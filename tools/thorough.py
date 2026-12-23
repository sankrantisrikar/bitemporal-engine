"""Run the thorough profile in parallel parts and add up what the property tests covered.

Run with: make test-thorough. Each test runs in exactly one part, and the script fails if the
parts together did not pass every test that pytest collected.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).parent.parent
PYTEST = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-o", "addopts="]


def main() -> int:
    listing = subprocess.run(
        [*PYTEST, "--collect-only", "-q", "tests"], cwd=ROOT, capture_output=True, text=True
    )
    tests = [line for line in listing.stdout.splitlines() if "::" in line]
    if listing.returncode or not tests:
        print(listing.stdout + listing.stderr)
        return 1
    parts = int(os.environ.get("TEST_WORKERS", max(1, min(6, (os.cpu_count() or 2) // 2))))
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as scratch:

        def run(part: int) -> subprocess.CompletedProcess[str]:
            env = {
                **os.environ,
                "HYPOTHESIS_PROFILE": "thorough",
                "TM_STATS": f"{scratch}/{part}.json",
            }
            return subprocess.run(
                [*PYTEST, "-q", *tests[part::parts]],
                cwd=ROOT, env=env, capture_output=True, text=True,
            )  # fmt: skip

        with ThreadPoolExecutor(parts) as pool:
            results = list(pool.map(run, range(parts)))
        counts: Counter[str] = Counter()
        for path in Path(scratch).glob("*.json"):
            counts.update(json.loads(path.read_text()))
    passed = 0
    for result in results:
        if result.returncode:
            print(result.stdout + result.stderr)
        passed += sum(int(n) for n in re.findall(r"(\d+) passed", result.stdout))
    (ROOT / ".test-stats.json").write_text(json.dumps(counts, indent=2, sort_keys=True) + "\n")
    print(json.dumps(counts, indent=2, sort_keys=True))
    print(f"{passed} of {len(tests)} tests passed in {time.perf_counter() - started:.0f} s")
    return 0 if passed == len(tests) and not any(r.returncode for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
