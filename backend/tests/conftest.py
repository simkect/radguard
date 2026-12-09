from __future__ import annotations

import os
import uuid
from decimal import Decimal

import psycopg
import pytest

from radguard.ledger import Ledger, load_or_create_key
from radguard.model import Config, EdgeSemantics
from radguard.service import RadGuardService
from radguard.store import Store

# Postgres test wiring.  Each test gets its own schema inside a dedicated test
# database, so tests are isolated and can run in parallel.
ADMIN_DSN = os.environ.get("RADGUARD_TEST_ADMIN_DSN", "postgresql:///postgres")
TEST_DSN = os.environ.get("RADGUARD_TEST_DSN", "postgresql:///radguard_test")
TEST_DB = "radguard_test"


@pytest.fixture(scope="session")
def pg_test_db():
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (TEST_DB,)).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{TEST_DB}"')
    yield


@pytest.fixture()
def store(pg_test_db, tmp_path):
    schema = f"t{uuid.uuid4().hex[:12]}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')
    st = Store(
        TEST_DSN,
        Ledger(load_or_create_key(tmp_path / "audit.key")),
        tenant="test",
        schema=schema,
    )
    try:
        yield st
    finally:
        st.close()
        with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE')


@pytest.fixture()
def service(store):
    config = Config(
        tenant="test",
        jurisdiction="ME",
        config_version="cfg-test",
        quantity="Hp(10)",
        limit_mSv=Decimal(20),
        limit_name="annual effective dose limit",
        limit_version="2026.1",
        provider="TestDosimetry",
        semantics=EdgeSemantics.SINGLE_PREDECESSOR,
        rso_exception_permitted=True,
        forecasts_enabled=False,
        period_start="2026-01-01",
        period_end="2026-12-31",
        display_places=2,
        p22_uses=("work_planning",),
    )
    svc = RadGuardService(store, config)
    yield svc


def reading_payload(
    *,
    badge: str = "B-1",
    person: str = "Tester",
    value: str = "0.50",
    event: str | None = "ev-1",
    supersedes: str | None = None,
    replaces: dict | None = None,
    placement: str = "chest",
    period: tuple[str, str] = ("2026-01-01", "2026-03-31"),
    quantity: str = "Hp(10)",
    evidence: dict | None = None,
    provider: str | None = "TestDosimetry",
) -> dict:
    return {
        "badge_id": badge,
        "person_ref": person,
        "quantity": quantity,
        "placement": placement,
        "period_start": period[0],
        "period_end": period[1],
        "value": value,
        "unit": "mSv",
        "provider": provider,
        "provider_event_id": event,
        "source_kind": "docx",
        "supersedes": supersedes,
        "replaces": replaces,
        "evidence": evidence
        if evidence is not None
        else {
            "dosimeter_serial": "DOS-1",
            "conversion_version": "conv-1",
            "source_document_hash": f"doc-{event}",
        },
    }


SCOPE = "B-1|Hp(10)|chest|2026-01-01|2026-03-31"


def add_reading(svc: RadGuardService, data: dict, *, complete: bool = True, actor: str = "rso") -> tuple[str, str]:
    result = svc.receive_reading(data, actor=actor)
    scope = result["scope"]
    rid = result["reading_id"]
    calc = svc.world.calcs.get(scope)
    if complete and calc and calc.status.value == "PendingRecalculation":
        svc.complete_recalculation(scope, calc.attempt_id, "W1a", actor="worker", value=data["value"])
    return rid, scope


def fact_types(svc: RadGuardService, after: int = 0) -> list[str]:
    return [f["type"] for f in svc.store.facts(after=after, limit=10000)]
