"""The correctness properties of the incremental views, checked against the oracle."""

from __future__ import annotations

import random
from datetime import date
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests import stats
from tests.strategies import DOMAIN, GROUPS, arrivals
from tests.test_oracle import DOMAIN as WORKED_DOMAIN
from tests.test_oracle import MARCH, WORKED
from timemachine import oracle
from timemachine.engine import Engine
from timemachine.events import Domain, Event, Kind
from timemachine.generator import GenConfig, generate
from timemachine.snapshot import Snapshot
from timemachine.views import Views

DAYS = range(-1, DOMAIN.days)


def _run(directory: Path, events: list[Event]) -> Engine:
    engine = Engine(directory, DOMAIN)
    for n, event in enumerate(events, start=1):
        engine.ingest([event], system_time=n)
    return engine


def _all_days(views: Views) -> list[Snapshot]:
    return [views.snapshot(v) for v in DAYS]


@given(arrivals())
def test_incremental_equals_batch_after_every_event(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event]
) -> None:
    """Property 3. Every view, at every as_of day, after every single event."""
    stats.count("incremental_equals_batch.histories")
    engine = Engine(tmp_path_factory.mktemp("e"), DOMAIN)
    for n, event in enumerate(events, start=1):
        engine.ingest([event], system_time=n)
        stats.count("incremental_equals_batch.events")
        for v in DAYS:
            assert engine.views.snapshot(v) == oracle.snapshot(events[:n], DOMAIN, v)
    for v in (0, DOMAIN.days // 2, DOMAIN.days - 1):
        expected = oracle.days_to_settle(events, DOMAIN, v)
        for group in GROUPS:
            values = expected.get(group, [])
            assert engine.views.settled_count(group, v) == len(values)
            for p in range(1, 101):
                want = oracle.percentile(values, p) if values else None
                assert engine.views.percentile(group, p, v) == want
    engine.close()


@given(arrivals(), st.randoms(use_true_random=False))
def test_order_independence(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event], rng: random.Random
) -> None:
    """Property 1. Any arrival order of the same events gives identical view state."""
    stats.count("order_independence.histories")
    shuffled = list(events)
    rng.shuffle(shuffled)
    a = _run(tmp_path_factory.mktemp("a"), events)
    b = _run(tmp_path_factory.mktemp("b"), shuffled)
    assert a.views.serialize() == b.views.serialize()
    assert _all_days(a.views) == _all_days(b.views)
    a.close()
    b.close()


@given(arrivals(), st.data())
def test_idempotence(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event], data: st.DataObject
) -> None:
    """Property 2. Delivering any events again, at any later point, changes nothing."""
    stats.count("idempotence.histories")
    clean = _run(tmp_path_factory.mktemp("a"), events)
    noisy = Engine(tmp_path_factory.mktemp("b"), DOMAIN)
    for n, event in enumerate(events, start=1):
        repeats = data.draw(st.lists(st.sampled_from(events[:n]), max_size=3))
        assert noisy.ingest([event, *repeats], system_time=n) == 1
        assert noisy.ingest(repeats, system_time=n) == 0
    assert noisy.log.head_seq == len(events)
    assert noisy.views.serialize() == clean.views.serialize()
    clean.close()
    noisy.close()


@given(arrivals())
def test_as_known_returns_what_the_system_returned_then(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event]
) -> None:
    """Property 4. Past answers never change, for every view and every as_of day."""
    stats.count("bitemporal_views.histories")
    engine = Engine(
        tmp_path_factory.mktemp("e"), DOMAIN, checkpoint_every=4, retain=None, past_cache=2
    )
    recorded = [_all_days(engine.views)]
    digests = [engine.views.digest()]
    for n, event in enumerate(events, start=1):
        engine.ingest([event], system_time=n)
        recorded.append(_all_days(engine.views))
        digests.append(engine.views.digest())
    for n, then in enumerate(recorded):
        past = engine.at(n)
        assert past.digest() == digests[n]
        assert _all_days(past) == then
    engine.close()


@given(arrivals())
def test_determinism_and_serialization_round_trip(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event]
) -> None:
    """Property 6. The same log gives byte-identical view state."""
    stats.count("determinism.histories")
    a = _run(tmp_path_factory.mktemp("a"), events)
    b = _run(tmp_path_factory.mktemp("b"), events)
    data = a.views.serialize()
    assert data == b.views.serialize()
    assert a.log.head_chain == b.log.head_chain
    restored = Views.deserialize(DOMAIN, data)
    assert restored.serialize() == data
    assert _all_days(restored) == _all_days(a.views)
    assert a.views.copy().serialize() == data
    a.close()
    b.close()


def test_worked_example_from_design(tmp_path: Path) -> None:
    engine = Engine(tmp_path, WORKED_DOMAIN)
    for n, event in enumerate(WORKED, start=1):
        engine.ingest([event], system_time=n)
    last = WORKED_DOMAIN.days - 1
    assert engine.views.rejection("ACME", MARCH) == (1, 2)
    assert engine.at(3).rejection("ACME", MARCH) == (0, 1)
    assert engine.views.rejection("ACME", MARCH, as_of=21) == (0, 1)
    assert engine.views.percentile("ACME", 50, as_of=31) == 18
    assert engine.views.percentile("ACME", 50, as_of=last) is None
    assert engine.views.aging(as_of=30) == ((1, 25000), (0, 0), (0, 0), (0, 0))
    assert engine.views.aging(as_of=44) == ((0, 0), (2, 65000), (0, 0), (0, 0))
    assert engine.views.groups() == ["ACME"]
    assert engine.views.months() == [MARCH]


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_generated_claims_match_oracle(tmp_path: Path, seed: int) -> None:
    """The realistic generator at the full default calendar, against the oracle."""
    domain = Domain(epoch=date(2025, 1, 1))
    arrived = generate(GenConfig(domain=domain, seed=seed, entities=400))
    engine = Engine(tmp_path, domain)
    known: dict[str, Event] = {}
    checkpoints = {len(arrived) // 3, 2 * len(arrived) // 3, len(arrived)}
    for start in range(0, len(arrived), 25):
        batch = arrived[start : start + 25]
        engine.ingest([a.event for a in batch], batch[-1].system_time)
        known.update((a.event.event_id, a.event) for a in batch)
        if any(start < c <= start + 25 for c in checkpoints):
            for v in (0, 45, 120, 200, 365, 500, domain.days - 1):
                assert engine.views.snapshot(v) == oracle.snapshot(known.values(), domain, v)
    assert engine.log.head_seq == len(known)
    stats.count("generated_differential.events", len(known))
    engine.close()


def test_latest_amend_wins_whatever_the_arrival_order(tmp_path: Path) -> None:
    opened = Event("X", Kind.OPEN, 2, group="P", amount_cents=100)
    early = Event(
        "X", Kind.AMEND, 5, target=opened.event_id, amended_day=2, group="P", amount_cents=7
    )
    late = Event(
        "X", Kind.AMEND, 9, target=opened.event_id, amended_day=2, group="P", amount_cents=9
    )
    for n, order in enumerate(
        ([opened, early, late], [late, opened, early], [early, late, opened])
    ):
        engine = _run(tmp_path / str(n), order)
        assert engine.views.aging(as_of=3) == ((1, 9), (0, 0), (0, 0), (0, 0))
        engine.close()


@pytest.mark.parametrize(
    "kinds",
    [
        (Kind.OPEN, Kind.SETTLE, Kind.REVERSE),
        (Kind.OPEN, Kind.REJECT, Kind.SETTLE),
        (Kind.OPEN, Kind.REJECT, Kind.CONTEST, Kind.SETTLE, Kind.REVERSE),
        (Kind.SETTLE, Kind.REVERSE, Kind.OPEN),
    ],
)
def test_same_day_events_follow_the_lifecycle_order(
    tmp_path: Path, kinds: tuple[Kind, ...]
) -> None:
    """Events on one day sort OPEN, REJECT, CONTEST, SETTLE, REVERSE, in any arrival order."""
    events = [Event("X", k, 3, group="P" if k is Kind.OPEN else "", amount_cents=5) for k in kinds]
    for n, order in enumerate((events, events[::-1])):
        engine = _run(tmp_path / str(n), order)
        for v in DAYS:
            assert engine.views.snapshot(v) == oracle.snapshot(events, DOMAIN, v)
        if Kind.REVERSE in kinds:  # the reversal always lands last, so nothing stays settled
            assert engine.views.settled_count("P") == 0
            assert engine.views.aging(as_of=3) == ((1, 5), (0, 0), (0, 0), (0, 0))
        engine.close()


@pytest.mark.parametrize("settle_day", [14, 15, 16, 39])
def test_days_to_settle_saturates_at_the_cap(tmp_path: Path, settle_day: int) -> None:
    """Values at or past the cap read as cap - 1. The edge is where this goes wrong."""
    events = [Event("X", Kind.OPEN, 0, group="P"), Event("X", Kind.SETTLE, settle_day)]
    engine = _run(tmp_path, events)
    assert engine.views.percentile("P", 50) == min(settle_day, DOMAIN.dts_cap - 1)
    assert engine.views.snapshot() == oracle.snapshot(events, DOMAIN, DOMAIN.days - 1)
    engine.close()
