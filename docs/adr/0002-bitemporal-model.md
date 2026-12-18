# ADR 2: Bitemporal state as atoms over valid time, replayed over system time

## Context

Every question has two times. Valid time: which day in the world. System time: how much had
arrived. Corrections and retractions must work, and the answer must not depend on the order
events arrived in.

## Decision

- **Valid time** is a day number in a bounded calendar. Each entity's events are corrected
  (voids, amends), sorted by `(valid_day, kind rank, event_id)`, and turned into atoms: signed
  changes placed at valid days. `as_of(v)` is a prefix sum over atoms with day at most `v`.
- **System time** is the log sequence number. `as_known(s)` is the state after exactly the
  first `s` log entries. It is rebuilt from a checkpoint plus replay.
- **Three kinds of change.** `REVERSE` lives on valid time: the settlement was real until the
  reversal day. `VOID` and `AMEND` live on system time only: they change what we believe about
  every valid day, from the moment they arrive.
- An entity's atoms are a pure function of its set of events. A new event changes the views
  by `atoms(with it) - atoms(without it)`.

Code: `src/timemachine/rules.py`, `src/timemachine/engine.py` (`_delta`, `at`).

## Options rejected

| Option | Why not |
|---|---|
| Bitemporal rows with four timestamps (valid from/to, system from/to), queried with SQL | The standard model, and right for point lookups. But the views would be recomputed by a scan per query. The goal was incremental views. |
| "Latest arrival wins" for corrections | Simple, and wrong here: the result would depend on arrival order. Winners are chosen by `(valid_day, event_id)` of the correction instead. |
| System time as a third dimension of the index | Every atom would need a persistent structure versioned by sequence number. Memory would grow with the event count. Checkpoint plus replay reuses recovery and costs nothing extra to maintain. |
| Unbounded valid time | The views would need trees that grow. A fixed calendar keeps state size constant and serialization canonical. |

## Consequences

- `as_of` is cheap at the head: `O(log T)` to `O(log^2 T)` per number.
- `as_known` is not constant time. It costs a checkpoint load plus replay of up to one
  checkpoint interval. The benchmark reports the measured latency.
- Events outside the calendar are rejected.
- The claim "past answers never change" rests on the log being append only and replay being
  deterministic. Both are tested.
