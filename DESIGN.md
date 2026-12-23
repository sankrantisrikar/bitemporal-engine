# Design

All data in this project is synthetic.

## 1. The one idea

Every view is a sum of small signed records called **atoms**. An atom says "at this valid
day, this cell changes by this much". An entity's atoms are a pure function of the set of
events known for that entity. An entity is a claim, a card payment or an order, depending on
the dataset.

When an event arrives, the engine:

1. reads the entity's events from the log,
2. computes the entity's atoms without the new event and with it,
3. applies the difference to the views (subtract the old atoms, add the new ones).

Everything else follows from this.

- **Late events, corrections and reversals** need no special case. They change the entity's
  atom set, and the difference is applied.
- **Order independence** holds because atoms depend on the set of events, not on arrival
  order, and the views are linear in the atoms.
- **`as_of(v)`** is a prefix sum over valid time: add up the atoms with valid day at most `v`.
- **`as_known(s)`** is the view state after exactly the first `s` log entries. It is rebuilt
  from a checkpoint plus replay, which is the same code path as crash recovery.
- **Explain the change** between two system times is the list of each log entry's atoms in
  between. They sum to the difference because the views are sums.

## 2. Components

Three components. No fourth.

| Component | What it is | Depends on |
|---|---|---|
| `src/timemachine/` | Typed Python library. Log, rules, views, checkpoints, oracle, dataset adapters, generator. | Standard library only |
| `src/timemachine_api/` | FastAPI app. Also serves the built dashboard files. | `timemachine`, FastAPI |
| `dashboard/` | One React page (Vite, TypeScript, Observable Plot). | The API over HTTP |

`docker compose up` runs one container: the API serving the dashboard.

DuckDB is used only by the benchmark, as the full-recompute baseline. The engine and the API
do not import it.

Observable Plot is chosen because it draws line charts and heatmaps with labelled axes from
one small library.

## 3. Event model

```python
@dataclass(frozen=True)
class Event:
    entity_id: str
    kind: Kind  # OPEN, REJECT, CONTEST, SETTLE, REVERSE, AMEND, VOID
    valid_day: int  # day number in the calendar domain (see 3.4)
    group: str  # set on OPEN. On AMEND, the replacement value
    amount_cents: int  # set on OPEN. On AMEND, the replacement value
    amended_day: int  # AMEND only: the replacement valid_day for the target
    target: str  # AMEND and VOID only: the event_id being corrected
    source_ref: str  # nonce from the source system
    # event_id is derived: sha256 of the canonical JSON of all fields above
```

### 3.1 Dataset adapters

The engine is domain neutral. It knows five lifecycle steps. An adapter in
`timemachine/datasets.py` names them for one business domain, labels the three views, and
sets the profile of its synthetic data.

| Engine | Healthcare claims | Card payments | E-commerce orders |
|---|---|---|---|
| entity | claim | payment | order |
| group | payer | card network | category |
| `OPEN` | SUBMIT | AUTHORIZE | PLACE |
| `REJECT` | DENY | DECLINE | CANCEL |
| `CONTEST` | APPEAL | RETRY | REINSTATE |
| `SETTLE` | PAY | SETTLE | DELIVER |
| `REVERSE` | REVERSE | CHARGEBACK | RETURN |
| rejection rate | initial denial rate | decline rate | cancellation rate |
| days to settle | days to payment | days to settlement | days to delivery |
| open aging | accounts receivable aging | unsettled and charged-back volume | undelivered and returned orders |

Limit: all three share one lifecycle shape. This is a vocabulary and data-profile layer, not
a rules plug-in. A domain whose rules do not fit the five steps needs new rules.

### 3.2 Identity and idempotence

`event_id` is a hash of the content. Two deliveries of the same event have the same id and
are stored once. Two different events can never share an id, so there is no "same id,
different content" conflict to resolve. Two real events that look identical are told apart
by `source_ref`.

### 3.3 Two kinds of change

| Kind | Meaning | Timeline it lives on |
|---|---|---|
| `REVERSE` | The settlement was real and was later taken back. | Valid time. Before the reversal day the entity was settled. |
| `VOID` | The target event never happened. It was a data error. | System time only. It removes the target at every valid time. |
| `AMEND` | The target's day, group and amount were wrong. Here are the right ones. | System time only. It replaces the target at every valid time. |

Rules, chosen so the result never depends on arrival order:

- `VOID` and `AMEND` can target only the five lifecycle kinds, on the same entity. Other
  targets are ignored.
- `VOID` beats `AMEND`. A voided event stays voided.
- If several `AMEND`s target one event, the one with the greatest `(valid_day, event_id)`
  wins. For an `AMEND`, `valid_day` is the day the source issued the correction.
- A `VOID` or `AMEND` that arrives before its target waits. It takes effect when the target
  arrives. This needs no code: the rules look at the entity's whole event set each time.

### 3.4 Calendar domain

Valid time is a whole day number in `[0, T)`, counted from a configured epoch date. Default
`T = 1024` days. An event outside the domain is rejected at ingest with a clear error.
This bound is what makes the view state fixed size. It is a real limitation, see section 11.

### 3.5 System time

The log assigns each new event a sequence number `seq` (1, 2, 3, ...) and stores a
`system_time` in microseconds from the caller's clock. The log forces `system_time` to never
decrease. A demo run uses a simulated clock so that weeks of arrivals fit in seconds.
`as_known` is a `seq`. A timestamp maps to the largest `seq` with `system_time` at or
before it.

## 4. Entity rules

`entity_atoms(events) -> atoms` in `rules.py` is a pure, total function. Steps:

1. Drop voided events. Apply the winning amend to each remaining target.
2. Sort the lifecycle events by `(valid_day, kind rank, event_id)`.
   Kind rank is OPEN, REJECT, CONTEST, SETTLE, REVERSE.
3. Walk them in order:
   - Events before the first `OPEN` are ignored. A later `OPEN` is ignored.
   - The first `REJECT` or `SETTLE` is the **first decision**.
   - `SETTLE` on an unsettled entity settles it. `SETTLE` on a settled entity is ignored.
   - `REVERSE` on a settled entity unsettles it. Otherwise it is ignored.
   - `CONTEST` changes the entity's status label only.

An entity with no `OPEN` produces no atoms. It starts counting when the `OPEN` arrives.

Atoms produced, for an entity opened on day `s0` with group `G` and amount `B`:

| View | When | Atom |
|---|---|---|
| Rejection | first decision on day `d` | cell `(G, month(s0))`: decided +1 at day `d`; rejected +1 at day `d` if it was a rejection |
| Days to settle | settled on day `p`, reversed on day `r` | group `G`, value `p - s0`: +1 at day `p`, and -1 at day `r` |
| Open aging | open from day `a` to day `b` | open day `s0`: (+1 entity, +B) at day `a`, and (-1, -B) at day `b` |

An entity is open while it is opened and not settled. A rejected entity stays open.

Because an entity's history as of valid day `v` is a prefix of its sorted events, summing
atoms with day at most `v` gives exactly the view at `as_of(v)`.

## 5. The log

One SQLite file in WAL mode with `synchronous=FULL`.

```sql
CREATE TABLE events (
  seq         INTEGER PRIMARY KEY,   -- arrival order
  event_id    TEXT NOT NULL UNIQUE,  -- content hash, the idempotency key
  entity_id   TEXT NOT NULL,
  valid_day   INTEGER NOT NULL,
  system_time INTEGER NOT NULL,
  body        BLOB NOT NULL,         -- canonical JSON of the event
  chain       BLOB NOT NULL          -- sha256(previous chain || body)
);
CREATE INDEX events_by_entity ON events (entity_id, seq);
```

- **Append only.** The library has no update or delete statement.
- **Idempotent.** An event whose `event_id` is present is skipped. A batch is one transaction.
- **Checksummed.** `chain` is a hash chain. `verify()` walks it and detects a changed,
  missing or reordered row.
- **Also the entity store.** The engine reads an entity's events through
  `events_by_entity`. So the engine keeps no per-entity state in memory, and memory does not
  grow with the event count.

Why SQLite and not hand-written segment files: the engine needs two indexes (by `event_id`
and by `entity_id`) and atomic multi-row commits. Segment files would mean writing a B-tree
or loading an index into memory. That is effort spent away from the hard part. The cost is
that torn-write safety of the log is SQLite's work, not mine.

## 6. The views

### 6.1 The structure: a Fenwick tree of Fenwick trees

A Fenwick tree stores counts in an array and gives point update and prefix sum in
`O(log n)`. Nest one inside another and you get a 2D version: update a point `(x, day)`, and
ask for the sum over `x <= X` and `day <= v`, both in `O(log X * log T)`.

All three views use it. The inner dimension is always the valid day.

| View | Outer dimension `x` | Stored value | Query |
|---|---|---|---|
| Rejection, per `(group, month)` | none (1 wide) | decided count, rejected count | two prefix sums |
| Days to settle, per group | days to settle, `[0, 256)` | count | quantile by descent |
| Open aging | open day, `[0, T)` | entity count, amount in cents | four range sums |

**Open aging at `as_of(v)`.** An entity's age is `v - s0`. Bucket 0 to 30 is the entities
with `s0` in `[v-30, v]`, and so on. Each bucket is a range over the outer dimension, summed
over atoms with day at most `v`.

### 6.2 Percentiles under deletion

The definition is nearest rank: the `p`th percentile of `n` values is the value at rank
`ceil(p * n / 100)` in sorted order. The median is `p = 50`. It is computed in integers.

To answer it, walk down the outer tree from the largest power of two. At each step, ask the
inner tree how many values sit in the next block as of day `v`. If that is less than the
rank still needed, step over the block and subtract. This is `O(log 256 * log T)`.

Deletion is an update with weight -1. Nothing is special about it.

Why this and not the usual choices:

| Option | Why rejected |
|---|---|
| Two heaps with lazy deletion | Median only. Its internal layout depends on operation order, so two runs over the same events in a different order give different bytes. No `as_of`. |
| Balanced order-statistic tree or skip list | Handles deletion, but layout also depends on history (or on random numbers). No `as_of` without making it persistent. |
| t-digest or other sketch | Approximate. Deletion is not supported exactly. The goal here is exact answers. |
| Sorted list with bisect | `O(n)` insert and delete. |

The Fenwick array is a linear function of the atoms. So the same atoms always give the same
bytes, whatever order they were applied in. That is what makes order independence and
determinism checkable by comparing bytes.

The cost: the value domain is bounded. Days to settle saturates at 255, meaning "255 or
more".

### 6.3 Canonical state

The serialized view state is the trees in sorted key order, skipping trees that are all
zero. A group seen only in a voided event leaves an all-zero tree in one arrival order and
no tree in another. Skipping zeros makes both give the same bytes.

### 6.4 Not maintained incrementally

- **Lateness heatmap.** One SQL `GROUP BY` over the log, cached per head `seq`.
- **Restatement history of one number.** One forward walk over the log positions asked for,
  jumping through checkpoints on the way. Cached per head `seq`. The API samples the end of
  each day from the start of the chosen month to 240 days after it, so restatements later
  than that are not on the chart.

## 7. Time travel

| Query | How |
|---|---|
| `as_of(v)`, latest knowledge | Prefix sum to day `v` on the live views. |
| `as_known(s)` | Load the newest checkpoint with `applied_seq <= s`. Replay log entries up to `s`. Then answer as above. |
| Both | The same, then prefix sum to `v`. |
| One entity at `(v, s)` | Read the entity's events with `seq <= s`, apply the rules, stop at day `v`. No checkpoint needed. |

"Past answers never change" holds because the log is append only and replay is
deterministic. The engine keeps a few rebuilt past states in a small LRU cache.

## 8. Explain the change

Question: "this number was X as known at time A and is Y as known at time B. Which events
did that?"

Every number the views report is a **measure**: the sum of one tree over a range of `x`, as
of a day. `Engine.explain(tree, x range, as_of, A, B)` reads the log entries in `(A, B]`.
For each it recomputes that entry's atom difference, keeps the atoms inside the measure, and
returns the entry with its signed contribution. Entries that contribute zero are left out.

The contributions sum to `measure(B) - measure(A)` exactly, because the state at `B` is the
state at `A` plus those atoms. A property test checks this for every measure, on every day
on which something happens.

What it does not do:

- **Rates.** A ratio does not split into per-event parts. The API explains the numerator and
  the denominator separately. Both are exact.
- **Percentiles.** A percentile is not a sum. The API explains the set of values instead:
  which events added or removed which value. The per-value changes are exact. The moved
  percentile follows from them.
- **Attribution inside one event.** If a late event and a correction to it both arrive in
  the window, each gets the change it caused at the moment it arrived.

The API labels each returned event: correction (AMEND), retraction (VOID), reversal, late
arrival (arrived more than 2 days after its valid day), or on time.

Cost: `O((B - A) * (log n + k log k))`. It is a scan of the window, not an index lookup.

### 8.1 Changed records

Explain answers "which events moved this number". `Engine.changes` answers "which records read
differently now". For a day `v` and two log positions `s1 <= s2` it returns every entity whose
state as of `v` differs between them, with both states and what arrived in between.

Only an entity with an event in `(s1, s2]` can differ, so only those are read. One index read
per entity gives both states: the rules run once on the events up to `s1` and once on all of
them. Cost is `O(w + m (log n + k log k))` for `w` log entries in the window on `m` entities.

The two answers are different on purpose. A denied claim that is now appealed is a changed
record, but it does not move the denial rate, so explain does not list it.

### 8.2 What each event does

The trace view labels each event of a record, then and now: counts, counts as amended,
retracted, after the as-of day, waiting for its target, or no effect. `rules.fates` works out
"no effect" by removing the event and comparing the entity's state. That is slower than a
second set of lifecycle rules, `O(k^2 log k)`, but it cannot disagree with the first set, and
`k` is a handful.

One consequence is worth knowing. The label is about today's answer, not about history. If a
claim is paid, reversed and paid again, the first payment has no effect on where the claim
stands now, although it had one in between.

## 9. Checkpoint and recovery

The log is the only durable truth. View state is derived. A checkpoint is a cache of it.

**Checkpoint file:** magic, header (calendar, byte order, `applied_seq`, log chain hash at
`applied_seq`), the canonical view bytes compressed with zlib, then a sha256 of everything
before it.

**Write protocol:** write to a temp file, `fsync`, rename over the final name, `fsync` the
directory. A reader sees a whole old file or a whole new file.

**Recovery:**

1. Open the log. Delete leftover temp files.
2. Try checkpoints from newest to oldest. Accept the first whose checksum is good, whose
   calendar matches, and whose stored chain hash equals the log's at `applied_seq`. If none,
   start empty.
3. Replay every log entry after `applied_seq`.

There is no "applied but not logged" state, and no counter that could be bumped twice. An
event is in the views if and only if it is in the replayed prefix of the log. That is why no
event is lost or double counted.

**Fault injection.** The engine calls a named hook at each write boundary: inside a log
batch, before log commit, after log commit, between atom updates, before the checkpoint temp
write, in the middle of it, before rename, after rename, before pruning old checkpoints.
Tests make the hook raise, throw away the in-memory engine, reopen from disk, retry the
batch, finish the run, and compare view bytes, log chain and newest checkpoint file with an
uninterrupted run. Corrupt and truncated checkpoint files are also tested. One test kills a
real subprocess with SIGKILL.

**Crash button.** The dashboard can start a child process that streams events into a scratch
engine directory, kill it with SIGKILL partway, reopen the directory, and compare the
recovered views with the oracle's recompute of the same log. It runs on a scratch directory
so the main datasets keep one writer.

Not tested: power loss inside SQLite's own commit. That is trusted to SQLite.

## 10. Complexity

`n` events in the log, `k` events on one entity, `a` atoms changed by one event (a small
constant), `T` days in the domain, `V = 256`, `C` events between checkpoints.

| Operation | Time | Space |
|---|---|---|
| Append one event | `O(log n)` | `O(1)` |
| Apply one event to views | `O(log n + k log k + a log V log T)` | `O(k)` scratch |
| Rejection rate, one cell | `O(log T)` | |
| Median or p90, one group | `O(log V log T)` | |
| Open aging, four buckets | `O(log^2 T)` | |
| `as_known(s)` | `O(state + C * apply)` | one extra copy of the state |
| Explain a window of `w` entries | `O(w * (log n + k log k))` | `O(result)` |
| Checkpoint write or load | `O(state)` | |
| Recovery | `O(state + C * apply)` | |
| Oracle full recompute | `O(n log n)` | `O(n)` |
| View state size | | `O(groups * V * T + T^2 + groups * months * T)`, independent of `n` |

The benchmark compares time per update against two full recomputes: the Python oracle and a
DuckDB SQL query over the same events. The DuckDB query's answers are checked against the
engine's before its time is reported. Incremental wins per single update and loses when many
updates are batched between reads. `docs/benchmarks.md` reports the measured ratio and
the batch size where the two cross.

## 11. What I chose not to build

- **Partial settlements and settled amounts.** An entity is settled or not. The open amount
  is the full amount.
- **Line items, adjustment codes, write-offs.**
- **Unbounded dates.** Valid days outside the domain are rejected. Days to settle saturates
  at 255.
- **Open aging by group.** Total only. It would multiply the largest structure by the group
  count.
- **Pluggable rules per dataset.** One lifecycle shape for all adapters.
- **An incremental restatement index.** History is rebuilt by replay.
- **Concurrent writers.** One process owns a log.
- **Approximate sketches, streaming frameworks, a message broker.**
- **Authentication on the API.** It is a local demo.

## 12. The oracle

`timemachine/oracle.py` shares only the `Event` type with the engine. It has its own, naive
copy of the rules. It never builds atoms. For a question "as of day `v`" it takes the events
known, works out where each entity stood on day `v` directly, puts values in plain lists,
and uses `sorted()` and loops. Two independent statements of the same rules must agree on
every generated history. The DuckDB query in the benchmark is a third statement.

A mutation check (`tools/mutation_check.py`) breaks the engine in small ways, one at a time,
and requires the test suite to fail each time.

## 13. Worked example

Claims dataset, payer ACME. The same five events are a test (`tests/test_oracle.py`,
`tests/test_views_properties.py`, `tests/test_explain.py`).

| seq | Arrived | Claim | Kind | Valid day | Note |
|---|---|---|---|---|---|
| 1 | Mar 3 | C1 | SUBMIT, $400 | Mar 2 | |
| 2 | Mar 21 | C1 | PAY | Mar 20 | |
| 3 | Mar 25 | C2 | SUBMIT, $250 | Mar 10 | |
| 4 | Apr 9 | C2 | DENY | Mar 24 | late by 16 days |
| 5 | Apr 14 | C1 | REVERSE | Apr 12 | reversal |

State after each event, at latest valid time:

| After seq | Atoms added | March denial (denied / decided) | Days to payment | Open AR |
|---|---|---|---|---|
| 1 | open (+1, +$400) at Mar 2, open day Mar 2 | 0 / 0, undefined | empty | C1 $400 |
| 2 | decided +1 at Mar 20. Days value 18: +1 at Mar 20. Open (-1, -$400) at Mar 20 | 0 / 1 = 0% | {18} | none |
| 3 | open (+1, +$250) at Mar 10, open day Mar 10 | 0 / 1 = 0% | {18} | C2 $250 |
| 4 | decided +1 and rejected +1 at Mar 24 | 1 / 2 = 50% | {18} | C2 $250 |
| 5 | Days value 18: -1 at Apr 12. Open (+1, +$400) at Apr 12, open day Mar 2 | 1 / 2 = 50% | empty | C1 $400, C2 $250 |

Time-travel answers:

| Question | Answer | Why |
|---|---|---|
| March denial rate, as known today | 50% | all five events |
| March denial rate, as known Apr 5 | 0% (0 / 1) | only seq 1 to 3 had arrived |
| March denial rate, as of Mar 22, known today | 0% (0 / 1) | C2's denial is valid on Mar 24 |
| Median days to payment, as of Apr 1, known today | 18 | the reversal is valid on Apr 12 |
| Median days to payment, as of today | undefined | no paid claims |
| AR aging as of Mar 31, known today | 0 to 30: 1 claim, $250 | C1 was paid then. C2 is 21 days old. |
| AR aging as of Apr 14, known today | 31 to 60: 2 claims, $650 | C1 is 43 days old, C2 is 35 |
| Explain March denials between Apr 5 and today | seq 4, a late arrival: denied +1, decided +1 | the only entry in the window that touches the cell |

The reversal did not change the denial rate. C1's first decision was a payment and stays so.
