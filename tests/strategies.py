"""Hypothesis strategies shared by the property tests.

Histories are small and hostile on purpose: a tiny calendar, few entities, events in any
order, settlements before submissions, corrections that target missing or foreign events.
"""

from __future__ import annotations

from datetime import date

from hypothesis import strategies as st

from timemachine.events import Domain, Event, Kind

# The calendar starts mid-month so cohorts split across three months in 40 days.
DOMAIN = Domain(epoch=date(2025, 1, 20), days=40, dts_cap=16)
ENTITIES = ("A", "B", "C")
GROUPS = ("P", "Q")
_KINDS = (
    Kind.OPEN,
    Kind.OPEN,
    Kind.OPEN,
    Kind.REJECT,
    Kind.CONTEST,
    Kind.SETTLE,
    Kind.SETTLE,
    Kind.REVERSE,
    Kind.AMEND,
    Kind.VOID,
)
# Half the days come from the first week. Same-day collisions and tight orderings are where
# the rules are easiest to get wrong, and uniform days over the calendar rarely produce them.
_DAYS = st.one_of(st.integers(0, 6), st.integers(0, DOMAIN.days - 1))
# Most events land on entity A, so one entity often has a long, tangled history.
_ENTITY = st.sampled_from(("A", "A", "A", "B", "C"))


@st.composite
def histories(draw: st.DrawFn, max_events: int = 12) -> list[Event]:
    """A list of distinct valid events. Corrections may point anywhere."""
    events: list[Event] = []
    seen: set[str] = set()
    for _ in range(draw(st.integers(0, max_events))):
        kind = draw(st.sampled_from(_KINDS))
        target = ""
        if kind in (Kind.AMEND, Kind.VOID):
            # Prefer recent events as targets, so several corrections pile onto one event.
            ids = [e.event_id for e in events if e.kind not in (Kind.AMEND, Kind.VOID)]
            # Re-use the targets of earlier amends, so two amends compete for one event.
            amended = [e.target for e in events if e.kind is Kind.AMEND]
            every = [e.event_id for e in events]
            target = draw(st.sampled_from([*amended, *ids[-3:], *ids, *every, "missing"]))
        event = Event(
            entity_id=draw(_ENTITY),
            kind=kind,
            valid_day=draw(_DAYS),
            group=draw(st.sampled_from(GROUPS)) if kind in (Kind.OPEN, Kind.AMEND) else "",
            amount_cents=draw(st.integers(0, 3)) * 100 if kind in (Kind.OPEN, Kind.AMEND) else 0,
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
