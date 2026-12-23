"""Hypothesis profiles and a counter of how much the property tests covered."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

from tests import stats

_COMMON = {"deadline": None, "suppress_health_check": [HealthCheck.too_slow]}
# quick and ci are derandomized: the same examples every run, so CI cannot flake.
settings.register_profile("quick", max_examples=100, derandomize=True, **_COMMON)  # type: ignore[arg-type]
settings.register_profile("ci", max_examples=300, derandomize=True, **_COMMON)  # type: ignore[arg-type]
settings.register_profile("thorough", max_examples=3000, **_COMMON)  # type: ignore[arg-type]
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "quick"))


def pytest_sessionfinish(session: pytest.Session) -> None:
    # TM_STATS lets test runs side by side keep separate counts.
    default = Path(__file__).parent.parent / ".test-stats.json"
    out = Path(os.environ.get("TM_STATS", default))
    out.write_text(json.dumps(stats.COUNTS, indent=2, sort_keys=True) + "\n")
