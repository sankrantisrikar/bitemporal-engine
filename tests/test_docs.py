"""The README's numbers must be the measured ones."""

from __future__ import annotations

import json
from pathlib import Path

from bench.tables import RESULTS, refresh_table

ROOT = Path(__file__).parent.parent


def test_readme_table_matches_the_results_file() -> None:
    table = refresh_table(json.loads(RESULTS.read_text()))
    assert table in (ROOT / "README.md").read_text()
