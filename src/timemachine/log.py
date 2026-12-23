"""The append-only event log. One SQLite file. It is the only durable truth.

It also serves as the entity store: the engine reads one entity's events through an index
instead of keeping them in memory.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path

from timemachine.events import Event
from timemachine.faults import NO_FAULTS, Faults

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  seq         INTEGER PRIMARY KEY,
  event_id    TEXT NOT NULL UNIQUE,
  entity_id    TEXT NOT NULL,
  valid_day   INTEGER NOT NULL,
  system_time INTEGER NOT NULL,
  body        BLOB NOT NULL,
  chain       BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_entity ON events (entity_id, seq);
"""

GENESIS = b"\x00" * 32


class LogCorruption(Exception):
    """The hash chain does not match the stored rows."""


def chain_step(previous: bytes, body: bytes) -> bytes:
    return hashlib.sha256(previous + body).digest()


class EventLog:
    def __init__(self, path: Path, faults: Faults = NO_FAULTS) -> None:
        self._faults = faults
        self._conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.executescript(_SCHEMA)
        row = self._conn.execute(
            "SELECT seq, system_time, chain FROM events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        self.head_seq: int = row[0] if row else 0
        self.head_time: int = row[1] if row else 0
        self.head_chain: bytes = row[2] if row else GENESIS

    def close(self) -> None:
        """Close the file. An open transaction is rolled back, as a crash would."""
        self._conn.close()

    def append(self, events: Sequence[Event], system_time: int) -> int:
        """Store the events not already present, in one transaction. Returns how many.

        Time O(b log n) for a batch of b events and a log of n. The same event_id is never
        stored twice, whether the repeat is in this batch or an earlier one.
        system_time never goes backwards: it is raised to the head's time if needed.
        """
        stamp = max(system_time, self.head_time)
        seq, chain = self.head_seq, self.head_chain
        cur = self._conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            for event in events:
                found = cur.execute(
                    "SELECT 1 FROM events WHERE event_id = ?", (event.event_id,)
                ).fetchone()
                if found:
                    continue
                seq += 1
                chain = chain_step(chain, event.body)
                cur.execute(
                    "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        seq,
                        event.event_id,
                        event.entity_id,
                        event.valid_day,
                        stamp,
                        event.body,
                        chain,
                    ),
                )
                self._faults.hit("log.mid_batch")
            self._faults.hit("log.before_commit")
            cur.execute("COMMIT")
        except Exception:
            cur.execute("ROLLBACK")
            raise
        stored = seq - self.head_seq
        if stored:
            self.head_seq, self.head_time, self.head_chain = seq, stamp, chain
        self._faults.hit("log.after_commit")
        return stored

    def read(self, after_seq: int, upto_seq: int) -> Iterator[tuple[int, Event]]:
        """Events with after_seq < seq <= upto_seq, in order. O(log n + rows)."""
        rows = self._conn.execute(
            "SELECT seq, body FROM events WHERE seq > ? AND seq <= ? ORDER BY seq",
            (after_seq, upto_seq),
        )
        for seq, body in rows:
            yield seq, Event.from_body(body)

    def read_timed(self, after_seq: int, upto_seq: int) -> Iterator[tuple[int, int, Event]]:
        """Like read, with each event's system_time. O(log n + rows)."""
        rows = self._conn.execute(
            "SELECT seq, system_time, body FROM events WHERE seq > ? AND seq <= ? ORDER BY seq",
            (after_seq, upto_seq),
        )
        for seq, system_time, body in rows:
            yield seq, system_time, Event.from_body(body)

    def read_by_entity(self, upto_seq: int) -> Iterator[tuple[str, bytes]]:
        """(entity_id, body) for all events up to upto_seq, grouped by entity. O(n)."""
        rows = self._conn.execute(
            "SELECT entity_id, body FROM events WHERE seq <= ? ORDER BY entity_id, seq",
            (upto_seq,),
        )
        yield from rows

    def entity_events(self, entity_id: str, upto_seq: int) -> list[Event]:
        """One entity's events with seq <= upto_seq, in arrival order. O(log n + k)."""
        rows = self._conn.execute(
            "SELECT body FROM events WHERE entity_id = ? AND seq <= ? ORDER BY seq",
            (entity_id, upto_seq),
        )
        return [Event.from_body(body) for (body,) in rows]

    def entity_log(self, entity_id: str, upto_seq: int) -> list[tuple[int, int, Event]]:
        """Like entity_events, with each event's seq and system_time. O(log n + k)."""
        rows = self._conn.execute(
            "SELECT seq, system_time, body FROM events WHERE entity_id = ? AND seq <= ? "
            "ORDER BY seq",
            (entity_id, upto_seq),
        )
        return [(seq, system_time, Event.from_body(body)) for seq, system_time, body in rows]

    def entities_between(self, after_seq: int, upto_seq: int) -> list[str]:
        """Entities with an event in (after_seq, upto_seq], by first arrival. O(rows)."""
        rows = self._conn.execute(
            "SELECT entity_id FROM events WHERE seq > ? AND seq <= ? "
            "GROUP BY entity_id ORDER BY MIN(seq)",
            (after_seq, upto_seq),
        )
        return [entity_id for (entity_id,) in rows]

    def chain_at(self, seq: int) -> bytes | None:
        """The chain hash stored at seq. GENESIS for 0, None if there is no such row."""
        if seq == 0:
            return GENESIS
        row = self._conn.execute("SELECT chain FROM events WHERE seq = ?", (seq,)).fetchone()
        return row[0] if row else None

    def seq_at_time(self, system_time: int) -> int:
        """The largest seq whose system_time is at or before the given time. O(log n).

        A binary search over seq, which works because system_time never decreases.
        """
        lo, hi = 0, self.head_seq
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.time_at_seq(mid) <= system_time:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def time_at_seq(self, seq: int) -> int:
        row = self._conn.execute("SELECT system_time FROM events WHERE seq = ?", (seq,)).fetchone()
        if row is None:
            raise KeyError(seq)
        return int(row[0])

    def lateness(
        self, upto_seq: int, epoch_unix_day: int, day_bin: int, lag_bin: int
    ) -> list[tuple[int, int, int]]:
        """Histogram of (valid day bin, arrival lag bin, count). One scan, O(n)."""
        rows = self._conn.execute(
            "SELECT valid_day / ?, "
            "  MAX(0, system_time / 86400000000 - ? - valid_day) / ?, COUNT(*) "
            "FROM events WHERE seq <= ? GROUP BY 1, 2 ORDER BY 1, 2",
            (day_bin, epoch_unix_day, lag_bin, upto_seq),
        )
        return [(int(a), int(b), int(c)) for a, b, c in rows]

    def plane(self, epoch_unix_day: int, day_bin: int) -> list[tuple[int, int, int]]:
        """Counts by (valid day bin, arrival day bin), both from the epoch. One scan, O(n)."""
        rows = self._conn.execute(
            "SELECT valid_day / ?, (system_time / 86400000000 - ?) / ?, COUNT(*) "
            "FROM events GROUP BY 1, 2 ORDER BY 1, 2",
            (day_bin, epoch_unix_day, day_bin),
        )
        return [(int(a), int(b), int(c)) for a, b, c in rows]

    def size_bytes(self) -> int:
        pages = self._conn.execute("PRAGMA page_count").fetchone()[0]
        size = self._conn.execute("PRAGMA page_size").fetchone()[0]
        return int(pages) * int(size)

    def verify(self) -> int:
        """Walk the whole chain. Returns the row count. Raises LogCorruption. O(n)."""
        chain, expected_seq = GENESIS, 0
        for seq, event_id, body, stored in self._conn.execute(
            "SELECT seq, event_id, body, chain FROM events ORDER BY seq"
        ):
            expected_seq += 1
            chain = chain_step(chain, body)
            if seq != expected_seq:
                raise LogCorruption(f"gap before seq {seq}")
            if hashlib.sha256(body).hexdigest() != event_id:
                raise LogCorruption(f"body does not match event_id at seq {seq}")
            if chain != stored:
                raise LogCorruption(f"chain mismatch at seq {seq}")
        return expected_seq
