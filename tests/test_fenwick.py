from __future__ import annotations

import random

from hypothesis import given
from hypothesis import strategies as st

from claims_engine.fenwick import Fenwick2D

W, D = 11, 13
_POINTS = st.lists(
    st.tuples(st.integers(0, W - 1), st.integers(0, D - 1), st.integers(-3, 3)), max_size=30
)


@given(_POINTS)
def test_prefix_matches_brute_force(points: list[tuple[int, int, int]]) -> None:
    tree = Fenwick2D(W, D)
    for x, day, w in points:
        tree.add(x, day, w)
    for x in range(-2, W + 2):
        for day in range(-1, D):
            expected = sum(w for px, pd, w in points if px <= x and pd <= day)
            assert tree.prefix(x, day) == expected


@given(_POINTS, st.randoms(use_true_random=False))
def test_bytes_do_not_depend_on_update_order(
    points: list[tuple[int, int, int]], rng: random.Random
) -> None:
    a, b = Fenwick2D(W, D), Fenwick2D(W, D)
    for x, day, w in points:
        a.add(x, day, w)
    shuffled = list(points)
    rng.shuffle(shuffled)
    for x, day, w in shuffled:
        b.add(x, day, w)
    assert a.tobytes() == b.tobytes()
    assert Fenwick2D(W, D, a.tobytes()).tobytes() == a.tobytes()


@given(
    st.lists(
        st.tuples(st.integers(0, W - 1), st.integers(0, D - 1), st.integers(0, D)), max_size=25
    )
)
def test_kth_with_insert_and_delete(intervals: list[tuple[int, int, int]]) -> None:
    """Each value x is present from day `start` for `length` days, then deleted."""
    tree = Fenwick2D(W, D)
    for x, start, length in intervals:
        tree.add(x, start, 1)
        if start + length < D:
            tree.add(x, start + length, -1)
    for day in range(D):
        present = sorted(x for x, s, n in intervals if s <= day < s + n)
        assert tree.prefix(W - 1, day) == len(present)
        for k, value in enumerate(present, start=1):
            assert tree.kth(k, day) == value


def test_zero_and_copy() -> None:
    tree = Fenwick2D(4, 4)
    assert tree.is_zero()
    tree.add(1, 2, 5)
    clone = tree.copy()
    tree.add(1, 2, -5)
    assert tree.is_zero() and not clone.is_zero()
    assert clone.prefix(3, 3) == 5 and clone.nbytes() == 8 * 5 * 5
