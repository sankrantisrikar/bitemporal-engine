"""The plain answer shape that both the engine and the oracle produce."""

from __future__ import annotations

from dataclasses import dataclass

AGING_BUCKETS = ("0-30", "31-60", "61-90", "90+")


@dataclass(frozen=True)
class Snapshot:
    """All three views at one (as_of, as_known) point.

    rejection: (group, month) -> (rejected, decided). Cells with nothing decided are absent.
    settle: group -> (settled entities, median days, p90 days). Groups with none are absent.
    aging: one (open entities, amount cents) pair per bucket in AGING_BUCKETS.
    """

    rejection: dict[tuple[str, int], tuple[int, int]]
    settle: dict[str, tuple[int, int, int]]
    aging: tuple[tuple[int, int], ...]


def nearest_rank(p: int, n: int) -> int:
    """The 1-based rank of the p-th percentile among n values: ceil(p * n / 100), min 1."""
    return max(1, -(-p * n // 100))
