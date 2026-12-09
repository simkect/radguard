from __future__ import annotations

import threading

from conftest import add_reading, reading_payload

from radguard.service import DomainError


def test_concurrent_actions_one_wins_one_conflicts(service):
    rid, scope = add_reading(service, reading_payload(event="conc-1"))
    fence = service.store.get_fence(scope)
    results: list[str] = []
    barrier = threading.Barrier(2)

    def act(reason: str) -> None:
        barrier.wait()
        try:
            service.set_dispute(
                scope, rid, actor="rso", reason=reason, expected_fence=fence
            )
            results.append("ok")
        except DomainError as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=act, args=(f"reason-{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(results) == ["ok", "scope_fence_conflict"]
    # exactly one dispute fact was committed
    facts = [f for f in service.store.facts(limit=1000) if f["type"] == "reading.disputed"]
    assert len(facts) == 1


def test_concurrent_completion_cannot_double_compute(service):
    rid, scope = add_reading(service, reading_payload(event="conc-2"), complete=False)
    attempt = service.world.calcs[scope].attempt_id
    results: list[str] = []
    barrier = threading.Barrier(2)

    def complete() -> None:
        barrier.wait()
        try:
            service.complete_recalculation(scope, attempt, "W1a", actor="w", value="0.5")
            results.append("ok")
        except DomainError as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=complete) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    computed = [f for f in service.store.facts(limit=1000) if f["type"] == "calculation.computed"]
    assert len(computed) == 1
    assert len(results) == 2
