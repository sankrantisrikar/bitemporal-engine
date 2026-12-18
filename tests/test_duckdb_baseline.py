"""The DuckDB recompute used as the benchmark baseline must give the oracle's answers."""

from __future__ import annotations

from datetime import date

import duckdb
from hypothesis import given
from hypothesis import strategies as st

from bench import duckdb_recompute
from tests import stats
from tests.strategies import DOMAIN, arrivals
from timemachine import oracle
from timemachine.datasets import DATASETS
from timemachine.events import Domain, Event
from timemachine.generator import GenConfig, generate

_CONN = duckdb.connect()


@given(arrivals(), st.integers(0, DOMAIN.days - 1))
def test_duckdb_recompute_equals_oracle(events: list[Event], day: int) -> None:
    stats.count("duckdb_baseline.histories")
    duckdb_recompute.load_events(_CONN, events)
    for v in (day, DOMAIN.days - 1):
        assert duckdb_recompute.snapshot(_CONN, DOMAIN, v) == oracle.snapshot(events, DOMAIN, v)


def test_duckdb_recompute_equals_oracle_on_generated_data() -> None:
    domain = Domain(epoch=date(2025, 1, 1))
    for n, dataset in enumerate(DATASETS.values()):
        cfg = GenConfig(domain=domain, dataset=dataset, seed=20 + n, entities=1500)
        events = list({a.event.event_id: a.event for a in generate(cfg)}.values())
        duckdb_recompute.load_events(_CONN, events)
        for v in (90, 365, domain.days - 1):
            assert duckdb_recompute.snapshot(_CONN, domain, v) == oracle.snapshot(events, domain, v)
