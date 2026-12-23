"""Print the README's refresh table from bench/results/refresh.json.

Usage: python -m bench.tables. The table is pasted, never typed, so it cannot drift from the
measured file. A test checks that the README still contains it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

RESULTS = Path(__file__).parent / "results" / "refresh.json"


def _time(seconds: float) -> str:
    return f"{seconds * 1000:.2f} ms" if seconds < 0.01 else f"{seconds * 1000:.0f} ms"


def refresh_table(payload: dict[str, Any]) -> str:
    lines = [
        "| Events in log | New events per refresh | Engine | DuckDB recompute | Faster "
        "| Peak memory: engine, DuckDB |",
        "|---|---|---|---|---|---|",
    ]
    for size in payload["sizes"]:
        for case in size["cases"]:
            ratio = case["duckdb_over_engine"]
            engine, duck = case["engine"], case["duckdb"]
            winner = (
                f"engine, {ratio:.1f} times" if ratio >= 1 else f"DuckDB, {1 / ratio:.1f} times"
            )
            lines.append(
                f"| {size['events']:,} | {case['batch']:,} "
                f"| {_time(engine['refresh_s']['median'])} | {_time(duck['refresh_s']['median'])} "
                f"| {winner} | {engine['peak_rss_mb']:.0f} MB, {duck['peak_rss_mb']:.0f} MB |"
            )
    return "\n".join(lines)


if __name__ == "__main__":
    print(refresh_table(json.loads(RESULTS.read_text())))
