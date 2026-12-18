"""The crash button: kill a real process mid-stream, recover, compare with the oracle.

A child process streams synthetic events into a scratch engine directory. This process
kills it with SIGKILL, reopens the directory (which runs recovery), then recomputes the
views from the surviving log with the batch oracle and compares.
"""

from __future__ import annotations

import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from timemachine import oracle
from timemachine.datasets import DATASETS
from timemachine.engine import Engine
from timemachine.events import Domain
from timemachine.generator import GenConfig, generate

LAB_DOMAIN = Domain(epoch=date(2025, 1, 1))
CHECKPOINT_EVERY = 1000
BATCH = 10
ENTITIES = 40_000


@dataclass(frozen=True)
class CrashReport:
    dataset: str
    killed_mid_stream: bool
    kill_after_seconds: float
    events_durable: int  # log entries that survived the kill
    checkpoint_seq: int  # the checkpoint recovery started from
    events_replayed: int
    recovery_ms: float
    log_chain_verified: bool
    days_compared: list[int]
    views_match_oracle: bool
    oracle_ms: float
    mismatches: list[int]


def child_main(directory: str, dataset_key: str, seed: int) -> None:
    """The process that gets killed. Ingests until done or dead."""
    cfg = GenConfig(domain=LAB_DOMAIN, dataset=DATASETS[dataset_key], seed=seed, entities=ENTITIES)
    arrived = generate(cfg)
    engine = Engine(Path(directory), LAB_DOMAIN, checkpoint_every=CHECKPOINT_EVERY, retain=2)
    print("ready", flush=True)
    for i in range(0, len(arrived), BATCH):
        batch = arrived[i : i + BATCH]
        engine.ingest([a.event for a in batch], batch[-1].system_time)
    print("done", flush=True)


def run(dataset_key: str, seed: int, kill_after_seconds: float, scratch: Path) -> CrashReport:
    scratch.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=f"{dataset_key}-", dir=scratch))
    try:
        child = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "timemachine_api.crashlab",
                str(directory),
                dataset_key,
                str(seed),
            ],
            stdout=subprocess.PIPE,
        )
        assert child.stdout is not None
        if child.stdout.readline().strip() != b"ready":
            child.kill()
            raise RuntimeError("the child process did not start")
        time.sleep(kill_after_seconds)
        child.send_signal(signal.SIGKILL)
        finished = b"done" in child.stdout.read()
        child.wait()

        started = time.perf_counter()
        engine = Engine(directory, LAB_DOMAIN, checkpoint_every=0)
        recovery_ms = (time.perf_counter() - started) * 1000
        try:
            metrics = engine.metrics()
            verified = engine.log.verify() == metrics.head_seq
            events = [e for _, e in engine.log.read(0, metrics.head_seq)]
            days = sorted({*range(30, LAB_DOMAIN.days, 97), LAB_DOMAIN.days - 1})
            started = time.perf_counter()
            mismatches = [
                day
                for day in days
                if engine.views.snapshot(day) != oracle.snapshot(events, LAB_DOMAIN, day)
            ]
            oracle_ms = (time.perf_counter() - started) * 1000
        finally:
            engine.close()
        return CrashReport(
            dataset=dataset_key,
            killed_mid_stream=not finished,
            kill_after_seconds=kill_after_seconds,
            events_durable=metrics.head_seq,
            checkpoint_seq=metrics.recovered_from_seq,
            events_replayed=metrics.head_seq - metrics.recovered_from_seq,
            recovery_ms=recovery_ms,
            log_chain_verified=verified,
            days_compared=days,
            views_match_oracle=not mismatches,
            oracle_ms=oracle_ms,
            mismatches=mismatches,
        )
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def report_dict(report: CrashReport) -> dict[str, object]:
    return asdict(report)


if __name__ == "__main__":
    child_main(sys.argv[1], sys.argv[2], int(sys.argv[3]))
