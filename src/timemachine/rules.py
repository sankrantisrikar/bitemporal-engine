"""Entity rules: from the set of events known for one entity to its atoms.

An atom is "at this valid day, this cell of this tree changes by this much". A entity's
atoms are a pure function of its event set. Arrival order never matters here, which is what
makes the views order independent.
"""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

from timemachine.events import BUSINESS_KINDS, Domain, Event, Kind

_RANK = {Kind.OPEN: 0, Kind.REJECT: 1, Kind.CONTEST: 2, Kind.SETTLE: 3, Kind.REVERSE: 4}


class Tree(enum.Enum):
    DECIDED = "dec"  # per (group, month), 1 wide
    REJECTED = "rej"  # per (group, month), 1 wide
    DAYS_TO_SETTLE = "dts"  # per group, x = days to settlement
    OPEN_COUNT = "opc"  # one tree, x = opened day
    OPEN_CENTS = "opa"  # one tree, x = opened day


class TreeKey(NamedTuple):
    tree: Tree
    group: str
    month: int


class Atom(NamedTuple):
    key: TreeKey
    x: int
    day: int


_OPEN_COUNT = TreeKey(Tree.OPEN_COUNT, "", 0)
_OPEN_CENTS = TreeKey(Tree.OPEN_CENTS, "", 0)


class Fact(NamedTuple):
    """A business event after voids and amends. Sorts into the order things happened."""

    day: int
    rank: int
    event_id: str
    kind: Kind
    group: str
    amount_cents: int


def facts(events: Sequence[Event]) -> list[Fact]:
    """Apply voids and amends, then sort. Time O(k log k) for k events on the entity.

    A void removes its target at every valid time. An amend replaces its target's day, group
    and amount. If several amends target one event, the greatest (valid_day, event_id) wins.
    Corrections that point at nothing, or at another correction, have no effect.
    """
    voided: set[str] = set()
    amends: dict[str, Event] = {}
    for e in events:
        if e.kind is Kind.VOID:
            voided.add(e.target)
        elif e.kind is Kind.AMEND:
            best = amends.get(e.target)
            if best is None or (e.valid_day, e.event_id) > (best.valid_day, best.event_id):
                amends[e.target] = e
    out: list[Fact] = []
    for e in events:
        if e.kind not in BUSINESS_KINDS or e.event_id in voided:
            continue
        amend = amends.get(e.event_id)
        if amend is None:
            out.append(
                Fact(e.valid_day, _RANK[e.kind], e.event_id, e.kind, e.group, e.amount_cents)
            )
        else:
            out.append(
                Fact(
                    amend.amended_day,
                    _RANK[e.kind],
                    e.event_id,
                    e.kind,
                    amend.group,
                    amend.amount_cents,
                )
            )
    out.sort()
    return out


def entity_atoms(events: Sequence[Event], domain: Domain) -> dict[Atom, int]:
    """The net atoms of one entity. Atoms that cancel to zero are left out.

    Time O(k log k), space O(k), for k events on the entity.
    """
    atoms: dict[Atom, int] = {}

    def add(atom: Atom, weight: int) -> None:
        total = atoms.get(atom, 0) + weight
        if total:
            atoms[atom] = total
        else:
            atoms.pop(atom, None)

    opened: Fact | None = None
    decided = False
    settled_value: int | None = None
    for f in facts(events):
        if opened is None:
            if f.kind is Kind.OPEN:
                opened = f
                add(Atom(_OPEN_COUNT, f.day, f.day), 1)
                add(Atom(_OPEN_CENTS, f.day, f.day), f.amount_cents)
            continue
        cell = (opened.group, domain.month_of(opened.day))
        if f.kind is Kind.REJECT and not decided:
            decided = True
            add(Atom(TreeKey(Tree.DECIDED, *cell), 0, f.day), 1)
            add(Atom(TreeKey(Tree.REJECTED, *cell), 0, f.day), 1)
        elif f.kind is Kind.SETTLE and settled_value is None:
            if not decided:
                decided = True
                add(Atom(TreeKey(Tree.DECIDED, *cell), 0, f.day), 1)
            settled_value = min(f.day - opened.day, domain.dts_cap - 1)
            add(Atom(TreeKey(Tree.DAYS_TO_SETTLE, opened.group, 0), settled_value, f.day), 1)
            add(Atom(_OPEN_COUNT, opened.day, f.day), -1)
            add(Atom(_OPEN_CENTS, opened.day, f.day), -opened.amount_cents)
        elif f.kind is Kind.REVERSE and settled_value is not None:
            add(Atom(TreeKey(Tree.DAYS_TO_SETTLE, opened.group, 0), settled_value, f.day), -1)
            add(Atom(_OPEN_COUNT, opened.day, f.day), 1)
            add(Atom(_OPEN_CENTS, opened.day, f.day), opened.amount_cents)
            settled_value = None
    return atoms


def atom_delta(before: dict[Atom, int], after: dict[Atom, int]) -> dict[Atom, int]:
    """after minus before, without zeros. O(len(before) + len(after))."""
    delta = dict(after)
    for atom, weight in before.items():
        total = delta.get(atom, 0) - weight
        if total:
            delta[atom] = total
        else:
            delta.pop(atom, None)
    return delta


class Status(enum.Enum):
    UNKNOWN = "unknown"  # no opening known yet
    OPEN = "open"
    REJECTED = "rejected"
    CONTESTED = "contested"
    SETTLED = "settled"
    REVERSED = "reversed"


@dataclass(frozen=True)
class EntityState:
    status: Status
    group: str = ""
    amount_cents: int = 0
    open_day: int | None = None
    first_decision: Kind | None = None
    settled_day: int | None = None


def entity_state(events: Sequence[Event], as_of: int) -> EntityState:
    """Where one entity stood at the end of day as_of. O(k log k)."""
    opened: Fact | None = None
    status = Status.UNKNOWN
    first: Kind | None = None
    settled_day: int | None = None
    for f in facts(events):
        if f.day > as_of:
            break
        if opened is None:
            if f.kind is Kind.OPEN:
                opened, status = f, Status.OPEN
        elif f.kind is Kind.REJECT:
            if first is None:
                first = Kind.REJECT
            if settled_day is None:
                status = Status.REJECTED
        elif f.kind is Kind.CONTEST:
            if status is Status.REJECTED:
                status = Status.CONTESTED
        elif f.kind is Kind.SETTLE and settled_day is None:
            settled_day, status = f.day, Status.SETTLED
            if first is None:
                first = Kind.SETTLE
        elif f.kind is Kind.REVERSE and settled_day is not None:
            settled_day, status = None, Status.REVERSED
    if opened is None:
        return EntityState(Status.UNKNOWN)
    return EntityState(status, opened.group, opened.amount_cents, opened.day, first, settled_day)


class Fate(enum.Enum):
    """What one known event does to its entity's state as of a day."""

    COUNTS = "counts"
    AMENDED = "amended"  # counts, with the day, group or amount of its winning amend
    VOIDED = "voided"
    LATER = "later"  # happened after the as_of day
    WAITING = "waiting"  # a correction whose target has not arrived
    NO_EFFECT = "no_effect"  # the state would be the same without it


def fates(events: Sequence[Event], as_of: int) -> dict[str, Fate]:
    """The fate of each event, by event_id. Time O(k^2 log k) for k events on the entity.

    "No effect" is decided by removing the event and comparing states, not by a second copy
    of the lifecycle rules, so it cannot disagree with entity_state.
    """
    state = entity_state(events, as_of)
    after_corrections = {f.event_id: f for f in facts(events)}
    correctable = {e.event_id for e in events if e.kind in BUSINESS_KINDS}
    amended = {e.target for e in events if e.kind is Kind.AMEND}
    out: dict[str, Fate] = {}
    for i, e in enumerate(events):
        if e.kind in BUSINESS_KINDS:
            fact = after_corrections.get(e.event_id)
            if fact is None:
                out[e.event_id] = Fate.VOIDED
                continue
            if fact.day > as_of:
                out[e.event_id] = Fate.LATER
                continue
        elif e.target not in correctable:
            out[e.event_id] = Fate.WAITING
            continue
        if entity_state([*events[:i], *events[i + 1 :]], as_of) == state:
            out[e.event_id] = Fate.NO_EFFECT
        else:
            out[e.event_id] = Fate.AMENDED if e.event_id in amended else Fate.COUNTS
    return out
