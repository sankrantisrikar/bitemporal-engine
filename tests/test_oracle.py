"""The oracle checked by hand, including the worked example from DESIGN.md."""

from __future__ import annotations

from datetime import date

from claims_engine import oracle
from claims_engine.events import Domain, Event, Kind
from claims_engine.snapshot import nearest_rank

DOMAIN = Domain(epoch=date(2026, 3, 1), days=64, dtp_cap=32)
MARCH = DOMAIN.month_of(0)
MAR2, MAR10, MAR20, MAR22, MAR24, MAR31, APR1, APR12, APR14 = 1, 9, 19, 21, 23, 30, 31, 42, 44
LAST = DOMAIN.days - 1

E1 = Event("C1", Kind.SUBMIT, MAR2, payer="ACME", billed_cents=40000)
E2 = Event("C1", Kind.PAY, MAR20)
E3 = Event("C2", Kind.SUBMIT, MAR10, payer="ACME", billed_cents=25000)
E4 = Event("C2", Kind.DENY, MAR24)
E5 = Event("C1", Kind.REVERSE, APR12)
WORKED = [E1, E2, E3, E4, E5]
EMPTY_AR = ((0, 0),) * 4


def test_worked_example_state_after_each_event() -> None:
    after = [oracle.snapshot(WORKED[:n], DOMAIN, LAST) for n in range(1, 6)]
    assert [s.denial.get(("ACME", MARCH)) for s in after] == [None, (0, 1), (0, 1), (1, 2), (1, 2)]
    assert [s.dtp.get("ACME") for s in after] == [None, (1, 18, 18), (1, 18, 18), (1, 18, 18), None]
    assert [sum(n for n, _ in s.ar) for s in after] == [1, 0, 1, 1, 2]
    assert [sum(c for _, c in s.ar) for s in after] == [40000, 0, 25000, 25000, 65000]


def test_worked_example_time_travel() -> None:
    known_apr5 = WORKED[:3]
    assert oracle.snapshot(known_apr5, DOMAIN, LAST).denial == {("ACME", MARCH): (0, 1)}
    assert oracle.snapshot(WORKED, DOMAIN, MAR22).denial == {("ACME", MARCH): (0, 1)}
    assert oracle.snapshot(WORKED, DOMAIN, APR1).dtp == {"ACME": (1, 18, 18)}
    assert oracle.snapshot(WORKED, DOMAIN, MAR31).ar == ((1, 25000), (0, 0), (0, 0), (0, 0))
    assert oracle.snapshot(WORKED, DOMAIN, APR14).ar == ((0, 0), (2, 65000), (0, 0), (0, 0))


def test_nothing_counts_before_submit() -> None:
    events = [Event("X", Kind.PAY, 5), Event("X", Kind.DENY, 3)]
    snap = oracle.snapshot(events, DOMAIN, LAST)
    assert (snap.denial, snap.dtp, snap.ar) == ({}, {}, EMPTY_AR)
    events.append(Event("X", Kind.SUBMIT, 4, payer="P", billed_cents=100))
    snap = oracle.snapshot(events, DOMAIN, LAST)
    assert snap.denial == {("P", MARCH): (0, 1)}  # the day-3 denial came before the submit
    assert snap.dtp == {"P": (1, 1, 1)}


def test_void_removes_the_event_at_every_valid_time() -> None:
    deny = Event("X", Kind.DENY, 10)
    events = [Event("X", Kind.SUBMIT, 2, payer="P"), deny, Event("X", Kind.PAY, 20)]
    assert oracle.snapshot(events, DOMAIN, 15).denial == {("P", MARCH): (1, 1)}
    events.append(Event("X", Kind.VOID, 40, target=deny.event_id))
    assert oracle.snapshot(events, DOMAIN, 15).denial == {}
    assert oracle.snapshot(events, DOMAIN, LAST).denial == {("P", MARCH): (0, 1)}


def test_amend_replaces_day_and_amount_and_latest_amend_wins() -> None:
    submit = Event("X", Kind.SUBMIT, 2, payer="P", billed_cents=100)
    events = [
        submit,
        Event("X", Kind.AMEND, 9, target=submit.event_id, amended_day=5, payer="Q", billed_cents=7),
        Event("X", Kind.AMEND, 8, target=submit.event_id, amended_day=6, payer="R", billed_cents=9),
    ]
    assert oracle.snapshot(events, DOMAIN, 4).ar == EMPTY_AR
    assert oracle.snapshot(events, DOMAIN, 5).ar == ((1, 7), (0, 0), (0, 0), (0, 0))


def test_void_beats_amend_and_foreign_targets_are_ignored() -> None:
    submit = Event("X", Kind.SUBMIT, 2, payer="P", billed_cents=100)
    other = Event("Y", Kind.SUBMIT, 2, payer="P", billed_cents=100)
    events = [
        submit,
        other,
        Event("X", Kind.AMEND, 3, target=submit.event_id, amended_day=2, payer="P"),
        Event("X", Kind.VOID, 3, target=submit.event_id),
        Event("X", Kind.VOID, 3, target=other.event_id),  # wrong claim: no effect
    ]
    assert oracle.snapshot(events, DOMAIN, LAST).ar == ((0, 0), (0, 0), (1, 100), (0, 0))


def test_repeat_pay_is_ignored_and_reverse_reopens() -> None:
    events = [
        Event("X", Kind.SUBMIT, 0, payer="P", billed_cents=5),
        Event("X", Kind.PAY, 4),
        Event("X", Kind.PAY, 6),
        Event("X", Kind.REVERSE, 8),
        Event("X", Kind.PAY, 50),
    ]
    assert oracle.snapshot(events, DOMAIN, 7).dtp == {"P": (1, 4, 4)}
    assert oracle.snapshot(events, DOMAIN, 8).dtp == {}
    assert oracle.snapshot(events, DOMAIN, 8).ar[0] == (1, 5)
    assert oracle.snapshot(events, DOMAIN, 50).dtp == {"P": (1, 31, 31)}  # 50 saturates at 31


def test_same_day_order_is_submit_deny_appeal_pay_reverse() -> None:
    events = [
        Event("X", Kind.REVERSE, 3),
        Event("X", Kind.PAY, 3),
        Event("X", Kind.DENY, 3),
        Event("X", Kind.SUBMIT, 3, payer="P", billed_cents=1),
    ]
    snap = oracle.snapshot(events, DOMAIN, 3)
    assert snap.denial == {("P", MARCH): (1, 1)}
    assert snap.dtp == {}
    assert snap.ar[0] == (1, 1)


def test_aging_bucket_edges() -> None:
    days = {30: 0, 31: 1, 60: 1, 61: 2}
    for age, bucket in days.items():
        events = [Event("X", Kind.SUBMIT, 0, payer="P", billed_cents=1)]
        ar = oracle.snapshot(events, DOMAIN, age).ar
        assert [n for n, _ in ar].index(1) == bucket


def test_percentile_is_nearest_rank() -> None:
    values = [5, 1, 9, 3]
    assert [oracle.percentile(values, p) for p in (1, 25, 26, 50, 75, 90, 100)] == [
        1, 1, 3, 3, 5, 9, 9,
    ]  # fmt: skip
    assert [nearest_rank(50, n) for n in (1, 2, 3, 4, 5)] == [1, 1, 2, 2, 3]
    assert oracle.days_to_payment(WORKED[:4], DOMAIN, LAST) == {"ACME": [18]}
