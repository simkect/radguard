from __future__ import annotations

from radguard.seed import seed_demo


def test_seed_is_deterministic_and_covers_states(service):
    seed_demo(service)
    views = {v["key"]: v for v in service.scope_views()}
    assert len(views) == 7
    states = {v["display_state"] for v in views.values()}
    assert "authoritative" in states
    assert "quarantine" in states
    assert "scope_ambiguous" in states
    assert "excluded" in states
    assert service.store.verify()["ok"] is True
    assert service.world.notifications["ntf-B1042-1"].aggregate.value == "Successful"
    assert any(v["calc"]["status"] == "PendingRecalculation" for v in views.values())
    # seed is idempotent
    before = service.store.last_seq()
    seed_demo(service)
    assert service.store.last_seq() == before
