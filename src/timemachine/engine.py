"""The engine: the log plus everything derived from it.

The log is the only durable truth. The views are a pure function of a log prefix, so
recovery and time travel are the same operation: load a checkpoint, replay the log.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from timemachine import checkpoint
from timemachine.events import Domain, Event, validate
from timemachine.faults import NO_FAULTS, Faults
from timemachine.log import EventLog
from timemachine.rules import Atom, EntityState, TreeKey, atom_delta, entity_atoms, entity_state
from timemachine.views import Views


@dataclass(frozen=True)
class Metrics:
    head_seq: int
    applied_seq: int
    events_applied: int  # by this process, including recovery replay
    apply_seconds: float
    last_batch_events: int
    last_batch_seconds: float
    checkpoint_seq: int
    checkpoint_unix_time: float | None
    checkpoints: int
    state_bytes: int
    log_bytes: int
    recovered_from_seq: int
    recovery_seconds: float


@dataclass(frozen=True)
class Contribution:
    """One log entry's exact effect on a measure: x -> signed change."""

    seq: int
    system_time: int
    event: Event
    by_x: dict[int, int]

    @property
    def delta(self) -> int:
        return sum(self.by_x.values())


@dataclass(frozen=True)
class Change:
    """One entity whose state on a day differs between two system times."""

    entity_id: str
    before: EntityState
    after: EntityState
    arrived: list[tuple[int, int, Event]]  # (seq, system_time, event) in between


class Engine:
    def __init__(
        self,
        directory: Path,
        domain: Domain,
        *,
        checkpoint_every: int = 10_000,
        retain: int | None = 2,
        past_cache: int = 4,
        faults: Faults = NO_FAULTS,
    ) -> None:
        """Open or create an engine in a directory, and recover.

        checkpoint_every: write a checkpoint when the log position is a multiple of this.
            0 turns automatic checkpoints off.
        retain: keep this many newest checkpoints. None keeps all, which makes as_known
            queries cheaper at the cost of disk.
        """
        directory.mkdir(parents=True, exist_ok=True)
        self.domain = domain
        self._dir = directory
        self._every = checkpoint_every
        self._retain = retain
        self._faults = faults
        self._past: OrderedDict[int, Views] = OrderedDict()
        self._past_size = past_cache
        self._applied_count = 0
        self._apply_seconds = 0.0
        self._last_batch = (0, 0.0)
        self.log = EventLog(directory / "log.db", faults)

        started = time.perf_counter()
        for stale in directory.glob("*.tmp"):
            stale.unlink()
        self.applied_seq, self.views = self._newest_checkpoint(self.log.head_seq)
        self._recovered_from = self.applied_seq
        self._catch_up()
        self._recovery_seconds = time.perf_counter() - started

    def close(self) -> None:
        self.log.close()

    # ---- writing

    def ingest(self, events: Sequence[Event], system_time: int) -> int:
        """Validate, append, then bring the views up to date. Returns how many were new.

        One invalid event rejects the whole batch before anything is written. A batch is
        durable once the log commits. If the process dies after that, recovery replays it.
        """
        for event in events:
            validate(event, self.domain)
        stored = self.log.append(events, system_time)
        self._catch_up()
        return stored

    def _catch_up(self) -> None:
        """Apply every log entry the views have not seen. Checkpoint on schedule."""
        started, count = time.perf_counter(), 0
        for seq, event in self.log.read(self.applied_seq, self.log.head_seq):
            self._apply(self.views, seq, event)
            self.applied_seq = seq
            count += 1
            if self._every and seq % self._every == 0:
                self.checkpoint()
        elapsed = time.perf_counter() - started
        self._applied_count += count
        self._apply_seconds += elapsed
        if count:
            self._last_batch = (count, elapsed)

    def _delta(self, seq: int, event: Event) -> dict[Atom, int]:
        """The atoms that log entry seq adds and removes.

        Re-derives the one entity with and without the event and takes the difference.
        Time O(log n + k log k): one index read of the entity's k events, the rules twice.
        """
        known = self.log.entity_events(event.entity_id, seq)
        before = entity_atoms(known[:-1], self.domain)
        return atom_delta(before, entity_atoms(known, self.domain))

    def _apply(self, views: Views, seq: int, event: Event) -> None:
        """Fold log entry seq into the views by changing only what this event changes.

        Time O(log n + k log k + a log^2 days) for a changed atoms. It does not depend on
        the number of entities.
        """
        views.apply(self._delta(seq, event), self._faults)

    def checkpoint(self) -> None:
        """Save the views at the current log position, then drop old checkpoints."""
        chain = self.log.chain_at(self.applied_seq)
        assert chain is not None
        checkpoint.write(self._dir, self.views, self.applied_seq, chain, self._faults)
        if self._retain is not None:
            for seq in checkpoint.list_seqs(self._dir)[: -self._retain]:
                self._faults.hit("ckpt.before_prune")
                checkpoint.path_for(self._dir, seq).unlink()

    # ---- recovery and time travel

    def _newest_checkpoint(self, upto_seq: int) -> tuple[int, Views]:
        """The newest usable checkpoint at or before upto_seq, or the empty state at 0.

        A checkpoint is usable if its checksum is good, it was written for this calendar,
        and its chain hash equals the log's at the same position. The last test rejects a
        checkpoint that belongs to a different log.
        """
        for seq in reversed(checkpoint.list_seqs(self._dir)):
            if seq > upto_seq:
                continue
            try:
                applied, chain, views = checkpoint.load(
                    checkpoint.path_for(self._dir, seq), self.domain
                )
            except (checkpoint.CheckpointError, ValueError, KeyError, OSError):
                continue
            if applied == seq and chain == self.log.chain_at(seq):
                return seq, views
        return 0, Views(self.domain)

    def known_seq(self, as_known: int | None) -> int:
        """Clamp an as_known sequence number to what the log holds. None means the head."""
        head = self.log.head_seq
        return head if as_known is None else max(0, min(as_known, head))

    def _base(self, seq: int, after: int = -1) -> tuple[int, Views] | None:
        """A private copy of the newest known state in (after, seq], if there is one."""
        cached = max((s for s in self._past if after < s <= seq), default=-1)
        on_disk = max((s for s in checkpoint.list_seqs(self._dir) if after < s <= seq), default=-1)
        if on_disk > cached:
            found, views = self._newest_checkpoint(seq)
            if found > max(after, cached):
                return found, views
        if cached >= 0:
            return cached, self._past[cached].copy()
        return None

    def at(self, as_known: int | None = None) -> Views:
        """The views exactly as they stood after log entry as_known. Do not modify.

        Time O(state + r * apply) where r is the distance to the nearest earlier
        checkpoint or cached state. A few past states are cached.
        """
        seq = self.known_seq(as_known)
        if seq == self.applied_seq:
            return self.views
        if seq in self._past:
            self._past.move_to_end(seq)
            return self._past[seq]
        start, views = self._base(seq) or (0, Views(self.domain))
        for s, event in self.log.read(start, seq):
            self._apply(views, s, event)
        self._past[seq] = views
        while len(self._past) > self._past_size:
            self._past.popitem(last=False)
        return views

    def walk(self, seqs: Sequence[int]) -> Iterator[tuple[int, Views]]:
        """Visit the views at each of the ascending log positions, in one forward pass.

        Yields the same object each time, moved forward. Read it before asking for the
        next one. Jumps ahead through checkpoints when one lies on the way.
        Time O(state + events between the first and last position).
        """
        position, views = -1, Views(self.domain)
        for target in seqs:
            seq = self.known_seq(target)
            if seq < position:
                raise ValueError("positions must be ascending")
            jump = self._base(seq, after=position)
            if jump is not None:
                position, views = jump
            for s, event in self.log.read(max(position, 0), seq):
                self._apply(views, s, event)
            position = seq
            yield seq, views

    def explain(
        self,
        key: TreeKey,
        x_lo: int,
        x_hi: int,
        as_of: int | None,
        from_known: int,
        to_known: int,
    ) -> list[Contribution]:
        """Why one measure differs between two system times, event by event.

        Returns each log entry in (from_known, to_known] that moved the measure, with the
        exact amount it moved it. The amounts sum to the difference of the measure between
        the two times. This is exact because the views are sums of atoms and each entry's
        atoms are known. Time O((to - from) * (log n + k log k)).
        """
        day = self.domain.days - 1 if as_of is None else as_of
        out = []
        for seq, system_time, event in self.log.read_timed(
            self.known_seq(from_known), self.known_seq(to_known)
        ):
            by_x: dict[int, int] = {}
            for atom, weight in self._delta(seq, event).items():
                if atom.key == key and x_lo <= atom.x <= x_hi and atom.day <= day:
                    by_x[atom.x] = by_x.get(atom.x, 0) + weight
            by_x = {x: w for x, w in by_x.items() if w}
            if by_x:
                out.append(Contribution(seq, system_time, event, by_x))
        return out

    def entity(
        self, entity_id: str, as_of: int | None = None, as_known: int | None = None
    ) -> EntityState:
        """One entity as of a valid day, using only what was known at a sequence number.

        Time O(log n + k log k): one index read of the entity's k events, then the rules.
        """
        day = self.domain.days - 1 if as_of is None else as_of
        return entity_state(self.log.entity_events(entity_id, self.known_seq(as_known)), day)

    def changes(self, as_of: int | None, from_known: int, to_known: int) -> list[Change]:
        """Every entity whose state as of a day differs between two system times.

        Only entities with an event in the window can differ, so only those are read.
        Time O(w + m * (log n + k log k)) for w entries in the window on m entities.
        """
        day = self.domain.days - 1 if as_of is None else as_of
        start, end = self.known_seq(from_known), self.known_seq(to_known)
        out = []
        for entity_id in self.log.entities_between(start, end):
            rows = self.log.entity_log(entity_id, end)
            before = entity_state([e for seq, _, e in rows if seq <= start], day)
            after = entity_state([e for _, _, e in rows], day)
            if before != after:
                out.append(Change(entity_id, before, after, [r for r in rows if r[0] > start]))
        return out

    def recompute(self) -> Views:
        """Rebuild the current views from every event, one entity at a time. O(n).

        The slow path that incremental maintenance avoids. It reads the log and nothing else,
        so comparing its result with the live views checks them.
        """
        views = Views(self.domain)
        for _, rows in groupby(self.log.read_by_entity(self.log.head_seq), key=lambda r: r[0]):
            views.apply(entity_atoms([Event.from_body(body) for _, body in rows], self.domain))
        return views

    def metrics(self) -> Metrics:
        seqs = checkpoint.list_seqs(self._dir)
        newest = checkpoint.path_for(self._dir, seqs[-1]) if seqs else None
        return Metrics(
            head_seq=self.log.head_seq,
            applied_seq=self.applied_seq,
            events_applied=self._applied_count,
            apply_seconds=self._apply_seconds,
            last_batch_events=self._last_batch[0],
            last_batch_seconds=self._last_batch[1],
            checkpoint_seq=seqs[-1] if seqs else 0,
            checkpoint_unix_time=newest.stat().st_mtime if newest else None,
            checkpoints=len(seqs),
            state_bytes=self.views.nbytes(),
            log_bytes=self.log.size_bytes(),
            recovered_from_seq=self._recovered_from,
            recovery_seconds=self._recovery_seconds,
        )
