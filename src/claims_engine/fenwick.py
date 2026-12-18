"""A Fenwick tree of Fenwick trees over (x, day).

The array is a linear function of the points added. The same multiset of updates always
gives the same bytes, whatever order they were applied in. Deleting is adding a negative
weight.
"""

from __future__ import annotations

from array import array


class Fenwick2D:
    """Sums of signed weights over x in [0, width) and day in [0, days).

    Space O(width * days) of 64-bit integers, fixed at construction.
    """

    __slots__ = ("_a", "_stride", "_top", "days", "width")

    def __init__(self, width: int, days: int, raw: bytes | None = None) -> None:
        self.width = width
        self.days = days
        self._stride = days + 1
        self._top = 1 << (width.bit_length() - 1)
        self._a = array("q")
        if raw is None:
            self._a.frombytes(bytes(8 * (width + 1) * (days + 1)))
        else:
            if len(raw) != 8 * (width + 1) * (days + 1):
                raise ValueError("raw size does not match the tree shape")
            self._a.frombytes(raw)

    def add(self, x: int, day: int, weight: int) -> None:
        """Add weight at (x, day). Time O(log width * log days)."""
        a, stride, width, days = self._a, self._stride, self.width, self.days
        i = x + 1
        while i <= width:
            base = i * stride
            j = day + 1
            while j <= days:
                a[base + j] += weight
                j += j & -j
            i += i & -i

    def _row(self, i: int, day: int) -> int:
        """Sum of one outer node over days <= day. Time O(log days)."""
        a, base = self._a, i * self._stride
        total = 0
        j = day + 1
        while j > 0:
            total += a[base + j]
            j -= j & -j
        return total

    def prefix(self, x: int, day: int) -> int:
        """Sum over x' <= x and day' <= day. Negative x gives 0. O(log width * log days)."""
        total = 0
        i = min(x, self.width - 1) + 1
        while i > 0:
            total += self._row(i, day)
            i -= i & -i
        return total

    def kth(self, k: int, day: int) -> int:
        """The smallest x with prefix(x, day) >= k, for 1 <= k <= prefix(width - 1, day).

        Walks down the outer tree from the largest power of two. Each step asks one outer
        node for its count as of the day. Time O(log width * log days).
        Needs every prefix count to be non-negative as of the day.
        """
        position, step = 0, self._top
        while step:
            nxt = position + step
            if nxt <= self.width:
                count = self._row(nxt, day)
                if count < k:
                    position = nxt
                    k -= count
            step >>= 1
        return position

    def is_zero(self) -> bool:
        return not any(self._a)

    def tobytes(self) -> bytes:
        return self._a.tobytes()

    def copy(self) -> Fenwick2D:
        return Fenwick2D(self.width, self.days, self._a.tobytes())

    def nbytes(self) -> int:
        return len(self._a) * 8
