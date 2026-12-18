"""Claim-level bitemporal queries: as_of (valid time) and as_known (system time)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from hypothesis import given

from claims_engine import oracle
from claims_engine.engine import Engine
from claims_engine.events import Domain, Event, InvalidEvent, Kind
from claims_engine.rules import ClaimState, Status
from tests import stats
from tests.strategies import CLAIMS, DOMAIN, arrivals


def _matches(state: ClaimState, expected: oracle.ClaimOnDay | None) -> bool:
    if expected is None:
        return state.status is Status.UNKNOWN
    return (state.payer, state.billed_cents, state.submit_day) == (
        expected.payer,
        expected.billed_cents,
        expected.submit_day,
    ) and (state.first_decision, state.paid_day) == (expected.first_decision, expected.paid_day)


@given(arrivals())
def test_claim_queries_match_oracle_and_past_answers_never_change(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event]
) -> None:
    stats.count("claim_bitemporal.histories")
    engine = Engine(tmp_path_factory.mktemp("e"), DOMAIN)
    days = range(DOMAIN.days)
    recorded: list[dict[tuple[str, int], ClaimState]] = []
    for n, event in enumerate(events, start=1):
        engine.ingest([event], system_time=n)
        now = {(c, v): engine.claim(c, as_of=v) for c in CLAIMS for v in days}
        for (c, v), state in now.items():
            known = [e for e in events[:n] if e.claim_id == c]
            assert _matches(state, oracle.claim_on_day(known, v))
        recorded.append(now)
    for n, then in enumerate(recorded, start=1):
        for (c, v), state in then.items():
            assert engine.claim(c, as_of=v, as_known=n) == state
    engine.close()


def test_status_labels(tmp_path: Path) -> None:
    domain = Domain(epoch=date(2026, 3, 1), days=64)
    engine = Engine(tmp_path, domain)
    engine.ingest(
        [
            Event("X", Kind.SUBMIT, 1, payer="P", billed_cents=500),
            Event("X", Kind.DENY, 5),
            Event("X", Kind.APPEAL, 9),
            Event("X", Kind.PAY, 20),
            Event("X", Kind.REVERSE, 30),
        ],
        system_time=1,
    )
    seen = [engine.claim("X", as_of=d).status for d in (0, 1, 5, 9, 20, 30)]
    assert seen == [
        Status.UNKNOWN,
        Status.OPEN,
        Status.DENIED,
        Status.APPEALED,
        Status.PAID,
        Status.REVERSED,
    ]
    assert engine.claim("X").first_decision is Kind.DENY
    assert engine.claim("X", as_known=0).status is Status.UNKNOWN
    assert engine.claim("nobody").status is Status.UNKNOWN


def test_invalid_event_rejects_whole_batch(tmp_path: Path) -> None:
    engine = Engine(tmp_path, DOMAIN)
    good = Event("A", Kind.SUBMIT, 1, payer="P")
    with pytest.raises(InvalidEvent):
        engine.ingest([good, Event("A", Kind.PAY, DOMAIN.days)], system_time=1)
    assert engine.log.head_seq == 0
