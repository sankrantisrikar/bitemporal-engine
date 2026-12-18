"""Hypothesis strategies shared by the property tests.

Histories are small and hostile on purpose: a tiny calendar, few claims, events in any
order, payments before submissions, corrections that target missing or foreign events.
"""

from __future__ import annotations

from datetime import date

from hypothesis import strategies as st

from claims_engine.events import Domain, Event, Kind

# The calendar starts mid-month so cohorts split across three months in 40 days.
DOMAIN = Domain(epoch=date(2025, 1, 20), days=40, dtp_cap=16)
CLAIMS = ("A", "B", "C")
PAYERS = ("P", "Q")
_KINDS = (
    Kind.SUBMIT,
    Kind.SUBMIT,
    Kind.SUBMIT,
    Kind.DENY,
    Kind.APPEAL,
    Kind.PAY,
    Kind.PAY,
    Kind.REVERSE,
    Kind.AMEND,
    Kind.VOID,
)
_DAYS = st.integers(0, DOMAIN.days - 1)


@st.composite
def histories(draw: st.DrawFn, max_events: int = 12) -> list[Event]:
    """A list of distinct valid events. Corrections may point anywhere."""
    events: list[Event] = []
    seen: set[str] = set()
    for _ in range(draw(st.integers(0, max_events))):
        kind = draw(st.sampled_from(_KINDS))
        target = ""
        if kind in (Kind.AMEND, Kind.VOID):
            target = draw(st.sampled_from([e.event_id for e in events] + ["missing"]))
        event = Event(
            claim_id=draw(st.sampled_from(CLAIMS)),
            kind=kind,
            valid_day=draw(_DAYS),
            payer=draw(st.sampled_from(PAYERS)) if kind in (Kind.SUBMIT, Kind.AMEND) else "",
            billed_cents=draw(st.integers(0, 3)) * 100 if kind in (Kind.SUBMIT, Kind.AMEND) else 0,
            amended_day=draw(_DAYS) if kind is Kind.AMEND else 0,
            target=target,
            source_ref=str(draw(st.integers(0, 2))),
        )
        if event.event_id not in seen:
            seen.add(event.event_id)
            events.append(event)
    return events


@st.composite
def arrivals(draw: st.DrawFn, max_events: int = 12) -> list[Event]:
    """A history in a random arrival order, so corrections can arrive before targets."""
    return list(draw(st.permutations(draw(histories(max_events)))))
