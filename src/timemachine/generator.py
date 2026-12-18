"""Seeded synthetic data for any dataset adapter. Nothing here comes from real data.

Produces entity lifecycles (open, reject, contest, settle, reverse) plus the things that
make this kind of data hard: late arrival, out-of-order arrival, duplicate delivery,
amended amounts and dates, voided events and reversals.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date

from timemachine.datasets import CLAIMS, Dataset
from timemachine.events import Domain, Event, Kind

DAY_US = 86_400_000_000


@dataclass(frozen=True)
class GenConfig:
    domain: Domain
    dataset: Dataset = CLAIMS
    seed: int = 7
    entities: int = 2000
    open_span_days: int = 365
    entity_prefix: str = "E"


@dataclass(frozen=True)
class Arrival:
    """An event and the system time (microseconds since the Unix epoch) it arrives at."""

    system_time: int
    event: Event


class _Builder:
    def __init__(self, rng: random.Random, cfg: GenConfig, entity_id: str, epoch_us: int) -> None:
        self.rng = rng
        self.cfg = cfg
        self.entity_id = entity_id
        self.epoch_us = epoch_us
        self.out: list[Arrival] = []
        self.counter = 0

    def _lag_days(self) -> int:
        """Days between an event happening and the system hearing of it. Heavy tailed."""
        d, roll = self.cfg.dataset, self.rng.random()
        if roll < d.very_late_share:
            return self.rng.randint(21, 75)
        if roll < d.very_late_share + d.late_share:
            return self.rng.randint(3, 20)
        return self.rng.randint(0, 2)

    def emit(
        self,
        kind: Kind,
        day: int,
        *,
        group: str = "",
        amount_cents: int = 0,
        amended_day: int = 0,
        target: str = "",
    ) -> Event | None:
        """Add one event with a random arrival lag. Returns None if it is past the domain."""
        if day >= self.cfg.domain.days:
            return None
        self.counter += 1
        event = Event(
            entity_id=self.entity_id,
            kind=kind,
            valid_day=day,
            group=group,
            amount_cents=amount_cents,
            amended_day=amended_day,
            target=target,
            source_ref=f"{self.entity_id}-{self.counter}",
        )
        arrival_day = day + self._lag_days()
        when = self.epoch_us + arrival_day * DAY_US + self.rng.randrange(DAY_US)
        self.out.append(Arrival(when, event))
        if self.rng.random() < self.cfg.dataset.duplicate_rate:
            again = when + self.rng.randint(1, 10) * DAY_US
            self.out.append(Arrival(again, event))
        return event


def _one_entity(rng: random.Random, cfg: GenConfig, entity_id: str, epoch_us: int) -> list[Arrival]:
    d = cfg.dataset
    b = _Builder(rng, cfg, entity_id, epoch_us)
    group = rng.choices(d.groups, weights=[g.weight for g in d.groups])[0]
    day = rng.randrange(cfg.open_span_days)
    amount = max(100, int(rng.lognormvariate(d.amount_mu, d.amount_sigma)))
    opened = b.emit(Kind.OPEN, day, group=group.name, amount_cents=amount)
    if opened is None:
        return b.out
    if rng.random() < d.amend_open_rate:
        b.emit(
            Kind.AMEND,
            day + rng.randint(1, 30),
            target=opened.event_id,
            amended_day=day,
            group=group.name,
            amount_cents=max(100, int(amount * rng.uniform(0.5, 1.5))),
        )
    if rng.random() < d.undecided_rate:
        return b.out

    seasonal = 0.04 if (day // 30) % 4 == 2 else 0.0
    day += max(1, int(rng.gammavariate(4.0, group.settle_lag_days / 4.0)))
    if rng.random() < group.reject_rate + seasonal:
        reject = b.emit(Kind.REJECT, day)
        if reject is None:
            return b.out
        if rng.random() < d.void_reject_rate:
            b.emit(Kind.VOID, day + rng.randint(1, 20), target=reject.event_id)
        if rng.random() >= d.contest_rate:
            return b.out
        day += rng.randint(1, 20)
        if b.emit(Kind.CONTEST, day) is None or rng.random() >= d.contest_win_rate:
            return b.out
        day += max(1, int(rng.gammavariate(4.0, group.settle_lag_days / 4.0)))

    settle = b.emit(Kind.SETTLE, day)
    if settle is None:
        return b.out
    if rng.random() < d.amend_settle_rate:
        b.emit(
            Kind.AMEND,
            day + rng.randint(1, 15),
            target=settle.event_id,
            amended_day=min(cfg.domain.days - 1, day + rng.randint(1, 5)),
        )
    if rng.random() < d.reverse_rate:
        day += rng.randint(*d.reverse_delay_days)
        if b.emit(Kind.REVERSE, day) is not None and rng.random() < d.resettle_rate:
            b.emit(Kind.SETTLE, day + rng.randint(3, 30))
    return b.out


def generate(cfg: GenConfig) -> list[Arrival]:
    """All arrivals for cfg.entities entities, sorted by arrival time. Same seed, same output."""
    rng = random.Random(cfg.seed)
    epoch_us = (cfg.domain.epoch - date(1970, 1, 1)).days * DAY_US
    out: list[Arrival] = []
    for n in range(cfg.entities):
        out.extend(_one_entity(rng, cfg, f"{cfg.entity_prefix}{n:07d}", epoch_us))
    out.sort(key=lambda a: a.system_time)
    return out


def reorder(arrivals: list[Arrival], seed: int) -> list[Arrival]:
    """The same events in a shuffled order. The arrival times stay sorted."""
    events = [a.event for a in arrivals]
    random.Random(seed).shuffle(events)
    return [Arrival(a.system_time, e) for a, e in zip(arrivals, events, strict=True)]
