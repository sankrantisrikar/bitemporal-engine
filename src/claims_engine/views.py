"""The three views, held as Fenwick trees and updated by atoms.

Every query takes an as_of day and is a prefix sum over valid time. The state holds no
per-claim data, so its size does not grow with the number of events.
"""

from __future__ import annotations

import hashlib
import json
import struct
from collections.abc import Mapping

from claims_engine.events import Domain
from claims_engine.faults import NO_FAULTS, Faults
from claims_engine.fenwick import Fenwick2D
from claims_engine.rules import Atom, Tree, TreeKey
from claims_engine.snapshot import Snapshot, nearest_rank

_AR_COUNT = TreeKey(Tree.AR_COUNT, "", 0)
_AR_CENTS = TreeKey(Tree.AR_CENTS, "", 0)
# The last age, in days, of each of the first three aging buckets. The fourth is the rest.
_AGE_EDGES = (30, 60, 90)


class Views:
    def __init__(self, domain: Domain) -> None:
        self.domain = domain
        self._trees: dict[TreeKey, Fenwick2D] = {}

    def _width(self, tree: Tree) -> int:
        if tree is Tree.DAYS_TO_PAY:
            return self.domain.dtp_cap
        if tree in (Tree.AR_COUNT, Tree.AR_CENTS):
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

    def denial(self, payer: str, month: int, as_of: int | None = None) -> tuple[int, int]:
        """(denied, adjudicated) for claims of one payer submitted in one month. O(log days)."""
        day = self._day(as_of)
        return (
            self._sum(TreeKey(Tree.DENIED, payer, month), 0, day),
            self._sum(TreeKey(Tree.ADJUDICATED, payer, month), 0, day),
        )

    def paid_count(self, payer: str, as_of: int | None = None) -> int:
        """How many claims of the payer are paid as of the day. O(log cap * log days)."""
        key = TreeKey(Tree.DAYS_TO_PAY, payer, 0)
        return self._sum(key, self.domain.dtp_cap - 1, self._day(as_of))

    def percentile(self, payer: str, p: int, as_of: int | None = None) -> int | None:
        """Nearest-rank p-th percentile of days to payment. None if nothing is paid.

        Exact under insertion and deletion. Time O(log cap * log days).
        """
        day = self._day(as_of)
        tree = self._trees.get(TreeKey(Tree.DAYS_TO_PAY, payer, 0))
        if tree is None:
            return None
        n = tree.prefix(self.domain.dtp_cap - 1, day)
        return tree.kth(nearest_rank(p, n), day) if n > 0 else None

    def ar_aging(self, as_of: int | None = None) -> tuple[tuple[int, int], ...]:
        """(open claims, billed cents) in each aging bucket as of the day. O(log^2 days).

        A claim's age is as_of minus its submit day, so each bucket is a range of submit
        days, summed over the atoms valid by the day.
        """
        day = self._day(as_of)
        edges = [day, *(day - age - 1 for age in _AGE_EDGES), -1]
        counts = [self._sum(_AR_COUNT, edge, day) for edge in edges]
        cents = [self._sum(_AR_CENTS, edge, day) for edge in edges]
        return tuple((counts[b] - counts[b + 1], cents[b] - cents[b + 1]) for b in range(4))

    def payers(self) -> list[str]:
        """Payers with any decision or payment on record. O(state)."""
        return sorted({k.payer for k, t in self._trees.items() if k.payer and not t.is_zero()})

    def months(self) -> list[int]:
        """Submission months with any decision on record. O(state)."""
        return sorted(
            {
                k.month
                for k, t in self._trees.items()
                if k.tree is Tree.ADJUDICATED and not t.is_zero()
            }
        )

    def snapshot(self, as_of: int | None = None) -> Snapshot:
        """All three views in the plain shape the oracle also produces."""
        denial = {}
        dtp = {}
        for key in self._trees:
            if key.tree is Tree.ADJUDICATED:
                denied, adjudicated = self.denial(key.payer, key.month, as_of)
                if adjudicated:
                    denial[(key.payer, key.month)] = (denied, adjudicated)
            elif key.tree is Tree.DAYS_TO_PAY:
                n = self.paid_count(key.payer, as_of)
                if n:
                    p50 = self.percentile(key.payer, 50, as_of)
                    p90 = self.percentile(key.payer, 90, as_of)
                    assert p50 is not None and p90 is not None
                    dtp[key.payer] = (n, p50, p90)
        return Snapshot(denial, dtp, self.ar_aging(as_of))

    def serialize(self) -> bytes:
        """Canonical bytes: non-zero trees in sorted key order. Time O(state).

        All-zero trees are skipped. A payer seen only through a voided event leaves a zero
        tree in one arrival order and no tree in another. Both must give the same bytes.
        """
        keys = sorted(
            (k for k, t in self._trees.items() if not t.is_zero()),
            key=lambda k: (k.tree.value, k.payer, k.month),
        )
        index = json.dumps(
            [[k.tree.value, k.payer, k.month] for k in keys], separators=(",", ":")
        ).encode()
        parts = [struct.pack("<I", len(index)), index]
        parts.extend(self._trees[k].tobytes() for k in keys)
        return b"".join(parts)

    @staticmethod
    def deserialize(domain: Domain, data: bytes) -> Views:
        views = Views(domain)
        (size,) = struct.unpack_from("<I", data, 0)
        offset = 4 + size
        for name, payer, month in json.loads(data[4:offset]):
            key = TreeKey(Tree(name), payer, month)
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
