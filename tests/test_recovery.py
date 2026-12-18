"""Property 5: crash at any write boundary, restart, reach the uninterrupted final state."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from claims_engine import checkpoint
from claims_engine.engine import Engine
from claims_engine.events import Domain, Event, Kind
from claims_engine.faults import CrashAt, Faults, SimulatedCrash
from claims_engine.generator import GenConfig, generate
from tests import stats
from tests.strategies import DOMAIN, arrivals

EVERY = 3  # checkpoint every 3 events, so most runs cross several checkpoints


def _batches(events: list[Event], size: int) -> list[list[Event]]:
    return [events[i : i + size] for i in range(0, len(events), size)]


def _open(directory: Path, faults: Faults | None = None) -> Engine:
    return Engine(directory, DOMAIN, checkpoint_every=EVERY, retain=2, faults=faults or Faults())


def _final(engine: Engine, directory: Path) -> tuple[bytes, bytes, int, bytes]:
    """Everything that must match: view bytes, log chain, and the newest checkpoint file."""
    seqs = checkpoint.list_seqs(directory)
    newest = checkpoint.path_for(directory, seqs[-1]).read_bytes() if seqs else b""
    out = (engine.views.serialize(), engine.log.head_chain, engine.log.head_seq, newest)
    assert engine.applied_seq == engine.log.head_seq
    assert engine.log.verify() == engine.log.head_seq
    engine.close()
    return out


def _uninterrupted(
    directory: Path, batches: list[list[Event]]
) -> tuple[CrashAt, tuple[bytes, bytes, int, bytes]]:
    counter = CrashAt(None)
    engine = _open(directory, counter)
    for n, batch in enumerate(batches, start=1):
        engine.ingest(batch, system_time=n)
    return counter, _final(engine, directory)


def _with_crashes(
    directory: Path, batches: list[list[Event]], crash_hits: list[int]
) -> tuple[bytes, bytes, int, bytes]:
    """Run to the end. Each entry in crash_hits kills the process once at that hit number,
    counted from the latest restart. After a crash the client retries the same batch."""
    pending = list(crash_hits)

    def start() -> Engine:
        """Open, which also recovers. A crash during recovery is followed by another open."""
        while True:
            faults = CrashAt(pending.pop(0)) if pending else Faults()
            try:
                return _open(directory, faults)
            except SimulatedCrash:
                stats.count("crash.injected")

    engine = start()
    for n, batch in enumerate(batches, start=1):
        while True:
            try:
                engine.ingest(batch, system_time=n)
                break
            except SimulatedCrash:
                stats.count("crash.injected")
                engine.close()  # drops the open transaction, as a dead process would
                engine = start()
    return _final(engine, directory)


@given(arrivals(max_events=14), st.integers(1, 5), st.data())
def test_crash_anywhere_then_recover(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event], size: int, data: st.DataObject
) -> None:
    stats.count("crash.histories")
    batches = _batches(events, size)
    counter, expected = _uninterrupted(tmp_path_factory.mktemp("ref"), batches)
    if counter.hits == 0:
        return
    hits = data.draw(
        st.lists(st.integers(0, counter.hits - 1), min_size=1, max_size=6, unique=True)
    )
    for hit in hits:
        got = _with_crashes(tmp_path_factory.mktemp("one"), batches, [hit])
        assert got == expected, f"crash at hit {hit} ({counter.points[hit]})"
    # Several crashes in one run, including crashes during recovery itself.
    chain = data.draw(st.lists(st.integers(0, max(1, counter.hits // 2)), min_size=2, max_size=5))
    assert _with_crashes(tmp_path_factory.mktemp("many"), batches, chain) == expected


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_every_single_crash_point_of_a_generated_run(tmp_path: Path, seed: int) -> None:
    """Exhaustive: kill at every hit of every fault point, one run per hit."""
    domain = Domain(epoch=date(2025, 1, 1), days=DOMAIN.days, dtp_cap=DOMAIN.dtp_cap)
    arrived = generate(GenConfig(domain=domain, seed=seed, claims=12, submit_span_days=10))
    events = [a.event for a in arrived]
    batches = _batches(events, 4)
    counter, expected = _uninterrupted(tmp_path / "ref", batches)
    assert set(counter.points) == {
        "log.mid_batch",
        "log.before_commit",
        "log.after_commit",
        "views.mid_apply",
        "ckpt.before_write",
        "ckpt.mid_write",
        "ckpt.before_rename",
        "ckpt.after_rename",
        "ckpt.before_prune",
    }
    for hit in range(counter.hits):
        got = _with_crashes(tmp_path / f"hit{hit}", batches, [hit])
        assert got == expected, f"crash at hit {hit} ({counter.points[hit]})"
    stats.count("crash.exhaustive_points", counter.hits)


def _three_events() -> list[Event]:
    return [
        Event("A", Kind.SUBMIT, 1, payer="P", billed_cents=100),
        Event("A", Kind.PAY, 5),
        Event("B", Kind.SUBMIT, 2, payer="Q", billed_cents=300),
    ]


@given(st.data())
def test_torn_or_corrupt_checkpoint_is_ignored(
    tmp_path_factory: pytest.TempPathFactory, data: st.DataObject
) -> None:
    directory = tmp_path_factory.mktemp("torn")
    engine = Engine(directory, DOMAIN, checkpoint_every=1, retain=None)
    engine.ingest(_three_events(), system_time=1)
    expected = engine.views.serialize()
    engine.close()
    for seq in checkpoint.list_seqs(directory):
        path = checkpoint.path_for(directory, seq)
        blob = path.read_bytes()
        if data.draw(st.booleans()):
            path.write_bytes(blob[: data.draw(st.integers(0, len(blob) - 1))])
        else:
            i = data.draw(st.integers(0, len(blob) - 1))
            path.write_bytes(blob[:i] + bytes([blob[i] ^ 0x01]) + blob[i + 1 :])
        with pytest.raises(checkpoint.CheckpointError):
            checkpoint.load(path, DOMAIN)
    stats.count("crash.corrupt_checkpoint_sets")
    reopened = Engine(directory, DOMAIN, checkpoint_every=0)
    assert reopened.metrics().recovered_from_seq == 0
    assert reopened.views.serialize() == expected
    reopened.close()


def test_recovery_starts_from_the_newest_good_checkpoint(tmp_path: Path) -> None:
    engine = Engine(tmp_path, DOMAIN, checkpoint_every=1, retain=None)
    engine.ingest(_three_events(), system_time=1)
    expected = engine.views.serialize()
    engine.close()
    assert checkpoint.list_seqs(tmp_path) == [1, 2, 3]
    checkpoint.path_for(tmp_path, 3).write_bytes(b"garbage")
    (tmp_path / "000000000009.tmp").write_bytes(b"half written")

    reopened = Engine(tmp_path, DOMAIN, checkpoint_every=0)
    assert reopened.metrics().recovered_from_seq == 2
    assert reopened.views.serialize() == expected
    assert not list(tmp_path.glob("*.tmp"))
    reopened.close()


def test_checkpoint_from_another_log_or_calendar_is_ignored(tmp_path: Path) -> None:
    a = Engine(tmp_path / "a", DOMAIN, checkpoint_every=1, retain=None)
    a.ingest(_three_events(), system_time=1)
    a.close()
    b = Engine(tmp_path / "b", DOMAIN, checkpoint_every=0)
    b.ingest(list(reversed(_three_events())), system_time=1)
    expected = b.views.serialize()
    b.close()
    # Same events in another order: every chain hash differs, so none of a's files fit b.
    for seq in (1, 2, 3):
        src = checkpoint.path_for(tmp_path / "a", seq)
        checkpoint.path_for(tmp_path / "b", seq).write_bytes(src.read_bytes())
    reopened = Engine(tmp_path / "b", DOMAIN, checkpoint_every=0)
    assert reopened.metrics().recovered_from_seq == 0
    assert reopened.views.serialize() == expected
    reopened.close()

    other_calendar = Domain(epoch=DOMAIN.epoch, days=DOMAIN.days, dtp_cap=DOMAIN.dtp_cap + 1)
    reopened = Engine(tmp_path / "a", other_calendar, checkpoint_every=0)
    assert reopened.metrics().recovered_from_seq == 0
    reopened.close()


def test_retention_keeps_the_newest_checkpoints(tmp_path: Path) -> None:
    engine = Engine(tmp_path, DOMAIN, checkpoint_every=1, retain=2)
    engine.ingest(_three_events(), system_time=1)
    assert checkpoint.list_seqs(tmp_path) == [2, 3]
    m = engine.metrics()
    assert (m.head_seq, m.applied_seq, m.checkpoint_seq, m.checkpoints) == (3, 3, 3, 2)
    assert m.events_applied == 3 and m.state_bytes > 0 and m.log_bytes > 0
    engine.close()


def test_walk_matches_at_and_uses_checkpoints(tmp_path: Path) -> None:
    domain = Domain(epoch=date(2025, 1, 1), days=128, dtp_cap=64)
    arrived = generate(GenConfig(domain=domain, seed=5, claims=40, submit_span_days=60))
    engine = Engine(tmp_path, domain, checkpoint_every=16, retain=None, past_cache=2)
    engine.ingest([a.event for a in arrived], system_time=1)
    head = engine.log.head_seq
    targets = [0, 1, 15, 16, 17, 40, head - 1, head, head + 5]
    walked = [(seq, views.digest()) for seq, views in engine.walk(targets)]
    assert [seq for seq, _ in walked] == [*targets[:-1], head]
    fresh = Engine(tmp_path / "fresh", domain, checkpoint_every=0)
    live = {0: fresh.views.digest()}
    for a in arrived:
        fresh.ingest([a.event], system_time=1)
        live[fresh.log.head_seq] = fresh.views.digest()
    for seq, digest in walked:
        assert digest == live[seq]
        assert engine.at(seq).digest() == digest
    with pytest.raises(ValueError):
        list(engine.walk([5, 4]))
    engine.close()
    fresh.close()


_CHILD = """
import sys
from datetime import date
from pathlib import Path
from claims_engine.engine import Engine
from claims_engine.events import Domain
from claims_engine.generator import GenConfig, generate

domain = Domain(epoch=date(2025, 1, 1), days=128, dtp_cap=64)
arrived = generate(GenConfig(domain=domain, seed=9, claims=1500, submit_span_days=60))
engine = Engine(Path(sys.argv[1]), domain, checkpoint_every=50, retain=2)
print("ready", flush=True)
for i in range(0, len(arrived), 7):
    batch = arrived[i : i + 7]
    engine.ingest([a.event for a in batch], batch[-1].system_time)
print("done", flush=True)
"""


def test_real_sigkill_then_recover(tmp_path: Path) -> None:
    """A sanity check with a real process and a real kill, not a simulated one."""
    domain = Domain(epoch=date(2025, 1, 1), days=128, dtp_cap=64)
    arrived = generate(GenConfig(domain=domain, seed=9, claims=1500, submit_span_days=60))

    def finish(directory: Path) -> tuple[bytes, bytes]:
        engine = Engine(directory, domain, checkpoint_every=50, retain=2)
        assert engine.applied_seq == engine.log.head_seq
        for i in range(0, len(arrived), 7):
            batch = arrived[i : i + 7]
            engine.ingest([a.event for a in batch], batch[-1].system_time)
        out = (engine.views.serialize(), engine.log.head_chain)
        assert engine.log.verify() == engine.log.head_seq
        engine.close()
        return out

    expected = finish(tmp_path / "ref")
    killed_midway = 0
    for n, delay in enumerate((0.05, 0.15, 0.3, 0.5)):
        directory = tmp_path / f"kill{n}"
        child = subprocess.Popen(
            [sys.executable, "-c", _CHILD, str(directory)],
            stdout=subprocess.PIPE,
            env={**os.environ, "PYTHONHASHSEED": "0"},
        )
        assert child.stdout is not None
        assert child.stdout.readline().strip() == b"ready"
        time.sleep(delay)
        child.send_signal(signal.SIGKILL)
        rest = child.stdout.read()
        child.wait()
        killed_midway += b"done" not in rest
        assert finish(directory) == expected
    assert killed_midway > 0, "every child finished before it was killed"
    stats.count("crash.real_sigkills", killed_midway)
