"""The event model.

An event is an immutable fact reported by a source system. Its identity is a hash of its
content, so delivering the same event twice can always be detected.
"""

from __future__ import annotations

import enum
import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, timedelta


class Kind(enum.Enum):
    OPEN = "OPEN"
    REJECT = "REJECT"
    CONTEST = "CONTEST"
    SETTLE = "SETTLE"
    REVERSE = "REVERSE"
    AMEND = "AMEND"
    VOID = "VOID"


BUSINESS_KINDS = frozenset({Kind.OPEN, Kind.REJECT, Kind.CONTEST, Kind.SETTLE, Kind.REVERSE})


class InvalidEvent(ValueError):
    """The event breaks a rule that can be checked without any other event."""


@dataclass(frozen=True)
class Domain:
    """The bounded calendar. Valid time is a day number in [0, days) counted from epoch."""

    epoch: date
    days: int = 1024
    dts_cap: int = 256

    def __post_init__(self) -> None:
        if self.days < 1 or self.dts_cap < 1:
            raise ValueError("days and dts_cap must be positive")

    def month_of(self, day: int) -> int:
        """Month number (year * 12 + month - 1) of a day in the domain. O(1)."""
        d = self.epoch + timedelta(days=day)
        return d.year * 12 + d.month - 1

    def day_of(self, d: date) -> int:
        return (d - self.epoch).days

    def date_of(self, day: int) -> date:
        return self.epoch + timedelta(days=day)


def month_label(month: int) -> str:
    return f"{month // 12:04d}-{month % 12 + 1:02d}"


def parse_month(label: str) -> int:
    year, month = label.split("-")
    return int(year) * 12 + int(month) - 1


@dataclass(frozen=True)
class Event:
    """One reported fact.

    valid_day: the day the fact became true. For AMEND and VOID, the day the source issued
        the correction.
    group, amount_cents: set on OPEN. On AMEND they are the replacement values.
    amended_day: AMEND only. The replacement valid_day for the target.
    target: AMEND and VOID only. The event_id being corrected.
    source_ref: a nonce from the source. It separates two real events that look the same.
    """

    entity_id: str
    kind: Kind
    valid_day: int
    group: str = ""
    amount_cents: int = 0
    amended_day: int = 0
    target: str = ""
    source_ref: str = ""
    body: bytes = field(init=False, repr=False, compare=False)
    event_id: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        body = json.dumps(
            {
                "amended_day": self.amended_day,
                "amount_cents": self.amount_cents,
                "entity_id": self.entity_id,
                "kind": self.kind.value,
                "group": self.group,
                "source_ref": self.source_ref,
                "target": self.target,
                "valid_day": self.valid_day,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        object.__setattr__(self, "body", body)
        object.__setattr__(self, "event_id", hashlib.sha256(body).hexdigest())

    @staticmethod
    def from_body(body: bytes) -> Event:
        raw = json.loads(body)
        return Event(
            entity_id=raw["entity_id"],
            kind=Kind(raw["kind"]),
            valid_day=raw["valid_day"],
            group=raw["group"],
            amount_cents=raw["amount_cents"],
            amended_day=raw["amended_day"],
            target=raw["target"],
            source_ref=raw["source_ref"],
        )


def validate(event: Event, domain: Domain) -> None:
    """Reject an event that could never be applied. O(1)."""
    if not event.entity_id:
        raise InvalidEvent("entity_id is empty")
    if not 0 <= event.valid_day < domain.days:
        raise InvalidEvent(f"valid_day {event.valid_day} is outside [0, {domain.days})")
    if event.amount_cents < 0:
        raise InvalidEvent("amount_cents is negative")
    if event.kind is Kind.OPEN and not event.group:
        raise InvalidEvent("OPEN needs a group")
    if event.kind in (Kind.AMEND, Kind.VOID) and not event.target:
        raise InvalidEvent(f"{event.kind.value} needs a target")
    if event.kind is Kind.AMEND and not 0 <= event.amended_day < domain.days:
        raise InvalidEvent(f"amended_day {event.amended_day} is outside [0, {domain.days})")
