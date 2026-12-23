"""Dataset adapters. Each one gives the neutral engine a vocabulary and a data profile.

The engine knows five lifecycle steps: OPEN, REJECT, CONTEST, SETTLE, REVERSE. An adapter
says what those are called in one business domain, what the three views mean there, and
how its synthetic data behaves. The engine code is the same for all of them.

Limit: all adapters share this one lifecycle shape. A domain whose rules do not fit it
needs new rules, not only a new adapter.
"""

from __future__ import annotations

from dataclasses import dataclass

from timemachine.events import Kind
from timemachine.rules import Status


@dataclass(frozen=True)
class GroupProfile:
    name: str
    weight: float
    reject_rate: float
    settle_lag_days: float  # mean days from open to the first decision


@dataclass(frozen=True)
class Dataset:
    key: str
    title: str
    entity_noun: str
    group_noun: str
    kind_names: dict[Kind, str]
    status_names: dict[Status, str]
    rejection_label: str
    settle_label: str
    aging_label: str
    amount_label: str
    groups: tuple[GroupProfile, ...]
    amount_mu: float  # lognormal parameters of the amount in cents
    amount_sigma: float
    undecided_rate: float  # entities that never get a decision in the data
    contest_rate: float  # of rejected entities, how many are contested
    contest_win_rate: float  # of contested entities, how many then settle
    reverse_rate: float  # of settled entities, how many are reversed
    reverse_delay_days: tuple[int, int]
    resettle_rate: float  # of reversed entities, how many settle again
    amend_open_rate: float
    amend_settle_rate: float
    void_reject_rate: float
    late_share: float  # events arriving 3 to 20 days late
    very_late_share: float  # events arriving 21 to 75 days late
    duplicate_rate: float

    def kind_of(self, name: str) -> Kind:
        for kind, label in self.kind_names.items():
            if label == name:
                return kind
        raise KeyError(name)


CLAIMS = Dataset(
    key="claims",
    title="Healthcare claims",
    entity_noun="claim",
    group_noun="payer",
    kind_names={
        Kind.OPEN: "SUBMIT",
        Kind.REJECT: "DENY",
        Kind.CONTEST: "APPEAL",
        Kind.SETTLE: "PAY",
        Kind.REVERSE: "REVERSE",
        Kind.AMEND: "AMEND",
        Kind.VOID: "VOID",
    },
    status_names={
        Status.UNKNOWN: "not known",
        Status.OPEN: "submitted",
        Status.REJECTED: "denied",
        Status.CONTESTED: "appealed",
        Status.SETTLED: "paid",
        Status.REVERSED: "payment reversed",
    },
    rejection_label="Initial denial rate",
    settle_label="Days to payment",
    aging_label="Accounts receivable aging",
    amount_label="Billed amount",
    groups=(
        GroupProfile("Northwind Health", 0.28, 0.07, 18.0),
        GroupProfile("Cedar Mutual", 0.22, 0.11, 27.0),
        GroupProfile("Bluepeak", 0.18, 0.16, 34.0),
        GroupProfile("Harbor Plan", 0.14, 0.09, 22.0),
        GroupProfile("Unity Public", 0.12, 0.21, 46.0),
        GroupProfile("Summit Care", 0.06, 0.13, 30.0),
    ),
    amount_mu=10.3,
    amount_sigma=0.9,
    undecided_rate=0.04,
    contest_rate=0.6,
    contest_win_rate=0.5,
    reverse_rate=0.03,
    reverse_delay_days=(10, 60),
    resettle_rate=0.5,
    amend_open_rate=0.03,
    amend_settle_rate=0.02,
    void_reject_rate=0.05,
    late_share=0.15,
    very_late_share=0.05,
    duplicate_rate=0.02,
)

CARDS = Dataset(
    key="cards",
    title="Card payments",
    entity_noun="payment",
    group_noun="card network",
    kind_names={
        Kind.OPEN: "AUTHORIZE",
        Kind.REJECT: "DECLINE",
        Kind.CONTEST: "RETRY",
        Kind.SETTLE: "SETTLE",
        Kind.REVERSE: "CHARGEBACK",
        Kind.AMEND: "AMEND",
        Kind.VOID: "VOID",
    },
    status_names={
        Status.UNKNOWN: "not known",
        Status.OPEN: "authorized",
        Status.REJECTED: "declined",
        Status.CONTESTED: "retried",
        Status.SETTLED: "settled",
        Status.REVERSED: "charged back",
    },
    rejection_label="Decline rate",
    settle_label="Days to settlement",
    aging_label="Unsettled and charged-back volume aging",
    amount_label="Authorized amount",
    groups=(
        GroupProfile("Aster", 0.40, 0.04, 2.0),
        GroupProfile("Meridian", 0.32, 0.06, 2.5),
        GroupProfile("Kestrel", 0.18, 0.09, 4.0),
        GroupProfile("Local Debit", 0.10, 0.03, 1.5),
    ),
    amount_mu=8.3,
    amount_sigma=1.1,
    undecided_rate=0.01,
    contest_rate=0.7,
    contest_win_rate=0.6,
    reverse_rate=0.02,
    reverse_delay_days=(15, 90),
    resettle_rate=0.3,
    amend_open_rate=0.01,
    amend_settle_rate=0.01,
    void_reject_rate=0.02,
    late_share=0.06,
    very_late_share=0.02,
    duplicate_rate=0.03,
)

ORDERS = Dataset(
    key="orders",
    title="E-commerce orders",
    entity_noun="order",
    group_noun="category",
    kind_names={
        Kind.OPEN: "PLACE",
        Kind.REJECT: "CANCEL",
        Kind.CONTEST: "REINSTATE",
        Kind.SETTLE: "DELIVER",
        Kind.REVERSE: "RETURN",
        Kind.AMEND: "AMEND",
        Kind.VOID: "VOID",
    },
    status_names={
        Status.UNKNOWN: "not known",
        Status.OPEN: "placed",
        Status.REJECTED: "cancelled",
        Status.CONTESTED: "reinstated",
        Status.SETTLED: "delivered",
        Status.REVERSED: "returned",
    },
    rejection_label="Cancellation rate",
    settle_label="Days to delivery",
    aging_label="Undelivered and returned order aging",
    amount_label="Order value",
    groups=(
        GroupProfile("Apparel", 0.34, 0.08, 5.0),
        GroupProfile("Electronics", 0.24, 0.05, 4.0),
        GroupProfile("Home", 0.20, 0.06, 8.0),
        GroupProfile("Grocery", 0.14, 0.03, 2.0),
        GroupProfile("Furniture", 0.08, 0.12, 21.0),
    ),
    amount_mu=8.8,
    amount_sigma=0.8,
    undecided_rate=0.02,
    contest_rate=0.2,
    contest_win_rate=0.7,
    reverse_rate=0.12,
    reverse_delay_days=(3, 45),
    resettle_rate=0.25,
    amend_open_rate=0.04,
    amend_settle_rate=0.02,
    void_reject_rate=0.03,
    late_share=0.10,
    very_late_share=0.06,
    duplicate_rate=0.02,
)

DATASETS = {d.key: d for d in (CLAIMS, CARDS, ORDERS)}
