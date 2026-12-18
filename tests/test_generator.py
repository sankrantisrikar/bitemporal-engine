from __future__ import annotations

from collections import Counter
from datetime import date

import pytest

from timemachine.datasets import DATASETS, Dataset
from timemachine.events import Domain, Kind, validate
from timemachine.generator import DAY_US, GenConfig, generate, reorder

DOMAIN = Domain(epoch=date(2025, 1, 1))
CFG = GenConfig(domain=DOMAIN, seed=11, entities=3000)


def test_same_seed_same_output() -> None:
    assert generate(CFG) == generate(CFG)
    assert generate(CFG) != generate(GenConfig(domain=DOMAIN, seed=12, entities=3000))


def test_output_is_valid_and_sorted_by_arrival() -> None:
    arrivals = generate(CFG)
    for a in arrivals:
        validate(a.event, DOMAIN)
    times = [a.system_time for a in arrivals]
    assert times == sorted(times)


@pytest.mark.parametrize("dataset", DATASETS.values(), ids=list(DATASETS))
def test_every_dataset_contains_every_hard_case(dataset: Dataset) -> None:
    arrivals = generate(GenConfig(domain=DOMAIN, dataset=dataset, seed=11, entities=8000))
    assert {a.event.group for a in arrivals if a.event.kind is Kind.OPEN} == {
        g.name for g in dataset.groups
    }
    assert dataset.kind_of(dataset.kind_names[Kind.REVERSE]) is Kind.REVERSE
    kinds = Counter(a.event.kind for a in arrivals)
    assert all(kinds[k] > 0 for k in Kind)

    ids = Counter(a.event.event_id for a in arrivals)
    assert sum(1 for n in ids.values() if n > 1) > 0, "no duplicate deliveries"

    epoch_day = (DOMAIN.epoch - date(1970, 1, 1)).days
    lags = [a.system_time // DAY_US - epoch_day - a.event.valid_day for a in arrivals]
    assert sum(1 for lag in lags if lag > 20) > 0, "no late events"

    valid_days = [a.event.valid_day for a in arrivals]
    assert valid_days != sorted(valid_days), "events arrive in valid-time order"


def test_reorder_keeps_events_and_times() -> None:
    arrivals = generate(CFG)
    shuffled = reorder(arrivals, seed=3)
    assert [a.system_time for a in shuffled] == [a.system_time for a in arrivals]
    assert Counter(a.event.event_id for a in shuffled) == Counter(
        a.event.event_id for a in arrivals
    )
    assert [a.event for a in shuffled] != [a.event for a in arrivals]
    assert shuffled == reorder(arrivals, seed=3)
