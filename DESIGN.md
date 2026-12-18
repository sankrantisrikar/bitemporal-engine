# Design

Status: draft, waiting for approval. No engine code exists yet.

All data in this project is synthetic.

## 1. The one idea

Every view is a sum of small signed records called **atoms**. An atom says "at this valid
day, this cell changes by this much". A claim's atoms are a pure function of the set of events
known for that claim.

When an event arrives, the engine:

1. reads the claim's events from the log,
2. computes the claim's atoms without the new event and with it,
3. applies the difference to the views (subtract the old atoms, add the new ones).

Everything else follows from this.

- **Late events, corrections and reversals** need no special case. They change the claim's atom
  set, and the difference is applied.
- **Order independence** holds because atoms depend on the set of events, not on arrival order,
  and the views are linear in the atoms.
- **`as_of(v)`** is a prefix sum over valid time: add up the atoms with valid day at most `v`.
- **`as_known(s)`** is the view state after exactly the first `s` log entries. It is rebuilt
  from a checkpoint plus replay, which is the same code path as crash recovery.

## 2. Components

Three components. No fourth.

| Component | What it is | Depends on |
|---|---|---|
| `engine/` | Typed Python library. Log, claim rules, views, checkpoints, oracle, generator. | Standard library only |
| `api/` | FastAPI app. Also serves the built dashboard files. | `engine`, FastAPI |
| `dashboard/` | One React page (Vite, TypeScript, Observable Plot). | The API over HTTP |

`docker compose up` runs one container: the API serving the dashboard.

Observable Plot is chosen because it draws line charts and heatmaps with labelled axes from one
small library. Recharts has no heatmap.

## 3. Event model

```python
@dataclass(frozen=True, slots=True)
class Event:
    claim_id: str
    kind: Kind            # SUBMIT, DENY, APPEAL, PAY, REVERSE, AMEND, VOID
    valid_day: int        # day number in the calendar domain (see 3.3)
    fields: Fields        # payer and billed_cents for SUBMIT, reason for DENY, else empty
    target: str | None    # event_id being corrected, for AMEND and VOID only
    source_ref: str       # nonce from the source system
    # event_id is derived: sha256 of the canonical encoding of all fields above
```

### 3.1 Identity and idempotence

`event_id` is a hash of the content. Two deliveries of the same event have the same id and are
stored once. Two different events can never share an id, so there is no "same id, different
content" conflict to resolve. Two real payments that look identical are told apart by
`source_ref`.

### 3.2 Two kinds of change

| Kind | Meaning | Timeline it lives on |
|---|---|---|
| `REVERSE` | The payment was real and was later taken back. | Valid time. Before the reversal day the claim was paid. |
| `VOID` | The target event never happened. It was a data error. | System time only. It removes the target at every valid time. |
| `AMEND` | The target event's `valid_day` and `fields` were wrong. Here are the right ones. | System time only. It replaces the target at every valid time. |

Rules, chosen so the result never depends on arrival order:

- `VOID` and `AMEND` can target only the five business kinds. Other targets are ignored.
- `VOID` beats `AMEND`. A voided event stays voided.
- If several `AMEND`s target one event, the one with the greatest `(valid_day, event_id)` wins.
  For an `AMEND`, `valid_day` is the day the source issued the correction.
- A `VOID` or `AMEND` that arrives before its target waits. It takes effect when the target
  arrives. This needs no code: the rules look at the claim's whole event set each time.

### 3.3 Calendar domain

Valid time is a whole day number in `[0, T)`, counted from a configured epoch date. Default
`T = 1024` days. An event outside the domain is rejected at ingest with a clear error.
This bound is what makes the view state fixed size. It is a real limitation and is listed in
section 10.

### 3.4 System time

The log assigns each new event a sequence number `seq` (1, 2, 3, ...) and stores a
`system_time` in microseconds from the caller's clock. The log forces `system_time` to never
decrease. A demo run uses a simulated clock so that weeks of arrivals fit in seconds.
`as_known` accepts either a `seq` or a timestamp. A timestamp maps to the largest `seq` with
`system_time` at or before it.

## 4. Claim rules

`claim_atoms(events) -> set of atoms` is a pure, total function. Steps:

1. Drop voided events. Apply the winning amend to each remaining target.
2. Sort the business events by `(valid_day, kind rank, event_id)`.
   Kind rank is SUBMIT, DENY, APPEAL, PAY, REVERSE.
3. Walk them in order:
   - Events before the first `SUBMIT` are ignored. A later `SUBMIT` is ignored.
   - The first `DENY` or `PAY` is the **first decision**.
   - `PAY` on an unpaid claim makes it paid. `PAY` on a paid claim is ignored.
   - `REVERSE` on a paid claim makes it unpaid. Otherwise it is ignored.
   - `APPEAL` changes the claim's status label only.

A claim with no `SUBMIT` produces no atoms. It starts counting when the `SUBMIT` arrives.

Atoms produced, for a claim submitted on day `s0` with payer `P` and billed amount `B`:

| View | When | Atom |
|---|---|---|
| Denial | first decision on day `d` | cell `(P, month(s0))`: adjudicated +1 at day `d`; denied +1 at day `d` if it was a denial |
| Days to payment | paid on day `p`, reversed on day `r` | payer `P`, value `p - s0`: +1 at day `p`, and -1 at day `r` |
| AR aging | open from day `a` to day `b` | submit day `s0`: (+1 claim, +B) at day `a`, and (-1, -B) at day `b` |

A claim is open while it is submitted and not paid. A denied claim stays open.

Because a claim's history as of valid day `v` is a prefix of its sorted events, summing atoms
with day at most `v` gives exactly the view at `as_of(v)`.

## 5. The log

One SQLite file in WAL mode with `synchronous=FULL`.

```sql
CREATE TABLE events (
  seq         INTEGER PRIMARY KEY,   -- arrival order
  event_id    TEXT NOT NULL UNIQUE,  -- content hash, the idempotency key
  claim_id    TEXT NOT NULL,
  system_time INTEGER NOT NULL,
  body        BLOB NOT NULL,         -- canonical JSON of the event
  chain       BLOB NOT NULL          -- sha256(previous chain || body)
);
CREATE INDEX events_by_claim ON events (claim_id, seq);
```

- **Append only.** The library has no update or delete statement.
- **Idempotent.** `INSERT ... ON CONFLICT(event_id) DO NOTHING`. A batch is one transaction.
- **Checksummed.** `chain` is a hash chain. `verify()` walks it and detects a changed, missing
  or reordered row.
- **Also the claim store.** The engine reads a claim's events through `events_by_claim`. So the
  engine keeps no per-claim state in memory, and memory does not grow with the event count.

Why SQLite and not hand-written segment files: the engine needs two indexes (by `event_id` and
by `claim_id`) and atomic multi-row commits. Segment files would mean writing a B-tree or
loading an index into memory. That is effort spent away from the hard part. The cost is that
torn-write safety of the log is SQLite's work, not mine, and the README will say so.

## 6. The views

### 6.1 The structure: a Fenwick tree of Fenwick trees

A Fenwick tree stores counts in an array and gives point update and prefix sum in
`O(log n)`. Nest one inside another and you get a 2D version: update a point `(x, day)`, and
ask for the sum over `x <= X` and `day <= v`, both in `O(log X * log T)`.

All three views use it. The inner dimension is always the valid day.

| View | Outer dimension | Stored value | Query |
|---|---|---|---|
| Denial, per `(payer, month)` | none (1D over day) | adjudicated count, denied count | two prefix sums |
| Days to payment, per payer | days to payment, `[0, 256)` | count | quantile by descent |
| AR aging | submit day, `[0, T)` | claim count, amount in cents | four range sums |

**AR aging at `as_of(v)`.** A claim's age is `v - s0`. Bucket 0 to 30 is the claims with
`s0` in `[v-30, v]`, and so on. Each bucket is a range over the outer dimension, summed over
atoms with day at most `v`.

### 6.2 Percentiles under deletion

The definition is nearest rank: the `p`th percentile of `n` values is the value at rank
`ceil(p * n / 100)` in sorted order. The median is `p = 50`. It is computed in integers.

To answer it, walk down the outer tree from the largest power of two. At each step, ask the
inner tree how many values sit in the next block as of day `v`. If that is less than the rank
still needed, step over the block and subtract. This is `O(log 256 * log T)`.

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
determinism checkable by comparing hashes.

The cost: the value domain is bounded. Days to payment saturates at 255, meaning "255 or
more". This is a deliberate limit, see section 10.

### 6.3 Canonical state

The digest of the view state is sha256 over the trees in sorted key order, skipping trees that
are all zero. A payer seen only in a voided event leaves an all-zero tree in one arrival order
and no tree in another. Skipping zeros makes both hash the same.

### 6.4 Not maintained incrementally

- **Lateness heatmap.** One SQL `GROUP BY` over the log, cached per head `seq`.
- **Restatement history of one number.** One forward walk from a checkpoint, reading the number
  at each sample point. Cached per head `seq`.

Both are `O(events)` on first request. The README will say this.

## 7. Time travel

| Query | How |
|---|---|
| `as_of(v)`, latest knowledge | Prefix sum to day `v` on the live views. |
| `as_known(s)` | Load the newest checkpoint with `applied_seq <= s`. Replay log entries up to `s`. Then answer as above. |
| Both | The same, then prefix sum to `v`. |
| One claim at `(v, s)` | Read the claim's events with `seq <= s`, apply the rules, stop at day `v`. No checkpoint needed. |

"Past answers never change" holds because the log is append only and replay is deterministic.
The API keeps a few rebuilt past states in a small LRU cache so slider moves are fast.

## 8. Checkpoint and recovery

The log is the only durable truth. View state is derived. A checkpoint is a cache of it.

**Checkpoint file:** header (format version, domain config, `applied_seq`, log chain hash at
`applied_seq`), then the trees in canonical order, compressed, then a sha256 of everything
before it.

**Write protocol:** write to a temp file, `fsync`, rename over the final name, `fsync` the
directory. A reader sees a whole old file or a whole new file.

**Recovery:**

1. Open the log.
2. Try checkpoints from newest to oldest. Accept the first whose checksum is good and whose
   stored chain hash matches the log at `applied_seq`. If none, start empty.
3. Replay every log entry after `applied_seq`.

There is no "applied but not logged" state, and no counter that could be bumped twice. An
event is in the views if and only if it is in the replayed prefix of the log. That is why no
event is lost or double counted.

**Fault injection.** The engine calls a named hook at each write boundary: before log commit,
after log commit, between atom updates, before checkpoint temp write, mid write, before
rename, after rename. Tests make the hook raise, throw away the in-memory engine, reopen from
disk, finish the run, and compare the digest with an uninterrupted run. Torn checkpoint files
are also simulated by truncating at random byte offsets. One test kills a real subprocess with
SIGKILL as a sanity check.

Not tested: power loss inside SQLite's own commit. That is trusted to SQLite.

## 9. Complexity

`n` events in the log, `k` events on one claim, `a` atoms changed by one event (a small
constant), `T` days in the domain, `V = 256`, `C` events between checkpoints.

| Operation | Time | Space |
|---|---|---|
| Append one event | `O(log n)` | `O(1)` |
| Apply one event to views | `O(log n + k log k + a log V log T)` | `O(k)` scratch |
| Denial rate, one cell | `O(log T)` | |
| Median or p90, one payer | `O(log V log T)` | |
| AR aging, four buckets | `O(log^2 T)` | |
| `as_known(s)` | `O(state + C * apply)` | one extra copy of the state |
| Checkpoint write or load | `O(state)` | |
| Recovery | `O(state + C * apply)` | |
| Oracle full recompute | `O(n log n)` | `O(n)` |
| View state size | | `O(payers * V * T + T^2 + payers * months * T)`, independent of `n` |

With defaults the state is a few tens of megabytes. The benchmarks must show apply time flat
as `n` grows and recompute time growing with `n`. If they do not, the README reports what
they show.

## 10. What I chose not to build

- **Partial payments and payment amounts.** A claim is paid or not. AR is the billed amount.
- **Line-level claims, adjustment codes, write-offs.**
- **Unbounded dates.** Valid days outside the domain are rejected. Days to payment saturates
  at 255.
- **AR aging by payer.** Total only. It would multiply the largest structure by the payer
  count.
- **An incremental restatement index.** History is rebuilt by replay.
- **Concurrent writers.** One process owns the log.
- **Approximate sketches, streaming frameworks, a message broker.**
- **Authentication on the API.** It is a local demo.

## 11. The oracle

`engine/oracle.py` shares only the `Event` type with the engine. It has its own, naive copy of
the claim rules. It never builds atoms. For a query `(v, s)` it reads all events with
`seq <= s`, works out each claim's status on day `v` directly, puts values in plain lists, and
uses `sorted()` and loops. Two independent statements of the same rules must agree on every
generated history.

## 12. Worked example

Payer ACME. Epoch chosen so dates read naturally. All queries below use the definitions above.

| seq | Arrived | Claim | Kind | Valid day | Note |
|---|---|---|---|---|---|
| 1 | Mar 3 | C1 | SUBMIT, $400 | Mar 2 | |
| 2 | Mar 21 | C1 | PAY | Mar 20 | |
| 3 | Mar 25 | C2 | SUBMIT, $250 | Mar 10 | |
| 4 | Apr 9 | C2 | DENY | Mar 24 | late by 16 days |
| 5 | Apr 14 | C1 | REVERSE | Apr 12 | reversal |

State after each event, at latest valid time:

| After seq | Atoms added | March denial (denied / adjudicated) | Days to payment | Open AR |
|---|---|---|---|---|
| 1 | AR (+1, +$400) at Mar 2, submit day Mar 2 | 0 / 0, undefined | empty | C1 $400 |
| 2 | adjudicated +1 at Mar 20. Days value 18: +1 at Mar 20. AR (-1, -$400) at Mar 20 | 0 / 1 = 0% | {18} | none |
| 3 | AR (+1, +$250) at Mar 10, submit day Mar 10 | 0 / 1 = 0% | {18} | C2 $250 |
| 4 | adjudicated +1 and denied +1 at Mar 24 | 1 / 2 = 50% | {18} | C2 $250 |
| 5 | Days value 18: -1 at Apr 12. AR (+1, +$400) at Apr 12, submit day Mar 2 | 1 / 2 = 50% | empty | C1 $400, C2 $250 |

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

The reversal did not change the denial rate. C1's first decision was a payment and stays so.

## 13. Decisions I need you to confirm

1. **Denial rate means initial denial rate.** Cohort is the submission month. Numerator is
   claims whose first decision was a denial. Denominator is claims with any decision.
2. **Bounded calendar** of 1024 days, and days to payment saturating at 255.
3. **AR aging is a total**, not split by payer.
4. **No partial payments.**
5. **`as_known` by checkpoint plus replay.** Cost depends on checkpoint spacing. Not constant
   time.
6. **SQLite for the log**, with my own hash chain on top.
