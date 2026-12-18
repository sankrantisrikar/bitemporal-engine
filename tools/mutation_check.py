"""Break the engine on purpose and check that the tests notice.

Each mutant is one small wrong edit to the engine. The run passes only if the test suite
fails for every mutant. Run with: python tools/mutation_check.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
SRC = ROOT / "src" / "claims_engine"

# (file, original text, mutated text, what is wrong)
MUTANTS = [
    (
        "rules.py",
        "if best is None or (e.valid_day, e.event_id) > (best.valid_day, best.event_id)",
        "if best is None or (e.valid_day, e.event_id) < (best.valid_day, best.event_id)",
        "earliest amend wins instead of latest",
    ),
    (
        "rules.py",
        "if e.kind not in BUSINESS_KINDS or e.event_id in voided:",
        "if e.kind not in BUSINESS_KINDS:",
        "voids are ignored",
    ),
    (
        "rules.py",
        "_RANK = {Kind.SUBMIT: 0, Kind.DENY: 1, Kind.APPEAL: 2, Kind.PAY: 3, Kind.REVERSE: 4}",
        "_RANK = {Kind.SUBMIT: 0, Kind.DENY: 1, Kind.APPEAL: 2, Kind.PAY: 4, Kind.REVERSE: 3}",
        "same-day reverse sorts before pay",
    ),
    (
        "rules.py",
        "        elif f.kind is Kind.PAY and paid_value is None:\n            if not decided:",
        "        elif f.kind is Kind.PAY and paid_value is None:\n            if True:",
        "a payment after a denial counts as a second decision",
    ),
    (
        "rules.py",
        "paid_value = min(f.day - submit.day, domain.dtp_cap - 1)",
        "paid_value = min(f.day - submit.day, domain.dtp_cap - 2)",
        "saturation off by one",
    ),
    (
        "rules.py",
        "            add(Atom(_AR_COUNT, submit.day, f.day), 1)\n            add(Atom(_AR_CENTS, submit.day, f.day), submit.billed_cents)\n            paid_value = None",
        "            paid_value = None",
        "a reversal does not reopen receivables",
    ),
    (
        "rules.py",
        "        if f.kind is Kind.DENY and not decided:",
        "        if f.kind is Kind.DENY:",
        "every denial counts, not only the first decision",
    ),
    (
        "fenwick.py",
        "                if count < k:",
        "                if count <= k:",
        "percentile descent off by one",
    ),
    (
        "fenwick.py",
        "            j -= j & -j\n        return total",
        "            j -= j & -j\n        return total if day + 1 < self.days else total + 0 * 1 if total != 1 else 0",
        "a prefix sum of exactly 1 on the last day reads as 0",
    ),
    (
        "views.py",
        "_AGE_EDGES = (30, 60, 90)",
        "_AGE_EDGES = (31, 60, 90)",
        "aging bucket edge moved",
    ),
    (
        "views.py",
        "(k for k, t in self._trees.items() if not t.is_zero())",
        "(k for k, t in self._trees.items())",
        "all-zero trees are serialized",
    ),
    (
        "engine.py",
        "before = claim_atoms(known[:-1], self.domain)",
        "before = claim_atoms([], self.domain)",
        "old atoms are never retracted",
    ),
    (
        "log.py",
        "                if found:\n                    continue",
        "                if found and False:\n                    continue",
        "duplicates are stored again",
    ),
    (
        "snapshot.py",
        "return max(1, -(-p * n // 100))",
        "return max(1, p * n // 100)",
        "percentile rank rounds down",
    ),
]


def main() -> int:
    survived = []
    for name, original, mutated, what in MUTANTS:
        path = SRC / name
        text = path.read_text()
        if text.count(original) != 1:
            print(f"STALE   {name}: {what} (the original text is not there exactly once)")
            survived.append(what)
            continue
        path.write_text(text.replace(original, mutated))
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider"],
                cwd=ROOT,
                capture_output=True,
            )
        finally:
            path.write_text(text)
        killed = result.returncode != 0
        print(f"{'killed  ' if killed else 'SURVIVED'} {name}: {what}")
        if not killed:
            survived.append(what)
    print(f"{len(MUTANTS) - len(survived)} of {len(MUTANTS)} mutants killed")
    return 1 if survived else 0


if __name__ == "__main__":
    raise SystemExit(main())
