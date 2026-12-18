# ADR 1: The event log is one SQLite file with a hash chain

## Context

The log is the only durable truth. It must be append only, ordered by arrival, checksummed,
and must store an event once however many times it is delivered. The engine also needs to
read all events of one entity quickly, because it re-derives one entity per update.

## Decision

One SQLite file in WAL mode with `synchronous=FULL`. One table, `events`, with `seq` as the
primary key, a unique `event_id`, and an index on `(entity_id, seq)`.

- `event_id` is the sha256 of the event's canonical JSON. Duplicates are found by content.
- `chain` is `sha256(previous chain || body)`. `EventLog.verify()` walks it.
- A batch is one transaction. The in-memory head is updated only after commit.

Code: `src/timemachine/log.py`.

## Options rejected

| Option | Why not |
|---|---|
| Hand-written segment files | Needs my own index by `event_id` and by `entity_id`, either as a B-tree on disk or a map in memory. The first is a large project. The second makes memory grow with the event count, which the design avoids everywhere else. |
| SQLite without my own chain | SQLite protects pages, not history. A row changed or removed by any tool with file access would go unnoticed. The chain also lets a checkpoint prove which log it belongs to. |
| A source-supplied event id | Two deliveries with the same id and different content would need a conflict rule, and any rule based on arrival order breaks order independence. A content hash makes the conflict impossible. |
| Kafka or another broker | An extra service for a single-process system. Nothing here needs it. |

## Consequences

- Torn-write safety of the log is SQLite's work. It is trusted, not tested here.
- One writer per log.
- Reading one entity is an index lookup, so the engine holds no per-entity state in memory.
- `synchronous=FULL` costs one fsync per batch. Single-event batches are much slower than
  large ones. The benchmark reports both.
