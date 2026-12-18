"""The engine: the log plus everything derived from it."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from claims_engine.events import Domain, Event, validate
from claims_engine.faults import NO_FAULTS, Faults
from claims_engine.log import EventLog
from claims_engine.rules import ClaimState, claim_state


class Engine:
    def __init__(self, directory: Path, domain: Domain, *, faults: Faults = NO_FAULTS) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.domain = domain
        self._faults = faults
        self.log = EventLog(directory / "log.db", faults)

    def close(self) -> None:
        self.log.close()

    def ingest(self, events: Sequence[Event], system_time: int) -> int:
        """Validate, then append. Returns how many events were new.

        One invalid event rejects the whole batch before anything is written.
        """
        for event in events:
            validate(event, self.domain)
        return self.log.append(events, system_time)

    def known_seq(self, as_known: int | None) -> int:
        """Clamp an as_known sequence number to what the log holds. None means the head."""
        head = self.log.head_seq
        return head if as_known is None else max(0, min(as_known, head))

    def claim(
        self, claim_id: str, as_of: int | None = None, as_known: int | None = None
    ) -> ClaimState:
        """One claim as of a valid day, using only what was known at a sequence number.

        Time O(log n + k log k): one index read of the claim's k events, then the rules.
        """
        day = self.domain.days - 1 if as_of is None else as_of
        return claim_state(self.log.claim_events(claim_id, self.known_seq(as_known)), day)
