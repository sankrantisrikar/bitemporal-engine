# Postmortem: the tests that passed too easily

The brief asked for one real bug that a property test found during the build. That did not
happen. No property test caught a bug in the engine: every engine property passed on its
first run. This document records what did happen instead, because it is the more useful
story. Everything below occurred during this build.

There are two incidents. The first is about the tests. The second is a real bug in the demo
data, found by an ordinary test.

## Incident 1: the property tests could not see some bugs

### What happened

The incremental views were written and the five property tests (order independence,
idempotence, incremental equals batch, past answers never change, determinism) all passed
on the first run, and again at 3,000 generated histories each.

A test suite that has never failed has not shown it can fail. So I wrote
`tools/mutation_check.py`. It makes one small wrong edit to the engine at a time, runs the
suite, and requires a failure.

First run: **11 of 14 mutants killed.** Three deliberate bugs passed every test:

| Mutant | The bug it plants |
|---|---|
| Earliest amend wins | Of two corrections to one event, the older one is used |
| Same-day reverse sorts before pay | A payment and its reversal on one day are applied in the wrong order |
| Every denial counts | A second rejection on a claim is counted as another decision |

### Root cause

The history generator in `tests/strategies.py` drew each event independently: any of three
claims, any of 40 days, any kind. The three bugs need specific collisions:

- two amends aimed at the same event,
- a settle and a reverse on the same claim on the same day,
- two rejections, or a settlement then a rejection, on one claim after its opening.

With up to 12 independent events, those shapes were rare. Fifty examples per property
almost never contained one. The tests were correct. They were looking in the wrong places.

### Fix

1. Half of all days are drawn from the first week, so same-day collisions are common.
2. Three of five events land on one claim, so one claim has a long history.
3. Amends and voids prefer recent events and the targets of earlier amends as targets.
4. The quick profile went from 50 to 100 examples.

Result: 14 of 14.

### It came back twice

**In CI.** The next two pushes failed in GitHub Actions. The mutant "saturation off by one"
survived there and not on my machine. Hypothesis picks different examples on each run, so
whether a rare edge was reached was luck. Two fixes:

- The `quick` and `ci` profiles are now derandomized. Same examples every run.
- The edge has its own test, `test_days_to_settle_saturates_at_the_cap`, with settle days
  14, 15, 16 and 39 against a cap of 16.

**After adding explain-the-change.** I added three mutants with the feature. 15 of 17 were
killed. One survivor was new: explain dropped changes that take effect exactly on the
`as_of` day (`<` in place of `<=`). The property test drew one random day per history, and
that day rarely matched a day on which something happened. The test now checks every day on
which an event falls. The other survivor was the same-day ordering mutant again, by luck of
the draw. It now has a direct test too.

Current state: 17 of 17, and CI runs the mutation check on every push.

### Minimal cases kept as regression tests

| Case | Test |
|---|---|
| Two amends on one event, in three arrival orders | `test_latest_amend_wins_whatever_the_arrival_order` |
| Open, settle, reverse all on day 3, forwards and backwards | `test_same_day_events_follow_the_lifecycle_order` |
| Open on day 0, settle on day 15, cap 16 | `test_days_to_settle_saturates_at_the_cap` |

### What I take from it

- "All properties pass" says little until the same suite has been seen to fail on a planted
  bug.
- Uniform random inputs under-sample the collisions where rules interact. The generator
  needs to be biased toward them on purpose.
- A randomized check in CI needs a fixed seed, or it will fail on someone else's commit.
- The mutation check found no bug in the engine. It found three bugs I could have
  introduced later without any test noticing.

## Incident 2: the demo stamped events with the wrong arrival time

### What happened

The API test `test_explain_adds_up_for_every_metric[claims]` failed on its first run:

```
assert body["events"], ask
AssertionError: {'metric': 'rejection', 'group': 'Bluepeak', 'month': '2025-02'}
```

It asked which events changed February's denial count between the first and the last
system time in the log. The answer was none: 0 of 4 before, 0 of 4 after. The sums matched,
so explain itself was right. The data was wrong.

### Root cause

`seed()` in `timemachine_api/demo.py` ingested the generated stream in batches of 250
events. A batch has one system time, and the code used the arrival time of the batch's last
event. With 600 claims, the first 250 events span January to April. All of them were
stamped April 2. So the log's "first system time" was April 2, and by then February's
decisions were already in.

This was not only a test problem. In the dashboard it would have made events look up to
three months later than they were, and flattened the restatement chart into steps one batch
wide.

### Fix

`seed()` now makes one batch per arrival day. A batch still has one system time, but every
event in it arrived on that day, so the lateness in days is exact.

### What I take from it

The engine was given a wrong clock and faithfully reported wrong history. System time is an
input. Anything that batches events before the log must not batch across the resolution the
reports use.

## What these incidents do not show

They do not show the engine is free of bugs. They show that the bugs I planted are caught,
and that the properties hold on the histories generated. The README lists what is and is
not verified.
