"""The batch oracle. Slow, simple, and written separately from the engine.

It never builds atoms and never updates anything in place. For a question "as of day v" it
works out where every entity stood on day v, puts the results in plain lists, and counts.
The engine's views must equal this on every generated history.

Time O(n log n) and space O(n) per call for n events.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from timemachine.events import Domain, Event, Kind
from timemachine.snapshot import Snapshot, nearest_rank

_ORDER = [Kind.OPEN, Kind.REJECT, Kind.CONTEST, Kind.SETTLE, Kind.REVERSE]


@dataclass
class EntityOnDay:
    group: str
    amount_cents: int
    open_day: int
    first_decision: Kind | None = None
    settled_day: int | None = None


def _corrected(events: list[Event]) -> list[tuple[int, int, str, Kind, str, int]]:
    """The business events after voids and amends, sorted into the order they happened."""
    rows = []
    for e in events:
        if e.kind not in _ORDER:
            continue
        if any(v.kind is Kind.VOID and v.target == e.event_id for v in events):
            continue
        day, group, amount = e.valid_day, e.group, e.amount_cents
        amends = [a for a in events if a.kind is Kind.AMEND and a.target == e.event_id]
        if amends:
            winner = max(amends, key=lambda a: (a.valid_day, a.event_id))
            day, group, amount = winner.amended_day, winner.group, winner.amount_cents
        rows.append((day, _ORDER.index(e.kind), e.event_id, e.kind, group, amount))
    return sorted(rows)


def entity_on_day(events: list[Event], as_of: int) -> EntityOnDay | None:
    """Where one entity stood at the end of day as_of. None if not yet opened."""
    entity: EntityOnDay | None = None
    for day, _, _, kind, group, amount in _corrected(events):
        if day > as_of:
            break
        if entity is None:
            if kind is Kind.OPEN:
                entity = EntityOnDay(group, amount, day)
        elif kind is Kind.REJECT:
            if entity.first_decision is None:
                entity.first_decision = Kind.REJECT
        elif kind is Kind.SETTLE:
            if entity.settled_day is None:
                entity.settled_day = day
                if entity.first_decision is None:
                    entity.first_decision = Kind.SETTLE
        elif kind is Kind.REVERSE:
            entity.settled_day = None
    return entity


def _entities_on_day(events: Iterable[Event], as_of: int) -> list[EntityOnDay]:
    by_entity: dict[str, list[Event]] = defaultdict(list)
    for e in events:
        by_entity[e.entity_id].append(e)
    return [c for evs in by_entity.values() if (c := entity_on_day(evs, as_of)) is not None]


def days_to_settle(events: Iterable[Event], domain: Domain, as_of: int) -> dict[str, list[int]]:
    """The sorted days-to-settlement values per group, for entities settled as of the day."""
    out: dict[str, list[int]] = defaultdict(list)
    for c in _entities_on_day(events, as_of):
        if c.settled_day is not None:
            out[c.group].append(min(c.settled_day - c.open_day, domain.dts_cap - 1))
    return {group: sorted(v) for group, v in out.items()}


def snapshot(events: Iterable[Event], domain: Domain, as_of: int) -> Snapshot:
    """All three views as of a day, from scratch, given the events known."""
    events = list(events)
    entities = _entities_on_day(events, as_of)

    rejection: dict[tuple[str, int], tuple[int, int]] = {}
    for c in entities:
        if c.first_decision is not None:
            cell = (c.group, domain.month_of(c.open_day))
            rejected, decided = rejection.get(cell, (0, 0))
            rejection[cell] = (rejected + (c.first_decision is Kind.REJECT), decided + 1)

    settle = {
        group: (len(v), percentile(v, 50), percentile(v, 90))
        for group, v in days_to_settle(events, domain, as_of).items()
    }

    aging = [[0, 0], [0, 0], [0, 0], [0, 0]]
    for c in entities:
        if c.settled_day is None:
            age = as_of - c.open_day
            bucket = 0 if age <= 30 else 1 if age <= 60 else 2 if age <= 90 else 3
            aging[bucket][0] += 1
            aging[bucket][1] += c.amount_cents
    return Snapshot(rejection, settle, tuple((n, cents) for n, cents in aging))


def percentile(values: list[int], p: int) -> int:
    """Nearest-rank percentile of a non-empty list."""
    return sorted(values)[nearest_rank(p, len(values)) - 1]
