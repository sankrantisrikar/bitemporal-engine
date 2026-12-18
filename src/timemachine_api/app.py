"""A thin HTTP API over one engine per dataset. All data is synthetic."""

from __future__ import annotations

import json
import random
import threading
import time
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from timemachine.datasets import DATASETS, Dataset
from timemachine.engine import Contribution, Engine
from timemachine.events import (
    Domain,
    Event,
    InvalidEvent,
    Kind,
    month_label,
    parse_month,
)
from timemachine.generator import DAY_US
from timemachine.rules import Tree, TreeKey
from timemachine.snapshot import AGING_BUCKETS
from timemachine.views import Views
from timemachine_api import crashlab

DOMAIN = Domain(epoch=date(2025, 1, 1))
EPOCH_UNIX_DAY = (DOMAIN.epoch - date(1970, 1, 1)).days
LATE_AFTER_DAYS = 2


class EventIn(BaseModel):
    entity_id: str
    kind: str  # in the dataset's own vocabulary, for example SUBMIT or CHARGEBACK
    valid_date: date
    group: str = ""
    amount_cents: int = 0
    amended_date: date | None = None
    target: str = ""
    source_ref: str = ""


class IngestIn(BaseModel):
    events: list[EventIn]
    system_time: datetime | None = None


def _us(when: datetime) -> int:
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return int(when.timestamp() * 1_000_000)


def _iso(system_time_us: int) -> str:
    return datetime.fromtimestamp(system_time_us / 1_000_000, tz=UTC).isoformat()


def _rate(rejected: int, decided: int) -> float | None:
    return rejected / decided if decided else None


class Store:
    """One engine and one lock per dataset. The lock keeps one request in an engine."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.engines = {
            key: Engine(data_dir / key, DOMAIN, checkpoint_every=1000, retain=None, past_cache=8)
            for key in DATASETS
        }
        self.locks = {key: threading.Lock() for key in DATASETS}
        self.cache: dict[tuple[Any, ...], Any] = {}

    def get(self, key: str) -> tuple[Dataset, Engine, threading.Lock]:
        if key not in DATASETS:
            raise HTTPException(404, f"unknown dataset {key!r}")
        return DATASETS[key], self.engines[key], self.locks[key]

    def close(self) -> None:
        for engine in self.engines.values():
            engine.close()


def _day(as_of: date | None) -> int:
    if as_of is None:
        return DOMAIN.days - 1
    return max(-1, min(DOMAIN.day_of(as_of), DOMAIN.days - 1))


def _seq(engine: Engine, as_known: datetime | None, as_known_seq: int | None) -> int:
    if as_known_seq is not None:
        return engine.known_seq(as_known_seq)
    if as_known is not None:
        return engine.log.seq_at_time(_us(as_known))
    return engine.log.head_seq


def _views_payload(views: Views, day: int) -> dict[str, Any]:
    snap = views.snapshot(day)
    return {
        "rejection": [
            {
                "group": group,
                "month": month_label(month),
                "rejected": rejected,
                "decided": decided,
                "rate": _rate(rejected, decided),
            }
            for (group, month), (rejected, decided) in sorted(snap.rejection.items())
        ],
        "settle": [
            {"group": group, "n": n, "p50": p50, "p90": p90}
            for group, (n, p50, p90) in sorted(snap.settle.items())
        ],
        "aging": [
            {"bucket": label, "count": count, "cents": cents}
            for label, (count, cents) in zip(AGING_BUCKETS, snap.aging, strict=True)
        ],
    }


def _label(event: Event, lag_days: int) -> str:
    if event.kind is Kind.AMEND:
        return "correction"
    if event.kind is Kind.VOID:
        return "retraction"
    if event.kind is Kind.REVERSE:
        return "reversal"
    return "late arrival" if lag_days > LATE_AFTER_DAYS else "on time"


def _event_row(dataset: Dataset, c: Contribution) -> dict[str, Any]:
    lag = c.system_time // DAY_US - EPOCH_UNIX_DAY - c.event.valid_day
    return {
        "seq": c.seq,
        "system_time": _iso(c.system_time),
        "entity_id": c.event.entity_id,
        "kind": dataset.kind_names[c.event.kind],
        "valid_date": DOMAIN.date_of(c.event.valid_day).isoformat(),
        "lag_days": lag,
        "label": _label(c.event, lag),
    }


def _merge(
    dataset: Dataset, parts: dict[str, list[Contribution]], values: bool = False
) -> list[dict[str, Any]]:
    """Join per-measure contributions into one row per log entry, in log order."""
    rows: dict[int, dict[str, Any]] = {}
    for name, contributions in parts.items():
        for c in contributions:
            row = rows.setdefault(c.seq, {**_event_row(dataset, c), "contributions": {}})
            row["contributions"][name] = c.delta
            if values:
                row["values"] = [{"days": x, "change": w} for x, w in sorted(c.by_x.items())]
    return [rows[seq] for seq in sorted(rows)]


def create_app(
    data_dir: Path, static_dir: Path | None = None, bench_dir: Path | None = None
) -> FastAPI:
    app = FastAPI(title="Time machine", description="Synthetic data only.")
    store = Store(data_dir)
    app.state.store = store

    @app.get("/api/datasets")
    def datasets() -> list[dict[str, Any]]:
        out = []
        for key, dataset in DATASETS.items():
            _, engine, lock = store.get(key)
            with lock:
                head = engine.log.head_seq
                first = engine.log.time_at_seq(1) if head else None
                out.append(
                    {
                        "key": key,
                        "title": dataset.title,
                        "entity_noun": dataset.entity_noun,
                        "group_noun": dataset.group_noun,
                        "kinds": [dataset.kind_names[k] for k in Kind],
                        "labels": {
                            "rejection": dataset.rejection_label,
                            "settle": dataset.settle_label,
                            "aging": dataset.aging_label,
                            "amount": dataset.amount_label,
                        },
                        "groups": engine.views.groups(),
                        "months": [month_label(m) for m in engine.views.months()],
                        "epoch": DOMAIN.epoch.isoformat(),
                        "days": DOMAIN.days,
                        "head_seq": head,
                        "first_system_time": _iso(first) if first is not None else None,
                        "last_system_time": _iso(engine.log.head_time) if head else None,
                    }
                )
        return out

    @app.post("/api/{key}/events")
    def ingest(key: str, body: IngestIn) -> dict[str, int]:
        dataset, engine, lock = store.get(key)
        events = []
        for e in body.events:
            try:
                kind = dataset.kind_of(e.kind)
            except KeyError:
                raise HTTPException(422, f"{e.kind!r} is not a kind of {key}") from None
            events.append(
                Event(
                    entity_id=e.entity_id,
                    kind=kind,
                    valid_day=DOMAIN.day_of(e.valid_date),
                    group=e.group,
                    amount_cents=e.amount_cents,
                    amended_day=DOMAIN.day_of(e.amended_date) if e.amended_date else 0,
                    target=e.target,
                    source_ref=e.source_ref,
                )
            )
        stamp = _us(body.system_time) if body.system_time else int(time.time() * 1_000_000)
        with lock:
            try:
                stored = engine.ingest(events, stamp)
            except InvalidEvent as error:
                raise HTTPException(422, str(error)) from None
            return {
                "stored": stored,
                "duplicates": len(events) - stored,
                "head_seq": engine.log.head_seq,
            }

    @app.get("/api/{key}/views")
    def views(
        key: str,
        as_of: date | None = None,
        as_known: datetime | None = None,
        as_known_seq: int | None = None,
    ) -> dict[str, Any]:
        _, engine, lock = store.get(key)
        with lock:
            seq = _seq(engine, as_known, as_known_seq)
            day = _day(as_of)
            return {
                "as_of": DOMAIN.date_of(day).isoformat(),
                "as_known_seq": seq,
                "head_seq": engine.log.head_seq,
                **_views_payload(engine.at(seq), day),
            }

    @app.get("/api/{key}/restatement")
    def restatement(
        key: str,
        group: str,
        month: str,
        points: Annotated[int, Query(ge=2, le=200)] = 60,
    ) -> list[dict[str, Any]]:
        """How one cell of the rejection view read at evenly spaced system times."""
        try:
            parse_month(month)
        except ValueError:
            raise HTTPException(422, "month must look like 2025-03") from None
        _, engine, lock = store.get(key)
        with lock:
            head = engine.log.head_seq
            cache_key = ("restatement", key, group, month, points, head)
            if cache_key not in store.cache and head:
                # Sample from the start of the month to 240 days later, inside the log's
                # own time range. That is where the number moves.
                cell = parse_month(month)
                month_start = date(cell // 12, cell % 12 + 1, 1)
                opens = ((month_start - date(1970, 1, 1)).days) * DAY_US
                first = max(engine.log.time_at_seq(1), opens)
                last = max(first, min(engine.log.head_time, opens + 240 * DAY_US))
                times = [first + (last - first) * i // (points - 1) for i in range(points)]
                seqs = [engine.log.seq_at_time(t) for t in times]
                rows = []
                for when, (seq, past) in zip(times, engine.walk(seqs), strict=True):
                    rejected, decided = past.rejection(group, cell)
                    rows.append(
                        {
                            "system_time": _iso(when),
                            "seq": seq,
                            "rejected": rejected,
                            "decided": decided,
                            "rate": _rate(rejected, decided),
                        }
                    )
                store.cache[cache_key] = rows
            return list(store.cache.get(cache_key, []))

    @app.get("/api/{key}/explain")
    def explain(
        key: str,
        metric: str,
        from_known: datetime,
        to_known: datetime,
        group: str = "",
        month: str = "",
        bucket: int = 0,
        as_of: date | None = None,
    ) -> dict[str, Any]:
        """The exact events behind the change of one number between two system times."""
        dataset, engine, lock = store.get(key)
        with lock:
            start, end = (
                engine.log.seq_at_time(_us(from_known)),
                engine.log.seq_at_time(_us(to_known)),
            )
            if start > end:
                raise HTTPException(422, "from_known is after to_known")
            day = _day(as_of)
            then, now = engine.at(start), engine.at(end)
            if metric == "rejection":
                cell = parse_month(month)
                measures = {
                    "rejected": (TreeKey(Tree.REJECTED, group, cell), 0, 0),
                    "decided": (TreeKey(Tree.DECIDED, group, cell), 0, 0),
                }
            elif metric == "settle":
                measures = {
                    "settled": (TreeKey(Tree.DAYS_TO_SETTLE, group, 0), 0, DOMAIN.dts_cap - 1)
                }
            elif metric == "aging":
                if not 0 <= bucket < len(AGING_BUCKETS):
                    raise HTTPException(422, "bucket must be 0 to 3")
                lo, hi = engine.views.aging_range(bucket, day)
                measures = {
                    "count": (TreeKey(Tree.OPEN_COUNT, "", 0), lo, hi),
                    "cents": (TreeKey(Tree.OPEN_CENTS, "", 0), lo, hi),
                }
            else:
                raise HTTPException(422, "metric must be rejection, settle or aging")
            parts = {
                name: engine.explain(tree, lo, hi, day, start, end)
                for name, (tree, lo, hi) in measures.items()
            }
            before = {n: then.measure(t, lo, hi, day) for n, (t, lo, hi) in measures.items()}
            after = {n: now.measure(t, lo, hi, day) for n, (t, lo, hi) in measures.items()}
            summed = {n: sum(c.delta for c in cs) for n, cs in parts.items()}
            out: dict[str, Any] = {
                "metric": metric,
                "as_of": DOMAIN.date_of(day).isoformat(),
                "from_seq": start,
                "to_seq": end,
                "entries_scanned": end - start,
                "before": before,
                "after": after,
                "sum_of_contributions": summed,
                "sums_match": all(before[n] + summed[n] == after[n] for n in measures),
                "events": _merge(dataset, parts, values=metric == "settle"),
            }
            if metric == "settle":
                out["percentiles"] = {
                    "before": {p: then.percentile(group, p, day) for p in (50, 90)},
                    "after": {p: now.percentile(group, p, day) for p in (50, 90)},
                }
            return out

    @app.get("/api/{key}/lateness")
    def lateness(
        key: str, as_known: datetime | None = None, as_known_seq: int | None = None
    ) -> dict[str, Any]:
        """Counts of events by valid week and by how many days late they arrived."""
        _, engine, lock = store.get(key)
        with lock:
            seq = _seq(engine, as_known, as_known_seq)
            cache_key = ("lateness", key, seq)
            if cache_key not in store.cache:
                store.cache[cache_key] = engine.log.lateness(seq, EPOCH_UNIX_DAY, 7, 7)
            cells = store.cache[cache_key]
        return {
            "day_bin": 7,
            "lag_bin": 7,
            "cells": [
                {
                    "valid_week": DOMAIN.date_of(a * 7).isoformat(),
                    "lag_days": b * 7,
                    "count": n,
                }
                for a, b, n in cells
            ],
        }

    @app.get("/api/{key}/metrics")
    def metrics(key: str) -> dict[str, Any]:
        _, engine, lock = store.get(key)
        with lock:
            m = engine.metrics()
        out = asdict(m)
        out["events_per_second"] = (
            m.events_applied / m.apply_seconds if m.apply_seconds > 0 else None
        )
        out["last_batch_events_per_second"] = (
            m.last_batch_events / m.last_batch_seconds if m.last_batch_seconds > 0 else None
        )
        out["checkpoint_age_events"] = m.head_seq - m.checkpoint_seq
        out["checkpoint_age_seconds"] = (
            time.time() - m.checkpoint_unix_time if m.checkpoint_unix_time else None
        )
        return out

    @app.post("/api/{key}/crash")
    def crash(key: str) -> dict[str, Any]:
        """Kill a real ingesting process, recover, and compare with the oracle."""
        store.get(key)
        rng = random.Random()
        report = crashlab.run(
            key, rng.randrange(1_000_000), rng.uniform(0.4, 1.4), data_dir / "crashlab"
        )
        return crashlab.report_dict(report)

    @app.get("/api/bench")
    def bench() -> dict[str, Any]:
        path = (bench_dir or Path("bench/results")) / "results.json"
        if not path.exists():
            return {"available": False}
        return {"available": True, **json.loads(path.read_text())}

    if static_dir is not None and static_dir.exists():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="dashboard")
    return app
