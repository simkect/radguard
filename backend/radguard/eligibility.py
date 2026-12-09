"""Eligibility predicate (§8.4) and derived display state.

Eligibility is evaluated **at the moment of use**, never stored as truth.  The
result is an immutable snapshot that can be written to the audit chain (§8.5).
The twelve checks are ordered so the first failing check is the one shown to
the user; the full check map is always returned so the cockpit can explain
absence instead of hiding it (H-11).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from .model import (
    CalcState,
    CalcStatus,
    Config,
    Disposition,
    Eligibility,
    Lineage,
    Reading,
    Scope,
    Validity,
    utcnow,
)


@dataclass(frozen=True)
class UseContext:
    purpose: str = "display"           # display | consequential | forecast
    use: str = "display"
    snapshot_seq: int | None = None
    required_seq: int | None = None
    rso_reviewed: bool = False
    second_approver: bool = False
    break_glass: bool = False
    decision_maker: str | None = None
    eligibility_snapshot_id: str | None = None


def _commensurate(reading: Reading, config: Config) -> bool:
    if reading.dose.quantity != config.quantity:
        return False
    if not reading.dose.unit:
        return False
    if reading.placement not in ("chest", "abdomen", "wrist", "finger", "eye", "collar", "other", "internal"):
        return False
    return reading.evidence.get("conversion_version") is not None


def evaluate_eligibility(
    *,
    reading: Reading,
    lineage: Lineage,
    scope: Scope,
    config: Config,
    candidates: list[str],
    selectable_id: str | None,
    calc: CalcState | None,
    use: UseContext | None = None,
    now: datetime | None = None,
) -> Eligibility:
    use = use or UseContext()
    now = now or utcnow()

    checks: dict[str, bool] = {}
    checks["selectable_active"] = selectable_id == reading.id
    checks["validity"] = reading.validity in (
        Validity.VALIDATED_PROVIDER,
        Validity.VALIDATED_RSO_EXCEPTION,
    )
    checks["disposition_active"] = reading.disposition is Disposition.ACTIVE
    checks["not_disputed"] = not reading.disputed
    checks["not_currently_superseded"] = not lineage.is_currently_superseded(reading.id)
    checks["not_quarantined"] = not lineage.quarantine
    checks["reconstruction_committed"] = reading.reconstruction_committed
    checks["no_competing_lineages"] = not scope.competing
    checks["commensurate"] = _commensurate(reading, config)
    checks["older_reading_restriction"] = reading.id in candidates

    if use.purpose == "consequential":
        policy_ok = (
            use.use in config.p22_uses
            and not use.break_glass
            and use.rso_reviewed
            and bool(use.decision_maker)
        )
        if reading.validity is Validity.VALIDATED_RSO_EXCEPTION:
            policy_ok = policy_ok and use.second_approver and config.rso_exception_permitted
        checks["consequential_policy"] = policy_ok
    elif use.purpose == "forecast":
        checks["forecast_governance"] = config.forecasts_enabled
    else:
        checks["consequential_policy"] = True

    read_barrier_ok = True
    if use.purpose == "consequential" and use.snapshot_seq is None:
        read_barrier_ok = False  # fail closed: no snapshot, no consequential use
    elif use.snapshot_seq is not None and use.required_seq is not None:
        read_barrier_ok = use.snapshot_seq >= use.required_seq
    checks["read_barrier"] = read_barrier_ok

    failed = next((k for k, ok in checks.items() if not ok), None)
    snapshot: dict[str, Any] = {
        "reading_id": reading.id,
        "lineage_id": lineage.id,
        "scope_key": scope.key,
        "use": use.use,
        "purpose": use.purpose,
        "quantity": reading.dose.quantity,
        "placement": reading.placement,
        "period": {"start": reading.period_start, "end": reading.period_end},
        "config_version": config.config_version,
        "jurisdiction": config.jurisdiction,
        "validity": reading.validity.value,
        "disposition": reading.disposition.value,
        "disputed": reading.disputed,
        "quarantine": lineage.quarantine,
        "competing_lineages": scope.competing,
        "graph_version": lineage.reconstruction_version,
        "graph_candidates": candidates,
        "selectable": selectable_id,
        "calc_status": calc.status.value if calc else CalcStatus.NOT_COMPUTED.value,
        "calc_attempt_id": calc.attempt_id if calc else None,
        "snapshot_seq": use.snapshot_seq,
        "required_seq": use.required_seq,
        "decision_maker": use.decision_maker,
        "rso_reviewed": use.rso_reviewed,
        "second_approver": use.second_approver,
        "break_glass": use.break_glass,
        "evaluated_at": now.isoformat(),
        "checks": checks,
        "result": "eligible" if failed is None else f"ineligible: {failed}",
    }
    return Eligibility(
        eligible=failed is None,
        failed_condition=failed,
        checks=checks,
        snapshot=snapshot,
    )


def display_state(reading: Reading, lineage: Lineage, scope: Scope) -> str:
    """Derived, never stored (DR-01).  The UI shows this label plus raw flags."""
    if reading.disposition is Disposition.EXCLUDED:
        return "excluded"
    if reading.disputed:
        return "disputed"
    if lineage.quarantine:
        return "quarantine"
    if scope.competing:
        return "scope_ambiguous"
    if lineage.is_currently_superseded(reading.id):
        return "superseded_current"
    if reading.superseded_historical:
        return "validated_historical_superseded"
    if reading.validity is Validity.PROVISIONAL:
        return "provisional"
    if reading.validity is Validity.INCOMPLETE:
        return "incomplete"
    if reading.validity is Validity.VALIDATED_RSO_EXCEPTION:
        return "validated_rso_exception"
    return "authoritative"


def limit_comparison(
    reading: Reading | None,
    config: Config,
    *,
    eligible: bool,
    reason: str | None = None,
) -> dict[str, Any]:
    """§3.4 signed comparison: ``limit - active eligible dose``."""
    if config.limit_mSv is None:
        return {
            "available": False,
            "label": "unavailable — no deployment-approved limit",
            "classification": "unavailable",
        }
    if reading is None or not eligible:
        return {
            "available": False,
            "label": f"unavailable — {reason or 'no eligible active reading'}",
            "classification": "unavailable",
        }
    comparison: Decimal = config.limit_mSv - reading.dose.value_mSv
    if comparison > 0:
        sign = "below"
    elif comparison == 0:
        sign = "at"
    else:
        sign = "above"
    places = config.display_places
    label = (
        f"Comparison with {config.limit_name} ({config.jurisdiction}, version "
        f"{config.limit_version}): {comparison.quantize(Decimal(1).scaleb(-places))} "
        f"mSv ({sign})"
    )
    return {
        "available": True,
        "value": str(comparison),
        "sign": sign,
        "label": label,
        "classification": "regulatory_limit",
        "unit": "mSv",
        "precision_places": places,
    }
