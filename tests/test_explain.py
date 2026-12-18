"""Explain the change: the per-event contributions must sum to the difference exactly."""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests import stats
from tests.strategies import DOMAIN, GROUPS, arrivals
from tests.test_oracle import DOMAIN as WORKED_DOMAIN
from tests.test_oracle import MARCH, WORKED
from timemachine.engine import Engine
from timemachine.events import Event
from timemachine.rules import Tree, TreeKey

_MONTHS = sorted({DOMAIN.month_of(d) for d in range(DOMAIN.days)})


def _measures(day: int) -> list[tuple[TreeKey, int, int]]:
    """Every number the dashboard shows, as (tree, x range) measures, as of a day."""
    out = []
    for group in GROUPS:
        for month in _MONTHS:
            out.append((TreeKey(Tree.REJECTED, group, month), 0, 0))
            out.append((TreeKey(Tree.DECIDED, group, month), 0, 0))
        out.append((TreeKey(Tree.DAYS_TO_SETTLE, group, 0), 0, DOMAIN.dts_cap - 1))
    for tree in (Tree.OPEN_COUNT, Tree.OPEN_CENTS):
        out.append((TreeKey(tree, "", 0), 0, DOMAIN.days - 1))
        out.append((TreeKey(tree, "", 0), day - 30, day))
        out.append((TreeKey(tree, "", 0), day - 60, day - 31))
    return out


@given(arrivals(), st.data())
def test_contributions_sum_to_the_difference(
    tmp_path_factory: pytest.TempPathFactory, events: list[Event], data: st.DataObject
) -> None:
    stats.count("explain.histories")
    engine = Engine(tmp_path_factory.mktemp("e"), DOMAIN, checkpoint_every=4, retain=None)
    for n, event in enumerate(events, start=1):
        engine.ingest([event], system_time=n)
    head = engine.log.head_seq
    start = data.draw(st.integers(0, head))
    end = data.draw(st.integers(start, head))
    then, now = engine.at(start), engine.at(end)
    # The days on which something happens are where an off-by-one would show.
    days = {data.draw(st.integers(0, DOMAIN.days - 1)), *(e.valid_day for e in events)}
    for day in sorted(days):
        for key, lo, hi in _measures(day):
            parts = engine.explain(key, lo, hi, day, start, end)
            stats.count("explain.measures")
            total = now.measure(key, lo, hi, day) - then.measure(key, lo, hi, day)
            assert sum(c.delta for c in parts) == total
            assert all(start < c.seq <= end and c.by_x for c in parts)
            assert all(w != 0 for c in parts for w in c.by_x.values())
            # Per value too: this is what explains a moved percentile, value by value.
            for x in {x for c in parts for x in c.by_x}:
                moved = sum(c.by_x.get(x, 0) for c in parts)
                assert moved == now.measure(key, x, x, day) - then.measure(key, x, x, day)
    engine.close()


def test_worked_example_explanation(tmp_path: Path) -> None:
    """March's denial count went from 0 of 1 to 1 of 2. One late event explains it."""
    engine = Engine(tmp_path, WORKED_DOMAIN)
    for n, event in enumerate(WORKED, start=1):
        engine.ingest([event], system_time=n)
    rejected = engine.explain(TreeKey(Tree.REJECTED, "ACME", MARCH), 0, 0, None, 3, 5)
    decided = engine.explain(TreeKey(Tree.DECIDED, "ACME", MARCH), 0, 0, None, 3, 5)
    assert [(c.seq, c.event, c.delta) for c in rejected] == [(4, WORKED[3], 1)]
    assert [(c.seq, c.event, c.delta) for c in decided] == [(4, WORKED[3], 1)]
    # The reversal removed the value 18 from the days-to-settlement set.
    days = engine.explain(TreeKey(Tree.DAYS_TO_SETTLE, "ACME", 0), 0, 63, None, 0, 5)
    assert [(c.seq, c.by_x) for c in days] == [(2, {18: 1}), (5, {18: -1})]
    assert engine.views.aging_range(0, as_of=44) == (14, 44)
    assert engine.views.aging_range(3, as_of=44) == (0, -47)
