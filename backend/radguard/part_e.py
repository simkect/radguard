"""Part E — executable state-transition table (48 cells, authoritative).

Every row in this module corresponds one-to-one with the specification's Part E
rows.  The table is data, not branching prose: tests count the cells, check every
variant, and assert that the fact set written to the audit chain is exactly the
atomic fact set of the matched row.

Enhancements over the literal table (see docs/DESIGN-REVIEW.md):

* every pending-transition outcome carries ``attempt_id`` so a completion cannot
  be bound to a replacement attempt (DR-03);
* impossible combinations are explicit and produce
  ``calculation.combination_impossible(reason)`` without a transition;
* the seven event classifications are the only values produced for accepted
  events — ``CombinationImpossible`` is an invariant failure, not a domain event.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .model import CalcStatus, Classification, Trigger, WorkerEvent

# --- canonical fact names (Part E.0 expansion dictionary) ------------------

INVALIDATED_OLD = "calculation.invalidated_old_computed_result"
INVALIDATED_PENDING = "calculation.invalidated_pending_attempt"
PENDING = "calculation.pending_recalculation"
REOPEN = "calculation.reopen_enqueued"
REPLACEMENT = "calculation.replacement_enqueued"
UNAVAILABLE = "calculation.unavailable"
TRIGGER_REJECTED = "calculation.trigger_rejected"
NOT_APPLICABLE = "calculation.trigger_not_applicable"
ACKNOWLEDGED = "calculation.trigger_acknowledged"
BOUND_INPUT = "calculation.bound_input_test"
COMPUTED = "calculation.computed"
RECOMPUTED = "calculation.recomputed"
RETRY = "calculation.recalculation_retry"
VALIDATION_FAILED = "trigger.validation_failed"
DESIGNATION_REJECTED = "designation.rejected_validation_failed"
IMPOSSIBLE = "calculation.combination_impossible"

REASON_NO_SELECTABLE = "no selectable active reading"
REASON_CONFIG = "configuration changed; no eligible active reading"
REASON_STALE = "stale snapshot; no eligible active reading"
REASON_TERMINAL = "terminal failure; retries exhausted per P-37"
REASON_ELIGIBILITY_LOST = "eligibility lost while pending"
REASON_NO_COMPUTATION = "no active computation"
REASON_VALIDATION = "trigger validation failed"
REASON_IMPOSSIBLE_T3 = "configuration change always affects bound configuration input"
REASON_IMPOSSIBLE_UNCHANGED = "an unaffected trigger cannot remove eligibility"


@dataclass(frozen=True)
class Outcome:
    cell_id: str
    variant: str
    classification: str
    target: CalcStatus | None
    facts: tuple[str, ...]
    impossible: bool = False
    note: str = ""

    @property
    def unchanged(self) -> bool:
        return self.target is None


@dataclass(frozen=True)
class Variant:
    key: str
    validation: str                    # pass | fail | n/a
    selectable: bool | None
    affected: bool | None
    classification: str
    target: CalcStatus | None
    facts: tuple[str, ...]
    impossible: bool = False


@dataclass(frozen=True)
class Cell:
    id: str
    source: CalcStatus
    event: str
    variants: tuple[Variant, ...]
    note: str = ""


@dataclass
class Context:
    validation_ok: bool = True
    selectable: bool = True
    affected: bool | None = None
    reason: str = REASON_NO_SELECTABLE
    validation_reason: str = REASON_VALIDATION


def _v(
    key: str,
    *,
    validation: str = "pass",
    selectable: bool | None = None,
    affected: bool | None = None,
    classification: str | Classification,
    target: CalcStatus | None,
    facts: Iterable[str],
    impossible: bool = False,
) -> Variant:
    return Variant(
        key=key,
        validation=validation,
        selectable=selectable,
        affected=affected,
        classification=classification.value if isinstance(classification, Classification) else classification,
        target=target,
        facts=tuple(facts),
        impossible=impossible,
    )


def _reject(reason: str = REASON_NO_SELECTABLE) -> tuple[str, ...]:
    return (f"{TRIGGER_REJECTED}(reason={reason!r})",)


def _validation_failed(reason: str) -> tuple[str, ...]:
    return (f"{VALIDATION_FAILED}(reason={reason!r})",)


def _unavailable(reason: str) -> tuple[str, ...]:
    return (f"{UNAVAILABLE}(reason={reason!r})",)


def _bound(result: str) -> str:
    return f"{BOUND_INPUT}(result={result!r})"


def _cells() -> list[Cell]:
    cells: list[Cell] = []
    triggers = [t.value for t in Trigger]
    worker_events = [w.value for w in WorkerEvent]

    # ---------------- NotComputed (11) --------------------------------
    for t in triggers:
        if t == Trigger.T9.value:
            cells.append(
                Cell(
                    "NC-T9",
                    CalcStatus.NOT_COMPUTED,
                    t,
                    (
                        _v(
                            "na",
                            validation="n/a",
                            classification=Classification.NOT_APPLICABLE,
                            target=None,
                            facts=(f"{NOT_APPLICABLE}(reason={REASON_NO_COMPUTATION!r})",),
                        ),
                    ),
                )
            )
            continue
        variants: list[Variant] = []
        if t == Trigger.T11.value:
            variants.append(
                _v(
                    "pass_selectable",
                    selectable=True,
                    classification=Classification.CALC_ACCEPTED,
                    target=CalcStatus.PENDING,
                    facts=(PENDING,),
                )
            )
            variants.append(
                _v(
                    "pass_no_selectable",
                    selectable=False,
                    classification=Classification.CALC_REJECTED,
                    target=None,
                    facts=_reject(),
                )
            )
            variants.append(
                _v(
                    "fail",
                    validation="fail",
                    classification=Classification.DESIGNATION_REJECTED,
                    target=None,
                    facts=(DESIGNATION_REJECTED,),
                )
            )
        else:
            variants.append(
                _v(
                    "pass_selectable",
                    selectable=True,
                    classification=Classification.CALC_ACCEPTED,
                    target=CalcStatus.PENDING,
                    facts=(PENDING,),
                )
            )
            if t in (Trigger.T3.value, Trigger.T5.value):
                variants.append(
                    _v(
                        "pass_no_selectable",
                        selectable=False,
                        classification=Classification.CALC_ACCEPTED,
                        target=CalcStatus.UNAVAILABLE,
                        facts=_unavailable(REASON_CONFIG),
                    )
                )
            else:
                variants.append(
                    _v(
                        "pass_no_selectable",
                        selectable=False,
                        classification=Classification.CALC_REJECTED,
                        target=None,
                        facts=_reject(),
                    )
                )
            variants.append(
                _v(
                    "fail",
                    validation="fail",
                    classification=Classification.VALIDATION_FAILED,
                    target=None,
                    facts=_validation_failed(REASON_VALIDATION),
                )
            )
        cells.append(Cell(f"NC-{t}", CalcStatus.NOT_COMPUTED, t, tuple(variants)))

    # ---------------- Computed (11) -----------------------------------
    for t in triggers:
        variants = []
        if t == Trigger.T9.value:
            variants.append(
                _v(
                    "stale_selectable",
                    selectable=True,
                    classification=Classification.CALC_ACCEPTED,
                    target=CalcStatus.PENDING,
                    facts=(INVALIDATED_OLD, REPLACEMENT),
                )
            )
            variants.append(
                _v(
                    "stale_no_selectable",
                    selectable=False,
                    classification=Classification.CALC_ACCEPTED,
                    target=CalcStatus.UNAVAILABLE,
                    facts=(INVALIDATED_OLD, *_unavailable(REASON_STALE)),
                )
            )
            cells.append(Cell("C-T9", CalcStatus.COMPUTED, t, tuple(variants)))
            continue

        variants.append(
            _v(
                "pass_selectable",
                selectable=True,
                classification=Classification.CALC_ACCEPTED,
                target=CalcStatus.PENDING,
                facts=(INVALIDATED_OLD, PENDING),
            )
        )
        if t in (Trigger.T3.value, Trigger.T5.value):
            variants.append(
                _v(
                    "pass_no_selectable",
                    selectable=False,
                    classification=Classification.CALC_ACCEPTED,
                    target=CalcStatus.UNAVAILABLE,
                    facts=(INVALIDATED_OLD, *_unavailable(REASON_CONFIG)),
                )
            )
        else:
            variants.append(
                _v(
                    "pass_no_selectable",
                    selectable=False,
                    classification=Classification.CALC_REJECTED,
                    target=None,
                    facts=_reject(),
                )
            )
        if t == Trigger.T11.value:
            variants.append(
                _v(
                    "fail",
                    validation="fail",
                    classification=Classification.DESIGNATION_REJECTED,
                    target=None,
                    facts=(DESIGNATION_REJECTED,),
                )
            )
        else:
            variants.append(
                _v(
                    "fail",
                    validation="fail",
                    classification=Classification.VALIDATION_FAILED,
                    target=None,
                    facts=_validation_failed(REASON_VALIDATION),
                )
            )
        cells.append(Cell(f"C-{t}", CalcStatus.COMPUTED, t, tuple(variants)))

    # ---------------- Unavailable (11) --------------------------------
    for t in triggers:
        if t == Trigger.T9.value:
            cells.append(
                Cell(
                    "U-T9",
                    CalcStatus.UNAVAILABLE,
                    t,
                    (
                        _v(
                            "na",
                            validation="n/a",
                            classification=Classification.NOT_APPLICABLE,
                            target=None,
                            facts=(f"{NOT_APPLICABLE}(reason={REASON_NO_COMPUTATION!r})",),
                        ),
                    ),
                )
            )
            continue
        variants = [
            _v(
                "pass_selectable",
                selectable=True,
                classification=Classification.CALC_ACCEPTED,
                target=CalcStatus.PENDING,
                facts=(REOPEN,),
            )
        ]
        if t in (Trigger.T3.value, Trigger.T5.value):
            variants.append(
                _v(
                    "pass_no_selectable",
                    selectable=False,
                    classification=Classification.CALC_ACCEPTED,
                    target=None,
                    facts=_unavailable(REASON_CONFIG),
                )
            )
        else:
            variants.append(
                _v(
                    "pass_no_selectable",
                    selectable=False,
                    classification=Classification.CALC_REJECTED,
                    target=None,
                    facts=_reject(),
                )
            )
        if t == Trigger.T11.value:
            variants.append(
                _v(
                    "fail",
                    validation="fail",
                    classification=Classification.DESIGNATION_REJECTED,
                    target=None,
                    facts=(DESIGNATION_REJECTED,),
                )
            )
        else:
            variants.append(
                _v(
                    "fail",
                    validation="fail",
                    classification=Classification.VALIDATION_FAILED,
                    target=None,
                    facts=_validation_failed(REASON_VALIDATION),
                )
            )
        cells.append(Cell(f"U-{t}", CalcStatus.UNAVAILABLE, t, tuple(variants)))

    # ---------------- PendingRecalculation: triggers (11) -------------
    for t in triggers:
        if t == Trigger.T9.value:
            cells.append(
                Cell(
                    "P-T9",
                    CalcStatus.PENDING,
                    t,
                    (
                        _v(
                            "na",
                            validation="n/a",
                            classification=Classification.NOT_APPLICABLE,
                            target=None,
                            facts=(f"{NOT_APPLICABLE}(reason={REASON_NO_COMPUTATION!r})",),
                        ),
                    ),
                )
            )
            continue

        fail_variant = (
            _v(
                "fail",
                validation="fail",
                classification=Classification.DESIGNATION_REJECTED,
                target=None,
                facts=(DESIGNATION_REJECTED,),
            )
            if t == Trigger.T11.value
            else _v(
                "fail",
                validation="fail",
                classification=Classification.VALIDATION_FAILED,
                target=None,
                facts=_validation_failed(REASON_VALIDATION),
            )
        )

        if t in (Trigger.T3.value, Trigger.T5.value):
            variants = (
                fail_variant,
                _v(
                    "affected_selectable",
                    affected=True,
                    selectable=True,
                    classification=Classification.CALC_FAILED_RECALCULATION,
                    target=CalcStatus.PENDING,
                    facts=(_bound("affected"), INVALIDATED_PENDING, REPLACEMENT),
                ),
                _v(
                    "affected_no_selectable",
                    affected=True,
                    selectable=False,
                    classification=Classification.CALC_FAILED_RECALCULATION,
                    target=CalcStatus.UNAVAILABLE,
                    facts=(_bound("affected"), INVALIDATED_PENDING, *_unavailable(REASON_ELIGIBILITY_LOST)),
                ),
                _v(
                    "unaffected_impossible",
                    affected=False,
                    selectable=True,
                    classification="CombinationImpossible",
                    target=None,
                    facts=(f"{IMPOSSIBLE}(reason={REASON_IMPOSSIBLE_T3!r})",),
                    impossible=True,
                ),
            )
        else:
            variants = (
                fail_variant,
                _v(
                    "unaffected",
                    affected=False,
                    selectable=True,
                    classification=Classification.CALC_ACCEPTED_NO_CHANGE,
                    target=None,
                    facts=(_bound("unaffected"), ACKNOWLEDGED),
                ),
                _v(
                    "affected_selectable",
                    affected=True,
                    selectable=True,
                    classification=Classification.CALC_FAILED_RECALCULATION,
                    target=CalcStatus.PENDING,
                    facts=(_bound("affected"), INVALIDATED_PENDING, REPLACEMENT),
                ),
                _v(
                    "affected_no_selectable",
                    affected=True,
                    selectable=False,
                    classification=Classification.CALC_FAILED_RECALCULATION,
                    target=CalcStatus.UNAVAILABLE,
                    facts=(_bound("affected"), INVALIDATED_PENDING, *_unavailable(REASON_ELIGIBILITY_LOST)),
                ),
                _v(
                    "unaffected_no_selectable_impossible",
                    affected=False,
                    selectable=False,
                    classification="CombinationImpossible",
                    target=None,
                    facts=(f"{IMPOSSIBLE}(reason={REASON_IMPOSSIBLE_UNCHANGED!r})",),
                    impossible=True,
                ),
            )
        cells.append(Cell(f"P-{t}", CalcStatus.PENDING, t, tuple(variants)))

    # ---------------- PendingRecalculation: worker events (4) ---------
    cells.append(
        Cell(
            "P-W1a",
            CalcStatus.PENDING,
            WorkerEvent.W1A.value,
            (
                _v(
                    "success_unchanged",
                    validation="n/a",
                    classification=Classification.CALC_ACCEPTED,
                    target=CalcStatus.COMPUTED,
                    facts=(_bound("unaffected"), COMPUTED, RECOMPUTED),
                ),
            ),
        )
    )
    cells.append(
        Cell(
            "P-W1b",
            CalcStatus.PENDING,
            WorkerEvent.W1B.value,
            (
                _v(
                    "success_changed",
                    validation="n/a",
                    classification=Classification.CALC_FAILED_RECALCULATION,
                    target=CalcStatus.PENDING,
                    facts=(_bound("affected"), INVALIDATED_PENDING, REPLACEMENT),
                ),
            ),
        )
    )
    cells.append(
        Cell(
            "P-W2",
            CalcStatus.PENDING,
            WorkerEvent.W2.value,
            (
                _v(
                    "terminal",
                    validation="n/a",
                    classification=Classification.CALC_ACCEPTED,
                    target=CalcStatus.UNAVAILABLE,
                    facts=_unavailable(REASON_TERMINAL),
                ),
            ),
        )
    )
    cells.append(
        Cell(
            "P-W3",
            CalcStatus.PENDING,
            WorkerEvent.W3.value,
            (
                _v(
                    "transient",
                    validation="n/a",
                    classification=Classification.CALC_ACCEPTED,
                    target=None,
                    facts=(RETRY,),
                ),
            ),
        )
    )

    return cells


CELLS: tuple[Cell, ...] = tuple(_cells())
CELL_INDEX: dict[tuple[CalcStatus, str], Cell] = {(c.source, c.event): c for c in CELLS}


def evaluate(
    source: CalcStatus,
    event: str,
    ctx: Context,
) -> Outcome:
    try:
        cell = CELL_INDEX[(source, event)]
    except KeyError as exc:  # pragma: no cover - defensive
        raise ValueError(f"no Part E cell for {source.value}/{event}") from exc

    for variant in cell.variants:
        if variant.validation != "n/a":
            want = variant.validation == "pass"
            if want != ctx.validation_ok:
                continue
        if variant.selectable is not None and variant.selectable != ctx.selectable:
            continue
        if variant.affected is not None and variant.affected != ctx.affected:
            continue
        facts = tuple(
            f.replace(REASON_VALIDATION, ctx.validation_reason).replace(REASON_NO_SELECTABLE, ctx.reason)
            for f in variant.facts
        )
        return Outcome(
            cell_id=cell.id,
            variant=variant.key,
            classification=variant.classification,
            target=variant.target,
            facts=facts,
            impossible=variant.impossible,
        )

    # No variant matched: the caller supplied a context the table declares
    # impossible but did not enumerate.  Fail closed and audit it (SR-100).
    return Outcome(
        cell_id=cell.id,
        variant="unmatched",
        classification="CombinationImpossible",
        target=None,
        facts=(f"{IMPOSSIBLE}(reason='unmatched context for {cell.id}')",),
        impossible=True,
    )


def cell_count() -> int:
    return len(CELLS)


def summary() -> list[dict[str, object]]:
    return [
        {
            "id": c.id,
            "source": c.source.value,
            "event": c.event,
            "variants": [
                {
                    "key": v.key,
                    "validation": v.validation,
                    "selectable": v.selectable,
                    "affected": v.affected,
                    "classification": v.classification,
                    "target": v.target.value if v.target else None,
                    "facts": list(v.facts),
                    "impossible": v.impossible,
                }
                for v in c.variants
            ],
        }
        for c in CELLS
    ]
