"""Fault injection.

The engine calls `faults.hit(name)` at every write boundary. In production the hook does
nothing. In tests it raises SimulatedCrash at a chosen hit, the test throws the in-memory
engine away, and reopens from disk.
"""

from __future__ import annotations


class SimulatedCrash(BaseException):
    """Stands in for the process dying. Derives from BaseException so nothing swallows it."""


class Faults:
    """The no-op hook."""

    def hit(self, point: str) -> None:
        return None


class CrashAt(Faults):
    """Counts hits and raises on hit number `n` (0-based). Records every point it saw."""

    def __init__(self, n: int | None = None) -> None:
        self.n = n
        self.hits = 0
        self.points: list[str] = []

    def hit(self, point: str) -> None:
        index = self.hits
        self.hits += 1
        self.points.append(point)
        if index == self.n:
            raise SimulatedCrash(point)


NO_FAULTS = Faults()
