# Walkthrough

A guided tour for defending this project in an interview. Seven ideas. For each: the files to
read in order, the idea in plain English, and the five hardest questions with answers taken
from this code. Measured numbers are in the README and `docs/benchmarks.md`. Quote them from there.

Read `DESIGN.md` section 13 first. It works five events through by hand, and the same five
events are tests.

---

## 1. The log: one durable truth, stored once

**Read in order**

1. `src/timemachine/events.py`: `Event`, `__post_init__`, `validate`
2. `src/timemachine/log.py`: `append`, `verify`, `entity_events`
3. `tests/test_events_log.py`

**In plain English**

Every event is hashed. The hash is its id. If the same event shows up again, the id is
already in the log and it is skipped. Each stored row also carries a running hash of
everything before it, so a changed, missing or reordered row is detectable. The log lives in
one SQLite file, and it doubles as the lookup table for "all events of this claim".

**Hard questions**

1. *Why hash the content for the id? Sources already send ids.*
   Because of the case a source id cannot handle: same id, different content. Any rule to
   pick a winner would depend on which copy arrived first, and then two replicas fed the
   same events in different orders would disagree. With a content hash that case cannot
   occur. Two real events with identical content are separated by `source_ref`, a nonce.

2. *You said "implemented by you". SQLite does the hard part of the log.*
   Yes, and the README says so. SQLite gives atomic commits and two B-tree indexes. I added
   what it does not give: content-addressed ids, the hash chain (`chain_step`), gapless
   sequence numbers, and non-decreasing system time. I chose not to rewrite a B-tree. That
   effort went into the views and the tests.

3. *What exactly is fsynced, and what does it cost?*
   `synchronous=FULL` in WAL mode: every commit syncs the WAL. One commit per `append` call,
   so one sync per batch. That is why single-event ingest is much slower than batched
   ingest. Both rates are in `docs/benchmarks.md`. On macOS, SQLite's default sync is `fsync`, not
   `F_FULLFSYNC`, so a power cut could still lose the last commits. That is a stated limit.

4. *The system clock goes backwards. What happens?*
   `append` stamps `max(given time, head time)`. Stored times never decrease, which is what
   lets `seq_at_time` binary-search by sequence number. Test:
   `test_log_survives_reopen_and_keeps_time_monotonic`.

5. *Does the hash chain cost anything at read time?*
   No. It is computed at append (one sha256 per event) and checked only by `verify()`, which
   is a full scan. Recovery does not run `verify()`. It reads one chain value to check that
   a checkpoint belongs to this log.

---

## 2. Two timelines: what was true, and what we knew

**Read in order**

1. `DESIGN.md` sections 3 and 4
2. `src/timemachine/rules.py`: `facts`, `entity_atoms`, `atom_delta`, `entity_state`
3. `src/timemachine/engine.py`: `_delta`, `_apply`, `entity`
4. `tests/test_entity_bitemporal.py`, `tests/test_oracle.py`

**In plain English**

Valid time is the day something happened. System time is the position in the log when we
heard. A claim's events are first corrected (voided ones dropped, amended ones replaced),
then sorted by the day they happened. Walking that sorted list gives a set of "atoms":
small signed changes pinned to days. To know the state as of a day, use only atoms up to
that day. To know what we believed at an earlier time, use only the log up to that
position.

**Hard questions**

1. *Why is a reversal different from a void?*
   A reversal is an event in the world: the payment was real from the 20th to the 12th of
   next month. Ask "as of the 1st" and the claim is paid. A void says the event never
   happened. Ask about any day and it is gone, but only for people asking after the void
   arrived. `REVERSE` puts a -1 atom at its valid day. `VOID` removes the target's atoms
   entirely.

2. *An amend arrives before the event it corrects. What happens?*
   Nothing, until the target arrives. `facts()` looks at the whole event set every time. An
   amend whose target is absent matches nothing. When the target arrives, the next
   `entity_atoms` call sees both and applies the amend. There is no pending queue. The
   order independence test covers it by shuffling arrival order.

3. *Two amends target one event. Which wins, and why not the latest to arrive?*
   The one with the greatest `(valid_day, event_id)`, where an amend's `valid_day` is the
   day the source issued it. "Latest to arrive" would make the result depend on arrival
   order. Test: `test_latest_amend_wins_whatever_the_arrival_order`.

4. *You re-derive the whole claim on every event. Is that not a recompute?*
   Of one claim, yes: `O(k log k)` for its `k` events, and `k` is small. Of the views, no.
   The views change by the difference between the claim's old and new atoms, a handful of
   point updates. Cost does not depend on the number of claims. The benchmark shows time
   per update staying flat as the log grows.

5. *A payment dated before the claim was submitted. What does the engine do?*
   The rules are total. Events before the first `OPEN` in valid-time order are ignored.
   If the `OPEN` is later amended to an earlier day, the payment starts to count, because
   the atoms are recomputed from the full set. Test: `test_nothing_counts_before_submit`.

---

## 3. Incremental views and percentiles under deletion

**Read in order**

1. `src/timemachine/fenwick.py`: all of it, about 100 lines
2. `src/timemachine/views.py`: `apply`, `measure`, `percentile`, `aging`, `serialize`
3. `docs/adr/0003-percentiles-under-deletion.md`
4. `tests/test_fenwick.py`, `tests/test_views_properties.py`

**In plain English**

A Fenwick tree keeps running totals in an array so that "add here" and "sum up to here"
both take a few steps. Put one inside another and you can ask "how many values at most X,
as of day V". The median is then a walk down the tree: is the count in the lower half
enough? If not, go to the upper half and subtract. Deleting a value is adding -1. Because
the array is just sums, the same set of updates gives the same bytes in any order.

**Hard questions**

1. *Why not two heaps? That is the standard streaming median.*
   Three reasons. Heaps give one quantile, and I need the 90th too. Deleting an arbitrary
   element from a heap needs lazy deletion, which leaves stale entries and a rebalancing
   problem. And the heap's layout depends on insertion order, so two replicas with the same
   data hold different bytes. I compare state byte for byte to test determinism and
   recovery, so a canonical structure matters.

2. *Your value domain is 0 to 255. Is that cheating?*
   It is a tradeoff and it is stated. Days to payment is a small integer in practice. The
   bounded domain buys exact answers, `O(log 256 * log T)` updates, and constant memory. A
   value over 255 is stored as 255, so the answer can read "255 or more". For an unbounded
   or continuous domain I would use an order-statistic tree and give up canonical bytes, or
   a sketch and give up exactness.

3. *Walk me through `kth`.*
   `position` starts at 0, `step` at the largest power of two not above the width. At each
   step, look at the outer node `position + step`. Ask it for its count as of the day
   (`_row`, an inner prefix sum). If that count is less than `k`, everything under that node
   is below the answer: move there and subtract. Otherwise stay. Halve the step. The final
   `position` is the answer. It needs counts to be non-negative as of the day, which holds
   because a -1 is never dated before its +1.

4. *How does aging work without touching every open claim each day?*
   An open claim's atom is stored under its open day. Its age as of day `v` is `v` minus
   that. So "aged 31 to 60 days as of `v`" is "opened between `v-60` and `v-31`", a range of
   the outer index. `aging()` takes five prefix sums and subtracts. Moving the "as of"
   slider triggers no updates at all.

5. *What does the state cost in memory, and how does it grow?*
   It does not grow with events. It is fixed by the calendar: about `257 * 1025 * 8` bytes
   per group for percentiles, `1025 * 1025 * 8` bytes twice for aging, and 8 KB per
   group-month cell. About 30 MB in the demo. The price: a longer calendar costs memory
   quadratically in the aging tree.

---

## 4. Recovery and time travel are the same thing

**Read in order**

1. `src/timemachine/checkpoint.py`: `write`, `load`
2. `src/timemachine/engine.py`: `__init__`, `_newest_checkpoint`, `_catch_up`, `at`, `walk`
3. `src/timemachine/faults.py`
4. `tests/test_recovery.py`
5. `src/timemachine_api/crashlab.py`

**In plain English**

Only the log is trusted. The views can always be rebuilt by replaying it. A checkpoint is a
saved copy of the views at some log position, to make the replay shorter. After a crash:
load the newest good checkpoint, replay the rest. To answer "what did we know on April
5th": load the newest checkpoint before April 5th, replay up to it. Same code.

**Hard questions**

1. *The process dies after the log commit and before the views are updated. Then what?*
   The event is durable and the in-memory views are gone anyway. On restart `_catch_up`
   replays every log entry past the checkpoint, including that one. The client retries the
   batch and gets "0 new". No loss, no double count. Fault point `log.after_commit` tests
   exactly this.

2. *How do you know a checkpoint file is safe to use?*
   Three checks in `_newest_checkpoint` and `load`: a sha256 over the file catches torn and
   corrupt files. The header must match the configured calendar and byte order. The chain
   hash stored in the header must equal the log's chain at that position, which rejects a
   checkpoint copied from a different log. Tests: `test_torn_or_corrupt_checkpoint_is_ignored`,
   `test_checkpoint_from_another_log_or_calendar_is_ignored`.

3. *Why should I believe "any crash point"? You cannot test them all.*
   Within the model, I can. The engine calls a hook at nine named write boundaries.
   `test_every_single_crash_point_of_a_generated_run` counts every hit in a run and then
   re-runs once per hit, crashing there. The property test adds random histories and chains
   of several crashes, including crashes during recovery. Outside the model: a crash inside
   a SQLite commit. I rely on SQLite for that and say so. A real SIGKILL test and the
   dashboard's crash button check that the model matches a real kill.

4. *What does `as_known` cost?*
   A checkpoint load (decompress about 30 MB) plus replay of at most one checkpoint
   interval. Not constant time. The API keeps eight past states in an LRU cache so dragging
   the slider is mostly cache hits and short replays. Measured latency is in `docs/benchmarks.md`.
   The alternative, a structure versioned by system time, would make memory grow with the
   event count.

5. *Is the checkpoint itself deterministic?*
   The view bytes are: `serialize()` sorts trees by key and skips all-zero trees. The file
   adds a fixed header and zlib at level 1, so on one machine with one zlib it is byte
   identical. The crash test compares the newest checkpoint file of a crashed-and-recovered
   run with that of a clean run. Across machines, I only claim identical view bytes on
   little-endian hardware.

---

## 5. Explain the change

**Read in order**

1. `DESIGN.md` section 8
2. `src/timemachine/engine.py`: `explain`, `Contribution`
3. `src/timemachine/views.py`: `measure`, `aging_range`
4. `src/timemachine_api/app.py`: `explain`, `_label`
5. `tests/test_explain.py`

**In plain English**

Every number on the dashboard is a sum over atoms. The state now is the state then plus the
atoms of every event that arrived in between. So to explain a change, go through those
events, work out each one's atoms again, and keep the ones that land in the number being
asked about. The pieces add up to the difference exactly. It is arithmetic, not a model.

**Hard questions**

1. *The denial rate went from 12% to 15%. Which events caused the 3 points?*
   No honest answer exists at the level of the rate. A ratio does not split into per-event
   parts: the effect of one more denial depends on the denominator at the time. The API
   returns exact contributions to the numerator and to the denominator. The property test
   proves those sums.

2. *And for the median?*
   Same issue. A median is not a sum. The API returns which events added or removed which
   value (`by_x`), and the percentile before and after. The value-level changes are exact
   and are checked per value in `test_contributions_sum_to_the_difference`.

3. *How does it label an event "late"?*
   `_label` in the API: an amend is a correction, a void is a retraction, a reverse is a
   reversal. Otherwise arrival day minus valid day: more than 2 days is a late arrival. The
   threshold is a constant, `LATE_AFTER_DAYS`. The engine returns the events and amounts.
   The labels are presentation.

4. *What does it cost? Could it be an index?*
   It scans the window: one index read and two rule evaluations per log entry in it. For a
   90 day window in the demo that is several thousand entries. An index of atoms by tree and
   sequence number would make it a range read, at the price of storing every atom, which
   grows with the data. I did not build it.

5. *One event can both add and remove. How is that shown?*
   A `Contribution` holds `by_x`, a map from position to signed change, and `delta`, their
   sum. A corrected amount shows as one event with the net change in cents. An event whose
   net effect on the measure is zero is left out, so the list contains only events that
   moved the number.

---

## 6. Then and now: changed records and one record's trace

**Read in order**

1. `DESIGN.md` sections 8.1 and 8.2
2. `src/timemachine/engine.py`: `changes`, `recompute`
3. `src/timemachine/rules.py`: `Fate`, `fates`
4. `tests/test_changes.py`
5. `tests/test_api.py`: `test_a_late_correction_changes_now_and_never_changes_then`

**In plain English**

Ask the same question twice: once with what was known then, once with what is known now. A
record is in the changed list if its two answers differ. For one record, each event gets a
label that says what it does to each answer.

**Hard questions**

1. *Why do 12 claims read differently when only 8 events moved the rate?*
   They answer different questions. A claim that went from denied to appealed changed, but its
   first decision did not, so the rate did not move. Explain follows one number. The changed
   list follows the records.

2. *How do you know the changed list is complete?*
   A state is a function of the entity's events, so an entity with no event in the window
   cannot differ. The property test compares the list with the oracle, for every entity, at
   every day on which something happens.

3. *Why remove each event and recompute to decide "no effect"?*
   The other way is a second copy of the lifecycle rules that says which events are ignored.
   Two copies drift apart. This costs `O(k^2 log k)` for one record's `k` events, on a page
   that shows one record.

4. *You send a correction. What stops it from changing the old report?*
   Its position in the log. "Then" is a sequence number, and the correction has a later one.
   There is no code that protects the old answer, because no code path can reach it: `at(s)`
   reads entries up to `s`.

5. *Which arrives first when the clock says they arrived together?*
   The sequence number decides, not the timestamp. A batch shares one timestamp, so "known at
   the end of that day" includes all of it.

---

## 7. How I know it is right

**Read in order**

1. `src/timemachine/oracle.py`: 100 lines, read all of it
2. `tests/strategies.py`
3. `tests/test_views_properties.py`
4. `tools/mutation_check.py`
5. `bench/duckdb_recompute.py`, `tests/test_duckdb_baseline.py`
6. `docs/postmortem.md`

**In plain English**

There are three separate statements of the rules: the engine (atoms and trees), the oracle
(plain loops, one day at a time), and a DuckDB SQL query. They are compared on thousands of
random histories. Then the engine is broken on purpose, 21 different ways, to check the
tests notice.

**Hard questions**

1. *The oracle and the engine were written by the same person. Same misunderstanding, same
   bug in both?*
   Possible, for a misread requirement. To lower the odds, they share only the `Event`
   type. The oracle computes "where does this claim stand on day v" directly and never
   builds atoms. The DuckDB query is a third formulation in a different language, using
   window functions instead of a state machine. The worked example in `DESIGN.md` was done
   by hand first and is asserted against the oracle and the engine.

2. *What do your property tests not cover?*
   Calendars other than the tiny one (40 days) in generated histories, though seeded
   generator runs at the full calendar are compared to the oracle. Concurrency: there is
   none. Power loss inside SQLite. Big-endian machines. Very long single-entity histories.
   Listed in the README under "not verified".

3. *What did the mutation check find?*
   That my first property tests passed with three planted bugs in place, because random
   histories rarely produced the collisions those bugs need. I biased the generator toward
   collisions and added direct tests. Then CI failed on a fourth mutant that survived by
   luck, so the CI profiles are now seeded. Full account in `docs/postmortem.md`.

4. *"Incremental equals batch after every event". Every event, really?*
   In the property test, yes: after each single-event ingest, every view at every "as of"
   day of the calendar is compared with the oracle's recompute from the events so far. The
   counts of histories and events covered are in the README.

5. *Is incremental actually faster?*
   For one update against one recompute, by a wide margin, and the gap widens with data.
   But DuckDB recomputes everything in a fraction of a second at sizes where the Python
   engine needs minutes to ingest. If the views are read once per large batch, recompute in
   DuckDB wins. `docs/benchmarks.md` gives the break-even batch size at each scale. Incremental earns
   its keep when reads follow writes closely, and when you need `as_of` and exact
   explanations, which the batch query does not give for free.

---

## Showing it in 90 seconds

`make demo`, then **Start the guided demo**. It has eight steps and plays by itself. Use Next
to go at your own pace. What to say at each:

| Step | Say |
|---|---|
| 1. A report someone read | "As of October 28, known on October 28. Both answers match." |
| 2. Late events arrive | "Same question. Only what we know moves. The number is restated." |
| 3. The difference | "These events, and only these, moved it. The sums are exact." |
| 4. One claim | "This event had not arrived then, so it could not count." |
| 5. A correction | "A retraction is appended. Nothing is edited." |
| 6. Then is unchanged | "The old report still reads the same. The new one moved by one." |
| 7. Recompute | "The slow path gives the same bytes." |
| 8. The benchmark | "And here is where a batch recompute beats me." |

Each run adds one correction to the demo log. `make reset-demo` starts over.
