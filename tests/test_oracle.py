"""The oracle checked by hand, including the worked example from DESIGN.md."""

from __future__ import annotations

from datetime import date

from timemachine import oracle
from timemachine.events import Domain, Event, Kind
from timemachine.snapshot import nearest_rank

DOMAIN = Domain(epoch=date(2026, 3, 1), days=64, dts_cap=32)
MARCH = DOMAIN.month_of(0)
MAR2, MAR10, MAR20, MAR22, MAR24, MAR31, APR1, APR12, APR14 = 1, 9, 19, 21, 23, 30, 31, 42, 44
LAST = DOMAIN.days - 1

E1 = Event("C1", Kind.OPEN, MAR2, group="ACME", amount_cents=40000)
E2 = Event("C1", Kind.SETTLE, MAR20)
E3 = Event("C2", Kind.OPEN, MAR10, group="ACME", amount_cents=25000)
E4 = Event("C2", Kind.REJECT, MAR24)
E5 = Event("C1", Kind.REVERSE, APR12)
WORKED = [E1, E2, E3, E4, E5]
EMPTY_AR = ((0, 0),) * 4


def test_worked_example_state_after_each_event() -> None:
    after = [oracle.snapshot(WORKED[:n], DOMAIN, LAST) for n in range(1, 6)]
    assert [s.rejection.get(("ACME", MARCH)) for s in after] == [
        None,
        (0, 1),
        (0, 1),
        (1, 2),
        (1, 2),
    ]
    assert [s.settle.get("ACME") for s in after] == [
        None,
        (1, 18, 18),
        (1, 18, 18),
        (1, 18, 18),
        None,
    ]
    assert [sum(n for n, _ in s.aging) for s in after] == [1, 0, 1, 1, 2]
    assert [sum(c for _, c in s.aging) for s in after] == [40000, 0, 25000, 25000, 65000]


def test_worked_example_time_travel() -> None:
    known_apr5 = WORKED[:3]
    assert oracle.snapshot(known_apr5, DOMAIN, LAST).rejection == {("ACME", MARCH): (0, 1)}
    assert oracle.snapshot(WORKED, DOMAIN, MAR22).rejection == {("ACME", MARCH): (0, 1)}
    assert oracle.snapshot(WORKED, DOMAIN, APR1).settle == {"ACME": (1, 18, 18)}
    assert oracle.snapshot(WORKED, DOMAIN, MAR31).aging == ((1, 25000), (0, 0), (0, 0), (0, 0))
    assert oracle.snapshot(WORKED, DOMAIN, APR14).aging == ((0, 0), (2, 65000), (0, 0), (0, 0))


def test_nothing_counts_before_submit() -> None:
    events = [Event("X", Kind.SETTLE, 5), Event("X", Kind.REJECT, 3)]
    snap = oracle.snapshot(events, DOMAIN, LAST)
    assert (snap.rejection, snap.settle, snap.aging) == ({}, {}, EMPTY_AR)
    events.append(Event("X", Kind.OPEN, 4, group="P", amount_cents=100))
    snap = oracle.snapshot(events, DOMAIN, LAST)
    assert snap.rejection == {("P", MARCH): (0, 1)}  # the day-3 rejection came before the opened
    assert snap.settle == {"P": (1, 1, 1)}


def test_void_removes_the_event_at_every_valid_time() -> None:
    deny = Event("X", Kind.REJECT, 10)
    events = [Event("X", Kind.OPEN, 2, group="P"), deny, Event("X", Kind.SETTLE, 20)]
    assert oracle.snapshot(events, DOMAIN, 15).rejection == {("P", MARCH): (1, 1)}
    events.append(Event("X", Kind.VOID, 40, target=deny.event_id))
    assert oracle.snapshot(events, DOMAIN, 15).rejection == {}
    assert oracle.snapshot(events, DOMAIN, LAST).rejection == {("P", MARCH): (0, 1)}


def test_amend_replaces_day_and_amount_and_latest_amend_wins() -> None:
    opened = Event("X", Kind.OPEN, 2, group="P", amount_cents=100)
    events = [
        opened,
        Event("X", Kind.AMEND, 9, target=opened.event_id, amended_day=5, group="Q", amount_cents=7),
        Event("X", Kind.AMEND, 8, target=opened.event_id, amended_day=6, group="R", amount_cents=9),
    ]
    assert oracle.snapshot(events, DOMAIN, 4).aging == EMPTY_AR
    assert oracle.snapshot(events, DOMAIN, 5).aging == ((1, 7), (0, 0), (0, 0), (0, 0))


def test_void_beats_amend_and_foreign_targets_are_ignored() -> None:
    opened = Event("X", Kind.OPEN, 2, group="P", amount_cents=100)
    other = Event("Y", Kind.OPEN, 2, group="P", amount_cents=100)
    events = [
        opened,
        other,
        Event("X", Kind.AMEND, 3, target=opened.event_id, amended_day=2, group="P"),
        Event("X", Kind.VOID, 3, target=opened.event_id),
        Event("X", Kind.VOID, 3, target=other.event_id),  # wrong entity: no effect
    ]
    assert oracle.snapshot(events, DOMAIN, LAST).aging == ((0, 0), (0, 0), (1, 100), (0, 0))


def test_repeat_pay_is_ignored_and_reverse_reopens() -> None:
    events = [
        Event("X", Kind.OPEN, 0, group="P", amount_cents=5),
        Event("X", Kind.SETTLE, 4),
        Event("X", Kind.SETTLE, 6),
        Event("X", Kind.REVERSE, 8),
        Event("X", Kind.SETTLE, 50),
    ]
    assert oracle.snapshot(events, DOMAIN, 7).settle == {"P": (1, 4, 4)}
    assert oracle.snapshot(events, DOMAIN, 8).settle == {}
    assert oracle.snapshot(events, DOMAIN, 8).aging[0] == (1, 5)
    assert oracle.snapshot(events, DOMAIN, 50).settle == {"P": (1, 31, 31)}  # 50 saturates at 31


def test_same_day_order_is_submit_deny_appeal_pay_reverse() -> None:
    events = [
        Event("X", Kind.REVERSE, 3),
        Event("X", Kind.SETTLE, 3),
        Event("X", Kind.REJECT, 3),
        Event("X", Kind.OPEN, 3, group="P", amount_cents=1),
    ]
    snap = oracle.snapshot(events, DOMAIN, 3)
    assert snap.rejection == {("P", MARCH): (1, 1)}
    assert snap.settle == {}
    assert snap.aging[0] == (1, 1)


def test_aging_bucket_edges() -> None:
    days = {30: 0, 31: 1, 60: 1, 61: 2}
    for age, bucket in days.items():
        events = [Event("X", Kind.OPEN, 0, group="P", amount_cents=1)]
        aging = oracle.snapshot(events, DOMAIN, age).aging
        assert [n for n, _ in aging].index(1) == bucket


def test_percentile_is_nearest_rank() -> None:
    values = [5, 1, 9, 3]
    assert [oracle.percentile(values, p) for p in (1, 25, 26, 50, 75, 90, 100)] == [
        1, 1, 3, 3, 5, 9, 9,
    ]  # fmt: skip
    assert [nearest_rank(50, n) for n in (1, 2, 3, 4, 5)] == [1, 1, 2, 2, 3]
    assert oracle.days_to_settle(WORKED[:4], DOMAIN, LAST) == {"ACME": [18]}
