from __future__ import annotations

from conftest import add_reading, reading_payload

from radguard import part_e
from radguard.model import CalcStatus, Classification


def test_48_cells_exact_count_and_ids():
    assert part_e.cell_count() == 48
    ids = [c.id for c in part_e.CELLS]
    expected = (
        [f"NC-T{i}" for i in range(1, 12)]
        + [f"C-T{i}" for i in range(1, 12)]
        + [f"U-T{i}" for i in range(1, 12)]
        + [f"P-T{i}" for i in range(1, 12)]
        + ["P-W1a", "P-W1b", "P-W2", "P-W3"]
    )
    assert ids == expected
    assert len(set(ids)) == 48


def test_every_variant_evaluates_to_its_row():
    seven = set(c.value for c in Classification)
    for cell in part_e.CELLS:
        for variant in cell.variants:
            ctx = part_e.Context(
                validation_ok=variant.validation != "fail",
                selectable=bool(variant.selectable),
                affected=variant.affected,
            )
            out = part_e.evaluate(cell.source, cell.event, ctx)
            assert out.cell_id == cell.id
            if variant.impossible:
                assert out.impossible is True
                assert out.classification == "CombinationImpossible"
                assert out.target is None
                assert out.facts and out.facts[0].startswith(part_e.IMPOSSIBLE)
                continue
            assert out.variant == variant.key, (cell.id, variant.key, out.variant, ctx)
            assert out.classification == variant.classification
            assert out.classification in seven
            assert out.target == variant.target
            assert out.facts == variant.facts


def test_computed_rows_never_contain_bound_input_test():
    for cell in part_e.CELLS:
        if cell.source is CalcStatus.COMPUTED:
            for variant in cell.variants:
                assert all(part_e.BOUND_INPUT not in f for f in variant.facts), cell.id


def test_pending_rows_always_bound_input_test_except_not_applicable():
    for cell in part_e.CELLS:
        if cell.source is CalcStatus.PENDING and cell.event != "T9":
            for variant in cell.variants:
                if variant.impossible:
                    continue
                if variant.key in ("fail",):
                    continue
                if cell.event in ("W2", "W3"):
                    continue
                assert any(part_e.BOUND_INPUT in f for f in variant.facts), cell.id


def test_t11_failure_is_designation_rejected_in_all_sources():
    for cell in part_e.CELLS:
        if cell.event == "T11":
            fail = [v for v in cell.variants if v.validation == "fail"][0]
            assert fail.classification == Classification.DESIGNATION_REJECTED.value


def test_validation_failed_and_calc_rejected_are_exclusive():
    for cell in part_e.CELLS:
        for variant in cell.variants:
            assert not (
                variant.classification == Classification.VALIDATION_FAILED.value
                and variant.facts
                and any(f.startswith(part_e.TRIGGER_REJECTED) for f in variant.facts)
            )


def test_t3_pending_unaffected_is_impossible():
    cell = next(c for c in part_e.CELLS if c.id == "P-T3")
    out = part_e.evaluate(CalcStatus.PENDING, "T3", part_e.Context(selectable=True, affected=False))
    assert out.impossible
    assert "impossible" in out.facts[0]


def test_no_unmatched_contexts_for_declared_combinations():
    # Every context the service can produce must match a row.
    for cell in part_e.CELLS:
        if cell.source is CalcStatus.PENDING and cell.event.startswith("W"):
            out = part_e.evaluate(cell.source, cell.event, part_e.Context(selectable=False))
            assert not out.impossible, cell.id


def test_service_pending_attempt_identity_binds_completion(service):
    rid, scope = add_reading(service, reading_payload(), complete=False)
    attempt = service.world.calcs[scope].attempt_id
    assert attempt
    wrong = service.complete_recalculation(scope, "att-wrong", "W1a", actor="worker", value="0.5")
    assert "calculation.trigger_rejected" in wrong["facts"]
    assert service.world.calcs[scope].status is CalcStatus.PENDING
    ok = service.complete_recalculation(scope, attempt, "W1a", actor="worker", value="0.5")
    assert ok["facts"] == [
        "calculation.bound_input_test",
        "calculation.computed",
        "calculation.recomputed",
    ]
    assert service.world.calcs[scope].status is CalcStatus.COMPUTED


def test_computed_t1_emits_invalidation_and_pending(service):
    rid, scope = add_reading(service, reading_payload())
    result = service.trigger(scope, "T1", actor="rso")
    assert "calculation.invalidated_old_computed_result" in result["facts"]
    assert "calculation.pending_recalculation" in result["facts"]
    assert "calculation.bound_input_test" not in result["facts"]
    assert service.world.calcs[scope].status is CalcStatus.PENDING


def test_not_computed_t3_without_selectable_goes_unavailable(service):
    rid, scope = add_reading(service, reading_payload(evidence={}), complete=False)
    service.set_exclusion(scope, rid, actor="rso", reason="test", excluded=True)
    result = service.trigger(scope, "T3", actor="rso")
    assert "calculation.unavailable" in result["facts"]
    assert service.world.calcs[scope].status is CalcStatus.UNAVAILABLE


def test_audit_facts_equal_atomic_facts_for_a_transition(service):
    rid, scope = add_reading(service, reading_payload())
    before = service.store.last_seq()
    result = service.trigger(scope, "T1", actor="rso")
    rows = service.store.facts(after=before, limit=100)
    assert [r["type"] for r in rows] == result["facts"]
    assert len({r["seq"] for r in rows}) == len(rows)
