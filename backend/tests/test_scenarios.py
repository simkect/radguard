from __future__ import annotations

from decimal import Decimal

import pytest
from conftest import add_reading, fact_types, reading_payload

from radguard.model import CalcStatus, Disposition, EdgeSemantics
from radguard.service import DomainError


def _notification(service, scope, parent="ntf-1"):
    service.open_notification(
        parent_id=parent,
        subject=scope,
        channel="email",
        target="a@example.org",
        canonical_target="a@example.org",
        actor="rso",
    )
    return next(iter(service.world.notifications[parent].attempts))


def test_d1_correction_after_dispute(service):
    r1, scope = add_reading(service, reading_payload(event="d1-r1"))
    _notification(service, scope)
    service.set_dispute(scope, r1, actor="rso", reason="provider correction expected")
    before = service.store.last_seq()
    result = service.receive_reading(
        reading_payload(event="d1-r2", value="0.61", supersedes=r1), actor="rso"
    )
    types = fact_types(service, after=before)
    assert "reading.dispute_resolved_by_supersession" in types
    assert "reading.superseded" in types
    assert "forecast.superseded" in types
    assert "notification.invalidated" in types
    assert "calculation.invalidated_old_computed_result" in types
    assert "calculation.pending_recalculation" in types
    assert "calculation.bound_input_test" not in types
    assert service.world.readings[r1].disputed is False
    assert service.world.readings[r1].superseded_historical is True
    assert service.world.scopes[scope].active_reading_id == result["reading_id"]


def test_d2_correction_without_provider_evidence(service):
    payload = reading_payload(event=None)
    before = service.store.last_seq()
    service.receive_reading(payload, actor="rso")
    types = fact_types(service, after=before)
    assert "reading.provider_unidentified" in types
    assert not any(t.startswith("calculation.") for t in types)


def test_d3_excluded_reading_later_corrected(service):
    r1, scope = add_reading(service, reading_payload(event="d3-r1"))
    service.set_exclusion(scope, r1, actor="rso", reason="test", excluded=True)
    before = service.store.last_seq()
    service.receive_reading(
        reading_payload(event="d3-r2", value="0.55", supersedes=r1), actor="rso"
    )
    types = fact_types(service, after=before)
    assert service.world.readings[r1].disposition is Disposition.EXCLUDED
    assert service.world.readings[r1].superseded_historical is True
    assert "calculation.invalidated_old_computed_result" in types
    assert "calculation.pending_recalculation" in types
    assert "calculation.bound_input_test" not in types


def test_d4_two_authenticated_conflicting_corrections_quarantine(service):
    r1, scope = add_reading(service, reading_payload(event="d4-r1"))
    r2, _ = add_reading(
        service, reading_payload(event="d4-r2", value="1.2", supersedes=r1)
    )
    before = service.store.last_seq()
    service.receive_reading(
        reading_payload(event="d4-r3", value="1.3", supersedes=r1), actor="rso"
    )
    types = fact_types(service, after=before)
    lineage = service.world.lineages[service.world.readings[r1].lineage_id]
    assert lineage.quarantine is True
    assert "lineage.quarantine_set" in types
    assert service.world.scopes[scope].active_reading_id is None
    assert "calculation.bound_input_test" not in types
    view = service.scope_view(scope)
    assert view["display_state"] == "quarantine"
    assert view["eligibility"]["eligible"] is False
    assert len(service.world.lineages[lineage.id].candidates()) == 2


def test_d5_rso_exception_second_approver(service):
    # Covered in detail by test_eligibility; here assert the domain action is blocked.
    r1, scope = add_reading(service, reading_payload(event="d5-r1"), complete=False)
    service.validate_rso_exception(r1, actor="rso", basis="provider outage")
    with pytest.raises(DomainError) as exc:
        service.record_consequential_use(
            scope,
            actor="rso",
            use="work_planning",
            snapshot_seq=service.store.max_scope_seq(scope),
            second_approver=False,
        )
    assert exc.value.code == "ineligible"
    blocked = [f for f in service.store.facts(limit=1000) if f["type"] == "reading.consequential_use_blocked"]
    assert blocked


def test_d6_notification_recipient_mismatch_then_retry(service):
    r1, scope = add_reading(service, reading_payload(event="d6-r1"))
    parent = "ntf-d6"
    service.open_notification(
        parent_id=parent, subject=scope, channel="email", target="a@example.org",
        canonical_target="a@example.org", actor="rso",
    )
    first = next(iter(service.world.notifications[parent].attempts))
    service.record_delivery(
        parent, first, transport_accepted=True, recipient_matched=False, actor="rso"
    )
    n = service.world.notifications[parent]
    assert n.aggregate.value == "Escalated"
    service.retry_notification(parent, actor="rso")
    n = service.world.notifications[parent]
    second = [a for a in n.attempts.values() if a.id != first][0]
    assert second.episode == 2
    service.record_delivery(
        parent, second.id, transport_accepted=True, recipient_matched=True, actor="rso"
    )
    n = service.world.notifications[parent]
    assert n.aggregate.value == "Successful"
    assert n.current_success().id == second.id
    # invalidating the only successful attempt exhausts the current episode
    service.invalidate_notification(parent, second.id, reason="contact corrected", actor="rso")
    n = service.world.notifications[parent]
    assert n.aggregate.value == "Exhausted"
    assert n.acknowledged_historically is False
    service.retry_notification(parent, actor="rso")
    n = service.world.notifications[parent]
    assert n.episode == 3
    assert n.aggregate.value == "InProgress"


def test_d7_pending_anchor_does_not_block_eligibility(service):
    rid, scope = add_reading(service, reading_payload(event="d7-r1"))
    anchored_before = service.anchor()
    assert anchored_before is not None
    service.set_dispute(scope, rid, actor="rso", reason="x", resolve=True)
    assert service.store.head()["seq"] > anchored_before["last_seq"]
    # reading remains usable; anchoring is an audit property, not a dose property
    assert service.eligibility(scope).eligible is True


def test_d8_correction_dispute_exclusion_race(service):
    r1, scope = add_reading(service, reading_payload(event="d8-r1"))
    service.set_dispute(scope, r1, actor="rso", reason="race")
    service.set_exclusion(scope, r1, actor="rso", reason="race", excluded=False)
    result = service.receive_reading(
        reading_payload(event="d8-r2", value="0.9", supersedes=r1), actor="rso"
    )
    assert service.world.readings[r1].disputed is False
    assert result["reading_id"] == service.world.scopes[scope].active_reading_id
    calc = service.world.calcs[scope]
    assert calc.status is CalcStatus.PENDING
    # complete binds to the attempt, not to a stale snapshot
    service.complete_recalculation(
        scope, calc.attempt_id, "W1a", actor="worker", value=Decimal("0.9")
    )
    assert service.world.calcs[scope].status is CalcStatus.COMPUTED


def test_d9_retry_after_partial_failure(service):
    rid, scope = add_reading(service, reading_payload(event="d9-r1"), complete=False)
    attempt = service.world.calcs[scope].attempt_id
    result = service.complete_recalculation(scope, attempt, "W3", actor="worker")
    assert "calculation.recalculation_retry" in result["facts"]
    assert service.world.calcs[scope].attempt_id == attempt
    result = service.complete_recalculation(scope, attempt, "W1a", actor="worker", value="0.5")
    assert "calculation.computed" in result["facts"]
    assert service.world.calcs[scope].status is CalcStatus.COMPUTED


def test_d11_competing_lineage_invalidation_and_restoration(service):
    payload = reading_payload(event="d11-a")
    first = service.receive_reading(payload, actor="rso", lineage_id="lin-a")
    scope = first["scope"]
    calc = service.world.calcs[scope]
    service.complete_recalculation(scope, calc.attempt_id, "W1a", actor="worker", value="0.5")
    before = service.store.last_seq()
    service.receive_reading(
        reading_payload(event="d11-b"), actor="rso", lineage_id="lin-b"
    )
    types = fact_types(service, after=before)
    assert "scope.competing_lineages_ambiguous" in types
    assert "reading.invalidated_by_competing_lineage" in types
    assert service.world.scopes[scope].competing is True
    assert service.world.scopes[scope].active_reading_id is None

    result = service.designate(scope, "lin-a", actor="rso", basis="provider designation")
    assert service.world.scopes[scope].competing is False
    assert service.world.scopes[scope].active_reading_id is not None
    assert "designation.selection_only" in result["facts"]
    assert "calculation.pending_recalculation" in result["facts"]


def test_d12_designation_rejections(service):
    # quarantined lineage
    r1, scope = add_reading(service, reading_payload(event="d12-r1"))
    service.receive_reading(reading_payload(event="d12-r2", value="0.7", supersedes=r1), actor="rso")
    service.receive_reading(reading_payload(event="d12-r3", value="0.8", supersedes=r1), actor="rso")
    lineage = service.world.lineages[service.world.readings[r1].lineage_id]
    result = service.designate(scope, lineage.id, actor="rso")
    assert any(f.startswith("designation.rejected") for f in result["facts"])

    # wrong scope for the lineage
    other_scope = service.receive_reading(
        reading_payload(event="d12-other", badge="B-2", period=("2026-04-01", "2026-06-30")),
        actor="rso",
    )["scope"]
    other_reading = service.world.readings[
        service.world.scopes[other_scope].active_reading_id
    ]
    result = service.designate(scope, other_reading.lineage_id, actor="rso")
    assert "designation.rejected_inconsistent_with_current_status" in result["facts"]
    assert service.world.scopes[scope].designated_lineage is None


def test_d13_duplicate_and_collision(service):
    payload = reading_payload(event="d13-1")
    service.receive_reading(payload, actor="rso")
    before = service.store.last_seq()
    service.receive_reading(payload, actor="rso")
    types = fact_types(service, after=before)
    assert "dedup.duplicate_suppressed" in types

    before = service.store.last_seq()
    service.receive_reading(reading_payload(event="d13-1", value="9.9"), actor="rso")
    types = fact_types(service, after=before)
    assert "dedup.collision_detected" in types
    assert "lineage.quarantine_set" in types


def test_d16_inconsistent_designation_rejected(service):
    r1, scope = add_reading(service, reading_payload(event="d16-r1"))
    other = service.receive_reading(
        reading_payload(event="d16-other", badge="B-9", period=("2026-04-01", "2026-06-30")),
        actor="rso",
    )
    other_lineage = service.world.readings[other["reading_id"]].lineage_id
    result = service.designate(scope, other_lineage, actor="rso")
    assert "designation.rejected_inconsistent_with_current_status" in result["facts"]


def test_d17_historical_supersession_does_not_block_selection(service):
    rid, scope = add_reading(service, reading_payload(event="d17-r1"))
    service.world.readings[rid].superseded_historical = True
    assert service.eligibility(scope).eligible


def test_d19_anchor_backlog_reconciles(service):
    add_reading(service, reading_payload(event="d19-r1"))
    first = service.anchor()
    add_reading(service, reading_payload(event="d19-r2", period=("2026-04-01", "2026-06-30")))
    second = service.anchor()
    assert second["first_seq"] == first["last_seq"] + 1
    assert service.store.verify()["ok"]
    assert service.store.verify()["last_anchored_seq"] == second["last_seq"]


def test_notification_projection_survives_replay(service):
    from radguard.service import RadGuardService
    r1, scope = add_reading(service, reading_payload(event="replay-ntf"))
    service.open_notification(
        parent_id="ntf-replay", subject=scope, channel="email",
        target="a@example.org", canonical_target="a@example.org", actor="rso",
    )
    attempt = next(iter(service.world.notifications["ntf-replay"].attempts))
    service.record_delivery(
        "ntf-replay", attempt, transport_accepted=True, recipient_matched=True, actor="rso"
    )
    fresh = RadGuardService(service.store, service.world.config)
    assert "ntf-replay" in fresh.world.notifications
    assert fresh.world.notifications["ntf-replay"].aggregate.value == "Successful"


def test_d20_semantics_change_is_recorded(service):
    rid, scope = add_reading(service, reading_payload(event="d20-r1"))
    result = service.change_semantics(scope, EdgeSemantics.MULTI_PREDECESSOR, actor="rso")
    assert "provider.semantics_changed" in result["facts"]
    assert service.world.lineages[service.world.readings[rid].lineage_id].semantics is EdgeSemantics.MULTI_PREDECESSOR
    result = service.change_semantics(scope, EdgeSemantics.SINGLE_PREDECESSOR, actor="rso")
    assert "provider.semantics_changed" in result["facts"]
