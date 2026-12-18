"""The three views, held as Fenwick trees and updated by atoms.

Every query takes an as_of day and is a prefix sum over valid time. The state holds no
per-entity data, so its size does not grow with the number of events.
"""

from __future__ import annotations

import hashlib
import json
import struct
from collections.abc import Mapping

from timemachine.events import Domain
from timemachine.faults import NO_FAULTS, Faults
from timemachine.fenwick import Fenwick2D
from timemachine.rules import Atom, Tree, TreeKey
from timemachine.snapshot import Snapshot, nearest_rank

_OPEN_COUNT = TreeKey(Tree.OPEN_COUNT, "", 0)
_OPEN_CENTS = TreeKey(Tree.OPEN_CENTS, "", 0)
# The last age, in days, of each of the first three aging buckets. The fourth is the rest.
_AGE_EDGES = (30, 60, 90)


class Views:
    def __init__(self, domain: Domain) -> None:
        self.domain = domain
        self._trees: dict[TreeKey, Fenwick2D] = {}

    def _width(self, tree: Tree) -> int:
        if tree is Tree.DAYS_TO_SETTLE:
            return self.domain.dts_cap
        if tree in (Tree.OPEN_COUNT, Tree.OPEN_CENTS):
            return self.domain.days
        return 1

    def apply(self, delta: Mapping[Atom, int], faults: Faults = NO_FAULTS) -> None:
        """Add signed atoms. Time O(a * log width * log days) for a atoms."""
        for atom, weight in delta.items():
            tree = self._trees.get(atom.key)
            if tree is None:
                tree = Fenwick2D(self._width(atom.key.tree), self.domain.days)
                self._trees[atom.key] = tree
            tree.add(atom.x, atom.day, weight)
            faults.hit("views.mid_apply")

    def _day(self, as_of: int | None) -> int:
        last = self.domain.days - 1
        return last if as_of is None else min(as_of, last)

    def _sum(self, key: TreeKey, x: int, day: int) -> int:
        tree = self._trees.get(key)
        return tree.prefix(x, day) if tree is not None else 0

    def measure(self, key: TreeKey, x_lo: int, x_hi: int, as_of: int | None = None) -> int:
        """The sum of one tree over x in [x_lo, x_hi] as of the day. O(log width * log days).

        Every number the views report is one of these or is derived from a few of them.
        """
        day = self._day(as_of)
        return self._sum(key, x_hi, day) - self._sum(key, x_lo - 1, day)

    def rejection(self, group: str, month: int, as_of: int | None = None) -> tuple[int, int]:
        """(rejected, decided) for entities of one group opened in one month. O(log days)."""
        day = self._day(as_of)
        return (
            self._sum(TreeKey(Tree.REJECTED, group, month), 0, day),
            self._sum(TreeKey(Tree.DECIDED, group, month), 0, day),
        )

    def settled_count(self, group: str, as_of: int | None = None) -> int:
        """How many entities of the group are settled as of the day. O(log cap * log days)."""
        key = TreeKey(Tree.DAYS_TO_SETTLE, group, 0)
        return self._sum(key, self.domain.dts_cap - 1, self._day(as_of))

    def percentile(self, group: str, p: int, as_of: int | None = None) -> int | None:
        """Nearest-rank p-th percentile of days to settlement. None if nothing is settled.

        Exact under insertion and deletion. Time O(log cap * log days).
        """
        day = self._day(as_of)
        tree = self._trees.get(TreeKey(Tree.DAYS_TO_SETTLE, group, 0))
        if tree is None:
            return None
        n = tree.prefix(self.domain.dts_cap - 1, day)
        return tree.kth(nearest_rank(p, n), day) if n > 0 else None

    def aging(self, as_of: int | None = None) -> tuple[tuple[int, int], ...]:
        """(open entities, amount cents) in each aging bucket as of the day. O(log^2 days).

        A entity's age is as_of minus its opened day, so each bucket is a range of opened
        days, summed over the atoms valid by the day.
        """
        day = self._day(as_of)
        edges = [day, *(day - age - 1 for age in _AGE_EDGES), -1]
        counts = [self._sum(_OPEN_COUNT, edge, day) for edge in edges]
        cents = [self._sum(_OPEN_CENTS, edge, day) for edge in edges]
        return tuple((counts[b] - counts[b + 1], cents[b] - cents[b + 1]) for b in range(4))

    def aging_range(self, bucket: int, as_of: int | None = None) -> tuple[int, int]:
        """The inclusive range of open days that falls in an aging bucket as of the day."""
        day = self._day(as_of)
        edges = [day, *(day - age - 1 for age in _AGE_EDGES), -1]
        return edges[bucket + 1] + 1, edges[bucket]

    def groups(self) -> list[str]:
        """Payers with any decision or settlement on record. O(state)."""
        return sorted({k.group for k, t in self._trees.items() if k.group and not t.is_zero()})

    def months(self) -> list[int]:
        """Submission months with any decision on record. O(state)."""
        return sorted(
            {k.month for k, t in self._trees.items() if k.tree is Tree.DECIDED and not t.is_zero()}
        )

    def snapshot(self, as_of: int | None = None) -> Snapshot:
        """All three views in the plain shape the oracle also produces."""
        rejection = {}
        settle = {}
        for key in self._trees:
            if key.tree is Tree.DECIDED:
                rejected, decided = self.rejection(key.group, key.month, as_of)
                if decided:
                    rejection[(key.group, key.month)] = (rejected, decided)
            elif key.tree is Tree.DAYS_TO_SETTLE:
                n = self.settled_count(key.group, as_of)
                if n:
                    p50 = self.percentile(key.group, 50, as_of)
                    p90 = self.percentile(key.group, 90, as_of)
                    assert p50 is not None and p90 is not None
                    settle[key.group] = (n, p50, p90)
        return Snapshot(rejection, settle, self.aging(as_of))

    def serialize(self) -> bytes:
        """Canonical bytes: non-zero trees in sorted key order. Time O(state).

        All-zero trees are skipped. A group seen only through a voided event leaves a zero
        tree in one arrival order and no tree in another. Both must give the same bytes.
        """
        keys = sorted(
            (k for k, t in self._trees.items() if not t.is_zero()),
            key=lambda k: (k.tree.value, k.group, k.month),
        )
        index = json.dumps(
            [[k.tree.value, k.group, k.month] for k in keys], separators=(",", ":")
        ).encode()
        parts = [struct.pack("<I", len(index)), index]
        parts.extend(self._trees[k].tobytes() for k in keys)
        return b"".join(parts)

    @staticmethod
    def deserialize(domain: Domain, data: bytes) -> Views:
        views = Views(domain)
        (size,) = struct.unpack_from("<I", data, 0)
        offset = 4 + size
        for name, group, month in json.loads(data[4:offset]):
            key = TreeKey(Tree(name), group, month)
            width = views._width(key.tree)
            length = 8 * (width + 1) * (domain.days + 1)
            views._trees[key] = Fenwick2D(width, domain.days, data[offset : offset + length])
            offset += length
        if offset != len(data):
            raise ValueError("trailing bytes after the last tree")
        return views

    def digest(self) -> str:
        return hashlib.sha256(self.serialize()).hexdigest()

    def copy(self) -> Views:
        other = Views(self.domain)
        other._trees = {k: t.copy() for k, t in self._trees.items()}
        return other

    def nbytes(self) -> int:
        return sum(t.nbytes() for t in self._trees.values())
