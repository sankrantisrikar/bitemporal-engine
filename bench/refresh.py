"""Matched refresh benchmark: the incremental engine against a DuckDB full recompute.

Usage: python -m bench.refresh [--sizes 10000,100000,1000000] [--out FILE]

One refresh is the same job for both systems: B new events arrive, they are made durable on
disk, and all three views are answered for the last day. Both start from a store on disk
that already holds N events, and both are given the same new events in the same order.

Every (size, batch, system) case runs in its own process, so peak memory belongs to that case
alone. Cases run one at a time. The two systems' final answers must be equal, or the run
fails and writes nothing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from bench import duckdb_recompute
from bench.run import BUILD_BATCH, CHECKPOINT_EVERY, DOMAIN, LAST_DAY, Stream, hardware
from timemachine.engine import Engine
from timemachine.events import Event
from timemachine.snapshot import Snapshot

ROUNDS = {1: 50, 100: 15, 1_000: 9, 10_000: 5}  # batch size -> timed refreshes
SYSTEMS = ("engine", "duckdb")
MB = 1024 * 1024


def _peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / MB if sys.platform == "darwin" else peak / 1024


def _digest(snapshot: Snapshot) -> str:
    parts = (sorted(snapshot.rejection.items()), sorted(snapshot.settle.items()), snapshot.aging)
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def _bodies(path: Path, count: int) -> list[Event]:
    with open(path, "rb") as f:
        return [Event.from_body(next(f)) for _ in range(count)]


def build(size: int, directory: Path) -> None:
    """Fill both stores with the same events, and set aside the events still to come."""
    stream = Stream()
    engine = Engine(directory / "engine", DOMAIN, checkpoint_every=CHECKPOINT_EVERY)
    while engine.log.head_seq < size:
        batch = stream.take(min(BUILD_BATCH, size - engine.log.head_seq))
        engine.ingest(batch, engine.log.head_time)
    csv_path = directory / "events.csv"
    duckdb_recompute.write_csv(
        csv_path, (body for _, body in engine.log.read_by_entity(engine.log.head_seq))
    )
    conn = duckdb.connect(str(directory / "duck.db"))
    duckdb_recompute.load(conn, csv_path)
    conn.close()
    csv_path.unlink()

    # The stream repeats events on purpose. The engine drops repeats and the DuckDB table does
    # not, so both are given distinct new events and do the same work.
    seen: set[str] = set()
    needed = max(batch * rounds for batch, rounds in ROUNDS.items())
    with open(directory / "next.jsonl", "wb") as f:
        while len(seen) < needed:
            for event in stream.take(BUILD_BATCH):
                known = engine.log.entity_events(event.entity_id, engine.log.head_seq)
                if event.event_id in seen or event in known:
                    continue
                seen.add(event.event_id)
                f.write(event.body + b"\n")
    engine.close()


def _case(system: str, batch: int, directory: Path) -> dict[str, Any]:
    rounds = ROUNDS[batch]
    events = _bodies(directory / "next.jsonl", batch * rounds)
    ingest, answer = [], []
    snapshot: Snapshot | None = None
    if system == "engine":
        engine = Engine(directory / "engine", DOMAIN, checkpoint_every=CHECKPOINT_EVERY)
        for i in range(rounds):
            new = events[i * batch : (i + 1) * batch]
            t0 = time.perf_counter()
            engine.ingest(new, engine.log.head_time)
            t1 = time.perf_counter()
            snapshot = engine.views.snapshot(LAST_DAY)
            t2 = time.perf_counter()
            ingest.append(t1 - t0)
            answer.append(t2 - t1)
        held = engine.log.head_seq
        engine.close()
        disk = sum(p.stat().st_size for p in (directory / "engine").iterdir())
    else:
        conn = duckdb.connect(str(directory / "duck.db"))
        csv_path = directory / "batch.csv"
        for i in range(rounds):
            new = events[i * batch : (i + 1) * batch]
            t0 = time.perf_counter()
            duckdb_recompute.append(conn, new, csv_path)
            t1 = time.perf_counter()
            snapshot = duckdb_recompute.snapshot(conn, DOMAIN, LAST_DAY)
            t2 = time.perf_counter()
            ingest.append(t1 - t0)
            answer.append(t2 - t1)
        row = conn.execute("SELECT count(*) FROM ev").fetchone()
        assert row is not None
        held = row[0]
        conn.close()
        disk = (directory / "duck.db").stat().st_size
    assert snapshot is not None
    total = [a + b for a, b in zip(ingest, answer, strict=True)]
    return {
        "system": system,
        "batch": batch,
        "rounds": rounds,
        "refresh_s": {"median": statistics.median(total), "min": min(total), "max": max(total)},
        "ingest_median_s": statistics.median(ingest),
        "answer_median_s": statistics.median(answer),
        "peak_rss_mb": _peak_rss_mb(),
        "disk_mb": disk / MB,
        "events_at_end": held,
        "answer_digest": _digest(snapshot),
    }


def _spawn(*args: str) -> str:
    done = subprocess.run(
        [sys.executable, "-m", "bench.refresh", *args], capture_output=True, text=True
    )
    if done.returncode:
        raise RuntimeError(done.stderr)
    return done.stdout


def measure(size: int, built: Path) -> dict[str, Any]:
    cases = []
    for batch in ROUNDS:
        pair = []
        for system in SYSTEMS:
            work = built.parent / "work"
            shutil.copytree(built, work)
            try:
                pair.append(json.loads(_spawn("--case", system, str(batch), str(work))))
            finally:
                shutil.rmtree(work)
        engine, duck = pair
        assert engine["events_at_end"] == duck["events_at_end"], "different events were loaded"
        assert engine["answer_digest"] == duck["answer_digest"], "the answers differ"
        ratio = duck["refresh_s"]["median"] / engine["refresh_s"]["median"]
        cases.append(
            {"batch": batch, "duckdb_over_engine": ratio, "engine": engine, "duckdb": duck}
        )
        cells = [
            f"{c['system']} {c['refresh_s']['median'] * 1000:9.2f} ms {c['peak_rss_mb']:5.0f} MB"
            for c in pair
        ]
        print(
            f"{size:>9,} events, batch {batch:>6,}: {', '.join(cells)}, ratio {ratio:.2f}",
            flush=True,
        )
    return {"events": size, "cases": cases}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", default="10000,100000,1000000")
    parser.add_argument("--out", default="bench/results/refresh.json")
    parser.add_argument("--build", nargs=2, metavar=("SIZE", "DIR"), help=argparse.SUPPRESS)
    parser.add_argument(
        "--case", nargs=3, metavar=("SYSTEM", "BATCH", "DIR"), help=argparse.SUPPRESS
    )
    args = parser.parse_args()
    if args.build:
        build(int(args.build[0]), Path(args.build[1]))
        return
    if args.case:
        print(json.dumps(_case(args.case[0], int(args.case[1]), Path(args.case[2]))))
        return

    sizes = sorted(int(s) for s in args.sizes.split(","))
    Path("data").mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="refresh-", dir="data"))
    try:
        # Building is not timed, so sizes are built side by side. Timing starts after.
        for size in sizes:
            (root / str(size) / "built").mkdir(parents=True)
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda n: _spawn("--build", str(n), str(root / str(n) / "built")), sizes))
        results = [measure(size, root / str(size) / "built") for size in sizes]
    finally:
        shutil.rmtree(root, ignore_errors=True)
    payload = {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "command": "python -m bench.refresh " + " ".join(sys.argv[1:]),
        "hardware": hardware(),
        "conditions": {
            "dataset": "claims (synthetic)",
            "refresh": "append B new events durably, then answer all three views for one day",
            "isolation": "one process per case, cases run one at a time",
            "peak_rss": "ru_maxrss of the case's process, including the interpreter",
            "engine": f"SQLite synchronous=FULL, checkpoint every {CHECKPOINT_EVERY} events",
            "duckdb": "database file on disk, default settings, all cores, no duplicate check",
        },
        "sizes": results,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
