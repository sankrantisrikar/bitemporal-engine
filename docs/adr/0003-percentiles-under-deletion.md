# ADR 3: Percentiles from a Fenwick tree of Fenwick trees

## Context

Median and 90th percentile of days to settle, per group, must stay exact when a settlement
is reversed (a deletion), and must be answerable as of any valid day.

## Decision

Per group, a two-level Fenwick tree. The outer level is indexed by the value (days to
settle, 0 to 255). The inner level is indexed by valid day. A settlement on day `p` with
value `d` adds +1 at `(d, p)`. A reversal on day `r` adds -1 at `(d, r)`.

The `k`th smallest value as of day `v` is found by walking down the outer tree from the
largest power of two, asking each outer node for its count as of `v`. Percentiles use the
nearest-rank definition in integer arithmetic.

Code: `src/timemachine/fenwick.py` (`kth`), `src/timemachine/views.py` (`percentile`).

## Options rejected

| Option | Why not |
|---|---|
| Two heaps with lazy deletion | The textbook streaming median. Median only, no other percentile. Stale entries pile up. Its layout depends on the order of operations, so the same events in a different order give different bytes, and determinism cannot be checked by comparing state. No `as_of`. |
| Order-statistic tree (treap, skip list, red-black with sizes) | Exact with deletion in `O(log n)`. Layout still depends on history or on random numbers. `as_of` would need a persistent version. More code, and memory grows with the data. |
| t-digest, KLL or another sketch | Approximate. Deletion is not exact. The project's claim is exact answers checked against an oracle. |
| Sorted list with bisect | `O(n)` per insert and delete. |
| One Fenwick tree over values only | Exact with deletion, but only "as of now". The second level is what answers any past day. |

## Consequences

- Update and query are `O(log 256 * log T)`. Neither depends on how many values are stored.
- The array is a linear function of the updates. Same updates, same bytes, any order.
- Space is `257 * (T + 1)` 64-bit integers per group, used or not. About 2.1 MB per group at
  the default calendar.
- The value domain is bounded. A value of 255 means "255 days or more". This is a stated
  limit. A domain with a long tail would need a wider cap or log-spaced buckets, and
  log-spaced buckets would make the answer approximate.
- `kth` needs every count to be non-negative as of the day asked. That holds because a value
  is removed only on or after the day it was added.
