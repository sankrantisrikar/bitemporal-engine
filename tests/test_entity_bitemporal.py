"""Entity-level bitemporal queries: as_of (valid time) and as_known (system time)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from hypothesis import given

from tests import stats
from tests.strategies import DOMAIN, ENTITIES, arrivals
from timemachine import oracle
from timemachine.engine import Engine
from timemachine.events import Domain, Event, InvalidEvent, Kind
from timemachine.rules import EntityState, Status


def _matches(state: EntityState, expected: oracle.EntityOnDay | None) -> bool:
    if expected is None:
        return state.status is Status.UNKNOWN
    return (state.group, state.amount_cents, state.open_day) == (
        expected.group,
        expected.amount_cents,
        expected.open_day,
    ) and (state.first_decision, state.settled_day) == (
        expected.first_decision,
        expected.settled_day,
    )


@given(arrivals())
def test_entity_queries_match_oracle_and_past_answers_never_change(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event]
) -> None:
    stats.count("entity_bitemporal.histories")
    engine = Engine(tmp_path_factory.mktemp("e"), DOMAIN)
    days = range(DOMAIN.days)
    recorded: list[dict[tuple[str, int], EntityState]] = []
    for n, event in enumerate(events, start=1):
        engine.ingest([event], system_time=n)
        now = {(c, v): engine.entity(c, as_of=v) for c in ENTITIES for v in days}
        for (c, v), state in now.items():
            known = [e for e in events[:n] if e.entity_id == c]
            assert _matches(state, oracle.entity_on_day(known, v))
        recorded.append(now)
    for n, then in enumerate(recorded, start=1):
        for (c, v), state in then.items():
            assert engine.entity(c, as_of=v, as_known=n) == state
    engine.close()


def test_status_labels(tmp_path: Path) -> None:
    domain = Domain(epoch=date(2026, 3, 1), days=64)
    engine = Engine(tmp_path, domain)
    engine.ingest(
        [
            Event("X", Kind.OPEN, 1, group="P", amount_cents=500),
            Event("X", Kind.REJECT, 5),
            Event("X", Kind.CONTEST, 9),
            Event("X", Kind.SETTLE, 20),
            Event("X", Kind.REVERSE, 30),
        ],
        system_time=1,
    )
    seen = [engine.entity("X", as_of=d).status for d in (0, 1, 5, 9, 20, 30)]
    assert seen == [
        Status.UNKNOWN,
        Status.OPEN,
        Status.REJECTED,
        Status.CONTESTED,
        Status.SETTLED,
        Status.REVERSED,
    ]
    assert engine.entity("X").first_decision is Kind.REJECT
    assert engine.entity("X", as_known=0).status is Status.UNKNOWN
    assert engine.entity("nobody").status is Status.UNKNOWN


def test_invalid_event_rejects_whole_batch(tmp_path: Path) -> None:
    engine = Engine(tmp_path, DOMAIN)
    good = Event("A", Kind.OPEN, 1, group="P")
    with pytest.raises(InvalidEvent):
        engine.ingest([good, Event("A", Kind.SETTLE, DOMAIN.days)], system_time=1)
    assert engine.log.head_seq == 0
