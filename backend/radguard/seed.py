"""Deterministic demo data for the reference cockpit.

The seed exercises the states the cockpit must render: authoritative reading,
supersession chain, quarantine, competing lineages, excluded/disputed reading,
pending recalculation, notification retry with a recipient mismatch, and an
ingestion anomaly.  It is idempotent: an existing fact log is never modified.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from .model import CalcStatus
from .service import RadGuardService

DEMO = {
    "provider": "DemoDosimetry",
    "jurisdiction": "ME",
    "conversion_version": "conversion-2026.1",
    "dosimeter_serial": "DOS-4471",
}


def _evidence(serial: str = "DOS-4471", doc: str = "seed") -> dict[str, str]:
    return {
        "dosimeter_serial": serial,
        "conversion_version": DEMO["conversion_version"],
        "source_document_hash": f"seed-{doc}",
    }


def _reading(
    *,
    badge: str,
    person: str,
    period: tuple[str, str],
    value: str,
    event: str,
    placement: str = "chest",
    supersedes: str | None = None,
    replaces: dict[str, str] | None = None,
    quantity: str = "Hp(10)",
    serial: str = "DOS-4471",
) -> dict[str, Any]:
    return {
        "badge_id": badge,
        "person_ref": person,
        "quantity": quantity,
        "placement": placement,
        "period_start": period[0],
        "period_end": period[1],
        "value": value,
        "unit": "mSv",
        "provider": DEMO["provider"],
        "provider_event_id": event,
        "source_kind": "docx",
        "supersedes": supersedes,
        "replaces": replaces,
        "evidence": _evidence(serial, event),
    }


def _add(service: RadGuardService, data: dict[str, Any], *, actor: str, complete: bool = True) -> tuple[str, str]:
    result = service.receive_reading(data, actor=actor)
    scope = result["scope"]
    rid = result["reading_id"]
    calc = service.world.calcs.get(scope)
    if complete and calc and calc.status is CalcStatus.PENDING:
        service.complete_recalculation(
            scope, calc.attempt_id, "W1a", actor="recalculation-worker", value=data["value"]
        )
    return rid, scope


def seed_demo(service: RadGuardService) -> None:
    if service.store.last_seq() > 0:
        return
    actor = "rso.seed"

    # --- B-1042: authoritative chain, computed results, notification retry ---
    r1, q1 = _add(
        service,
        _reading(badge="B-1042", person="Dr. A. Kovač", period=("2026-01-01", "2026-03-31"),
                 value="0.42", event="ev-1042-q1"),
        actor=actor,
    )
    r2, _ = _add(
        service,
        _reading(badge="B-1042", person="Dr. A. Kovač", period=("2026-01-01", "2026-03-31"),
                 value="0.51", event="ev-1042-q1-c1", supersedes=r1),
        actor=actor,
    )
    _add(
        service,
        _reading(badge="B-1042", person="Dr. A. Kovač", period=("2026-04-01", "2026-06-30"),
                 value="0.38", event="ev-1042-q2", supersedes=r2),
        actor=actor,
    )
    _add(
        service,
        _reading(badge="B-1042", person="Dr. A. Kovač", period=("2026-07-01", "2026-09-30"),
                 value="0.44", event="ev-1042-q3"),
        actor=actor,
    )

    # Notification: accepted by transport but wrong recipient, then retry.
    service.open_notification(
        parent_id="ntf-B1042-1",
        subject=q1,
        channel="email",
        target="a.kovac@example.org",
        canonical_target="a.kovac@example.org",
        actor=actor,
    )
    n = service.world.notifications["ntf-B1042-1"]
    attempt = next(iter(n.attempts))
    service.record_delivery(
        "ntf-B1042-1", attempt, transport_accepted=True, recipient_matched=False, actor=actor
    )
    service.retry_notification("ntf-B1042-1", actor=actor)
    n = service.world.notifications["ntf-B1042-1"]
    attempt2 = [a for a in n.attempts if a != attempt][0]
    service.record_delivery(
        "ntf-B1042-1", attempt2, transport_accepted=True, recipient_matched=True, actor=actor
    )

    # --- B-2077: competing corrections, intra-lineage ambiguity ---------------
    a1, _ = _add(
        service,
        _reading(badge="B-2077", person="M. Petrović", period=("2026-01-01", "2026-03-31"),
                 value="1.10", event="ev-2077-q1"),
        actor=actor,
    )
    _add(
        service,
        _reading(badge="B-2077", person="M. Petrović", period=("2026-01-01", "2026-03-31"),
                 value="1.20", event="ev-2077-q1-c1", supersedes=a1),
        actor=actor,
        complete=False,
    )
    _add(
        service,
        _reading(badge="B-2077", person="M. Petrović", period=("2026-01-01", "2026-03-31"),
                 value="1.30", event="ev-2077-q1-c2", supersedes=a1),
        actor=actor,
        complete=False,
    )

    # --- B-3311: competing lineages ------------------------------------------
    l1 = "lin-demo-3311-a"
    l2 = "lin-demo-3311-b"
    first = service.receive_reading(
        _reading(badge="B-3311", person="S. Jovanović", period=("2026-04-01", "2026-06-30"),
                 value="0.90", event="ev-3311-q2-a"),
        actor=actor,
        lineage_id=l1,
    )
    scope3311 = first["scope"]
    calc = service.world.calcs.get(scope3311)
    if calc and calc.status is CalcStatus.PENDING:
        service.complete_recalculation(
            scope3311, calc.attempt_id, "W1a", actor="recalculation-worker", value=Decimal("0.90")
        )
    service.receive_reading(
        _reading(badge="B-3311", person="S. Jovanović", period=("2026-04-01", "2026-06-30"),
                 value="1.00", event="ev-3311-q2-b"),
        actor=actor,
        lineage_id=l2,
    )

    # --- B-4500: exclusion + dispute -----------------------------------------
    x1, scope4500 = _add(
        service,
        _reading(badge="B-4500", person="L. Marković", period=("2026-01-01", "2026-03-31"),
                 value="2.40", event="ev-4500-q1", placement="collar"),
        actor=actor,
    )
    service.set_exclusion(scope4500, x1, actor=actor, reason="badge worn outside controlled area", excluded=True)
    service.set_dispute(scope4500, x1, actor=actor, reason="provider correction expected")

    # --- B-5600: pending recalculation --------------------------------------
    _add(
        service,
        _reading(badge="B-5600", person="N. Ilić", period=("2026-07-01", "2026-09-30"),
                 value="0.70", event="ev-5600-q3"),
        actor=actor,
        complete=False,
    )

    service.log_ingestion_event(
        actor=actor,
        event="ingestion.quarantined",
        payload={
            "filename": "provider-export-0926.docx",
            "reason": "missing conversion version",
            "visible": True,
            "provenance_hash": "seed-anomaly",
        },
    )
    service.anchor()
