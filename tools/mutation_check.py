"""Break the engine on purpose and check that the tests notice.

Each mutant is one small wrong edit to the engine. The run passes only if the test suite
fails for every mutant. Run with: python tools/mutation_check.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).parent.parent
SRC = ROOT / "src" / "timemachine"
IGNORE = shutil.ignore_patterns("__pycache__")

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
        "_RANK = {Kind.OPEN: 0, Kind.REJECT: 1, Kind.CONTEST: 2, Kind.SETTLE: 3, Kind.REVERSE: 4}",
        "_RANK = {Kind.OPEN: 0, Kind.REJECT: 1, Kind.CONTEST: 2, Kind.SETTLE: 4, Kind.REVERSE: 3}",
        "same-day reverse sorts before pay",
    ),
    (
        "rules.py",
        "        elif f.kind is Kind.SETTLE and settled_value is None:\n            if not decided:",
        "        elif f.kind is Kind.SETTLE and settled_value is None:\n            if True:",
        "a settlement after a rejection counts as a second decision",
    ),
    (
        "rules.py",
        "settled_value = min(f.day - opened.day, domain.dts_cap - 1)",
        "settled_value = min(f.day - opened.day, domain.dts_cap - 2)",
        "saturation off by one",
    ),
    (
        "rules.py",
        "            add(Atom(_OPEN_COUNT, opened.day, f.day), 1)\n            add(Atom(_OPEN_CENTS, opened.day, f.day), opened.amount_cents)\n            settled_value = None",
        "            settled_value = None",
        "a reversal does not reopen receivables",
    ),
    (
        "rules.py",
        "        if f.kind is Kind.REJECT and not decided:",
        "        if f.kind is Kind.REJECT:",
        "every rejection counts, not only the first decision",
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
        "before = entity_atoms(known[:-1], self.domain)",
        "before = entity_atoms([], self.domain)",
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
    (
        "engine.py",
        "if atom.key == key and x_lo <= atom.x <= x_hi and atom.day <= day:",
        "if atom.key == key and x_lo <= atom.x <= x_hi and atom.day < day:",
        "explain drops changes that take effect on the as_of day itself",
    ),
    (
        "checkpoint.py",
        "if len(blob) < len(_MAGIC) + 4 + 32 or hashlib.sha256(body).digest() != checksum:",
        "if len(blob) < len(_MAGIC) + 4 + 32:",
        "checkpoint checksum is not verified",
    ),
    (
        "engine.py",
        "            if applied == seq and chain == self.log.chain_at(seq):",
        "            if applied == seq:",
        "a checkpoint from a different log is accepted",
    ),
    (
        "engine.py",
        "            before = entity_state([e for seq, _, e in rows if seq <= start], day)",
        "            before = entity_state([e for seq, _, e in rows if seq < start], day)",
        "the changed-row diff forgets the last event known then",
    ),
    (
        "log.py",
        "SELECT entity_id FROM events WHERE seq > ? AND seq <= ? ",
        "SELECT entity_id FROM events WHERE seq > ? AND seq < ? ",
        "the changed-row diff misses the newest arrival",
    ),
    (
        "rules.py",
        "            if fact.day > as_of:",
        "            if fact.day >= as_of:",
        "an event on the as_of day itself is shown as later",
    ),
    (
        "rules.py",
        "        elif e.target not in correctable:",
        "        elif False:",
        "a correction with no target is not shown as waiting",
    ),
]


def suite_fails(edit: tuple[str, str, str] | None) -> bool:
    """Run the tests in a private copy of the project, with one edit made to the engine.

    A copy per run lets several run at once and never touches the working tree.
    """
    with tempfile.TemporaryDirectory(prefix="mutant-") as name:
        copy = Path(name)
        for part in ("src", "tests", "bench"):
            shutil.copytree(ROOT / part, copy / part, ignore=IGNORE)
        for file in ("pyproject.toml", "README.md"):
            shutil.copy(ROOT / file, copy)
        if edit is not None:
            path = copy / "src" / "timemachine" / edit[0]
            path.write_text(path.read_text().replace(edit[1], edit[2]))
        # PYTHONPATH comes before the installed package, so the copy is what gets tested.
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider"],
            cwd=copy,
            env={**os.environ, "PYTHONPATH": str(copy / "src")},
            capture_output=True,
        )
        return result.returncode != 0


def main() -> int:
    survived, ready = [], []
    for name, original, mutated, what in MUTANTS:
        if (SRC / name).read_text().count(original) == 1:
            ready.append((name, original, mutated, what))
        else:
            print(f"STALE   {name}: {what} (the original text is not there exactly once)")
            survived.append(what)
    workers = int(os.environ.get("MUTATION_WORKERS", max(1, min(5, (os.cpu_count() or 2) // 2))))
    with ThreadPoolExecutor(workers) as pool:
        control = pool.submit(suite_fails, None)
        runs = [pool.submit(suite_fails, m[:3]) for m in ready]
        # Without this, a copy that cannot run at all would look like a kill.
        if control.result():
            for run in runs:
                run.cancel()
            print("The unmutated copy fails its tests, so no result here would mean anything.")
            return 1
        print("control  the unmutated copy passes", flush=True)
        for (name, _, _, what), run in zip(ready, runs, strict=True):
            killed = run.result()
            print(f"{'killed  ' if killed else 'SURVIVED'} {name}: {what}", flush=True)
            if not killed:
                survived.append(what)
    print(f"{len(MUTANTS) - len(survived)} of {len(MUTANTS)} mutants killed")
    return 1 if survived else 0


if __name__ == "__main__":
    raise SystemExit(main())
