# Benchmarks

Every number here is copied from a file in `bench/results/`. All data is synthetic.

| Benchmark | Question it answers | Command | Results |
|---|---|---|---|
| Matched refresh | Same job, same new events, both on disk: which is faster, and in how much memory? | `make bench-refresh` | `refresh.json` |
| Growth | What does one update cost as the log grows to 10 million events? | `make bench` | `results.json` and two reruns |

## Matched refresh

One refresh is: B new events arrive, they are committed to disk, and all three views are
answered for one day. The engine appends to SQLite and applies the change. DuckDB inserts into
a database file and recomputes from all events.

| Events in log | New events per refresh | Engine | DuckDB recompute | Faster | Peak memory: engine, DuckDB |
|---|---|---|---|---|---|
| 10,000 | 1 | 0.17 ms | 15 ms | engine, 90.3 times | 120 MB, 201 MB |
| 10,000 | 100 | 4.17 ms | 18 ms | engine, 4.3 times | 122 MB, 164 MB |
| 10,000 | 1,000 | 38 ms | 31 ms | DuckDB, 1.2 times | 177 MB, 172 MB |
| 10,000 | 10,000 | 511 ms | 115 ms | DuckDB, 4.4 times | 427 MB, 226 MB |
| 100,000 | 1 | 0.23 ms | 66 ms | engine, 281.7 times | 124 MB, 389 MB |
| 100,000 | 100 | 4.94 ms | 66 ms | engine, 13.3 times | 126 MB, 304 MB |
| 100,000 | 1,000 | 59 ms | 79 ms | engine, 1.4 times | 155 MB, 292 MB |
| 100,000 | 10,000 | 547 ms | 157 ms | DuckDB, 3.5 times | 216 MB, 326 MB |
| 1,000,000 | 1 | 0.30 ms | 194 ms | engine, 643.1 times | 124 MB, 848 MB |
| 1,000,000 | 100 | 5.03 ms | 195 ms | engine, 38.8 times | 128 MB, 834 MB |
| 1,000,000 | 1,000 | 73 ms | 206 ms | engine, 2.8 times | 155 MB, 785 MB |
| 1,000,000 | 10,000 | 721 ms | 293 ms | DuckDB, 2.5 times | 227 MB, 790 MB |

Median of 50, 15, 9 and 5 refreshes for batches of 1, 100, 1,000 and 10,000. Apple M4 laptop,
10 cores, 16 GB, macOS, Python 3.13.5, DuckDB 2.0.1, run on 2026-12-23. Another program was
using about one core of ten during the run. An earlier run the same day put the crossover in
the same place, with ratios of 905 and 643 for the most extreme row (1 million events, one new
event), so read the large ratios as rough.

**How it is kept fair**

- Both stores start from the same N events and get the same new events in the same order.
- Every case runs in its own process, one at a time. Peak memory is that process's `ru_maxrss`,
  so it includes the Python interpreter and the batch of events waiting to be stored.
- The last answers of both systems are compared. If they differ, the run fails and writes
  nothing.
- Builds are not timed. New events are distinct, because the engine drops duplicates and the
  DuckDB table does not check.
- DuckDB uses its default settings and all cores. The engine uses one.
- DuckDB gets one prepared insert for a single event and a CSV bulk load for larger batches,
  whichever is faster for it. Writing that CSV is Python code and is counted in its time.

**What it does not show**

- The DuckDB query answers one as-of day. The engine can then answer any other day in
  microseconds without another refresh.
- A person tuning DuckDB for this job, for example with a partial recompute of the touched
  records, could do better than the full recompute measured here.
- One machine and one run. The spread between refreshes is in the results file and on the
  dashboard's chart.

## Growth

The numbers in this section come from `python -m bench.run`, run on 2026-12-18. The raw output is in
`bench/results/`.

**Hardware and conditions.** Apple M4 laptop, 10 cores, 16 GB RAM, macOS (Darwin 27.0.0),
Python 3.13.5, SQLite 3.45.3, DuckDB 2.0.1. Synthetic claims dataset, 1,024 day calendar.
SQLite `synchronous=FULL`. Checkpoint every 5,000 events. One run, not repeated. Other light
work (editing, small builds) was running on the laptop during the run, so treat the figures
as good to roughly 10 to 20 percent.

### 1. One incremental update against a full recompute

"One update" is one event ingested durably and applied to all three views (mean of 2,000
single-event ingests). The recomputes rebuild all three views from all events.

| Events in log | One update: mean (p50, p95) | Full recompute, DuckDB | Full recompute, Python | DuckDB recompute / one update | Python recompute / one update |
|---|---|---|---|---|---|
| 11,962 | 89 µs (76, 129) | 0.014 s | 0.23 s | 162 | 2,591 |
| 101,951 | 96 µs (76, 102) | 0.063 s | 1.83 s | 651 | 19,050 |
| 1,001,958 | 104 µs (78, 105) | 0.216 s | 18.1 s | 2,075 | 173,861 |
| 10,001,965 | 126 µs (83, 288) | 2.68 s | 230 s | 21,338 | 1,833,567 |

How each grows as the log grows 836 times:

- **One update:** mean 1.4 times slower, median 1.1 times slower. Close to flat, as the
  design predicts (`O(log n)` for the index read, the rest independent of `n`).
- **DuckDB recompute:** 187 times slower.
- **Python recompute:** 1,003 times slower.

**Where incremental loses.** The ratio column is also a break-even batch size. If you
refresh the views once per batch, incremental costs one update per event. At 1 million
events, a batch of more than about 2,075 events is cheaper to handle by recomputing
everything in DuckDB. At 10 million, more than about 21,000. For a nightly bulk load, a
DuckDB recompute beats this engine. Incremental is the better choice when reads follow
writes closely, and when you need what the recompute does not give: any "as of" day in
microseconds, "as known" history, and exact explanations of a change.

Notes on fairness:

- The DuckDB time is the query only, median of 3, with events already loaded in memory.
  Exporting the events from SQLite and loading them took 0.1 s, 0.9 s, 9.1 s and 116.5 s at
  the four sizes, mostly in my Python export code.
- The DuckDB query answers one "as of" day. Its answers were checked equal to the engine's
  before timing.
- The Python recompute uses the engine's own rules, one entity at a time. A separate naive
  oracle took 0.08 s, 0.71 s and 8.2 s at the first three sizes (from a second run,
  `results_rerun_to_1m.json`). At 10 million it was **not run**: it holds every event in
  memory.
- The engine is pure Python. DuckDB is vectorized C++ on 10 cores.

### 2. Ingest throughput

| Events in log | Batches of 1,000 | One event per call |
|---|---|---|
| up to 12 thousand | 14,536 events/s | 11,284 events/s |
| up to 102 thousand | 15,429 events/s | 10,402 events/s |
| up to 1.0 million | 11,220 events/s | 9,585 events/s |
| up to 10.0 million | 9,116 events/s | 7,961 events/s |

Durable append plus view update, including a checkpoint every 5,000 events. The batched
figure is over the whole growth phase to that size. The view update alone was 36 to 39 µs
per event at every size.

### 3. Query latency

| Events in log | "As of" on live views: p50 (p95) | Time travel, "as of" and "as known": p50 (p95) |
|---|---|---|
| 11,962 | 105 µs (137) | 78 ms (169) |
| 101,951 | 174 µs (219) | 96 ms (166) |
| 1,001,958 | 195 µs (262) | 97 ms (172) |
| 10,001,965 | 192 µs (243) | 148 ms (236) |

Each query returns all three views. 200 queries per cell. Time-travel queries hit scattered
log positions with a cache of 4 past states, so nearly every one loads a checkpoint and
replays up to 5,000 events. A closer checkpoint spacing makes them faster and uses more
disk. The dashboard uses a spacing of 1,000.

### 4. Recovery time

View state is fixed size (30 to 32 MB here, set by the calendar, not by the event count).
So recovery time depends on how many events must be replayed, not on the log size.

| Events in log | From newest checkpoint (about 1,960 events replayed) | No checkpoint, full replay |
|---|---|---|
| 11,962 | 0.075 s | 0.36 s |
| 101,951 | 0.083 s | 3.0 s |
| 1,001,958 | 0.086 s | 30.8 s |
| 10,001,965 | 0.107 s | not run |

Full replay figures are from the second run (`results_rerun_to_1m.json`). Log size on disk
was 5 MB, 41 MB, 407 MB and 4.1 GB.

### 5. Rerun on 2026-12-23

The same command up to 1 million events, on the same laptop, after this version's changes.
Every figure below is within 21 percent of the first run. The 10 million row was not run again.
Raw output: `results_rerun_2026-12-23.json`.

| Events in log | One update, mean: rerun (first) | DuckDB recompute: rerun (first) | Python recompute: rerun (first) | Recovery from checkpoint: rerun (first) |
|---|---|---|---|---|
| 11,962 | 85 µs (89) | 0.0153 s (0.0143) | 0.238 s (0.23) | 0.0813 s (0.0746) |
| 101,951 | 105 µs (96) | 0.0655 s (0.0625) | 1.93 s (1.83) | 0.0947 s (0.0826) |
| 1,001,958 | 114 µs (104) | 0.203 s (0.216) | 20 s (18.1) | 0.103 s (0.0858) |
