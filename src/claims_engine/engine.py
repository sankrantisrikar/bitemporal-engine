"""The engine: the log plus everything derived from it."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from claims_engine.events import Domain, Event, validate
from claims_engine.faults import NO_FAULTS, Faults
from claims_engine.log import EventLog
from claims_engine.rules import ClaimState, atom_delta, claim_atoms, claim_state
from claims_engine.views import Views


class Engine:
    def __init__(self, directory: Path, domain: Domain, *, faults: Faults = NO_FAULTS) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.domain = domain
        self._faults = faults
        self.log = EventLog(directory / "log.db", faults)
        self.views = Views(domain)
        self.applied_seq = 0
        self._catch_up()

    def close(self) -> None:
        self.log.close()

    def ingest(self, events: Sequence[Event], system_time: int) -> int:
        """Validate, append, then bring the views up to date. Returns how many were new.

        One invalid event rejects the whole batch before anything is written.
        """
        for event in events:
            validate(event, self.domain)
        stored = self.log.append(events, system_time)
        self._catch_up()
        return stored

    def _catch_up(self) -> None:
        for seq, event in self.log.read(self.applied_seq, self.log.head_seq):
            self._apply(self.views, seq, event)
            self.applied_seq = seq

    def _apply(self, views: Views, seq: int, event: Event) -> None:
        """Fold log entry seq into the views by changing only what this event changes.

        Re-derives the one claim with and without the event and applies the difference.
        Time O(log n + k log k + a log^2 days): one index read of the claim's k events,
        the rules twice, and a changed atoms.
        """
        known = self.log.claim_events(event.claim_id, seq)
        before = claim_atoms(known[:-1], self.domain)
        after = claim_atoms(known, self.domain)
        views.apply(atom_delta(before, after), self._faults)

    def known_seq(self, as_known: int | None) -> int:
        """Clamp an as_known sequence number to what the log holds. None means the head."""
        head = self.log.head_seq
        return head if as_known is None else max(0, min(as_known, head))

    def at(self, as_known: int | None = None) -> Views:
        """The views exactly as they stood after log entry as_known. Do not modify."""
        seq = self.known_seq(as_known)
        if seq == self.applied_seq:
            return self.views
        views = Views(self.domain)
        for s, event in self.log.read(0, seq):
            self._apply(views, s, event)
        return views

    def claim(
        self, claim_id: str, as_of: int | None = None, as_known: int | None = None
    ) -> ClaimState:
        """One claim as of a valid day, using only what was known at a sequence number.

        Time O(log n + k log k): one index read of the claim's k events, then the rules.
        """
        day = self.domain.days - 1 if as_of is None else as_of
        return claim_state(self.log.claim_events(claim_id, self.known_seq(as_known)), day)
