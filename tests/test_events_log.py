from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.strategies import DOMAIN, arrivals
from timemachine.events import Event, InvalidEvent, Kind, month_label, parse_month, validate
from timemachine.faults import CrashAt, SimulatedCrash
from timemachine.log import GENESIS, EventLog, LogCorruption, chain_step


def _fresh(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("log") / "log.db"


def test_event_id_depends_on_every_field() -> None:
    base = Event("A", Kind.SETTLE, 3, source_ref="1")
    assert base.event_id == Event("A", Kind.SETTLE, 3, source_ref="1").event_id
    others = [
        Event("B", Kind.SETTLE, 3, source_ref="1"),
        Event("A", Kind.REJECT, 3, source_ref="1"),
        Event("A", Kind.SETTLE, 4, source_ref="1"),
        Event("A", Kind.SETTLE, 3, source_ref="2"),
        Event("A", Kind.SETTLE, 3, source_ref="1", group="P"),
        Event("A", Kind.SETTLE, 3, source_ref="1", amount_cents=1),
        Event("A", Kind.SETTLE, 3, source_ref="1", amended_day=1),
        Event("A", Kind.SETTLE, 3, source_ref="1", target="x"),
    ]
    assert len({base.event_id, *(e.event_id for e in others)}) == 9


@given(arrivals())
def test_body_round_trip(events: list[Event]) -> None:
    for event in events:
        again = Event.from_body(event.body)
        assert again == event
        assert again.event_id == event.event_id


def test_month_labels() -> None:
    assert month_label(DOMAIN.month_of(0)) == "2025-01"
    assert month_label(DOMAIN.month_of(12)) == "2025-02"
    assert month_label(DOMAIN.month_of(39)) == "2025-02"
    assert parse_month("2025-02") == DOMAIN.month_of(12)


@pytest.mark.parametrize(
    "event",
    [
        Event("", Kind.SETTLE, 0),
        Event("A", Kind.SETTLE, -1),
        Event("A", Kind.SETTLE, DOMAIN.days),
        Event("A", Kind.OPEN, 0),
        Event("A", Kind.OPEN, 0, group="P", amount_cents=-1),
        Event("A", Kind.VOID, 0),
        Event("A", Kind.AMEND, 0, target="x", amended_day=DOMAIN.days),
    ],
)
def test_validate_rejects(event: Event) -> None:
    with pytest.raises(InvalidEvent):
        validate(event, DOMAIN)


@given(arrivals(), st.data())
def test_append_is_idempotent(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event], data: st.DataObject
) -> None:
    log = EventLog(_fresh(tmp_path_factory))
    assert log.append(events, 10) == len(events)
    head = (log.head_seq, log.head_chain, log.head_time)
    again = data.draw(st.lists(st.sampled_from(events), max_size=20)) if events else []
    assert log.append(again, 99) == 0
    assert (log.head_seq, log.head_chain, log.head_time) == head
    assert [e for _, e in log.read(0, log.head_seq)] == events
    assert log.verify() == len(events)
    log.close()


def test_duplicate_inside_one_batch(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "log.db")
    e = Event("A", Kind.SETTLE, 1)
    assert log.append([e, e, e], 5) == 1
    assert log.head_seq == 1


def test_log_survives_reopen_and_keeps_time_monotonic(tmp_path: Path) -> None:
    path = tmp_path / "log.db"
    log = EventLog(path)
    log.append([Event("A", Kind.OPEN, 1, group="P")], 100)
    log.append([Event("A", Kind.SETTLE, 2)], 50)  # clock went backwards
    log.append([Event("B", Kind.OPEN, 3, group="P")], 200)
    chain = log.head_chain
    log.close()

    log = EventLog(path)
    assert (log.head_seq, log.head_time, log.head_chain) == (3, 200, chain)
    assert [log.time_at_seq(s) for s in (1, 2, 3)] == [100, 100, 200]
    assert [log.seq_at_time(t) for t in (0, 99, 100, 150, 200, 999)] == [0, 0, 2, 2, 3, 3]
    assert [e.entity_id for e in log.entity_events("A", 3)] == ["A", "A"]
    assert len(log.entity_events("A", 1)) == 1
    assert log.chain_at(0) == GENESIS
    assert log.chain_at(3) == chain
    assert log.chain_at(4) is None


def test_chain_matches_definition(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "log.db")
    a, b = Event("A", Kind.SETTLE, 1), Event("A", Kind.SETTLE, 2)
    log.append([a, b], 1)
    assert log.head_chain == chain_step(chain_step(GENESIS, a.body), b.body)


@pytest.mark.parametrize(
    "tamper",
    [
        "UPDATE events SET body = CAST(replace(body, ':2}', ':3}') AS BLOB) WHERE seq = 2",
        "DELETE FROM events WHERE seq = 2",
        "UPDATE events SET chain = (SELECT chain FROM events WHERE seq = 1) WHERE seq = 3",
    ],
)
def test_verify_detects_tampering(tmp_path: Path, tamper: str) -> None:
    path = tmp_path / "log.db"
    log = EventLog(path)
    log.append([Event("A", Kind.SETTLE, d) for d in (1, 2, 3)], 1)
    assert log.verify() == 3
    log.close()
    conn = sqlite3.connect(path)
    conn.execute(tamper)
    conn.commit()
    conn.close()
    with pytest.raises(LogCorruption):
        EventLog(path).verify()


@pytest.mark.parametrize("crash_at", [0, 1, 2])
def test_crash_before_commit_stores_nothing(tmp_path: Path, crash_at: int) -> None:
    path = tmp_path / "log.db"
    log = EventLog(path, CrashAt(crash_at))
    with pytest.raises(SimulatedCrash):
        log.append([Event("A", Kind.SETTLE, 1), Event("A", Kind.SETTLE, 2)], 1)
    log.close()
    reopened = EventLog(path)
    assert reopened.head_seq == 0
    assert reopened.verify() == 0


def test_lateness_histogram(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "log.db")
    day_us = 86_400_000_000
    log.append([Event("A", Kind.SETTLE, 3)], (100 + 3) * day_us + 5)  # on time
    log.append([Event("A", Kind.SETTLE, 4)], (100 + 20) * day_us)  # 16 days late
    log.append([Event("A", Kind.SETTLE, 30)], (100 + 21) * day_us)  # arrives early: lag 0
    assert log.lateness(3, 100, 7, 7) == [(0, 0, 1), (0, 2, 1), (4, 0, 1)]
    assert log.lateness(1, 100, 7, 7) == [(0, 0, 1)]
