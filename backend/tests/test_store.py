from __future__ import annotations

import json

import pytest
from conftest import add_reading, reading_payload

from radguard.service import DomainError, RadGuardService
from radguard.store import FenceConflict


def test_fence_serializes_writers(store):
    store.append_facts(scope="s", facts=[{"type": "a", "payload": {}}], actor="t", expected_fence=0)
    with pytest.raises(FenceConflict):
        store.append_facts(scope="s", facts=[{"type": "b", "payload": {}}], actor="t", expected_fence=0)
    assert store.get_fence("s") == 1


def test_stale_fence_is_rejected_by_service(service):
    rid, scope = add_reading(service, reading_payload())
    stale = service.store.get_fence(scope) - 1
    with pytest.raises(DomainError) as exc:
        service.set_dispute(scope, rid, actor="rso", reason="x", expected_fence=stale)
    assert exc.value.code == "scope_fence_conflict"


def test_idempotency_replay_and_reuse(service):
    payload = reading_payload(event="idem-1")
    first = service.receive_reading(payload, actor="rso", idempotency_key="k1")
    second = service.receive_reading(payload, actor="rso", idempotency_key="k1")
    assert second.get("replayed") is True
    assert second["result"]["reading_id"] == first["reading_id"]
    with pytest.raises(DomainError) as exc:
        service.receive_reading(
            reading_payload(event="idem-2"), actor="rso", idempotency_key="k1"
        )
    assert exc.value.code == "idempotency_key_reuse"


def test_outbox_dispatch_is_fenced(service):
    add_reading(service, reading_payload(event="ob-1"), complete=False)
    results = service.dispatch_outbox()
    assert results
    assert results[0]["status"] == "dispatched"


def test_outbox_cancels_external_effect_after_fence_bump(service):
    rid, scope = add_reading(service, reading_payload(event="ob-2"), complete=False)
    service.set_dispute(scope, rid, actor="rso", reason="changed before dispatch")
    results = service.dispatch_outbox()
    assert results
    assert results[0]["status"] == "cancelled"
    types = [f["type"] for f in service.store.facts()]
    assert "committed_external_cancelled" in types
    # the action commit is not revoked
    assert "reading.disputed" in types


def test_audit_chain_detects_tampering(service):
    add_reading(service, reading_payload(event="tamper-1"))
    assert service.verify_audit()["ok"]
    row = service.store.conn.execute("SELECT seq, payload FROM facts ORDER BY seq LIMIT 1").fetchone()
    payload = json.loads(row["payload"])
    payload["tampered"] = True
    service.store.conn.execute(
        "UPDATE facts SET payload=%s WHERE seq=%s",
        (json.dumps(payload, sort_keys=True), row["seq"]),
    )
    result = service.verify_audit()
    assert result["ok"] is False
    assert any("hash mismatch" in e for e in result["errors"])


def test_replay_rebuilds_identical_projection(service):
    rid, scope = add_reading(service, reading_payload(event="replay-1"))
    before = service.scope_view(scope)
    fresh = RadGuardService(service.store, service.world.config)
    after = fresh.scope_view(scope)
    assert before["active_reading_id"] == after["active_reading_id"]
    assert before["calc"] == after["calc"]
    assert before["fence"] == after["fence"]
    assert fresh.store.verify()["ok"]


def test_anchor_and_inclusion_proof(service):
    add_reading(service, reading_payload(event="anchor-1"))
    anchor = service.anchor()
    assert anchor and anchor["count"] > 0
    proof = service.store.inclusion_proof(anchor["last_seq"])
    assert proof and proof["valid"] is True
    verify = service.verify_audit()
    assert verify["ok"] and verify["anchors"] == 1


def test_anchor_detects_truncated_chain(service):
    add_reading(service, reading_payload(event="trunc-1"))
    service.anchor()
    # Delete the last fact after anchoring: the anchor range no longer verifies.
    last = service.store.conn.execute("SELECT MAX(seq) AS s FROM facts").fetchone()["s"]
    service.store.conn.execute("DELETE FROM facts WHERE seq=%s", (last,))
    result = service.store.verify()
    assert result["ok"] is False


def test_audit_requires_all_facts_atomic(service):
    rid, scope = add_reading(service, reading_payload(event="atomic-1"))
    before = service.store.last_seq()
    result = service.set_exclusion(scope, rid, actor="rso", reason="test", excluded=True)
    rows = service.store.facts(after=before, limit=50)
    assert [r["type"] for r in rows] == result["facts"]
