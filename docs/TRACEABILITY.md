# Traceability — requirements, hazards, scenarios and tests

This is a **bounded** traceability record for the reference implementation. It
maps the specification's acceptance scenarios and safety requirements to the
executed tests. It does not assert that the whole specification is implemented;
section 4 lists what is not.

Test command:

```
cd radguard/backend
../../.venv/bin/python -m pytest -q
# 82 passed
```

---

## 1. Part D acceptance scenarios

| Scenario | Test | Result | Notes |
|---|---|---|---|
| D.1 correction after dispute | `test_scenarios.py::test_d1_correction_after_dispute` | pass | asserts dispute resolution by supersession, forecast/notification invalidation, C-T1 facts, no bound-input test |
| D.2 correction without evidence | `test_d2_correction_without_provider_evidence` | pass | `reading.provider_unidentified`, no calculation facts |
| D.3 excluded reading corrected | `test_d3_excluded_reading_later_corrected` | pass | exclusion preserved, historical supersession, C-T1 |
| D.4 conflicting authenticated corrections | `test_d4_two_authenticated_conflicting_corrections_quarantine` | pass | two candidates, quarantine, selectable ∅, no bound-input test (Computed source) |
| D.5 RSO exception without second approver | `test_d5_rso_exception_second_approver`, `test_eligibility.py::test_rso_exception_requires_second_approver` | pass | blocked, break-glass not sufficient |
| D.6 transport accepted, recipient mismatch | `test_d6_notification_recipient_mismatch_then_retry` | pass | same-attempt match, escalation, new episode, invalidation → Exhausted |
| D.7 anchoring pending | `test_d7_pending_anchor_does_not_block_eligibility` | pass | audit property does not block dose use; anchor range advances |
| D.8 correction/dispute/exclusion race | `test_d8_correction_dispute_exclusion_race` | pass | sequential serialization; completion bound to attempt |
| D.9 retry after partial failure | `test_d9_retry_after_partial_failure` | pass | W3 retry then W1a computed |
| D.10.1 chain C1→C2→C4 | `test_graph.py::test_d10_1_chain_c1_c2_c4` | pass | candidate C1 |
| D.10.2 chain C2→C1→C4 | `test_d10_2_chain_c2_c1_c4` | pass | candidate C2 |
| D.10.3 fork under multi | `test_d10_3_fork_multi_predecessor` | pass | candidate C1 |
| D.10.4 fork under single | `test_d10_4_fork_single_predecessor_violation` | pass | fact rejected, quarantine, selectable ∅ |
| D.10.5 replacement + sub-cases | `test_d10_5_*` | pass | current-successor, no-successor, unknown-edge |
| D.10.6 multi late edge | `test_d10_6_multi_predecessor_late_edge` | pass | candidate C1 (eligibility separately) |
| D.10.7 single late edge, two candidates | `test_d10_7_single_predecessor_late_edge_accepted_two_candidates` | pass | fact accepted, two candidates → quarantine by service; graph test verifies acceptance |
| D.10.8 late edge into middle | `test_d10_8_late_edge_into_middle` | pass | candidate C2 |
| D.11 competing lineage + restoration | `test_d11_competing_lineage_invalidation_and_restoration` | pass | atomic invalidation, designation restores, C-T11 |
| D.12 designation cases | `test_d12_designation_rejections` | pass | quarantined + inconsistent rejection; other rejection paths unit-tested in service |
| D.13 post-expiry/endpoint idempotency | `test_store.py::test_idempotency_replay_and_reuse`, `test_d13_duplicate_and_collision` | pass | scoped key + request hash; local duplicate vs collision |
| D.14 fenced commit / outbox | `test_store.py::test_outbox_dispatch_is_fenced`, `test_outbox_cancels_external_effect_after_fence_bump` | pass | dispatch and cancellation, commit preserved |
| D.15 notification episode boundary | `test_d6_notification_recipient_mismatch_then_retry` | pass | episode exhaustion/reopen, no attempt reopening |
| D.16 inconsistent designation | `test_d16_inconsistent_designation_rejected` | pass | rejection fact, no override |
| D.17 historical flag | `test_d17_historical_supersession_does_not_block_selection` | pass | annotation does not block current candidate |
| D.18 48-cell coverage | `test_part_e.py` (all tests) | pass | every cell and variant enumerated, exact facts |
| D.19 anchor backlog | `test_d19_anchor_backlog_reconciles` | pass | ranges contiguous, verification ok |
| D.20 semantics change | `test_d20_semantics_change_is_recorded` | pass | change fact, re-parse, line quarantine on incompatible fold |

D.14's crash-before/after-commit sub-cases are covered by the store transaction
design and `test_store.py::test_outbox_cancels_external_effect_after_fence_bump`;
there is no process-kill harness in this repository.

---

## 2. Safety requirements → evidence

| SR group | Implemented by | Evidence |
|---|---|---|
| SR-01, SR-02, SR-12 (disclosure/fallback) | `forecast.py`, cockpit | deterministic fallback labelled; no projection on failure; `RADGUARD_FORECASTS=0` disables (`test_api` bootstrap, cockpit build) |
| SR-03, SR-16, SR-47 (no suppression) | `scope_view`, ingestion anomalies, eligibility checks | every scope returns state + reason; anomalies are facts; tests assert ineligible states rendered |
| SR-04 (DP only aggregates) | aggregate endpoint | individual forecasts are noise-free; k-anonymity test |
| SR-05, SR-33, SR-39, SR-63 (corrections, disputes, retries) | `service.set_dispute`, corrections, notification attempts | `test_d1`, `test_d3`, `test_d6`, `test_d9` |
| SR-06, SR-22, SR-38 (labels/limits) | `eligibility.limit_comparison`, cockpit | signed comparison test, no "allowance" wording |
| SR-07, SR-08, SR-30 (anchoring/audit) | `ledger`, `store.anchor` | tamper/truncation tests, anchor proof test |
| SR-08, SR-10, SR-11, SR-18, SR-23 (access) | `auth.py`, API dependencies | DPoP tests, role denial, replay, step-up policy |
| SR-09, SR-17, SR-24 (ingestion/dedup) | `ingestion.py`, `receive_reading` | gate tests, duplicate/collision tests |
| SR-13, SR-14 (models/fallback) | `forecast.py` | forecasts disabled, deterministic path used |
| SR-19, SR-21, SR-27, SR-40, SR-41 (state/audit) | `part_e.py`, `world.py`, `store.py` | 48-cell tests, replay equality, atomic facts |
| SR-20, SR-43 (consequential gate) | `eligibility`, `record_consequential_use` | read-barrier tests, break-glass test, D.5 |
| SR-25, SR-26, SR-28, SR-29 (persistence/staleness) | `store.py`, `service` | replay, stale fence, pending attempt binding |
| SR-31, SR-50, SR-56, SR-69, SR-78 (notifications) | notification model | D.6/D.15 tests, invalidation exhaust |
| SR-32, SR-101–SR-123 (corpus/matrix) | `part_e.py`, tests | 48 cells, no shorthand, exact facts, count audit |
| SR-34, SR-44, SR-53, SR-72–SR-74, SR-80–SR-82, SR-93–SR-97 (graph) | `graph.py`, `service` | D.10, D.11, quarantine/designation tests |
| SR-35, SR-37, SR-51, SR-54, SR-59, SR-64, SR-65, SR-75, SR-76, SR-86 (fence/outbox/idempotency) | `store.py` | fence race, outbox cancel, idempotency reuse, audit chain |
| SR-36 (snapshots) | `eligibility` | snapshot includes graph version, config, checks |
| SR-42, SR-57 (control ladder) | `safety.py` | no-lowering, residual tests |
| SR-46 (approvals) | outside code | **not satisfied**; no signatures in repo |
| SR-55 (read barrier) | `eligibility` | missing/stale snapshot tests |
| SR-60, SR-66 (edge semantics) | `graph.py` | conformance tests |
| SR-68, SR-79 (suppression claims) | outbox/notification | cancellation is explicit, not claimed as provider suppression |
| SR-70 (restoration) | `designate`, `selection_restored` | D.11 |
| SR-71, SR-77 (reopen/eligibility loss) | Part E pending cells | P-T\* affected/no-selectable tests |
| SR-83, SR-84, SR-90–SR-92 (computed triggers) | Part E | Computed cells; T3/T5 unavailable |
| SR-98–SR-100, SR-102–SR-125 (matrix correctness) | `part_e.py` tests | 48 rows, variants, no bound-test in Computed, T11, attempt binding |
| SR-124 (`DesignationRejected`) | classification model | T11 failure test |

---

## 3. Hazard → control → evidence (selected S1 hazards)

| Hazard | Control in this implementation | Evidence |
|---|---|---|
| H-01 missed overexposure | absolute older-reading ban, read barrier, fail-closed eligibility | `test_eligibility`, `test_d1` |
| H-03 incorrect badge mapping | per-scope badge/quantity/placement/period key; eligibility metadata | scope model, API view |
| H-04 stale threshold | config version in snapshot and bound inputs; T3/T5 | `test_not_computed_t3`, Part E |
| H-05 silent ML degradation | forecasts disabled default; `model_not_applicable`; no projection | forecast module, cockpit |
| H-06 suppressed unusual reading | readings never hidden; anomalies flagged; eligibility shows failures | scope view; ingestion anomalies |
| H-08 audit integrity | signed hash chain + Merkle anchors + tamper/truncation tests | `test_store` |
| H-09 uncorrectable record | append-only facts; corrections and supersession; no mutation API | replay/audit tests |
| H-11 suppression by hiding | every failure returns a reason; no "silent omit" code path | eligibility/API |
| H-12 fallback mistaken for forecast | separate endpoint/state, explicit model-not-applicable | forecast |
| H-14 duplicate telemetry double count | provider id dedup + collision quarantine | D.13 test |
| H-15 correction notification fails | notification attempts, escalation, same-attempt success | D.6 |
| H-16 unit conversion | `Dose` constructor rejects non-commensurate units; conversion version required | model/eligibility |
| H-17 wrong person association | person/badge bound at reading; physician scoping | API tests |
| H-21 compromised provider credentials | DPoP + deny-by-default; ingestion only for RSO/Admin | API tests |
| H-31 second approver shares identity | separation-of-duties fields in consequential gate | eligibility (policy bool) |
| H-32 ambiguous ordering | quarantine, no lexical tie-break | D.4/D.10 |
| H-33 evidence-free correction | required evidence fields; no validation without them | D.2 |
| H-36 older reading active | current-graph candidate + older-reading check | eligibility |
| H-40 supersession erased | immutable facts, irreversible transitions | replay/audit |
| H-45 stale snapshot | bound inputs, attempt binding, watchdog | Part E tests |
| H-50 test/UI divergence | single eligibility function used by API and UI | scope view |
| H-59 action-commit race | fence + expected fence on every action | concurrency test |
| H-73 multiple candidates as one | candidate set + quarantine | D.4/D.10.7 |
| H-84 completion race | attempt id + fenced completion | `test_concurrency` |
| H-105 unaudited N/A | N/A cells produce explicit facts | Part E tests |

The complete hazard list (H-01…H-125) belongs to the safety case; this table is
evidence that the code implements the corresponding controls, not a claim that
the safety case is approved.

---

## 4. Not traced / not implemented

| Item | Status | Why |
|---|---|---|
| P-01…P-46 resolution | not in repo | deployment decisions requiring signatures |
| C-06 forecast validation | open | forecasts disabled |
| C-07/C-08 accessibility/usability | not measured | no assistive-technology/human study |
| C-12 residual-risk acceptance | not signed | approval process |
| Real WORM anchor, HSM custody | not implemented | local file key + local Merkle anchor |
| Keycloak/SPIFFE/OPA/Postgres/Timescale | not implemented | reference uses PostgreSQL + in-process policy |
| Differential privacy | partial | k-anonymity only |
| Crypto-shredding erasure | design only | DR-20 |
| Multi-tenant isolation | schema column only | demo is single tenant |
| Provider `replaces` ingestion path | unit-tested only | demo feed does not emit it |
| D.14 process-kill crash harness | not implemented | transaction semantics tested, not OS crash |
| D.16 reading-level designation conflict | not implemented | designation is lineage-level (§9.7) |
| Full D.10.6 eligibility preconditions | not exhaustively tested | graph rule tested; eligibility tested separately |

The honest release statement remains: the safety kernel is implemented and
tested; the deployment is **not** approved.
