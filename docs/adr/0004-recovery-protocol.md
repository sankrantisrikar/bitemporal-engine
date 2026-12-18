# ADR 4: Recovery is checkpoint plus replay, and the log decides

## Context

After a crash at any point, a restart must reach exactly the state an uninterrupted run
would have reached. No event lost, none counted twice.

## Decision

- The views are never the durable record. They are a pure function of a log prefix.
- A checkpoint is a file holding the canonical view bytes, the log position, and the log's
  chain hash at that position, followed by a sha256 of the file. It is written to a temp
  name, fsynced, renamed, and the directory is fsynced.
- On start: delete temp files. Take the newest checkpoint that passes its checksum, matches
  the calendar, and whose chain hash equals the log's at that position. Replay the log from
  there. If no checkpoint is usable, replay from the beginning.
- A client whose call died retries the same batch. Events already in the log are skipped.

Code: `src/timemachine/checkpoint.py`, `src/timemachine/engine.py` (`_newest_checkpoint`,
`_catch_up`), `src/timemachine/faults.py`.

## Options rejected

| Option | Why not |
|---|---|
| Write views and log in one transaction | Would need the views inside SQLite, as rows. Updates would become SQL writes and the Fenwick structure would be lost. |
| A separate "applied up to" marker file | Two files to keep in step. Putting the position inside the checkpoint makes them one atomic unit. |
| Trust the newest checkpoint file | A torn or foreign file would be loaded. The checksum catches the first, the chain hash the second. |
| Checkpoint on every event | Recovery would be instant and ingest would be dominated by writing the whole state each time. |
| Write-ahead log for the views | A second log describing the first. Replaying the event log already does this. |

## Consequences

- Exactly-once is by construction: an event is in the views if and only if it is in the
  replayed prefix. There is no counter that could be incremented twice.
- Recovery time is the checkpoint load plus up to one interval of replay. Measured in the
  benchmark.
- Time travel uses the same path, so every `as_known` query also exercises recovery.
- Tested by injected crashes at nine named write boundaries, by truncated and corrupted
  checkpoint files, and by real SIGKILLs. Not tested: power loss inside a SQLite commit.
