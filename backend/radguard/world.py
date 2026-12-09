"""In-memory projections rebuilt from the authoritative fact log.

The replay contract (§7.22/§7.40): facts are applied in local-sequence order to
rebuild state; projections are never the source of truth.  Every fact payload is
self-contained so replay after a crash produces an identical world.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .model import (
    Attempt,
    CalcState,
    CalcStatus,
    Config,
    Disposition,
    Dose,
    EdgeSemantics,
    Lineage,
    Notification,
    NotificationStatus,
    Reading,
    Scope,
    Validity,
)


@dataclass
class World:
    config: Config = field(default_factory=Config)
    readings: dict[str, Reading] = field(default_factory=dict)
    lineages: dict[str, Lineage] = field(default_factory=dict)
    scopes: dict[str, Scope] = field(default_factory=dict)
    calcs: dict[str, CalcState] = field(default_factory=dict)
    notifications: dict[str, Notification] = field(default_factory=dict)
    provider_events: dict[str, str] = field(default_factory=dict)  # provider_event_id -> reading id
    designation_version: int = 0
    ordering_version: int = 0
    hidden_scopes: dict[str, str] = field(default_factory=dict)

    # ---------------------------------------------------------------- helpers
    def scope(self, key: str) -> Scope:
        if key not in self.scopes:
            self.scopes[key] = Scope(key=key)
        return self.scopes[key]

    def calc(self, key: str) -> CalcState:
        if key not in self.calcs:
            self.calcs[key] = CalcState()
        return self.calcs[key]

    def lineage_for(self, scope_key: str) -> Lineage | None:
        scope = self.scopes.get(scope_key)
        if not scope or not scope.lineage_ids:
            return None
        if scope.designated_lineage and scope.designated_lineage in self.lineages:
            return self.lineages[scope.designated_lineage]
        return self.lineages[scope.lineage_ids[0]]

    def selectable(self, scope_key: str) -> tuple[str | None, list[str], str | None]:
        """Return (selectable_id, candidates, reason)."""
        scope = self.scopes.get(scope_key)
        if scope is None:
            return None, [], "unknown scope"
        if scope.competing:
            return None, [], "scope ambiguous; competing lineages"
        lineage = self.lineage_for(scope_key)
        if lineage is None:
            return None, [], "no lineage"
        candidates = lineage.candidates()
        if lineage.quarantine:
            return None, candidates, f"lineage quarantined: {lineage.quarantine_reason}"
        if not candidates:
            return None, candidates, "no graph candidate"
        if len(candidates) > 1:
            if lineage.ordering_choice in candidates:
                return lineage.ordering_choice, candidates, "provider ordering resolved"
            return None, candidates, "intra-lineage ambiguity"
        cand = self.readings.get(candidates[0])
        if cand is None:
            return None, candidates, "candidate missing"
        if not cand.reconstruction_committed:
            return None, candidates, "reconstruction in progress"
        if not cand.eligible_validity:
            return None, candidates, f"validity {cand.validity.value}"
        if cand.disposition is not Disposition.ACTIVE:
            return None, candidates, "excluded"
        if cand.disputed:
            return None, candidates, "disputed"
        return cand.id, candidates, None

    def required_seq(self, scope_key: str) -> int:
        scope = self.scopes.get(scope_key)
        return scope.last_seq if scope else 0

    def json_snapshot(self) -> dict[str, Any]:
        return {
            "config": self.config.json(),
            "readings": {k: v.json() for k, v in self.readings.items()},
            "lineages": {k: v.json() for k, v in self.lineages.items()},
            "scopes": {k: v.json() for k, v in self.scopes.items()},
            "calcs": {k: v.json() for k, v in self.calcs.items()},
            "notifications": {k: v.json() for k, v in self.notifications.items()},
        }


def _reading_from_payload(payload: dict[str, Any]) -> Reading:
    dose = Dose(
        value_mSv=Decimal(str(payload["dose"]["value"])),
        quantity=payload["dose"]["quantity"],
        unit=payload["dose"]["unit"],
    )
    return Reading(
        id=payload["id"],
        lineage_id=payload["lineage_id"],
        scope_key=payload["scope_key"],
        badge_id=payload["badge_id"],
        person_ref=payload["person_ref"],
        dose=dose,
        placement=payload["placement"],
        period_start=payload["period"]["start"],
        period_end=payload["period"]["end"],
        provider=payload.get("provider"),
        provider_event_id=payload.get("provider_event_id"),
        source_kind=payload.get("source_kind", "manual"),
        received_at=payload.get("received_at", ""),
        supersedes=payload.get("supersedes"),
        replaces=payload.get("replaces"),
        correction_of=payload.get("correction_of"),
        evidence=payload.get("evidence", {}),
        incomplete_reasons=list(payload.get("incomplete_reasons", [])),
        validity=Validity(payload.get("validity", "provisional")),
    )


def apply_fact(w: World, fact: dict[str, Any]) -> None:
    _apply_fact(w, fact)
    scope_key = fact.get("scope") or fact.get("payload", {}).get("scope_key")
    if scope_key and scope_key in w.scopes:
        w.scopes[scope_key].last_seq = fact["seq"]


def _apply_fact(w: World, fact: dict[str, Any]) -> None:
    t = fact["type"]
    p = fact.get("payload", {})
    scope_key = fact.get("scope") or p.get("scope_key")

    if t == "reading.received":
        rid = p["id"]
        if rid in w.readings:
            return
        r = _reading_from_payload(p)
        w.readings[rid] = r
        lin = w.lineages.get(r.lineage_id)
        if lin is None:
            lin = Lineage(
                id=r.lineage_id,
                scope_key=r.scope_key,
                badge_id=r.badge_id,
                quantity=r.dose.quantity,
                placement=r.placement,
                period_start=r.period_start,
                period_end=r.period_end,
                semantics=w.config.semantics,
            )
            w.lineages[lin.id] = lin
        if r.id not in lin.readings:
            lin.readings.append(r.id)
        sc = w.scope(r.scope_key)
        if lin.id not in sc.lineage_ids:
            sc.lineage_ids.append(lin.id)
        if r.provider_event_id:
            w.provider_events[r.provider_event_id] = r.id
        sc.last_seq = fact["seq"]
        return

    if t == "lineage.created":
        lid = p["lineage_id"]
        if lid not in w.lineages:
            w.lineages[lid] = Lineage(
                id=lid,
                scope_key=p["scope_key"],
                badge_id=p.get("badge_id", ""),
                quantity=p.get("quantity", w.config.quantity),
                placement=p.get("placement", ""),
                period_start=p.get("period_start", ""),
                period_end=p.get("period_end", ""),
                semantics=EdgeSemantics(p.get("semantics", w.config.semantics.value)),
            )
        return

    if t == "provider.supersedes_recorded":
        lin = w.lineages.get(p["lineage_id"])
        if lin:
            lin.current_edges.add((p["successor"], p["predecessor"]))
        return

    if t == "provider.semantics_changed":
        lin = w.lineages.get(p["lineage_id"])
        if lin:
            lin.semantics = EdgeSemantics(p["to"])
        return

    if t == "provider.replaces_recorded":
        lin = w.lineages.get(p["lineage_id"])
        if lin:
            old = tuple(p["old"])
            new = tuple(p["new"])
            lin.current_edges.discard(old)
            lin.historical_edges.add(old)
            lin.current_edges.add(new)
        return

    if t == "lineage.quarantine_set":
        lin = w.lineages.get(p["lineage_id"])
        if lin:
            lin.quarantine = True
            lin.quarantine_reason = p.get("reason")
        return

    if t == "lineage.quarantine_cleared":
        lin = w.lineages.get(p["lineage_id"])
        if lin:
            lin.quarantine = False
            lin.quarantine_reason = None
            if p.get("ordering"):
                lin.ordering_choice = p["ordering"]
        return

    if t == "provider.ordering_resolution":
        lin = w.lineages.get(p["lineage_id"])
        if lin:
            lin.ordering_choice = p["chosen"]
            w.ordering_version += 1
        return

    if t == "reading.validated_provider":
        r = w.readings.get(p["reading_id"])
        if r:
            r.validity = Validity.VALIDATED_PROVIDER
            r.version += 1
            r.evidence.update(p.get("evidence", {}))
            r.reconstruction_committed = bool(p.get("reconstruction_committed", True))
        return

    if t == "reading.validated_rso_exception":
        r = w.readings.get(p["reading_id"])
        if r:
            r.validity = Validity.VALIDATED_RSO_EXCEPTION
            r.version += 1
            r.reconstruction_committed = True
            r.evidence["basis"] = p.get("basis", "RSO-reviewed exception")
        return

    if t == "reading.incomplete":
        r = w.readings.get(p["reading_id"])
        if r:
            r.validity = Validity.INCOMPLETE
            r.incomplete_reasons = list(p.get("reasons", []))
            r.version += 1
        return

    if t == "reading.provider_unidentified":
        r = w.readings.get(p["reading_id"])
        if r:
            r.validity = Validity.INCOMPLETE
            r.incomplete_reasons = list(p.get("missing", ["provider evidence"]))
            r.version += 1
        return

    if t == "reading.superseded":
        r = w.readings.get(p["reading_id"])
        if r:
            r.superseded_historical = True
            r.version += 1
        return

    if t == "reading.disputed":
        r = w.readings.get(p["reading_id"])
        if r:
            r.disputed = True
            r.version += 1
        return

    if t in (
        "reading.dispute_resolved_by_supersession",
        "reading.dispute_resolved_rso_exception",
        "reading.dispute_withdrawn",
    ):
        r = w.readings.get(p["reading_id"])
        if r:
            r.disputed = False
            r.version += 1
        return

    if t == "reading.excluded":
        r = w.readings.get(p["reading_id"])
        if r:
            r.disposition = Disposition.EXCLUDED
            r.version += 1
        return

    if t == "reading.reincluded":
        r = w.readings.get(p["reading_id"])
        if r:
            r.disposition = Disposition.ACTIVE
            r.version += 1
        return

    if t == "lineage.reconstruction_committed":
        lin = w.lineages.get(p["lineage_id"])
        if lin:
            lin.reconstruction_version = int(p.get("version", lin.reconstruction_version + 1))
            for rid in lin.readings:
                w.readings[rid].reconstruction_committed = True
        return

    if t == "scope.competing_lineages_ambiguous":
        sc = w.scope(p["scope_key"])
        sc.competing = True
        sc.active_reading_id = None
        sc.selection_reason = "competing lineages"
        return

    if t == "scope.competing_lineages_resolved":
        sc = w.scope(p["scope_key"])
        sc.competing = False
        return

    if t == "reading.invalidated_by_competing_lineage":
        sc = w.scope(p["scope_key"])
        sc.active_reading_id = None
        sc.selection_reason = "invalidated by competing lineage"
        return

    if t == "reading.selection_restored":
        sc = w.scope(p["scope_key"])
        sc.active_reading_id = p["reading_id"]
        sc.selection_reason = p.get("reason", "restored")
        return

    if t == "graph.candidate_recorded":
        return  # audit-only; selection itself is recorded by graph.selectable_recorded

    if t == "graph.selectable_recorded":
        sc = w.scope(p["scope_key"])
        sc.active_reading_id = p.get("reading_id")
        sc.selection_reason = p.get("reason")
        return

    if t == "designation.selection_only":
        sc = w.scope(p["scope_key"])
        sc.designated_lineage = p["lineage_id"]
        sc.competing = False
        w.designation_version += 1
        return

    if t == "designation.revoked":
        sc = w.scope(p["scope_key"])
        if sc.designated_lineage == p.get("lineage_id"):
            sc.designated_lineage = None
        w.designation_version += 1
        return

    if t == "config.version_changed":
        w.config.config_version = p["config_version"]
        return

    if t == "reading.consequential_use":
        return  # audit fact only

    # ------------------------------- calculations -------------------------
    if t == "calculation.pending_recalculation" or t == "calculation.reopen_enqueued":
        st = w.calc(scope_key)
        st.status = CalcStatus.PENDING
        st.attempt_id = p.get("attempt_id")
        st.reading_id = p.get("reading_id", w.scopes.get(scope_key, Scope(scope_key)).active_reading_id)
        st.bound_inputs = p.get("bound_inputs", {})
        st.reason = None
        st.value = None
        return

    if t == "calculation.replacement_enqueued":
        st = w.calc(scope_key)
        st.status = CalcStatus.PENDING
        st.attempt_id = p.get("attempt_id")
        st.reading_id = p.get("reading_id", st.reading_id)
        st.bound_inputs = p.get("bound_inputs", st.bound_inputs)
        st.reason = None
        st.value = None
        return

    if t == "calculation.invalidated_old_computed_result":
        st = w.calc(scope_key)
        st.value = None
        return

    if t == "calculation.invalidated_pending_attempt":
        st = w.calc(scope_key)
        if st.attempt_id == p.get("attempt_id"):
            st.attempt_id = None
        return

    if t == "calculation.unavailable":
        st = w.calc(scope_key)
        st.status = CalcStatus.UNAVAILABLE
        st.reason = p.get("reason")
        st.attempt_id = None
        st.value = None
        st.reading_id = p.get("reading_id", st.reading_id)
        return

    if t == "calculation.computed":
        st = w.calc(scope_key)
        st.status = CalcStatus.COMPUTED
        st.reading_id = p.get("reading_id", st.reading_id)
        st.attempt_id = None
        st.value = Decimal(str(p["value"])) if p.get("value") is not None else None
        st.computed_at = p.get("computed_at") or fact.get("at")
        st.config_version = p.get("config_version", w.config.config_version)
        return

    if t == "calculation.recomputed":
        st = w.calc(scope_key)
        st.status = CalcStatus.COMPUTED
        if p.get("value") is not None:
            st.value = Decimal(str(p["value"]))
        return

    if t == "calculation.recalculation_retry":
        return

    if t == "calculation.trigger_rejected":
        return

    if t == "calculation.trigger_not_applicable":
        return

    if t == "calculation.trigger_acknowledged":
        return

    if t == "calculation.bound_input_test":
        return

    if t == "calculation.combination_impossible":
        return

    if t == "trigger.validation_failed":
        return

    if t == "designation.rejected_intra_lineage_ambiguous":
        return

    if t.startswith("designation.rejected"):
        return

    # ------------------------------- notifications ------------------------
    if t in ("notification.episode_opened", "notification.episode_reopened"):
        n = w.notifications.get(p["parent_id"])
        if n is None:
            n = Notification(parent_id=p["parent_id"], subject=p.get("subject", ""))
            w.notifications[p["parent_id"]] = n
        n.episode = int(p["episode"])
        if n.episode not in n.opened_episodes:
            n.opened_episodes.append(n.episode)
        return

    if t == "notification.attempt_opened":
        n = w.notifications.get(p["parent_id"])
        if n is None:
            n = Notification(parent_id=p["parent_id"], subject=p.get("subject", ""))
            w.notifications[p["parent_id"]] = n
        n.attempts[p["attempt_id"]] = Attempt(
                id=p["attempt_id"],
                episode=int(p["episode"]),
                channel=p["channel"],
                target=p["target"],
                canonical_target=p["canonical_target"],
                opened_seq=fact["seq"],
            )
        return

    if t == "notification.transport_accepted":
        n = w.notifications.get(p["parent_id"])
        a = n.attempts.get(p["attempt_id"]) if n else None
        if a:
            a.transport = "accepted"
        return

    if t == "notification.transport_rejected":
        n = w.notifications.get(p["parent_id"])
        a = n.attempts.get(p["attempt_id"]) if n else None
        if a:
            a.transport = "rejected"
        return

    if t == "notification.recipient_matched":
        n = w.notifications.get(p["parent_id"])
        a = n.attempts.get(p["attempt_id"]) if n else None
        if a:
            a.recipient_match = True
        return

    if t == "notification.recipient_mismatch":
        n = w.notifications.get(p["parent_id"])
        a = n.attempts.get(p["attempt_id"]) if n else None
        if a:
            a.recipient_match = False
        return

    if t == "notification.attempt_closed":
        n = w.notifications.get(p["parent_id"])
        a = n.attempts.get(p["attempt_id"]) if n else None
        if a:
            a.closed = p.get("outcome", "failure")
        return

    if t == "notification.fact_invalidated":
        n = w.notifications.get(p["parent_id"])
        a = n.attempts.get(p["attempt_id"]) if n else None
        if a:
            a.invalidated = True
            a.invalidated_reason = p.get("reason")
        return

    if t == "notification.acknowledged":
        n = w.notifications.get(p["parent_id"])
        if n:
            n.acknowledged_historically = True
            a = n.attempts.get(p["attempt_id"])
            if a:
                a.acknowledged = True
                a.ack_seq = fact["seq"]
        return

    if t == "notification.episode_exhausted":
        n = w.notifications.get(p["parent_id"])
        if n and int(p["episode"]) not in n.exhausted_episodes:
            n.exhausted_episodes.append(int(p["episode"]))
        return

    if t == "notification.aggregate_status_changed":
        n = w.notifications.get(p["parent_id"])
        if n:
            n.aggregate = NotificationStatus(p["status"])
        return

    if t == "notification.escalated":
        return

    if t == "notification.invalidated":
        for n in w.notifications.values():
            if n.subject == p.get("subject"):
                for a in n.attempts.values():
                    if a.transport == "accepted" and a.recipient_match is True and not a.invalidated:
                        a.invalidated = True
                        a.invalidated_reason = p.get("reason", "source reading superseded")
                n.aggregate = n.recompute()
        return

    if t == "forecast.superseded":
        return


def rebuild(facts: list[dict[str, Any]], config: Config | None = None) -> World:
    w = World(config=config or Config())
    for f in facts:
        apply_fact(w, f)
    for sc in w.scopes.values():
        pass
    return w
