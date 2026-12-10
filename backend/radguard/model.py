"""Core domain types for RadGuard AI.

Design note (DR-01): the specification's §8.1 table conflates five orthogonal
dimensions.  The implementation keeps them separate and derives a display label.
Nothing in this module mutates state; all state lives in ``World`` projections
that are rebuilt from immutable facts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from enum import Enum
from typing import Any


def utcnow() -> datetime:
    return datetime.now(UTC)


class Validity(str, Enum):
    PROVISIONAL = "provisional"
    VALIDATED_PROVIDER = "validated_provider"
    VALIDATED_RSO_EXCEPTION = "validated_rso_exception"
    INCOMPLETE = "incomplete"


class Disposition(str, Enum):
    ACTIVE = "active"
    EXCLUDED = "excluded"


class EdgeSemantics(str, Enum):
    """P-02 selects exactly one semantics per provider feed/version."""

    SINGLE_PREDECESSOR = "single_predecessor"  # out-degree <= 1
    MULTI_PREDECESSOR = "multi_predecessor"    # out-degree unbounded, DAG


class CalcStatus(str, Enum):
    NOT_COMPUTED = "NotComputed"
    COMPUTED = "Computed"
    UNAVAILABLE = "Unavailable"
    PENDING = "PendingRecalculation"


class Classification(str, Enum):
    NOT_APPLICABLE = "NotApplicable"
    VALIDATION_FAILED = "ValidationFailed"
    DESIGNATION_REJECTED = "DesignationRejected"
    CALC_REJECTED = "CalcRejected"
    CALC_ACCEPTED = "CalcAccepted"
    CALC_ACCEPTED_NO_CHANGE = "CalcAcceptedNoChange"
    CALC_FAILED_RECALCULATION = "CalcFailedRecalculation"


CLASSIFICATIONS = tuple(c.value for c in Classification)


class Trigger(str, Enum):
    T1 = "T1"
    T2 = "T2"
    T3 = "T3"
    T4 = "T4"
    T5 = "T5"
    T6 = "T6"
    T7 = "T7"
    T8 = "T8"
    T9 = "T9"
    T10 = "T10"
    T11 = "T11"


class WorkerEvent(str, Enum):
    W1A = "W1a"
    W1B = "W1b"
    W2 = "W2"
    W3 = "W3"


class NotificationStatus(str, Enum):
    IN_PROGRESS = "InProgress"
    SUCCESSFUL = "Successful"
    ESCALATED = "Escalated"
    EXHAUSTED = "Exhausted"


class Role(str, Enum):
    PHYSICIAN = "physician"
    RSO = "rso"
    AUDITOR = "auditor"
    ADMIN = "admin"
    SERVICE = "service"


# ---------------------------------------------------------------------------
# Dose values: Decimal internally, rounded only at the display boundary (3.4).
# ---------------------------------------------------------------------------

QUANTITY_UNITS = {
    "Hp(10)": "mSv",
    "Hp(0.07)": "mSv",
    "Hp(3)": "mSv",
    "effective_dose": "mSv",
    "collective_dose": "man-mSv",
}


@dataclass(frozen=True)
class Dose:
    value_mSv: Decimal
    quantity: str
    unit: str

    def __post_init__(self) -> None:
        if self.quantity not in QUANTITY_UNITS:
            raise ValueError(f"unsupported dose quantity: {self.quantity}")
        if self.unit != QUANTITY_UNITS[self.quantity]:
            raise ValueError(
                f"unit {self.unit!r} is not commensurate with {self.quantity!r}"
            )

    def display(self, places: int = 2) -> str:
        q = Decimal(1).scaleb(-places)
        return str(self.value_mSv.quantize(q, rounding=ROUND_HALF_EVEN))

    def json(self) -> dict[str, Any]:
        return {"value": str(self.value_mSv), "quantity": self.quantity, "unit": self.unit}


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


@dataclass
class Reading:
    id: str
    lineage_id: str
    scope_key: str
    badge_id: str
    person_ref: str
    dose: Dose
    placement: str
    period_start: str
    period_end: str
    provider: str | None
    provider_event_id: str | None
    source_kind: str                       # docx | epd | provider_api | manual
    received_at: str
    validity: Validity = Validity.PROVISIONAL
    disposition: Disposition = Disposition.ACTIVE
    disputed: bool = False
    superseded_historical: bool = False     # annotation only; see DR-02
    reconstruction_committed: bool = False
    supersedes: str | None = None           # provider edge successor -> this
    replaces: dict[str, str] | None = None  # {"old": "C1", "new": "C2"} for B
    correction_of: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    incomplete_reasons: list[str] = field(default_factory=list)
    version: int = 0

    @property
    def eligible_validity(self) -> bool:
        return self.validity in (
            Validity.VALIDATED_PROVIDER,
            Validity.VALIDATED_RSO_EXCEPTION,
        )

    def json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "lineage_id": self.lineage_id,
            "scope_key": self.scope_key,
            "badge_id": self.badge_id,
            "person_ref": self.person_ref,
            "dose": self.dose.json(),
            "placement": self.placement,
            "period": {"start": self.period_start, "end": self.period_end},
            "provider": self.provider,
            "provider_event_id": self.provider_event_id,
            "source_kind": self.source_kind,
            "received_at": self.received_at,
            "validity": self.validity.value,
            "disposition": self.disposition.value,
            "disputed": self.disputed,
            "superseded_historical": self.superseded_historical,
            "reconstruction_committed": self.reconstruction_committed,
            "supersedes": self.supersedes,
            "replaces": self.replaces,
            "evidence": self.evidence,
            "incomplete_reasons": self.incomplete_reasons,
            "version": self.version,
        }


@dataclass
class Lineage:
    id: str
    scope_key: str
    badge_id: str
    quantity: str
    placement: str
    period_start: str
    period_end: str
    semantics: EdgeSemantics = EdgeSemantics.SINGLE_PREDECESSOR
    current_edges: set[tuple[str, str]] = field(default_factory=set)  # (succ, pred)
    historical_edges: set[tuple[str, str]] = field(default_factory=set)
    quarantine: bool = False
    quarantine_reason: str | None = None
    ordering_choice: str | None = None
    reconstruction_version: int = 0
    joined_into: str | None = None
    readings: list[str] = field(default_factory=list)

    def successors_of(self, node: str) -> list[str]:
        """Nodes that supersede ``node`` (incoming edges)."""
        return sorted(s for (s, p) in self.current_edges if p == node)

    def predecessors_of(self, node: str) -> list[str]:
        """Nodes that ``node`` supersedes (outgoing edges)."""
        return sorted(p for (s, p) in self.current_edges if s == node)

    def is_currently_superseded(self, node: str) -> bool:
        return any(p == node for (_s, p) in self.current_edges)

    def candidates(self) -> list[str]:
        """Structural tips: indegree 0 under A -> B meaning A supersedes B."""
        nodes = set()
        for s, p in self.current_edges:
            nodes.add(s)
            nodes.add(p)
        nodes.update(self.readings)
        return sorted(n for n in nodes if not self.is_currently_superseded(n))

    def json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scope_key": self.scope_key,
            "semantics": self.semantics.value,
            "edges": [list(e) for e in sorted(self.current_edges)],
            "historical_edges": [list(e) for e in sorted(self.historical_edges)],
            "quarantine": self.quarantine,
            "quarantine_reason": self.quarantine_reason,
            "ordering_choice": self.ordering_choice,
            "reconstruction_version": self.reconstruction_version,
            "readings": self.readings,
        }


@dataclass
class Scope:
    key: str
    lineage_ids: list[str] = field(default_factory=list)
    designated_lineage: str | None = None
    competing: bool = False
    fence: int = 0
    active_reading_id: str | None = None
    selection_reason: str | None = None
    last_seq: int = 0

    def json(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "lineage_ids": self.lineage_ids,
            "designated_lineage": self.designated_lineage,
            "competing": self.competing,
            "fence": self.fence,
            "active_reading_id": self.active_reading_id,
            "selection_reason": self.selection_reason,
        }


@dataclass
class CalcState:
    status: CalcStatus = CalcStatus.NOT_COMPUTED
    reading_id: str | None = None
    attempt_id: str | None = None
    reason: str | None = None
    value: Decimal | None = None
    updated_seq: int = 0
    bound_inputs: dict[str, Any] = field(default_factory=dict)
    computed_at: str | None = None
    config_version: str | None = None

    def json(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "reading_id": self.reading_id,
            "attempt_id": self.attempt_id,
            "reason": self.reason,
            "value": str(self.value) if self.value is not None else None,
            "bound_inputs": self.bound_inputs,
            "computed_at": self.computed_at,
            "config_version": self.config_version,
        }


@dataclass
class Eligibility:
    eligible: bool
    failed_condition: str | None
    checks: dict[str, bool]
    snapshot: dict[str, Any]

    def json(self) -> dict[str, Any]:
        return {
            "eligible": self.eligible,
            "failed_condition": self.failed_condition,
            "checks": self.checks,
            "snapshot": self.snapshot,
        }


@dataclass
class Config:
    """Deployment configuration record (Part 5), only the fields the kernel uses."""

    tenant: str = "demo"
    jurisdiction: str = "UNSET"
    config_version: str = "cfg-0"
    quantity: str = "Hp(10)"
    limit_mSv: Decimal | None = None
    limit_name: str = "annual effective dose limit"
    limit_version: str = "0"
    career_limit_mSv: Decimal | None = None
    career_limit_name: str = "career effective dose limit"
    career_limit_version: str = "0"
    provider: str = "UNSET"
    semantics: EdgeSemantics = EdgeSemantics.SINGLE_PREDECESSOR
    rso_exception_permitted: bool = False
    forecasts_enabled: bool = False
    validation_study: bool = False
    period_start: str = ""
    period_end: str = ""
    display_places: int = 2
    k_anonymity: int = 11
    p22_uses: tuple[str, ...] = ("consequential",)
    p27_stale_seconds: int = 86400

    def json(self) -> dict[str, Any]:
        return {
            "tenant": self.tenant,
            "jurisdiction": self.jurisdiction,
            "config_version": self.config_version,
            "quantity": self.quantity,
            "limit": {
                "value": str(self.limit_mSv) if self.limit_mSv is not None else None,
                "name": self.limit_name,
                "version": self.limit_version,
                "unit": QUANTITY_UNITS.get(self.quantity, "mSv"),
            },
            "career_limit": {
                "value": str(self.career_limit_mSv) if self.career_limit_mSv is not None else None,
                "name": self.career_limit_name,
                "version": self.career_limit_version,
                "unit": QUANTITY_UNITS.get(self.quantity, "mSv"),
            },
            "provider": self.provider,
            "semantics": self.semantics.value,
            "rso_exception_permitted": self.rso_exception_permitted,
            "forecasts_enabled": self.forecasts_enabled,
            "validation_study": self.validation_study,
            "display_places": self.display_places,
            "p22_uses": list(self.p22_uses),
        }


@dataclass
class Attempt:
    id: str
    episode: int
    channel: str
    target: str
    canonical_target: str
    opened_seq: int = 0
    transport: str | None = None      # accepted | rejected | None
    recipient_match: bool | None = None
    invalidated: bool = False
    invalidated_reason: str | None = None
    closed: str | None = None         # success | failure | None
    acknowledged: bool = False
    ack_seq: int | None = None

    def json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "episode": self.episode,
            "channel": self.channel,
            "target": self.target,
            "transport": self.transport,
            "recipient_match": self.recipient_match,
            "invalidated": self.invalidated,
            "invalidated_reason": self.invalidated_reason,
            "closed": self.closed,
            "acknowledged": self.acknowledged,
        }


@dataclass
class Notification:
    parent_id: str
    subject: str
    attempts: dict[str, Attempt] = field(default_factory=dict)
    episode: int = 1
    opened_episodes: list[int] = field(default_factory=lambda: [1])
    exhausted_episodes: list[int] = field(default_factory=list)
    aggregate: NotificationStatus = NotificationStatus.IN_PROGRESS
    acknowledged_historically: bool = False
    reason: str | None = None

    def current_success(self) -> Attempt | None:
        for a in self.attempts.values():
            if (
                a.transport == "accepted"
                and a.recipient_match is True
                and not a.invalidated
                and a.closed == "success"
            ):
                return a
        return None

    def recompute(self) -> NotificationStatus:
        if self.current_success() is not None:
            return NotificationStatus.SUCCESSFUL
        open_attempts = [a for a in self.attempts.values() if not a.invalidated and a.closed is None]
        invalidated_all = bool(self.attempts) and all(a.invalidated for a in self.attempts.values())
        if open_attempts:
            return NotificationStatus.ESCALATED if self.exhausted_episodes else NotificationStatus.IN_PROGRESS
        if invalidated_all or self.exhausted_episodes:
            return NotificationStatus.EXHAUSTED
        if self.attempts:
            return NotificationStatus.EXHAUSTED
        return NotificationStatus.IN_PROGRESS

    def json(self) -> dict[str, Any]:
        return {
            "parent_id": self.parent_id,
            "subject": self.subject,
            "episode": self.episode,
            "opened_episodes": self.opened_episodes,
            "exhausted_episodes": self.exhausted_episodes,
            "aggregate": self.aggregate.value,
            "acknowledged_historically": self.acknowledged_historically,
            "attempts": [a.json() for a in sorted(self.attempts.values(), key=lambda x: x.opened_seq)],
        }
