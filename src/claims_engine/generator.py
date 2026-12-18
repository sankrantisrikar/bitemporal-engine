"""Seeded synthetic claims. Nothing here comes from real data.

Produces claim lifecycles (submit, deny, appeal, pay, reverse) plus the things that make
claims data hard: late arrival, out-of-order arrival, duplicate delivery, amended amounts
and dates, voided events and payment reversals.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date

from claims_engine.events import Domain, Event, Kind

DAY_US = 86_400_000_000


@dataclass(frozen=True)
class Payer:
    name: str
    weight: float
    deny_rate: float
    pay_lag_days: float


PAYERS = (
    Payer("Northwind Health", 0.28, 0.07, 18.0),
    Payer("Cedar Mutual", 0.22, 0.11, 27.0),
    Payer("Bluepeak", 0.18, 0.16, 34.0),
    Payer("Harbor Plan", 0.14, 0.09, 22.0),
    Payer("Unity Public", 0.12, 0.21, 46.0),
    Payer("Summit Care", 0.06, 0.13, 30.0),
)


@dataclass(frozen=True)
class GenConfig:
    domain: Domain
    seed: int = 7
    claims: int = 2000
    submit_span_days: int = 365
    claim_prefix: str = "C"


@dataclass(frozen=True)
class Arrival:
    """An event and the system time (microseconds since the Unix epoch) it arrives at."""

    system_time: int
    event: Event


def _lag_days(rng: random.Random) -> int:
    """Days between an event happening and the system hearing of it. Heavy tailed."""
    roll = rng.random()
    if roll < 0.80:
        return rng.randint(0, 2)
    if roll < 0.95:
        return rng.randint(3, 20)
    return rng.randint(21, 75)


class _ClaimBuilder:
    def __init__(self, rng: random.Random, cfg: GenConfig, claim_id: str, epoch_us: int) -> None:
        self.rng = rng
        self.cfg = cfg
        self.claim_id = claim_id
        self.epoch_us = epoch_us
        self.out: list[Arrival] = []
        self.counter = 0

    def emit(
        self,
        kind: Kind,
        day: int,
        *,
        payer: str = "",
        billed_cents: int = 0,
        amended_day: int = 0,
        target: str = "",
    ) -> Event | None:
        """Add one event with a random arrival lag. Returns None if it is past the domain."""
        if day >= self.cfg.domain.days:
            return None
        self.counter += 1
        event = Event(
            claim_id=self.claim_id,
            kind=kind,
            valid_day=day,
            payer=payer,
            billed_cents=billed_cents,
            amended_day=amended_day,
            target=target,
            source_ref=f"{self.claim_id}-{self.counter}",
        )
        arrival_day = day + _lag_days(self.rng)
        when = self.epoch_us + arrival_day * DAY_US + self.rng.randrange(DAY_US)
        self.out.append(Arrival(when, event))
        if self.rng.random() < 0.02:
            again = when + self.rng.randint(1, 10) * DAY_US
            self.out.append(Arrival(again, event))
        return event


def _one_claim(rng: random.Random, cfg: GenConfig, claim_id: str, epoch_us: int) -> list[Arrival]:
    b = _ClaimBuilder(rng, cfg, claim_id, epoch_us)
    payer = rng.choices(PAYERS, weights=[p.weight for p in PAYERS])[0]
    day = rng.randrange(cfg.submit_span_days)
    billed = int(rng.lognormvariate(10.3, 0.9))
    submit = b.emit(Kind.SUBMIT, day, payer=payer.name, billed_cents=billed)
    if submit is None:
        return b.out
    if rng.random() < 0.03:
        corrected = max(100, int(billed * rng.uniform(0.5, 1.5)))
        b.emit(
            Kind.AMEND,
            day + rng.randint(1, 30),
            target=submit.event_id,
            amended_day=day,
            payer=payer.name,
            billed_cents=corrected,
        )
    if rng.random() < 0.04:
        return b.out  # still waiting for a decision

    seasonal = 0.04 if (day // 30) % 4 == 2 else 0.0
    day += max(1, int(rng.gammavariate(4.0, payer.pay_lag_days / 4.0)))
    if rng.random() < payer.deny_rate + seasonal:
        deny = b.emit(Kind.DENY, day)
        if deny is None:
            return b.out
        if rng.random() < 0.05:
            b.emit(Kind.VOID, day + rng.randint(1, 20), target=deny.event_id)
        if rng.random() >= 0.6:
            return b.out
        day += rng.randint(5, 20)
        if b.emit(Kind.APPEAL, day) is None or rng.random() >= 0.5:
            return b.out
        day += rng.randint(15, 40)

    pay = b.emit(Kind.PAY, day)
    if pay is None:
        return b.out
    if rng.random() < 0.02:
        b.emit(
            Kind.AMEND,
            day + rng.randint(1, 15),
            target=pay.event_id,
            amended_day=min(cfg.domain.days - 1, day + rng.randint(1, 5)),
        )
    if rng.random() < 0.03:
        day += rng.randint(10, 60)
        if b.emit(Kind.REVERSE, day) is not None and rng.random() < 0.5:
            b.emit(Kind.PAY, day + rng.randint(5, 30))
    return b.out


def generate(cfg: GenConfig) -> list[Arrival]:
    """All arrivals for cfg.claims claims, sorted by arrival time. Same seed, same output."""
    rng = random.Random(cfg.seed)
    epoch_us = (cfg.domain.epoch - date(1970, 1, 1)).days * DAY_US
    out: list[Arrival] = []
    for n in range(cfg.claims):
        out.extend(_one_claim(rng, cfg, f"{cfg.claim_prefix}{n:07d}", epoch_us))
    out.sort(key=lambda a: a.system_time)
    return out


def reorder(arrivals: list[Arrival], seed: int) -> list[Arrival]:
    """The same events in a shuffled order. The arrival times stay sorted."""
    events = [a.event for a in arrivals]
    random.Random(seed).shuffle(events)
    return [Arrival(a.system_time, e) for a, e in zip(arrivals, events, strict=True)]
