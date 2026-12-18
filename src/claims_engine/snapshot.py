"""The plain answer shape that both the engine and the oracle produce."""

from __future__ import annotations

from dataclasses import dataclass

AGING_BUCKETS = ("0-30", "31-60", "61-90", "90+")


@dataclass(frozen=True)
class Snapshot:
    """All three views at one (as_of, as_known) point.

    denial: (payer, month) -> (denied, adjudicated). Cells with nothing adjudicated are absent.
    dtp: payer -> (paid claims, median days, p90 days). Payers with no paid claim are absent.
    ar: one (open claims, billed cents) pair per bucket in AGING_BUCKETS.
    """

    denial: dict[tuple[str, int], tuple[int, int]]
    dtp: dict[str, tuple[int, int, int]]
    ar: tuple[tuple[int, int], ...]


def nearest_rank(p: int, n: int) -> int:
    """The 1-based rank of the p-th percentile among n values: ceil(p * n / 100), min 1."""
    return max(1, -(-p * n // 100))
