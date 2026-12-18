"""Claim rules: from the set of events known for one claim to its atoms.

An atom is "at this valid day, this cell of this tree changes by this much". A claim's
atoms are a pure function of its event set. Arrival order never matters here, which is what
makes the views order independent.
"""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

from claims_engine.events import BUSINESS_KINDS, Domain, Event, Kind

_RANK = {Kind.SUBMIT: 0, Kind.DENY: 1, Kind.APPEAL: 2, Kind.PAY: 3, Kind.REVERSE: 4}


class Tree(enum.Enum):
    ADJUDICATED = "adj"  # per (payer, month), 1 wide
    DENIED = "den"  # per (payer, month), 1 wide
    DAYS_TO_PAY = "dtp"  # per payer, x = days to payment
    AR_COUNT = "arc"  # one tree, x = submit day
    AR_CENTS = "ara"  # one tree, x = submit day


class TreeKey(NamedTuple):
    tree: Tree
    payer: str
    month: int


class Atom(NamedTuple):
    key: TreeKey
    x: int
    day: int


_AR_COUNT = TreeKey(Tree.AR_COUNT, "", 0)
_AR_CENTS = TreeKey(Tree.AR_CENTS, "", 0)


class Fact(NamedTuple):
    """A business event after voids and amends. Sorts into the order things happened."""

    day: int
    rank: int
    event_id: str
    kind: Kind
    payer: str
    billed_cents: int


def facts(events: Sequence[Event]) -> list[Fact]:
    """Apply voids and amends, then sort. Time O(k log k) for k events on the claim.

    A void removes its target at every valid time. An amend replaces its target's day, payer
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
                Fact(e.valid_day, _RANK[e.kind], e.event_id, e.kind, e.payer, e.billed_cents)
            )
        else:
            out.append(
                Fact(
                    amend.amended_day,
                    _RANK[e.kind],
                    e.event_id,
                    e.kind,
                    amend.payer,
                    amend.billed_cents,
                )
            )
    out.sort()
    return out


def claim_atoms(events: Sequence[Event], domain: Domain) -> dict[Atom, int]:
    """The net atoms of one claim. Atoms that cancel to zero are left out.

    Time O(k log k), space O(k), for k events on the claim.
    """
    atoms: dict[Atom, int] = {}

    def add(atom: Atom, weight: int) -> None:
        total = atoms.get(atom, 0) + weight
        if total:
            atoms[atom] = total
        else:
            atoms.pop(atom, None)

    submit: Fact | None = None
    decided = False
    paid_value: int | None = None
    for f in facts(events):
        if submit is None:
            if f.kind is Kind.SUBMIT:
                submit = f
                add(Atom(_AR_COUNT, f.day, f.day), 1)
                add(Atom(_AR_CENTS, f.day, f.day), f.billed_cents)
            continue
        cell = (submit.payer, domain.month_of(submit.day))
        if f.kind is Kind.DENY and not decided:
            decided = True
            add(Atom(TreeKey(Tree.ADJUDICATED, *cell), 0, f.day), 1)
            add(Atom(TreeKey(Tree.DENIED, *cell), 0, f.day), 1)
        elif f.kind is Kind.PAY and paid_value is None:
            if not decided:
                decided = True
                add(Atom(TreeKey(Tree.ADJUDICATED, *cell), 0, f.day), 1)
            paid_value = min(f.day - submit.day, domain.dtp_cap - 1)
            add(Atom(TreeKey(Tree.DAYS_TO_PAY, submit.payer, 0), paid_value, f.day), 1)
            add(Atom(_AR_COUNT, submit.day, f.day), -1)
            add(Atom(_AR_CENTS, submit.day, f.day), -submit.billed_cents)
        elif f.kind is Kind.REVERSE and paid_value is not None:
            add(Atom(TreeKey(Tree.DAYS_TO_PAY, submit.payer, 0), paid_value, f.day), -1)
            add(Atom(_AR_COUNT, submit.day, f.day), 1)
            add(Atom(_AR_CENTS, submit.day, f.day), submit.billed_cents)
            paid_value = None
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
    UNKNOWN = "unknown"  # no submission known yet
    OPEN = "open"
    DENIED = "denied"
    APPEALED = "appealed"
    PAID = "paid"
    REVERSED = "reversed"


@dataclass(frozen=True)
class ClaimState:
    status: Status
    payer: str = ""
    billed_cents: int = 0
    submit_day: int | None = None
    first_decision: Kind | None = None
    paid_day: int | None = None


def claim_state(events: Sequence[Event], as_of: int) -> ClaimState:
    """Where one claim stood at the end of day as_of. O(k log k)."""
    submit: Fact | None = None
    status = Status.UNKNOWN
    first: Kind | None = None
    paid_day: int | None = None
    for f in facts(events):
        if f.day > as_of:
            break
        if submit is None:
            if f.kind is Kind.SUBMIT:
                submit, status = f, Status.OPEN
        elif f.kind is Kind.DENY:
            if first is None:
                first = Kind.DENY
            if paid_day is None:
                status = Status.DENIED
        elif f.kind is Kind.APPEAL:
            if status is Status.DENIED:
                status = Status.APPEALED
        elif f.kind is Kind.PAY and paid_day is None:
            paid_day, status = f.day, Status.PAID
            if first is None:
                first = Kind.PAY
        elif f.kind is Kind.REVERSE and paid_day is not None:
            paid_day, status = None, Status.REVERSED
    if submit is None:
        return ClaimState(Status.UNKNOWN)
    return ClaimState(status, submit.payer, submit.billed_cents, submit.day, first, paid_day)
