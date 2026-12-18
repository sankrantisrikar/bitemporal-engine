# ADR 5: One neutral engine, three dataset adapters

## Context

The engine began as a claims engine. The same problem (late events, corrections, reversals,
restated numbers) exists for card payments and for e-commerce orders.

## Decision

The engine speaks neutral words: entity, group, `OPEN`, `REJECT`, `CONTEST`, `SETTLE`,
`REVERSE`. A dataset adapter (`src/timemachine/datasets.py`) supplies the business names
for those kinds, the labels of the three views, and the parameters of a seeded generator.
The API translates kind names at the edge. Each dataset has its own log and engine.

## Options rejected

| Option | Why not |
|---|---|
| Pluggable rules per dataset (each adapter supplies its own `events -> atoms` function) | More general, and the engine's `_delta` would allow it. But each rule set needs its own oracle and its own property tests to mean anything. Three unverified rule sets would be worse than one verified one. |
| Three copies of the engine | Three places for every fix. |
| Keep it claims only | The user asked for the other two. |

## Consequences

- "Domain neutral" here means vocabulary and data profile. All three datasets share one
  lifecycle shape. A domain that needs partial settlements or several open states does not
  fit without new rules.
- Some labels are a stretch. "Open aging" for card payments means authorized volume that is
  unsettled or charged back, which is not a standard report.
- All correctness tests run on neutral histories, so they cover all three datasets at once.
