# Temporal Engine

**See what a number was, what it is now, and which late events changed it.**

A bitemporal data engine with incremental views, historical replay and exact explanations of
late corrections. It runs three synthetic datasets: healthcare claims, card payments and
e-commerce orders.

> **All data in this project is synthetic.** It is generated from a seed. No real claims,
> payments, orders, companies or people appear anywhere.

**[Open the demo in your browser](https://sankrantisrikar.github.io/temporal-engine/)**. It is a replay: it
plays recorded responses, with no engine behind it. The quickstart below runs the real one.

[![The guided demo: a late correction changes today's answer and leaves the old report alone](docs/media/guided-demo.gif)](docs/media/guided-demo.mp4)

*A recording of the guided demo on the live app, about 80 seconds, at normal speed and not edited. Select it for the video.*

## The problem

Operational data is never final. A claim is submitted, denied, appealed, paid, then reversed
weeks later, and the events arrive late, out of order and more than once. So every reported
number gets restated, and "what was August's denial rate?" has a different answer from "what
did we report as August's denial rate on October 28?".

This engine answers both, exactly. It keeps the answers current by processing only the change,
and it lists the events that account for the difference between two reports.

![Compare: every event by when it happened and when it arrived, with the two answers beside it](docs/media/compare.png)

Orange is what was known **then**. Blue is what is known **now**. Each answer uses only the
events inside its shaded rectangle: left of the as-of day, and below its known day.

## How it works

```mermaid
flowchart LR
    S["Events<br/>late, repeated, corrected"] --> L[("Append-only log<br/>SQLite, hash chained")]
    L -->|"one record's events"| D["Difference<br/>its atoms before and after"]
    D -->|"only what changed"| V["Three live views<br/>nested Fenwick trees"]
    V -->|"every 1,000 events"| C[("Checkpoints")]
    C -->|"load, then replay the log"| P["The views as known<br/>at any past moment"]
    L --> P
    V --> A["API and dashboard"]
    P --> A
```

1. **An append-only log.** An event's id is a hash of its content, so a repeat is stored once.
   A hash chain detects tampering.
2. **Two times.** *Valid time* is the day something happened. *Transaction time* is the log
   position when the system heard. A reversal is an event in the world. A correction or
   retraction changes what we believe about the past.
3. **Incremental views.** Rejection rate by group and month, median and 90th percentile days
   to settle, and open amounts by age. Percentiles stay exact when values are deleted.
4. **One path for recovery and history.** Load a checkpoint, replay the log. A crash and an
   "as known in October" question use the same code.

[DESIGN.md](DESIGN.md) has the full design and an example worked by hand.
[docs/adr](docs/adr) records what was rejected and why.

## Quickstart

```
git clone https://github.com/sankrantisrikar/temporal-engine && cd temporal-engine
docker compose up
```

Open http://localhost:8000 and choose **Start the guided demo**. No account or key is needed.

Without Docker: `make install`, then `make demo`. Built and tested with Python 3.13 and Node
24. `make replay` plays a recording of the demo with no engine running.

| Tab | What you can do |
|---|---|
| Compare | Set the as-of day and two known days. See both answers, the events between them and every record that changed. |
| Trace a record | See one record's events and what each does then and now. Send a real correction. |
| Reports | The three views and how late events arrive, as known then or now. |
| Engine | Recompute everything and compare, kill the engine mid-stream, read the benchmarks. |

![Trace: one claim, with what each of its events does to the answer then and now](docs/media/trace.png)

## Results

### Incremental against a DuckDB recompute

The same job for both: store new events on disk, then answer all three views. Equal answers
are required before a time is reported.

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

Median of 5 to 50 refreshes per row, on an Apple M4 laptop with 10 cores and 16 GB, on
2026-12-23. DuckDB used all cores. The engine used one.

- **Refresh often and incremental wins, by more as the log grows.** With 1 million events and
  one new event per refresh, it took 0.30 ms against 194 ms.
- **Load a large batch before each refresh and DuckDB wins.** At 10,000 new events it was
  faster at every size, by 2.5 to 4.4 times. The crossover is near 1,000 new events with a log
  of 10,000 to 100,000, and higher with 1 million.
- **Memory.** At 1 million events the engine peaked at 124 to 227 MB and DuckDB at 785 to
  848 MB. With a small log and a large batch it is the other way round: 427 MB against 226 MB.
- **Disk.** The engine is bigger: 389 MB against 46 MB at 1 million events. It keeps every event's
  body, two hashes and two indexes.

![Refresh time by batch size at three log sizes](docs/media/refresh.png)

[docs/benchmarks.md](docs/benchmarks.md) has the method, the fairness notes, recovery times,
query latency and growth to 10 million events.

### Tests

Every engine answer is compared with a separate, deliberately simple batch implementation (the
oracle) on random histories full of late, repeated, reordered and corrected events. From one
run of `make test-thorough` on 2026-12-23, 102 of 102 tests passed:

| Property | Coverage in that run |
|---|---|
| Incremental equals batch, on every day, after every event | 3,000 histories, 19,571 events |
| Any arrival order gives byte-identical state | 3,090 histories |
| Redelivery changes nothing | 3,126 histories |
| Past answers never change, for views and for single records | 3,000 histories each |
| Explained contributions sum to the difference exactly | 3,124 histories, 272,560 measures |
| The changed-record list is complete and correct | 3,108 histories |
| Recovery after a crash at any write boundary | 19,496 injected crashes, 3 real SIGKILLs |
| Corrupt or torn checkpoints are ignored | 3,000 generated sets |
| The DuckDB baseline equals the oracle | 3,000 histories |

- **The tests can fail.** `make mutation` plants 21 small bugs in the engine, one at a time. The
  suite fails for all 21.
- **The dashboard is tested in a real browser.** 15 Playwright tests cover the guided demo on
  all three datasets, the correction form, dragging and keyboard control, a phone-sized
  screen, error states, automated accessibility checks in light and dark, and the replay.

## Design trade-offs

| Choice | What it buys | What it costs |
|---|---|---|
| State indexed by a fixed 1,024 day calendar | Any as-of day in microseconds, and state that does not grow with events | About 30 MB of state, and events outside the calendar are refused |
| Re-derive one record on each event | Late, corrected and reordered events need no special case | A record with very many events would be slow |
| Checkpoint and replay for "as known" | History costs no memory | Tens of milliseconds, not microseconds |
| Exact percentiles over whole days, 0 to 255 | Values can be deleted and the answer stays exact | A longer wait reads as "255 or more" |
| Pure Python, standard library only | Every line can be read and explained | About 100 µs per update, and large batches lose to DuckDB |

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

## Not verified

- Power loss or a kernel crash during a SQLite commit. SQLite's durability is trusted. On
  macOS the default sync is `fsync`, not a full flush to the platter.
- Browsers other than Chromium. The browser tests run only there.
- Accessibility beyond automated axe checks and keyboard tests. No screen reader was used.
- Generated property-test histories use a 40 day calendar and at most 14 events. The full
  1,024 day calendar is checked against the oracle only on seeded generator runs.
- Big-endian machines. Checkpoints written on one are refused on the other.
- Docker on Linux or Windows hosts. Only tried on this Mac.
- Benchmarks on any other machine. The refresh benchmark repeats each refresh 5 to 50 times in
  one process. It gives medians and ranges, not confidence intervals.
- Concurrent writers. There is one writer per log by design.
- That the synthetic data resembles real claims, card or order data. The rates and delays
  are invented.

## Run the checks

| Command | What it runs |
|---|---|
| `make lint` | Ruff and strict mypy |
| `make test` | Unit and property tests, fixed seed |
| `make test-thorough` | The same with 3,000 random histories per property |
| `make mutation` | Plants 21 bugs, one at a time, and requires the tests to fail for each |
| `make test-e2e` | Browser tests on the live app and on the replay |
| `make bench-refresh`, `make bench` | The two benchmarks |
| `make record` | Records the replay, video and screenshots again |
| `make reset-demo` | Deletes the demo logs, with any corrections you sent, and seeds them again |

## Documents

- [DESIGN.md](DESIGN.md): the design, with a worked example
- [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md): a guided tour with hard interview questions
- [docs/benchmarks.md](docs/benchmarks.md): methods and full results
- [docs/postmortem.md](docs/postmortem.md): the tests that passed too easily, and a wrong clock
- [docs/adr](docs/adr): six decisions

This repository was called `claims-time-machine` until December 2026, at
`https://github.com/sankrantisrikar/claims-time-machine`. It was renamed because it now covers
payments and orders as well as claims. The history is unchanged, and the Python packages keep
their names.

## License and attribution

No license has been chosen yet, so all rights are reserved for now.

The code, tests and documents were written by Claude (Anthropic's model) working in Claude
Code, directed and reviewed by me. The design choices and the results are mine to defend, and
`docs/WALKTHROUGH.md` is how I prepared to do that. Dashboard type is
[Instrument Sans](https://github.com/Instrument/instrument-sans), under the SIL Open Font
License. Charts use [Observable Plot](https://observablehq.com/plot/), under the ISC license.
