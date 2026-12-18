# Time machine: a bitemporal engine with incremental views

**All data in this project is synthetic.** It is generated from a seed. No real claims,
payments, orders or people appear anywhere.

## The problem

Operational data is never final. A claim is submitted, denied, appealed, paid, then reversed
weeks later, and the events arrive late, out of order and more than once. So every reported
number gets restated, and "what was March's denial rate?" has a different answer from "what
did we report as March's denial rate on April 5th?". This engine answers both, exactly and
reproducibly, and keeps the answers current by processing only the change. It also says
which events account for the difference between two reports. The same engine runs three
synthetic datasets: healthcare claims, card payments and e-commerce orders.

![The dashboard](docs/img/dashboard.png)

## Run it

```
git clone https://github.com/sankrantisrikar/claims-time-machine && cd claims-time-machine
docker compose up
open http://localhost:8000
```

Without Docker: `make install`, then `make demo`. Built and tested with Python 3.13 and
Node 24. Other versions were not tried.

Other commands: `make test`, `make test-thorough`, `make lint`, `make bench`.

## What is in it

Three components.

| Component | What it is |
|---|---|
| `src/timemachine/` | The engine. Typed Python, standard library only. About 1,700 lines. |
| `src/timemachine_api/` | A FastAPI app with nine endpoints. It also serves the dashboard. |
| `dashboard/` | One React page with Observable Plot charts. |

The four ideas in the engine:

1. **An append-only log** in one SQLite file. Events are identified by a hash of their
   content, so a repeated delivery is stored once. A hash chain detects tampering.
2. **Two timelines.** Valid time is the day something happened. System time is the log
   position when we heard. Reversals live on valid time. Corrections and retractions live
   on system time.
3. **Incremental views.** Denial rate by payer and month, median and 90th percentile days
   to payment, and receivables aging. Each event changes only what it changes. Percentiles
   stay exact when values are deleted, using a Fenwick tree of Fenwick trees.
4. **Deterministic recovery.** Checkpoints plus log replay. The same path answers "as
   known" queries.

Read `DESIGN.md` for the design and a worked example, `docs/WALKTHROUGH.md` for a guided
tour with hard questions, `docs/adr/` for the decisions and what was rejected, and
`docs/postmortem.md` for what went wrong during the build.

## Measured results

Every number below comes from `python -m bench.run`, run on 2026-12-18. The raw output is in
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

### 5. What the tests covered

From one run of `make test-thorough` (3,000 examples per property) on the same machine:

| Property | Coverage in that run |
|---|---|
| Order independence | 3,103 generated histories |
| Idempotence | 3,102 histories |
| Incremental equals batch | 3,000 histories, checked after each of 20,851 single events |
| Bitemporal consistency, views | 3,000 histories |
| Bitemporal consistency, single entities | 3,000 histories |
| Determinism | 3,000 histories |
| Crash safety, random | 3,243 histories |
| Crash safety, exhaustive | every one of the 380 write-boundary hits of one generated run, crashed once each |
| Injected crashes, all crash tests together | 19,205 |
| Corrupt or torn checkpoints | 3,000 generated sets |
| Real process kills | 2 SIGKILLs in the test suite |
| Explain the change | 3,096 histories, 277,584 measure comparisons |
| DuckDB baseline equals oracle | 3,000 histories |
| Seeded generator against oracle | 2,572 events at the full calendar |

89 tests passed in 294 s. The default `make test` and CI use fewer examples (100 and 300 per
property) with a fixed seed. The thorough run uses random seeds, so its exact counts vary
between runs.

`tools/mutation_check.py` plants 17 small bugs in the engine, one at a time. The test suite
fails for all 17.

## What is verified and what is not

**Verified by tests in this repository**

| Claim | How |
|---|---|
| Order independence: any arrival order gives byte-identical view state | Property test, shuffled arrivals |
| Idempotence: redelivering any events changes nothing | Property test |
| Incremental equals batch after every single event, at every "as of" day | Property test against the oracle |
| "As known" returns what the system returned then, for entities and for views | Property tests, recorded answers compared later |
| Crash safety at nine named write boundaries, including crashes during recovery | Fault injection, exhaustive over generated runs, plus random histories |
| Torn, corrupt or foreign checkpoint files are ignored | Property test and direct tests |
| A real SIGKILL mid-stream recovers to the uninterrupted state | Subprocess test, and the dashboard's crash button |
| Determinism: same log, byte-identical view state and checkpoint file | Property test |
| Explain-the-change contributions sum to the difference exactly | Property test, every measure, every day on which an event falls |
| The DuckDB baseline gives the same answers as the oracle | Property test |
| The engine's own tests can fail | Mutation check, 17 of 17 |
| `docker compose up` works on an Apple Silicon Mac | Built and run once on this machine, including the crash test inside the container |
| The dashboard renders all panels for all three datasets | Viewed in headless Chrome screenshots |

**Not verified**

- Power loss or a kernel crash during a SQLite commit. SQLite's durability is trusted. On
  macOS the default sync is `fsync`, not a full flush to the platter.
- The dashboard has no automated tests. Its controls, the dataset switcher and the 90
  second story were checked by screenshot, not by clicking through every path.
- Generated property-test histories use a 40 day calendar and at most 14 events. The full
  1,024 day calendar is checked against the oracle only on seeded generator runs.
- Big-endian machines. Checkpoints written on one are refused on the other.
- Docker on Linux or Windows hosts. Only tried on this Mac.
- Benchmarks were run once. No confidence intervals.
- Concurrent writers. There is one writer per log by design.
- That the synthetic data resembles real claims, card or order data. The rates and delays
  are invented.

## Limitations

- **Bounded calendar.** Valid time is 1,024 days from a fixed epoch. Events outside it are
  rejected. This is what keeps the state fixed size.
- **Days to settle saturates at 255.** A larger value reads as "255 or more".
- **One lifecycle shape.** The three datasets share the same five steps. "Domain neutral"
  means vocabulary and data profile, not pluggable rules.
- **No partial payments.** An entity is settled or not. The open amount is the full amount.
- **Aging is a total,** not split by group.
- **"As known" is not constant time.** It loads a checkpoint and replays.
- **Explain scans the window.** It is exact, but its cost grows with the window.
- **Rates and percentiles are not split per event.** Explain gives exact contributions to
  the numerator and denominator, and exact value changes behind a percentile.
- **Pure Python.** About 100 µs per update. A compiled engine would be much faster.
- **No authentication.** A local demo.
- **Benchmark stream.** Arrival times restart for each generated chunk of 20,000 entities
  and are raised to be non-decreasing. That does not affect timing, but the benchmark log is
  not a realistic arrival history.

## How this was built

The code, tests and documents were written by Claude (Anthropic's model) working in Claude
Code, directed and reviewed by me. The design choices and the results are mine to defend,
and `docs/WALKTHROUGH.md` is how I prepared to do that.
