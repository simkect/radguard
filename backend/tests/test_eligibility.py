from __future__ import annotations

import pytest

from conftest import add_reading, reading_payload

from radguard.model import Disposition, Validity


def test_display_eligible(service):
    rid, scope = add_reading(service, reading_payload())
    result = service.eligibility(scope)
    assert result.eligible, result.failed_condition
    assert all(result.checks.values())


def test_consequential_requires_read_barrier_snapshot(service):
    rid, scope = add_reading(service, reading_payload())
    snapshot = service.store.max_scope_seq(scope)
    result = service.eligibility(
        scope,
        purpose="consequential",
        use="work_planning",
        snapshot_seq=snapshot,
        rso_reviewed=True,
        decision_maker="rso",
    )
    assert result.eligible, result.failed_condition

    no_snapshot = service.eligibility(
        scope,
        purpose="consequential",
        use="work_planning",
        rso_reviewed=True,
        decision_maker="rso",
    )
    assert not no_snapshot.eligible
    assert no_snapshot.failed_condition == "read_barrier"


def test_stale_snapshot_fails_closed(service):
    rid, scope = add_reading(service, reading_payload())
    result = service.eligibility(
        scope,
        purpose="consequential",
        use="work_planning",
        snapshot_seq=1,
        rso_reviewed=True,
        decision_maker="rso",
    )
    assert not result.eligible
    assert result.failed_condition == "read_barrier"


def test_break_glass_cannot_satisfy_consequential_gate(service):
    rid, scope = add_reading(service, reading_payload())
    snapshot = service.store.max_scope_seq(scope)
    result = service.eligibility(
        scope,
        purpose="consequential",
        use="work_planning",
        snapshot_seq=snapshot,
        rso_reviewed=True,
        break_glass=True,
        decision_maker="rso",
    )
    assert not result.eligible
    assert result.failed_condition == "consequential_policy"


def test_exclusion_dispute_quarantine_each_block(service):
    rid, scope = add_reading(service, reading_payload())
    reading = service.world.readings[rid]
    reading.disposition = Disposition.EXCLUDED
    assert service.eligibility(scope).failed_condition == "disposition_active"
    reading.disposition = Disposition.ACTIVE

    reading.disputed = True
    assert service.eligibility(scope).failed_condition == "not_disputed"
    reading.disputed = False

    lineage = service.world.lineages[reading.lineage_id]
    lineage.quarantine = True
    assert service.eligibility(scope).failed_condition == "not_quarantined"
    lineage.quarantine = False


def test_historical_supersession_flag_does_not_block_current_candidate(service):
    rid, scope = add_reading(service, reading_payload())
    reading = service.world.readings[rid]
    reading.superseded_historical = True  # annotation only (DR-02)
    assert service.eligibility(scope).eligible


def test_competing_lineages_block(service):
    rid, scope = add_reading(service, reading_payload())
    service.world.scopes[scope].competing = True
    result = service.eligibility(scope)
    assert not result.eligible
    assert result.failed_condition == "no_competing_lineages"


def test_rso_exception_requires_second_approver(service):
    rid, scope = add_reading(service, reading_payload(), complete=False)
    service.validate_rso_exception(rid, actor="rso", basis="provider outage")
    snapshot = service.store.max_scope_seq(scope)
    without = service.eligibility(
        scope,
        purpose="consequential",
        use="work_planning",
        snapshot_seq=snapshot,
        rso_reviewed=True,
        decision_maker="rso",
    )
    assert not without.eligible
    assert without.failed_condition == "consequential_policy"
    with_second = service.eligibility(
        scope,
        purpose="consequential",
        use="work_planning",
        snapshot_seq=snapshot,
        rso_reviewed=True,
        second_approver=True,
        decision_maker="rso",
    )
    assert with_second.eligible
    assert with_second.snapshot["validity"] == Validity.VALIDATED_RSO_EXCEPTION.value


def test_snapshot_ahead_of_head_is_rejected(service):
    rid, scope = add_reading(service, reading_payload())
    with pytest.raises(Exception) as exc:
        service.record_consequential_use(
            scope,
            actor="rso",
            use="work_planning",
            snapshot_seq=10**9,
        )
    assert exc.value.code == "invalid_snapshot"


def test_limit_comparison_never_calls_it_allowance(service):
    rid, scope = add_reading(service, reading_payload(value="0.5"))
    view = service.scope_view(scope)
    label = view["comparison"]["label"]
    assert "19.50" in label
    assert "(below)" in label
    assert "allowance" not in label.lower()
    assert "comparison with" in label.lower()
