"""The batch oracle. Slow, simple, and written separately from the engine.

It never builds atoms and never updates anything in place. For a question "as of day v" it
works out where every claim stood on day v, puts the results in plain lists, and counts.
The engine's views must equal this on every generated history.

Time O(n log n) and space O(n) per call for n events.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from claims_engine.events import Domain, Event, Kind
from claims_engine.snapshot import Snapshot, nearest_rank

_ORDER = [Kind.SUBMIT, Kind.DENY, Kind.APPEAL, Kind.PAY, Kind.REVERSE]


@dataclass
class ClaimOnDay:
    payer: str
    billed_cents: int
    submit_day: int
    first_decision: Kind | None = None
    paid_day: int | None = None


def _corrected(events: list[Event]) -> list[tuple[int, int, str, Kind, str, int]]:
    """The business events after voids and amends, sorted into the order they happened."""
    rows = []
    for e in events:
        if e.kind not in _ORDER:
            continue
        if any(v.kind is Kind.VOID and v.target == e.event_id for v in events):
            continue
        day, payer, billed = e.valid_day, e.payer, e.billed_cents
        amends = [a for a in events if a.kind is Kind.AMEND and a.target == e.event_id]
        if amends:
            winner = max(amends, key=lambda a: (a.valid_day, a.event_id))
            day, payer, billed = winner.amended_day, winner.payer, winner.billed_cents
        rows.append((day, _ORDER.index(e.kind), e.event_id, e.kind, payer, billed))
    return sorted(rows)


def claim_on_day(events: list[Event], as_of: int) -> ClaimOnDay | None:
    """Where one claim stood at the end of day as_of. None if not yet submitted."""
    claim: ClaimOnDay | None = None
    for day, _, _, kind, payer, billed in _corrected(events):
        if day > as_of:
            break
        if claim is None:
            if kind is Kind.SUBMIT:
                claim = ClaimOnDay(payer, billed, day)
        elif kind is Kind.DENY:
            if claim.first_decision is None:
                claim.first_decision = Kind.DENY
        elif kind is Kind.PAY:
            if claim.paid_day is None:
                claim.paid_day = day
                if claim.first_decision is None:
                    claim.first_decision = Kind.PAY
        elif kind is Kind.REVERSE:
            claim.paid_day = None
    return claim


def _claims_on_day(events: Iterable[Event], as_of: int) -> list[ClaimOnDay]:
    by_claim: dict[str, list[Event]] = defaultdict(list)
    for e in events:
        by_claim[e.claim_id].append(e)
    return [c for evs in by_claim.values() if (c := claim_on_day(evs, as_of)) is not None]


def days_to_payment(events: Iterable[Event], domain: Domain, as_of: int) -> dict[str, list[int]]:
    """The sorted days-to-payment values per payer, for claims paid as of the day."""
    out: dict[str, list[int]] = defaultdict(list)
    for c in _claims_on_day(events, as_of):
        if c.paid_day is not None:
            out[c.payer].append(min(c.paid_day - c.submit_day, domain.dtp_cap - 1))
    return {payer: sorted(v) for payer, v in out.items()}


def snapshot(events: Iterable[Event], domain: Domain, as_of: int) -> Snapshot:
    """All three views as of a day, from scratch, given the events known."""
    events = list(events)
    claims = _claims_on_day(events, as_of)

    denial: dict[tuple[str, int], tuple[int, int]] = {}
    for c in claims:
        if c.first_decision is not None:
            cell = (c.payer, domain.month_of(c.submit_day))
            denied, adjudicated = denial.get(cell, (0, 0))
            denial[cell] = (denied + (c.first_decision is Kind.DENY), adjudicated + 1)

    dtp = {
        payer: (len(v), percentile(v, 50), percentile(v, 90))
        for payer, v in days_to_payment(events, domain, as_of).items()
    }

    ar = [[0, 0], [0, 0], [0, 0], [0, 0]]
    for c in claims:
        if c.paid_day is None:
            age = as_of - c.submit_day
            bucket = 0 if age <= 30 else 1 if age <= 60 else 2 if age <= 90 else 3
            ar[bucket][0] += 1
            ar[bucket][1] += c.billed_cents
    return Snapshot(denial, dtp, tuple((n, cents) for n, cents in ar))


def percentile(values: list[int], p: int) -> int:
    """Nearest-rank percentile of a non-empty list."""
    return sorted(values)[nearest_rank(p, len(values)) - 1]
