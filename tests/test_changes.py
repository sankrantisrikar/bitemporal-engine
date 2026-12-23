"""The changed-row diff and per-event fates, against the oracle and by hand."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests import stats
from tests.strategies import DOMAIN, ENTITIES, arrivals
from timemachine import oracle
from timemachine.engine import Engine
from timemachine.events import BUSINESS_KINDS, Domain, Event, Kind
from timemachine.rules import Fate, Status, entity_state, fates


@given(arrivals(), st.data())
def test_changes_lists_exactly_the_entities_that_differ(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event], data: st.DataObject
) -> None:
    stats.count("changes.histories")
    engine = Engine(tmp_path_factory.mktemp("e"), DOMAIN)
    for n, event in enumerate(events, start=1):
        engine.ingest([event], system_time=n)
    start = data.draw(st.integers(0, len(events)))
    end = data.draw(st.integers(start, len(events)))
    for day in sorted({e.valid_day for e in events} | {DOMAIN.days - 1}):
        found = {c.entity_id: c for c in engine.changes(day, start, end)}
        for name in ENTITIES:
            known = [e for e in events if e.entity_id == name]
            then = [e for e in events[:start] if e.entity_id == name]
            now = [e for e in events[:end] if e.entity_id == name]
            if oracle.entity_on_day(then, day) != oracle.entity_on_day(now, day):
                assert name in found, "a changed entity is missing"
            if name in found:
                change = found[name]
                assert change.before == entity_state(then, day)
                assert change.after == entity_state(now, day)
                assert change.before != change.after
                assert [e for _, _, e in change.arrived] == [
                    e for e in events[start:end] if e in known
                ]
                stats.count("changes.rows")
    engine.close()


@given(arrivals())
def test_recompute_equals_the_live_views(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event]
) -> None:
    engine = Engine(tmp_path_factory.mktemp("e"), DOMAIN)
    engine.ingest(events, system_time=1)
    assert engine.recompute().serialize() == engine.views.serialize()
    engine.close()


@given(arrivals())
def test_fates_agree_with_the_oracle(events: list[Event]) -> None:
    """Voided and waiting events must be removable. Counting events must not be."""
    events = [e for e in events if e.entity_id == "A"]
    ids = {e.event_id for e in events if e.kind in BUSINESS_KINDS}
    for day in sorted({e.valid_day for e in events} | {DOMAIN.days - 1}):
        for event_id, fate in fates(events, day).items():
            event = next(e for e in events if e.event_id == event_id)
            without = [e for e in events if e.event_id != event_id]
            same = oracle.entity_on_day(without, day) == oracle.entity_on_day(events, day)
            if fate in (Fate.VOIDED, Fate.WAITING, Fate.LATER, Fate.NO_EFFECT):
                assert same, (fate, event)
            assert (fate is Fate.WAITING) == (
                event.kind not in BUSINESS_KINDS and event.target not in ids
            )
            stats.count(f"fates.{fate.value}")


def test_fates_by_hand() -> None:
    opened = Event("X", Kind.OPEN, 1, group="P", amount_cents=500)
    denied = Event("X", Kind.REJECT, 5)
    paid = Event("X", Kind.SETTLE, 20)
    resent = Event("X", Kind.OPEN, 3, group="P", amount_cents=900)
    void = Event("X", Kind.VOID, 9, target=denied.event_id)
    amend = Event("X", Kind.AMEND, 9, group="P", amended_day=1, amount_cents=700,
                  target=opened.event_id)  # fmt: skip
    lost = Event("X", Kind.VOID, 9, target="never arrived")
    events = [opened, denied, paid, resent, void, amend, lost]
    assert fates(events, 10) == {
        opened.event_id: Fate.AMENDED,
        denied.event_id: Fate.VOIDED,
        paid.event_id: Fate.LATER,
        resent.event_id: Fate.NO_EFFECT,
        void.event_id: Fate.COUNTS,
        amend.event_id: Fate.COUNTS,
        lost.event_id: Fate.WAITING,
    }
    assert fates(events, 20)[paid.event_id] is Fate.COUNTS, "the as_of day is included"


def test_changes_across_a_retraction(tmp_path: Path) -> None:
    engine = Engine(tmp_path, Domain(epoch=date(2026, 3, 1), days=64))
    denied = Event("X", Kind.REJECT, 5)
    engine.ingest([Event("X", Kind.OPEN, 1, group="P", amount_cents=500), denied], 1)
    engine.ingest([Event("Y", Kind.OPEN, 2, group="P", amount_cents=100)], 2)
    engine.ingest([Event("X", Kind.VOID, 9, target=denied.event_id)], 3)
    (change,) = engine.changes(30, 3, 4)
    assert change.entity_id == "X"
    assert (change.before.status, change.after.status) == (Status.REJECTED, Status.OPEN)
    assert [seq for seq, _, _ in change.arrived] == [4]
    assert engine.changes(3, 3, 4) == [], "on day 3 the denial had not happened either way"
    assert engine.changes(30, 2, 2) == []
    engine.close()
