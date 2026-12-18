"""Benchmarks. Every number in the README comes from a run of this file.

Usage: python -m bench.run [--sizes 10000,100000,1000000] [--out bench/results/results.json]

It grows one engine to each size in turn and, at each size, measures:
  - time per single update (incremental maintenance),
  - time of a full recompute three ways: Python rebuild, Python oracle, DuckDB SQL,
  - time-travel query latency,
  - recovery time.
The full recomputes are checked to give the engine's answers before timing is recorded.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb

from bench import duckdb_recompute
from timemachine import checkpoint, oracle
from timemachine.datasets import CLAIMS
from timemachine.engine import Engine
from timemachine.events import Domain, Event
from timemachine.generator import Arrival, GenConfig, generate
from timemachine.rules import entity_atoms
from timemachine.views import Views

DOMAIN = Domain(epoch=date(2025, 1, 1))
LAST_DAY = DOMAIN.days - 1
CHECKPOINT_EVERY = 5000
BUILD_BATCH = 1000
SINGLE_UPDATES = 2000
QUERIES = 200
ORACLE_MAX = 1_000_000  # the Python oracle holds every event in memory
FULL_REPLAY_MAX = 1_000_000


class Stream:
    """An endless seeded stream of arrivals, generated a chunk of entities at a time.

    Each chunk covers the whole calendar, so arrival times restart per chunk. The log
    raises them to be non-decreasing. That is fine for timing and is stated in the README.
    """

    def __init__(self) -> None:
        self._chunk = 0
        self._buffer: list[Arrival] = []

    def take(self, n: int) -> list[Event]:
        while len(self._buffer) < n:
            cfg = GenConfig(
                domain=DOMAIN,
                dataset=CLAIMS,
                seed=1000 + self._chunk,
                entities=20_000,
                entity_prefix=f"B{self._chunk:04d}-",
            )
            self._buffer.extend(generate(cfg))
            self._chunk += 1
        out, self._buffer = self._buffer[:n], self._buffer[n:]
        return [a.event for a in out]


def _percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(p * len(ordered)))]


def _summary(seconds: list[float]) -> dict[str, float]:
    return {
        "mean_us": statistics.fmean(seconds) * 1e6,
        "p50_us": _percentile(seconds, 0.50) * 1e6,
        "p95_us": _percentile(seconds, 0.95) * 1e6,
    }


def python_rebuild(engine: Engine) -> tuple[float, Views]:
    """Full recompute using the engine's own rules: every entity once, into empty views."""
    started = time.perf_counter()
    views = Views(DOMAIN)
    current: str | None = None
    events: list[Event] = []
    for entity_id, body in engine.log.read_by_entity(engine.log.head_seq):
        if entity_id != current:
            if events:
                views.apply(entity_atoms(events, DOMAIN))
            current, events = entity_id, []
        events.append(Event.from_body(body))
    if events:
        views.apply(entity_atoms(events, DOMAIN))
    return time.perf_counter() - started, views


def measure(
    engine: Engine, directory: Path, stream: Stream, scratch: Path, target: int
) -> dict[str, Any]:
    out: dict[str, Any] = {}

    # 1. Incremental: one event per ingest call, durable append plus view update.
    before = engine.metrics()
    end_to_end = []
    stamp = engine.log.head_time
    for event in stream.take(SINGLE_UPDATES):
        started = time.perf_counter()
        engine.ingest([event], stamp)
        end_to_end.append(time.perf_counter() - started)
    after = engine.metrics()
    applied = after.events_applied - before.events_applied
    out["events"] = engine.log.head_seq
    out["incremental_end_to_end"] = _summary(end_to_end)
    out["incremental_apply_only_mean_us"] = (
        (after.apply_seconds - before.apply_seconds) / applied * 1e6 if applied else None
    )
    out["state_bytes"] = after.state_bytes
    out["log_bytes"] = after.log_bytes
    expected = engine.views.snapshot(LAST_DAY)
    per_update = out["incremental_end_to_end"]["mean_us"] / 1e6

    # 2. Full recompute, Python, with the engine's rules.
    seconds, rebuilt = python_rebuild(engine)
    assert rebuilt.serialize() == engine.views.serialize(), "python rebuild disagrees"
    out["recompute_python_s"] = seconds

    # 3. Full recompute, the naive Python oracle.
    if target <= ORACLE_MAX:
        started = time.perf_counter()
        events = [e for _, e in engine.log.read(0, engine.log.head_seq)]
        got = oracle.snapshot(events, DOMAIN, LAST_DAY)
        out["recompute_oracle_s"] = time.perf_counter() - started
        assert got == expected, "oracle disagrees"
        del events
    else:
        out["recompute_oracle_s"] = None

    # 4. Full recompute, DuckDB SQL over the same events.
    csv_path = scratch / "events.csv"
    started = time.perf_counter()
    bodies = (body for _, body in engine.log.read_by_entity(engine.log.head_seq))
    duckdb_recompute.write_csv(csv_path, bodies)
    conn = duckdb.connect()
    duckdb_recompute.load(conn, csv_path)
    out["duckdb_export_and_load_s"] = time.perf_counter() - started
    runs = []
    for _ in range(3):
        started = time.perf_counter()
        got = duckdb_recompute.snapshot(conn, DOMAIN, LAST_DAY)
        runs.append(time.perf_counter() - started)
    assert got == expected, "duckdb disagrees"
    conn.close()
    csv_path.unlink()
    out["recompute_duckdb_s"] = statistics.median(runs)
    out["recompute_duckdb_runs_s"] = runs

    # 5. Ratios. Above 1 means one incremental update is cheaper than one recompute.
    out["ratio_python_recompute_over_update"] = out["recompute_python_s"] / per_update
    out["ratio_duckdb_recompute_over_update"] = out["recompute_duckdb_s"] / per_update
    # If you refresh once per B events, incremental costs B updates. It loses once B
    # exceeds this number.
    out["breakeven_batch_vs_duckdb"] = out["recompute_duckdb_s"] / per_update

    # 6. Query latency.
    head = engine.log.head_seq
    live = []
    for i in range(QUERIES):
        day = (i * 37) % DOMAIN.days
        started = time.perf_counter()
        engine.views.snapshot(day)
        live.append(time.perf_counter() - started)
    out["query_as_of_live"] = _summary(live)
    travel = []
    for i in range(QUERIES):
        seq = (i * 7919 * 104729) % head + 1
        day = (i * 37) % DOMAIN.days
        started = time.perf_counter()
        engine.at(seq).snapshot(day)
        travel.append(time.perf_counter() - started)
    out["query_time_travel"] = _summary(travel)
    out["query_time_travel_checkpoint_every"] = CHECKPOINT_EVERY

    # 7. Recovery from the newest checkpoint.
    engine.close()
    started = time.perf_counter()
    reopened = Engine(directory, DOMAIN, checkpoint_every=CHECKPOINT_EVERY, retain=None)
    out["recovery_from_checkpoint_s"] = time.perf_counter() - started
    m = reopened.metrics()
    out["recovery_from_checkpoint_replayed"] = m.head_seq - m.recovered_from_seq
    assert reopened.views.serialize() == rebuilt.serialize(), "recovery disagrees"
    reopened.close()

    # 8. Recovery with no checkpoint at all: replay the whole log.
    if target <= FULL_REPLAY_MAX:
        hidden = scratch / "hidden"
        hidden.mkdir()
        for seq in checkpoint.list_seqs(directory):
            path = checkpoint.path_for(directory, seq)
            path.rename(hidden / path.name)
        started = time.perf_counter()
        cold = Engine(directory, DOMAIN, checkpoint_every=0)
        out["recovery_full_replay_s"] = time.perf_counter() - started
        assert cold.views.serialize() == rebuilt.serialize(), "full replay disagrees"
        cold.close()
        for path in hidden.iterdir():
            path.rename(directory / path.name)
        hidden.rmdir()
    else:
        out["recovery_full_replay_s"] = None
    return out


def hardware() -> dict[str, Any]:
    def sysctl(name: str) -> str:
        try:
            return subprocess.run(
                ["sysctl", "-n", name], capture_output=True, text=True, check=True
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return ""

    memory = sysctl("hw.memsize")
    return {
        "cpu": sysctl("machdep.cpu.brand_string") or platform.processor(),
        "cores": os.cpu_count(),
        "memory_gb": round(int(memory) / 2**30) if memory else None,
        "machine": platform.machine(),
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "duckdb": duckdb.__version__,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", default="10000,100000,1000000")
    parser.add_argument("--out", default="bench/results/results.json")
    args = parser.parse_args()
    sizes = sorted(int(s) for s in args.sizes.split(","))

    Path("data").mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="bench-", dir="data"))
    directory, scratch = root / "engine", root / "scratch"
    scratch.mkdir()
    stream = Stream()
    results = []
    try:
        for size in sizes:
            engine = Engine(directory, DOMAIN, checkpoint_every=CHECKPOINT_EVERY, retain=None)
            started, start_seq = time.perf_counter(), engine.log.head_seq
            while engine.log.head_seq < size:
                batch = stream.take(min(BUILD_BATCH, size - engine.log.head_seq))
                engine.ingest(batch, engine.log.head_time)
            build_seconds = time.perf_counter() - started
            build_events = engine.log.head_seq - start_seq
            row = measure(engine, directory, stream, scratch, size)
            row["target_events"] = size
            row["ingest_events_per_second_batched"] = build_events / build_seconds
            results.append(row)
            print(json.dumps(row), flush=True)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "command": "python -m bench.run " + " ".join(sys.argv[1:]),
        "hardware": hardware(),
        "conditions": {
            "dataset": "claims (synthetic)",
            "calendar_days": DOMAIN.days,
            "checkpoint_every": CHECKPOINT_EVERY,
            "build_batch": BUILD_BATCH,
            "single_updates_timed": SINGLE_UPDATES,
            "queries_timed": QUERIES,
            "sqlite_synchronous": "FULL",
            "duckdb_timing": "query only, median of 3, events already loaded in memory",
        },
        "sizes": results,
    }
    out.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
