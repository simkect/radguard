"""Service layer: commands, planning, atomic commit, projections.

Every command follows the same shape:

1. take the in-process writer lock (single writer; production uses PostgreSQL
   ``SERIALIZABLE`` plus the fence);
2. deep-copy the projection and *plan* facts against the copy;
3. append the whole fact set, the fence bump, the outbox row and the
   idempotency record in one store transaction;
4. swap in the planned projection.

If the store transaction fails, the planned copy is discarded; the projection can
always be rebuilt from facts.
"""
from __future__ import annotations

import hashlib
import json
import threading
import uuid
from copy import deepcopy
from decimal import Decimal
from typing import Any

from . import eligibility as elig
from . import graph, part_e
from .model import (
    CalcState,
    CalcStatus,
    Config,
    Dose,
    EdgeSemantics,
    Notification,
    NotificationStatus,
    QUANTITY_UNITS,
    Reading,
    Role,
    Scope,
    Validity,
    WorkerEvent,
    utcnow,
)
from .store import FenceConflict, Store
from .world import World, apply_fact, rebuild


class DomainError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


REQUIRED_EVIDENCE = ("dosimeter_serial", "conversion_version", "source_document_hash")
BAN_STATES = "any state in the unified ban-trigger list"


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _scope_key(data: dict[str, Any]) -> str:
    return "|".join(
        str(data[k])
        for k in ("badge_id", "quantity", "placement", "period_start", "period_end")
    )


def _hash_payload(payload: Any) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


class RadGuardService:
    def __init__(self, store: Store, config: Config | None = None):
        self.store = store
        self.lock = threading.RLock()
        facts = store.all_facts()
        self.world = rebuild(facts, config or Config())
        if config is not None:
            self.world.config = config
        for scope in self.world.scopes.values():
            scope.fence = store.get_fence(scope.key)
        self._seq = facts[-1]["seq"] if facts else 0
        self._revocation_epoch = 0
        self._decision_cache: dict[tuple, Any] = {}

    # ------------------------------------------------------------- utilities
    def _plan(self) -> tuple[World, list[dict[str, Any]]]:
        return deepcopy(self.world), []

    def _emit(
        self,
        w: World,
        facts: list[dict[str, Any]],
        fact_type: str,
        payload: dict[str, Any] | None = None,
        *,
        scope: str,
    ) -> None:
        seq = self._seq + len(facts) + 1
        fact = {
            "seq": seq,
            "type": fact_type,
            "payload": payload or {},
            "scope": scope,
            "actor": "service",
            "at": utcnow().isoformat(),
            "hash": "",
            "prev_hash": "",
            "sig": "",
        }
        facts.append(fact)
        apply_fact(w, fact)

    def _commit(
        self,
        scope: str,
        w: World,
        facts: list[dict[str, Any]],
        *,
        actor: str,
        expected_fence: int,
        outbox: dict[str, Any] | None = None,
        command: dict[str, Any] | None = None,
        bump: bool = True,
    ) -> dict[str, Any]:
        if not facts:
            raise DomainError("no_facts", "command produced no facts", 500)
        try:
            result = self.store.append_facts(
                scope=scope,
                facts=[{"type": f["type"], "payload": f["payload"]} for f in facts],
                actor=actor,
                expected_fence=expected_fence if bump else None,
                bump=bump,
                outbox=outbox,
                command=command,
            )
        except FenceConflict as exc:
            raise DomainError(
                "scope_fence_conflict",
                f"scope changed concurrently (fence {exc.current}); re-read and retry",
                409,
            ) from exc
        # stitch real seq/hash into the planned world
        for f, written in zip(facts, result.facts):
            f.update(written)
            f["actor"] = actor
        self.world = w
        self._seq = result.seqs[-1]
        for sc in self.world.scopes.values():
            if sc.key == scope:
                sc.fence = result.fence
                sc.last_seq = result.seqs[-1]
        return {
            "facts": [f["type"] for f in facts],
            "seqs": result.seqs,
            "fence": result.fence,
            "scope": scope,
        }

    def _idempotency(
        self,
        *,
        tenant: str,
        principal: str,
        action: str,
        key: str | None,
        request: Any,
    ) -> tuple[str | None, dict[str, Any] | None]:
        if not key:
            return None, None
        scoped = Store.command_key(tenant, principal, action, key)
        prior = self.store.lookup_command(scoped)
        if prior is None:
            return scoped, None
        if prior["request_hash"] != _hash_payload(request):
            raise DomainError(
                "idempotency_key_reuse",
                "idempotency key was reused with a different request",
                409,
            )
        return scoped, {
            "replayed": True,
            "seq": prior["seq"],
            "result": json.loads(prior["result"]) if prior["result"] else None,
        }

    def _logical_fence(self, scope: str) -> int:
        return self.store.get_fence(scope)

    def _require_fence(self, scope: str, expected: int | None) -> int:
        current = self._logical_fence(scope)
        if expected is not None and expected != current:
            raise DomainError(
                "scope_fence_conflict",
                f"scope changed concurrently (fence {current}); re-read and retry",
                409,
            )
        return current

    def _fingerprint(self, w: World, scope: str) -> dict[str, Any]:
        sc = w.scope(scope)
        rid = sc.active_reading_id
        reading = w.readings.get(rid) if rid else None
        return {
            "reading_id": rid,
            "reading_version": reading.version if reading else None,
            "config_version": w.config.config_version,
            "designation_version": w.designation_version,
            "ordering_version": w.ordering_version,
        }

    # --------------------------------------------------------------- ingestion
    def receive_reading(
        self,
        data: dict[str, Any],
        *,
        actor: str,
        principal: str = "system",
        idempotency_key: str | None = None,
        lineage_id: str | None = None,
        commit: bool = True,
    ) -> dict[str, Any]:
        with self.lock:
            scope = _scope_key(data)
            key, replay = self._idempotency(
                tenant=self.world.config.tenant,
                principal=principal,
                action="reading.receive",
                key=idempotency_key,
                request=data,
            )
            if replay:
                return replay
            expected = self._logical_fence(scope)
            w, facts = self._plan()

            pid = data.get("provider_event_id")
            if pid and pid in w.provider_events:
                prior = w.readings[w.provider_events[pid]]
                same = (
                    prior.dose.value_mSv == Decimal(str(data["value"]))
                    and prior.badge_id == data["badge_id"]
                    and prior.provider_event_id == pid
                )
                fact = "dedup.duplicate_suppressed" if same else "dedup.collision_detected"
                self._emit(
                    w,
                    facts,
                    fact,
                    {
                        "provider_event_id": pid,
                        "existing_reading_id": prior.id,
                        "incoming": data.get("value"),
                        "existing": str(prior.dose.value_mSv),
                    },
                    scope=scope,
                )
                if not same:
                    lin = w.lineages.get(prior.lineage_id)
                    if lin and not lin.quarantine:
                        self._emit(
                            w,
                            facts,
                            "lineage.quarantine_set",
                            {"lineage_id": lin.id, "reason": "provider identifier collision"},
                            scope=scope,
                        )
                return self._commit(
                    scope,
                    w,
                    facts,
                    actor=actor,
                    expected_fence=expected,
                    command={
                        "key": key,
                        "principal": principal,
                        "action": "reading.receive",
                        "request_hash": _hash_payload(data),
                        "result": {"duplicate": fact},
                    }
                    if key
                    else None,
                )

            missing = [
                k
                for k in ("badge_id", "person_ref", "quantity", "placement",
                          "period_start", "period_end", "value", "unit")
                if data.get(k) in (None, "")
            ]
            if missing:
                raise DomainError("validation_failed", f"missing fields: {', '.join(missing)}", 422)

            if lineage_id is None:
                existing = w.scope(scope)
                lineage_id = existing.lineage_ids[0] if existing.lineage_ids else _new_id("lin")
            if lineage_id not in w.lineages:
                self._emit(
                    w,
                    facts,
                    "lineage.created",
                    {
                        "lineage_id": lineage_id,
                        "scope_key": scope,
                        "badge_id": data["badge_id"],
                        "quantity": data["quantity"],
                        "placement": data["placement"],
                        "period_start": data["period_start"],
                        "period_end": data["period_end"],
                        "semantics": w.config.semantics.value,
                    },
                    scope=scope,
                )

            rid = _new_id("rdg")
            dose = Dose(
                value_mSv=Decimal(str(data["value"])),
                quantity=data["quantity"],
                unit=data["unit"],
            )
            reading = Reading(
                id=rid,
                lineage_id=lineage_id,
                scope_key=scope,
                badge_id=data["badge_id"],
                person_ref=data["person_ref"],
                dose=dose,
                placement=data["placement"],
                period_start=data["period_start"],
                period_end=data["period_end"],
                provider=data.get("provider"),
                provider_event_id=pid,
                source_kind=data.get("source_kind", "manual"),
                received_at=utcnow().isoformat(),
                supersedes=data.get("supersedes"),
                replaces=data.get("replaces"),
                correction_of=data.get("correction_of"),
                evidence=dict(data.get("evidence", {})),
                incomplete_reasons=[],
            )
            payload = reading.json()
            payload["supersedes"] = reading.supersedes
            payload["replaces"] = reading.replaces
            self._emit(w, facts, "reading.received", payload, scope=scope)

            evidence_missing = [k for k in REQUIRED_EVIDENCE if not reading.evidence.get(k)]
            if not reading.provider or not pid:
                self._emit(
                    w,
                    facts,
                    "reading.provider_unidentified",
                    {"reading_id": rid, "missing": ["provider", "provider_event_id"]},
                    scope=scope,
                )
            elif evidence_missing:
                self._emit(
                    w,
                    facts,
                    "reading.incomplete",
                    {"reading_id": rid, "reasons": evidence_missing},
                    scope=scope,
                )
            else:
                w.readings[rid].validity = Validity.PROVISIONAL

            goal_scope = scope
            result = self._commit(
                goal_scope,
                w,
                facts,
                actor=actor,
                expected_fence=expected,
                command={
                    "key": key,
                    "principal": principal,
                    "action": "reading.receive",
                    "request_hash": _hash_payload(data),
                    "result": {"reading_id": rid},
                }
                if key
                else None,
            )
            result["reading_id"] = rid
            result["scope"] = scope
            if commit:
                result.update(self.commit_reconstruction(lineage_id, actor=actor))
            return result

    # ------------------------------------------------------- reconstruction
    def commit_reconstruction(
        self, lineage_id: str, *, actor: str, expected_fence: int | None = None
    ) -> dict[str, Any]:
        with self.lock:
            lin = self.world.lineages.get(lineage_id)
            if lin is None:
                raise DomainError("not_found", "lineage not found", 404)
            scope = lin.scope_key
            expected = self._require_fence(scope, expected_fence)
            w, facts = self._plan()
            lin = w.lineages[lineage_id]
            prior_active = w.scopes.get(scope, Scope(scope)).active_reading_id
            prior_computed = w.calc(scope).reading_id

            # 1. provider edges
            for rid in list(lin.readings):
                r = w.readings[rid]
                if r.supersedes:
                    edge = (r.id, r.supersedes)
                    if edge in lin.current_edges or edge in lin.historical_edges:
                        continue
                    check = graph.apply_edge(lin.current_edges, edge, lin.semantics)
                    if check.ok:
                        lin.current_edges.add(edge)
                        self._emit(
                            w,
                            facts,
                            "provider.supersedes_recorded",
                            {"lineage_id": lin.id, "successor": r.id, "predecessor": r.supersedes},
                            scope=scope,
                        )
                    elif check.violation is graph.Violation.DUPLICATE:
                        continue
                    elif check.violation is graph.Violation.CARDINALITY:
                        self._emit(
                            w,
                            facts,
                            "provider.fact_rejected_cardinality",
                            {
                                "lineage_id": lin.id,
                                "successor": r.id,
                                "predecessor": r.supersedes,
                                "reason": check.reason,
                                "semantics": lin.semantics.value,
                            },
                            scope=scope,
                        )
                        self._emit(
                            w,
                            facts,
                            "lineage.quarantine_set",
                            {"lineage_id": lin.id, "reason": "cardinality violation"},
                            scope=scope,
                        )
                    else:
                        kind = {
                            graph.Violation.CYCLE: "provider.fact_rejected_cycle",
                            graph.Violation.NO_SUCCESSOR: "provider.fact_rejected_replaces_no_successor",
                            graph.Violation.UNKNOWN_EDGE: "provider.fact_rejected_replaces_unknown_edge",
                        }.get(check.violation, "provider.fact_rejected")
                        self._emit(
                            w,
                            facts,
                            kind,
                            {"lineage_id": lin.id, "reason": check.reason},
                            scope=scope,
                        )

                if r.replaces:
                    old_s = r.replaces.get("old_successor")
                    pred = r.replaces.get("predecessor")
                    if old_s and pred:
                        old_edge = (old_s, pred)
                        new_edge = (r.id, pred)
                        if new_edge in lin.current_edges:
                            continue
                        check = graph.apply_replacement(
                            lin.current_edges,
                            old_edge,
                            new_edge,
                            lin.semantics,
                            allow_add_by_replace=False,
                        )
                        if check.ok:
                            lin.current_edges.discard(old_edge)
                            lin.historical_edges.add(old_edge)
                            lin.current_edges.add(new_edge)
                            self._emit(
                                w,
                                facts,
                                "provider.replaces_recorded",
                                {"lineage_id": lin.id, "old": list(old_edge), "new": list(new_edge)},
                                scope=scope,
                            )
                        else:
                            kind = {
                                graph.Violation.NO_SUCCESSOR: "provider.fact_rejected_replaces_no_successor",
                                graph.Violation.UNKNOWN_EDGE: "provider.fact_rejected_replaces_unknown_edge",
                                graph.Violation.CARDINALITY: "provider.fact_rejected_cardinality",
                            }.get(check.violation, "provider.fact_rejected")
                            self._emit(
                                w,
                                facts,
                                kind,
                                {"lineage_id": lin.id, "reason": check.reason},
                                scope=scope,
                            )

            # 2. validation of readings (provider evidence)
            for rid in lin.readings:
                r = w.readings[rid]
                if r.validity is Validity.PROVISIONAL and r.provider and r.provider_event_id:
                    missing = [k for k in REQUIRED_EVIDENCE if not r.evidence.get(k)]
                    if not missing:
                        self._emit(
                            w,
                            facts,
                            "reading.validated_provider",
                            {
                                "reading_id": rid,
                                "evidence": r.evidence,
                                "reconstruction_committed": True,
                            },
                            scope=scope,
                        )
                    elif not r.incomplete_reasons:
                        self._emit(
                            w,
                            facts,
                            "reading.incomplete",
                            {"reading_id": rid, "reasons": missing},
                            scope=scope,
                        )

            # 3. historical supersession annotations
            for r in list(w.readings.values()):
                if r.lineage_id == lin.id and lin.is_currently_superseded(r.id) and not r.superseded_historical:
                    self._emit(
                        w,
                        facts,
                        "reading.superseded",
                        {"reading_id": r.id, "by": lin.successors_of(r.id)},
                        scope=scope,
                    )
                if r.lineage_id == lin.id and lin.is_currently_superseded(r.id) and r.disputed:
                    self._emit(
                        w,
                        facts,
                        "reading.dispute_resolved_by_supersession",
                        {"reading_id": r.id, "by": lin.successors_of(r.id)},
                        scope=scope,
                    )

            # 4. quarantine / candidates
            cands = lin.candidates()
            if len(cands) > 1 and lin.ordering_choice is None and not lin.quarantine:
                self._emit(
                    w,
                    facts,
                    "lineage.quarantine_set",
                    {"lineage_id": lin.id, "reason": "multiple graph candidates"},
                    scope=scope,
                )
                lin.quarantine = True
                lin.quarantine_reason = "multiple graph candidates"

            # 5. competing lineages / designation
            sc = w.scope(scope)
            joined = lin.joined_into
            designated = sc.designated_lineage
            if len(sc.lineage_ids) > 1 and not designated and not joined:
                if not sc.competing:
                    prior_selection = sc.active_reading_id
                    self._emit(
                        w,
                        facts,
                        "scope.competing_lineages_ambiguous",
                        {"scope_key": scope, "lineage_ids": list(sc.lineage_ids)},
                        scope=scope,
                    )
                    sc.competing = True
                    if prior_selection:
                        self._emit(
                            w,
                            facts,
                            "reading.invalidated_by_competing_lineage",
                            {"scope_key": scope, "reading_id": prior_selection},
                            scope=scope,
                        )
            elif designated and sc.competing:
                self._emit(
                    w,
                    facts,
                    "scope.competing_lineages_resolved",
                    {"scope_key": scope, "designation": designated},
                    scope=scope,
                )
                sc.competing = False

            self._emit(
                w,
                facts,
                "lineage.reconstruction_committed",
                {"lineage_id": lin.id, "version": lin.reconstruction_version + 1},
                scope=scope,
            )

            selectable, candidates, reason = w.selectable(scope)
            self._emit(
                w,
                facts,
                "graph.candidate_recorded",
                {"scope_key": scope, "candidates": candidates, "graph_version": lin.reconstruction_version + 1},
                scope=scope,
            )
            self._emit(
                w,
                facts,
                "graph.selectable_recorded",
                {
                    "scope_key": scope,
                    "reading_id": selectable,
                    "candidates": candidates,
                    "reason": reason,
                },
                scope=scope,
            )
            # 6. downstream invalidation of superseded active reading
            if prior_computed and selectable != prior_computed:
                self._emit(
                    w,
                    facts,
                    "forecast.superseded",
                    {"scope_key": scope, "reading_id": prior_computed},
                    scope=scope,
                )
                if any(n.subject == scope for n in w.notifications.values()):
                    self._emit(
                        w,
                        facts,
                        "notification.invalidated",
                        {"subject": scope, "reading_id": prior_computed, "reason": "reading superseded"},
                        scope=scope,
                    )

            # 7. calculation consequence, in the same transaction
            outbox = None
            if selectable != prior_active or w.calc(scope).status is not CalcStatus.NOT_COMPUTED:
                event = "T1" if prior_active and selectable != prior_active else "T2"
                if w.calc(scope).status is CalcStatus.NOT_COMPUTED and prior_active is None:
                    event = "T2"
                outbox = self._plan_trigger(w, facts, scope, event, actor=actor)

            result = self._commit(
                scope,
                w,
                facts,
                actor=actor,
                expected_fence=expected,
                outbox=outbox,
            )
            result.update({"selectable": selectable, "candidates": candidates, "reason": reason})
            return result

    # -------------------------------------------------------- domain actions
    def set_dispute(
        self,
        scope: str,
        reading_id: str,
        *,
        actor: str,
        reason: str,
        resolve: bool = False,
        resolution: str = "rso_exception",
        expected_fence: int | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            w_check = self.world
            if reading_id not in w_check.readings:
                raise DomainError("not_found", "reading not found", 404)
            expected = self._require_fence(scope, expected_fence)
            w, facts = self._plan()
            if resolve:
                if resolution == "provider":
                    fact = "reading.dispute_resolved_provider"
                elif resolution == "supersession":
                    fact = "reading.dispute_resolved_by_supersession"
                else:
                    fact = "reading.dispute_resolved_rso_exception"
                self._emit(w, facts, fact, {"reading_id": reading_id, "reason": reason}, scope=scope)
            else:
                self._emit(w, facts, "reading.disputed", {"reading_id": reading_id, "reason": reason}, scope=scope)
            event = "T6"
            self._recompute_selection(w, scope)
            outbox = self._plan_trigger(w, facts, scope, event, actor=actor)
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected, outbox=outbox)

    def set_exclusion(
        self, scope: str, reading_id: str, *, actor: str, reason: str, excluded: bool,
        expected_fence: int | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            if reading_id not in self.world.readings:
                raise DomainError("not_found", "reading not found", 404)
            expected = self._require_fence(scope, expected_fence)
            w, facts = self._plan()
            self._emit(
                w,
                facts,
                "reading.excluded" if excluded else "reading.reincluded",
                {"reading_id": reading_id, "reason": reason},
                scope=scope,
            )
            self._recompute_selection(w, scope)
            outbox = self._plan_trigger(w, facts, scope, "T7", actor=actor)
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected, outbox=outbox)

    def set_provider_ordering(
        self, scope: str, lineage_id: str, chosen: str, *, actor: str,
        expected_fence: int | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            lin = self.world.lineages.get(lineage_id)
            if lin is None or chosen not in lin.readings:
                raise DomainError("validation_failed", "invalid provider ordering", 422)
            if chosen not in lin.candidates():
                raise DomainError(
                    "validation_failed", "ordering must name a graph candidate", 422
                )
            expected = self._require_fence(scope, expected_fence)
            w, facts = self._plan()
            self._emit(
                w,
                facts,
                "provider.ordering_resolution",
                {"lineage_id": lineage_id, "chosen": chosen},
                scope=scope,
            )
            if w.lineages[lineage_id].quarantine:
                self._emit(
                    w,
                    facts,
                    "lineage.quarantine_cleared",
                    {"lineage_id": lineage_id, "basis": "provider ordering", "ordering": chosen},
                    scope=scope,
                )
                w.lineages[lineage_id].quarantine = False
                w.lineages[lineage_id].quarantine_reason = None
            self._recompute_selection(w, scope)
            outbox = self._plan_trigger(w, facts, scope, "T10", actor=actor)
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected, outbox=outbox)

    def designate(self, scope: str, lineage_id: str, *, actor: str, basis: str = "",
                  expected_fence: int | None = None) -> dict[str, Any]:
        with self.lock:
            lin = self.world.lineages.get(lineage_id)
            if lin is None:
                raise DomainError("not_found", "lineage not found", 404)
            expected = self._require_fence(scope, expected_fence)
            w, facts = self._plan()
            rejection = self._designation_rejection(w, scope, lineage_id)
            if rejection:
                self._emit(
                    w,
                    facts,
                    f"designation.rejected_{rejection}",
                    {"scope_key": scope, "lineage_id": lineage_id, "basis": basis},
                    scope=scope,
                )
                return self._commit(
                    scope, w, facts, actor=actor, expected_fence=expected
                )
            self._emit(
                w,
                facts,
                "designation.selection_only",
                {"scope_key": scope, "lineage_id": lineage_id, "basis": basis},
                scope=scope,
            )
            w.scope(scope).designated_lineage = lineage_id
            w.designation_version += 1
            if w.scope(scope).competing:
                self._emit(
                    w,
                    facts,
                    "scope.competing_lineages_resolved",
                    {"scope_key": scope, "designation": lineage_id},
                    scope=scope,
                )
            w.scope(scope).competing = False
            self._recompute_selection(w, scope)
            sel = w.scope(scope).active_reading_id
            if sel:
                self._emit(
                    w,
                    facts,
                    "reading.selection_restored",
                    {"scope_key": scope, "reading_id": sel, "reason": "selection-only designation"},
                    scope=scope,
                )
            outbox = self._plan_trigger(w, facts, scope, "T11", actor=actor)
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected, outbox=outbox)

    def _designation_rejection(self, w: World, scope: str, lineage_id: str) -> str | None:
        lin = w.lineages[lineage_id]
        if lin.quarantine:
            return "lineage_quarantined"
        cands = lin.candidates()
        if len(cands) > 1:
            return "intra_lineage_ambiguous"
        if not cands:
            return "no_eligible_active_node"
        reading = w.readings[cands[0]]
        if not reading.reconstruction_committed or not reading.eligible_validity:
            return "no_eligible_active_node"
        if lin.scope_key != scope:
            return "inconsistent_with_current_status"
        return None

    def _recompute_selection(self, w: World, scope: str) -> None:
        selectable, candidates, reason = w.selectable(scope)
        sc = w.scope(scope)
        sc.active_reading_id = selectable
        sc.selection_reason = reason

    def validate_rso_exception(
        self, reading_id: str, *, actor: str, basis: str,
        expected_fence: int | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            reading = self.world.readings.get(reading_id)
            if reading is None:
                raise DomainError("not_found", "reading not found", 404)
            if not self.world.config.rso_exception_permitted:
                raise DomainError("not_permitted", "P-23 does not permit RSO exceptions", 403)
            scope = reading.scope_key
            expected = self._require_fence(scope, expected_fence)
            w, facts = self._plan()
            self._emit(
                w,
                facts,
                "reading.validated_rso_exception",
                {"reading_id": reading_id, "basis": basis, "actor": actor},
                scope=scope,
            )
            w.readings[reading_id].reconstruction_committed = True
            self._recompute_selection(w, scope)
            outbox = self._plan_trigger(w, facts, scope, "T2", actor=actor)
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected, outbox=outbox)

    def change_semantics(
        self, scope: str, semantics: EdgeSemantics, *, actor: str,
        expected_fence: int | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            lin = self.world.lineage_for(scope)
            if lin is None:
                raise DomainError("not_found", "lineage not found", 404)
            expected = self._require_fence(scope, expected_fence)
            w, facts = self._plan()
            wl = w.lineages[lin.id]
            self._emit(
                w,
                facts,
                "provider.semantics_changed",
                {"lineage_id": lin.id, "from": wl.semantics.value, "to": semantics.value},
                scope=scope,
            )
            wl.semantics = semantics
            if semantics is EdgeSemantics.SINGLE_PREDECESSOR:
                over = {}
                for succ, _pred in wl.current_edges:
                    over[succ] = over.get(succ, 0) + 1
                if any(v > 1 for v in over.values()):
                    self._emit(
                        w,
                        facts,
                        "lineage.quarantine_set",
                        {"lineage_id": lin.id, "reason": "semantics change violates single-predecessor"},
                        scope=scope,
                    )
                    wl.quarantine = True
                    wl.quarantine_reason = "semantics change violates single-predecessor"
                else:
                    self._emit(
                        w,
                        facts,
                        "lineage.quarantine_cleared",
                        {"lineage_id": lin.id, "basis": "semantics change compatible"},
                        scope=scope,
                    )
                    wl.quarantine = False
            self._recompute_selection(w, scope)
            outbox = self._plan_trigger(w, facts, scope, "T8", actor=actor)
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected, outbox=outbox)

    # --------------------------------------------------------- configuration
    def set_config(self, *, config_version: str, actor: str, scope: str | None = None) -> dict[str, Any]:
        with self.lock:
            targets = [scope] if scope else list(self.world.scopes.keys())
            results = []
            for sk in targets:
                expected = self._logical_fence(sk)
                w, facts = self._plan()
                w.config.config_version = config_version
                self._emit(
                    w,
                    facts,
                    "config.version_changed",
                    {"config_version": config_version, "jurisdiction": w.config.jurisdiction},
                    scope=sk,
                )
                outbox = self._plan_trigger(w, facts, sk, "T3", actor=actor)
                results.append(
                    self._commit(sk, w, facts, actor=actor, expected_fence=expected, outbox=outbox)
                )
            return {"updated": len(results), "results": results}

    # --------------------------------------------------------- Part E engine
    def trigger(self, scope: str, event: str, *, actor: str, reason: str = "",
                expected_fence: int | None = None) -> dict[str, Any]:
        with self.lock:
            if scope not in self.world.scopes:
                raise DomainError("not_found", "scope not found", 404)
            expected = self._require_fence(scope, expected_fence)
            w, facts = self._plan()
            outbox = self._plan_trigger(w, facts, scope, event, actor=actor)
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected, outbox=outbox)

    def _plan_trigger(
        self,
        w: World,
        facts: list[dict[str, Any]],
        scope: str,
        event: str,
        *,
        actor: str,
        validation_ok: bool = True,
        validation_reason: str = part_e.REASON_VALIDATION,
        attempt_id: str | None = None,
        worker_value: Decimal | None = None,
    ) -> dict[str, Any] | None:
        state = w.calc(scope)
        selectable, candidates, reason = w.selectable(scope)
        affected = None
        if state.status is CalcStatus.PENDING:
            current = self._fingerprint(w, scope)
            affected = current != state.bound_inputs
            if event.startswith("W") and affected and event == WorkerEvent.W1A.value:
                event = WorkerEvent.W1B.value
            if event.startswith("W") and attempt_id and state.attempt_id != attempt_id:
                self._emit(
                    w,
                    facts,
                    "calculation.trigger_rejected",
                    {
                        "scope": scope,
                        "attempt_id": attempt_id,
                        "reason": "attempt no longer pending",
                    },
                    scope=scope,
                )
                return None

        ctx = part_e.Context(
            validation_ok=validation_ok,
            selectable=selectable is not None,
            affected=affected,
            reason=reason or part_e.REASON_NO_SELECTABLE,
            validation_reason=validation_reason,
        )
        out = part_e.evaluate(state.status, event, ctx)
        if out.impossible:
            for fact in out.facts:
                self._emit(
                    w,
                    facts,
                    fact.split("(")[0],
                    {"reason": "impossible combination", "cell": out.cell_id, "variant": out.variant},
                    scope=scope,
                )
            return None

        reading_id = selectable or state.reading_id
        new_attempt: str | None = None
        bound = self._fingerprint(w, scope)
        if out.target is CalcStatus.PENDING:
            new_attempt = _new_id("att")
            bound = self._fingerprint(w, scope)
        old_attempt = state.attempt_id

        for fact in out.facts:
            ftype = fact.split("(")[0]
            payload: dict[str, Any] = {
                "scope": scope,
                "cell": out.cell_id,
                "variant": out.variant,
                "classification": out.classification,
            }
            if ftype == part_e.PENDING or ftype == part_e.REOPEN or ftype == part_e.REPLACEMENT:
                payload.update(
                    {
                        "reading_id": reading_id,
                        "attempt_id": new_attempt,
                        "bound_inputs": bound,
                    }
                )
            elif ftype == part_e.INVALIDATED_PENDING:
                payload["attempt_id"] = old_attempt
            elif ftype == part_e.BOUND_INPUT:
                payload["result"] = "affected" if "result='affected'" in fact else "unaffected"
                payload["attempt_id"] = attempt_id or old_attempt
                payload["bound_inputs"] = bound
            elif ftype == part_e.COMPUTED:
                payload.update(
                    {
                        "reading_id": reading_id,
                        "attempt_id": attempt_id or old_attempt,
                        "value": str(worker_value) if worker_value is not None else str(
                            w.readings[reading_id].dose.value_mSv if reading_id in w.readings else 0
                        ),
                        "config_version": w.config.config_version,
                        "computed_at": utcnow().isoformat(),
                    }
                )
            elif ftype == part_e.UNAVAILABLE or ftype == part_e.TRIGGER_REJECTED:
                if "reason=" in fact:
                    payload["reason"] = fact.split("reason=", 1)[1].strip(")'\"")
            self._emit(w, facts, ftype, payload, scope=scope)

        # The Part E target is authoritative over individual fact ordering.
        st = w.calc(scope)
        if out.target is not None:
            st.status = out.target
        if out.target is CalcStatus.PENDING:
            st.attempt_id = new_attempt
            st.bound_inputs = bound
            st.reading_id = reading_id
        elif out.target is CalcStatus.UNAVAILABLE:
            st.attempt_id = None
            st.reason = next(
                (f.split("reason=", 1)[1].strip(")'\"") for f in out.facts if "reason=" in f), None
            )
        elif out.target is CalcStatus.COMPUTED:
            st.reading_id = reading_id
            if worker_value is not None:
                st.value = worker_value
            st.attempt_id = None

        if out.target is CalcStatus.PENDING:
            return {
                "action_id": new_attempt,
                "action_type": "recalculation_requested",
                "payload": {
                    "scope": scope,
                    "attempt_id": new_attempt,
                    "reading_id": reading_id,
                    "bound_inputs": bound,
                    "cell": out.cell_id,
                },
            }
        return None

    def complete_recalculation(
        self,
        scope: str,
        attempt_id: str,
        event: str,
        *,
        actor: str,
        value: Decimal | str | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            if scope not in self.world.scopes:
                raise DomainError("not_found", "scope not found", 404)
            if event not in (WorkerEvent.W1A.value, WorkerEvent.W1B.value, WorkerEvent.W2.value, WorkerEvent.W3.value):
                raise DomainError("validation_failed", "unknown worker event", 422)
            expected = self._logical_fence(scope)
            w, facts = self._plan()
            state = w.calc(scope)
            if state.status is not CalcStatus.PENDING or state.attempt_id != attempt_id:
                self._emit(
                    w,
                    facts,
                    "calculation.trigger_rejected",
                    {"scope": scope, "attempt_id": attempt_id, "reason": "attempt no longer pending"},
                    scope=scope,
                )
                return self._commit(scope, w, facts, actor=actor, expected_fence=expected)
            outbox = self._plan_trigger(
                w,
                facts,
                scope,
                event,
                actor=actor,
                attempt_id=attempt_id,
                worker_value=Decimal(str(value)) if value is not None else None,
            )
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected, outbox=outbox)

    def stale_watchdog(self, scope: str, *, actor: str = "watchdog") -> dict[str, Any] | None:
        """DR-08: detect a pending attempt whose bound inputs drifted (T9 in pending)."""
        with self.lock:
            state = self.world.calcs.get(scope)
            if state is None or state.status is not CalcStatus.PENDING or not state.attempt_id:
                return None
            if self._fingerprint(self.world, scope) == state.bound_inputs:
                return None
            # equivalent to worker-detected input change; new attempt in same tx
            return self.complete_recalculation(
                scope, state.attempt_id, WorkerEvent.W1B.value, actor=actor
            )

    # ------------------------------------------------------- eligibility use
    def eligibility(
        self,
        scope: str,
        *,
        purpose: str = "display",
        use: str = "display",
        reading_id: str | None = None,
        snapshot_seq: int | None = None,
        rso_reviewed: bool = False,
        second_approver: bool = False,
        break_glass: bool = False,
        decision_maker: str | None = None,
    ) -> elig.Eligibility:
        w = self.world
        sc = w.scopes.get(scope)
        if sc is None:
            raise DomainError("not_found", "scope not found", 404)
        rid = reading_id or sc.active_reading_id
        candidates = []
        selectable = sc.active_reading_id
        lineage = w.lineage_for(scope)
        if lineage:
            candidates = lineage.candidates()
        reading = w.readings.get(rid) if rid else None
        if reading is None:
            any_candidate = (
                w.readings.get(candidates[0]) if candidates else next(
                    (r for r in w.readings.values() if r.scope_key == scope), None
                )
            )
            if any_candidate is None:
                raise DomainError("not_found", "no reading in scope", 404)
            reading = any_candidate
            lineage = w.lineages[reading.lineage_id]
        required = self.store.max_scope_seq(scope)
        return elig.evaluate_eligibility(
            reading=reading,
            lineage=lineage,
            scope=sc,
            config=w.config,
            candidates=candidates,
            selectable_id=selectable,
            calc=w.calcs.get(scope),
            use=elig.UseContext(
                purpose=purpose,
                use=use,
                snapshot_seq=snapshot_seq,
                required_seq=required if snapshot_seq is not None else None,
                rso_reviewed=rso_reviewed,
                second_approver=second_approver,
                break_glass=break_glass,
                decision_maker=decision_maker,
            ),
        )

    def record_consequential_use(
        self,
        scope: str,
        *,
        actor: str,
        use: str,
        snapshot_seq: int | None,
        second_approver: bool = False,
        break_glass: bool = False,
        expected_fence: int | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            sc = self.world.scopes.get(scope)
            if sc is None:
                raise DomainError("not_found", "scope not found", 404)
            self._require_fence(scope, expected_fence)
            head = self.store.last_seq()
            if snapshot_seq is not None and snapshot_seq > head:
                raise DomainError(
                    "invalid_snapshot", "snapshot sequence is ahead of the committed head", 409
                )
            result = self.eligibility(
                scope,
                purpose="consequential",
                use=use,
                snapshot_seq=snapshot_seq,
                rso_reviewed=True,
                second_approver=second_approver,
                break_glass=break_glass,
                decision_maker=actor,
            )
            expected = self._logical_fence(scope)
            w, facts = self._plan()
            if not result.eligible:
                self._emit(
                    w,
                    facts,
                    "reading.consequential_use_blocked",
                    {
                        "scope_key": scope,
                        "reading_id": result.snapshot["reading_id"],
                        "failed_condition": result.failed_condition,
                        "checks": result.checks,
                        "use": use,
                        "classified": "blocked",
                    },
                    scope=scope,
                )
                self._commit(scope, w, facts, actor=actor, expected_fence=expected)
                raise DomainError(
                    "read_barrier_failed" if result.failed_condition == "read_barrier" else "ineligible",
                    f"consequential use blocked: {result.failed_condition}",
                    409,
                )
            self._emit(
                w,
                facts,
                "reading.consequential_use",
                {
                    "scope_key": scope,
                    "reading_id": result.snapshot["reading_id"],
                    "use": use,
                    "eligibility_snapshot": result.snapshot,
                    "decision_maker": actor,
                },
                scope=scope,
            )
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected)

    def log_ingestion_event(
        self, *, actor: str, event: str, payload: dict[str, Any], scope: str = "ingestion"
    ) -> dict[str, Any]:
        with self.lock:
            expected = self._logical_fence(scope)
            w, facts = self._plan()
            self._emit(w, facts, event, payload, scope=scope)
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected)

    # --------------------------------------------------------- notifications
    def open_notification(
        self,
        *,
        parent_id: str,
        subject: str,
        channel: str,
        target: str,
        canonical_target: str,
        actor: str,
        scope: str = "notification",
    ) -> dict[str, Any]:
        with self.lock:
            expected = self._logical_fence(scope)
            w, facts = self._plan()
            self._emit(
                w,
                facts,
                "notification.episode_opened",
                {"parent_id": parent_id, "episode": 1, "subject": subject},
                scope=scope,
            )
            n = Notification(parent_id=parent_id, subject=subject)
            w.notifications[parent_id] = n
            attempt_id = _new_id("ntf")
            self._emit(
                w,
                facts,
                "notification.attempt_opened",
                {
                    "parent_id": parent_id,
                    "attempt_id": attempt_id,
                    "episode": 1,
                    "channel": channel,
                    "target": target,
                    "canonical_target": canonical_target,
                },
                scope=scope,
            )
            self._emit(
                w,
                facts,
                "notification.aggregate_status_changed",
                {"parent_id": parent_id, "status": NotificationStatus.IN_PROGRESS.value},
                scope=scope,
            )
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected)

    def record_delivery(
        self,
        parent_id: str,
        attempt_id: str,
        *,
        transport_accepted: bool,
        recipient_matched: bool,
        actor: str,
        scope: str = "notification",
    ) -> dict[str, Any]:
        with self.lock:
            n = self.world.notifications.get(parent_id)
            if n is None or attempt_id not in n.attempts:
                raise DomainError("not_found", "notification attempt not found", 404)
            expected = self._logical_fence(scope)
            w, facts = self._plan()
            n = w.notifications[parent_id]
            attempt = n.attempts[attempt_id]
            if attempt.invalidated:
                raise DomainError("conflict", "attempt is invalidated", 409)
            if attempt.target != attempt.canonical_target:
                recipient_matched = False  # never claim a match to an unverified target
            self._emit(
                w,
                facts,
                "notification.transport_accepted" if transport_accepted else "notification.transport_rejected",
                {"parent_id": parent_id, "attempt_id": attempt_id},
                scope=scope,
            )
            self._emit(
                w,
                facts,
                "notification.recipient_matched" if recipient_matched else "notification.recipient_mismatch",
                {"parent_id": parent_id, "attempt_id": attempt_id},
                scope=scope,
            )
            ok = transport_accepted and recipient_matched
            self._emit(
                w,
                facts,
                "notification.attempt_closed",
                {"parent_id": parent_id, "attempt_id": attempt_id, "outcome": "success" if ok else "failure"},
                scope=scope,
            )
            if ok:
                self._emit(
                    w,
                    facts,
                    "notification.aggregate_status_changed",
                    {"parent_id": parent_id, "status": NotificationStatus.SUCCESSFUL.value},
                    scope=scope,
                )
            else:
                self._emit(
                    w,
                    facts,
                    "notification.aggregate_status_changed",
                    {"parent_id": parent_id, "status": NotificationStatus.ESCALATED.value},
                    scope=scope,
                )
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected)

    def retry_notification(self, parent_id: str, *, actor: str, scope: str = "notification") -> dict[str, Any]:
        with self.lock:
            n = self.world.notifications.get(parent_id)
            if n is None:
                raise DomainError("not_found", "notification not found", 404)
            expected = self._logical_fence(scope)
            w, facts = self._plan()
            n = w.notifications[parent_id]
            prior_success = n.current_success() is not None
            if prior_success:
                raise DomainError("conflict", "notification already successful", 409)
            current_episode = n.episode
            closes_episode = all(a.closed is not None or a.invalidated for a in n.attempts.values())
            if closes_episode:
                self._emit(
                    w,
                    facts,
                    "notification.episode_exhausted",
                    {"parent_id": parent_id, "episode": current_episode},
                    scope=scope,
                )
                new_episode = current_episode + 1
                self._emit(
                    w,
                    facts,
                    "notification.episode_reopened",
                    {"parent_id": parent_id, "closed_episode": current_episode, "episode": new_episode},
                    scope=scope,
                )
            else:
                new_episode = current_episode
            attempt_id = _new_id("ntf")
            source = next(iter(n.attempts.values()))
            self._emit(
                w,
                facts,
                "notification.attempt_opened",
                {
                    "parent_id": parent_id,
                    "attempt_id": attempt_id,
                    "episode": new_episode,
                    "channel": source.channel,
                    "target": source.target,
                    "canonical_target": source.canonical_target,
                },
                scope=scope,
            )
            self._emit(
                w,
                facts,
                "notification.aggregate_status_changed",
                {"parent_id": parent_id, "status": NotificationStatus.IN_PROGRESS.value},
                scope=scope,
            )
            n.episode = new_episode
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected)

    def invalidate_notification(
        self, parent_id: str, attempt_id: str, *, reason: str, actor: str, scope: str = "notification"
    ) -> dict[str, Any]:
        with self.lock:
            n = self.world.notifications.get(parent_id)
            if n is None or attempt_id not in n.attempts:
                raise DomainError("not_found", "notification attempt not found", 404)
            expected = self._logical_fence(scope)
            w, facts = self._plan()
            self._emit(
                w,
                facts,
                "notification.fact_invalidated",
                {"parent_id": parent_id, "attempt_id": attempt_id, "reason": reason},
                scope=scope,
            )
            n = w.notifications[parent_id]
            a = n.attempts[attempt_id]
            a.invalidated = True
            a.invalidated_reason = reason
            status = n.recompute()
            if status is NotificationStatus.EXHAUSTED and not n.exhausted_episodes:
                self._emit(
                    w,
                    facts,
                    "notification.episode_exhausted",
                    {"parent_id": parent_id, "episode": n.episode},
                    scope=scope,
                )
            self._emit(
                w,
                facts,
                "notification.aggregate_status_changed",
                {"parent_id": parent_id, "status": status.value},
                scope=scope,
            )
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected)

    def acknowledge_notification(
        self, parent_id: str, attempt_id: str, *, actor: str, scope: str = "notification"
    ) -> dict[str, Any]:
        with self.lock:
            n = self.world.notifications.get(parent_id)
            if n is None or attempt_id not in n.attempts:
                raise DomainError("not_found", "notification attempt not found", 404)
            expected = self._logical_fence(scope)
            w, facts = self._plan()
            self._emit(
                w,
                facts,
                "notification.acknowledged",
                {"parent_id": parent_id, "attempt_id": attempt_id},
                scope=scope,
            )
            return self._commit(scope, w, facts, actor=actor, expected_fence=expected)

    # ------------------------------------------------------------ outbox/ops
    def dispatch_outbox(self, *, actor: str = "outbox-worker") -> list[dict[str, Any]]:
        out = []
        for row in self.store.pending_outbox():
            resolved = self.store.resolve_outbox(row["id"], "dispatch")
            final = resolved["status"]
            fact = (
                "committed_external_dispatched"
                if final == "dispatched"
                else "committed_external_cancelled"
            )
            with self.lock:
                expected = self.store.get_fence(row["scope"])
                w, facts = self._plan()
                self._emit(
                    w,
                    facts,
                    fact,
                    {
                        "action_id": row["action_id"],
                        "action_type": row["action_type"],
                        "outbox_id": row["id"],
                        "expected_fence": row["expected_fence"],
                        "fence_now": resolved.get("fence_now"),
                        "materially_different_effect": False,
                    },
                    scope=row["scope"],
                )
                self._commit(
                    row["scope"], w, facts, actor=actor, expected_fence=expected, bump=False
                )
            out.append(resolved)
        return out

    def anchor(self, *, actor: str = "anchor-worker") -> dict[str, Any] | None:
        return self.store.anchor()

    def verify_audit(self) -> dict[str, Any]:
        return self.store.verify()

    # ------------------------------------------------------------- read views
    def _career_summary(self, person_ref: str | None, quantity: str) -> dict[str, Any] | None:
        """Lifetime external cumulative dose, one latest computed scope per year."""
        if not person_ref:
            return None
        by_year: dict[str, float] = {}
        for sc in self.world.scopes.values():
            if sc.key in self.world.hidden_scopes:
                continue
            rid = sc.active_reading_id
            reading = self.world.readings.get(rid) if rid else None
            if reading is None or reading.person_ref != person_ref:
                continue
            if reading.dose.quantity != quantity or reading.placement == "internal":
                continue
            calc = self.world.calcs.get(sc.key)
            if calc is None or calc.status is not CalcStatus.COMPUTED or calc.value is None:
                continue
            year = reading.period_end[:4]
            by_year[year] = max(by_year.get(year, 0.0), float(calc.value))
        total = sum(by_year.values())
        limit = self.world.config.career_limit_mSv
        fraction = (total / float(limit)) if limit is not None and float(limit) > 0 else None
        return {
            "cumulative_mSv": round(total, 4),
            "limit_mSv": str(limit) if limit is not None else None,
            "fraction": round(fraction, 6) if fraction is not None else None,
            "years": len(by_year),
            "unit": QUANTITY_UNITS.get(self.world.config.quantity, "mSv"),
        }

    def scope_view(self, scope: str, *, role: Role = Role.RSO) -> dict[str, Any]:
        w = self.world
        sc = w.scopes.get(scope)
        if sc is None:
            raise DomainError("not_found", "scope not found", 404)
        lin = w.lineage_for(scope)
        reading = w.readings.get(sc.active_reading_id) if sc.active_reading_id else None
        candidates = lin.candidates() if lin else []
        if reading is None:
            reading = next(
                (w.readings[c] for c in candidates if c in w.readings), None
            )
            if reading is None:
                reading = next((r for r in w.readings.values() if r.scope_key == scope), None)
        calc = w.calcs.get(scope, CalcState())
        result = None
        if reading is not None:
            result = self.eligibility(scope, purpose="display", reading_id=reading.id)
        comparison = elig.limit_comparison(
            reading,
            w.config,
            eligible=bool(result and result.eligible),
            reason=result.failed_condition if result else "no reading",
        )
        hidden = None
        if role is Role.PHYSICIAN and reading and reading.person_ref != "self":
            hidden = "not_authorized: physician may only view own readings"
        return {
            "key": scope,
            "badge_id": reading.badge_id if reading else None,
            "person_ref": reading.person_ref if reading else None,
            "active_reading": reading.json() if reading else None,
            "active_reading_id": sc.active_reading_id,
            "display_state": elig.display_state(reading, lin, sc) if reading and lin else None,
            "candidates": candidates,
            "selection_reason": sc.selection_reason,
            "lineage": lin.json() if lin else None,
            "lineages": [w.lineages[l].json() for l in sc.lineage_ids if l in w.lineages],
            "competing": sc.competing,
            "designated_lineage": sc.designated_lineage,
            "calc": calc.json(),
            "eligibility": result.json() if result else None,
            "comparison": comparison,
            "career": self._career_summary(reading.person_ref if reading else None, w.config.quantity),
            "fence": sc.fence,
            "last_seq": self.store.max_scope_seq(scope),
            "notification": next(
                (n.json() for n in w.notifications.values() if n.subject == scope), None
            ),
            "hidden": hidden,
        }

    def scope_views(self, *, role: Role = Role.RSO) -> list[dict[str, Any]]:
        return [self.scope_view(k, role=role) for k in sorted(self.world.scopes)]

    def audit_view(self, after: int = 0, limit: int = 200) -> dict[str, Any]:
        rows = self.store.facts(after=after, limit=limit)
        cleaned = [
            {
                "seq": r["seq"],
                "type": r["type"],
                "scope": r["scope"],
                "actor": r["actor"],
                "at": r["at"],
                "hash": r["hash"],
                "prev_hash": r["prev_hash"],
                "payload": r["payload"],
            }
            for r in rows
        ]
        anchors = self.store.anchors()
        return {
            "facts": cleaned,
            "next": cleaned[-1]["seq"] if cleaned else after,
            "anchor": {
                "last_anchored_seq": anchors[-1]["last_seq"] if anchors else 0,
                "anchors": len(anchors),
                "head": self.store.head()["hash"] if self.store.head() else None,
            },
        }

    def stats(self) -> dict[str, Any]:
        w = self.world
        return {
            "readings": len(w.readings),
            "lineages": len(w.lineages),
            "scopes": len(w.scopes),
            "calculated": sum(1 for c in w.calcs.values() if c.status is CalcStatus.COMPUTED),
            "pending": sum(1 for c in w.calcs.values() if c.status is CalcStatus.PENDING),
            "unavailable": sum(1 for c in w.calcs.values() if c.status is CalcStatus.UNAVAILABLE),
            "quarantined": sum(1 for l in w.lineages.values() if l.quarantine),
            "competing": sum(1 for s in w.scopes.values() if s.competing),
            "notifications": len(w.notifications),
            "facts": self._seq,
            "audit_ok": self.store.verify()["ok"],
            "forecasts_enabled": w.config.forecasts_enabled,
        }

    def rebuild_from_facts(self) -> None:
        with self.lock:
            facts = self.store.all_facts()
            self.world = rebuild(facts, self.world.config)
            self._seq = facts[-1]["seq"] if facts else 0
