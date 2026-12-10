from __future__ import annotations

import hashlib
from decimal import Decimal
import json
import secrets
import time
from urllib.parse import quote, unquote

import pytest
from conftest import add_reading, reading_payload
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi.testclient import TestClient
from test_ingestion import make_docx

from radguard.api import create_app
from radguard.auth import Auth, b64url

BASE = "http://testserver"


class Dpop:
    def __init__(self, client: TestClient, role: str = "rso"):
        self.client = client
        self.key = ec.generate_private_key(ec.SECP256R1())
        numbers = self.key.public_key().public_numbers()
        self.jwk = {
            "kty": "EC",
            "crv": "P-256",
            "x": b64url(numbers.x.to_bytes(32, "big")),
            "y": b64url(numbers.y.to_bytes(32, "big")),
        }
        response = client.post("/api/v1/session", json={"role": role, "public_jwk": self.jwk})
        assert response.status_code == 200, response.text
        self.token = response.json()["token"]
        self.role = role

    @classmethod
    def login(cls, client: TestClient, username: str, password: str) -> "Dpop":
        self = cls.__new__(cls)
        self.client = client
        self.key = ec.generate_private_key(ec.SECP256R1())
        numbers = self.key.public_key().public_numbers()
        self.jwk = {
            "kty": "EC",
            "crv": "P-256",
            "x": b64url(numbers.x.to_bytes(32, "big")),
            "y": b64url(numbers.y.to_bytes(32, "big")),
        }
        response = client.post(
            "/api/v1/login",
            json={"username": username, "password": password, "public_jwk": self.jwk},
        )
        assert response.status_code == 200, response.text
        self.token = response.json()["token"]
        self.role = response.json()["claims"]["role"]
        return self

    def headers(self, method: str, path: str) -> dict[str, str]:
        header = {"typ": "dpop+jwt", "alg": "ES256", "jwk": self.jwk}
        ath = b64url(hashlib.sha256(self.token.encode()).digest())
        clean_path = unquote(path.split("?")[0])
        payload = {
            "htm": method.upper(),
            "htu": BASE + clean_path,
            "iat": int(time.time()),
            "jti": secrets.token_urlsafe(16),
            "ath": ath,
        }
        h = b64url(json.dumps(header, separators=(",", ":")).encode())
        p = b64url(json.dumps(payload, separators=(",", ":")).encode())
        der = self.key.sign(f"{h}.{p}".encode(), ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        sig = b64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        return {
            "Authorization": f"DPoP {self.token}",
            "DPoP": f"{h}.{p}.{sig}",
        }

    def get(self, path: str):
        return self.client.get(path, headers=self.headers("GET", path))

    def post(self, path: str, body=None, files=None):
        return self.client.post(path, headers=self.headers("POST", path), json=body, files=files)


@pytest.fixture()
def client(service):
    app = create_app(service=service, auth=Auth(dev_mode=True))
    with TestClient(app) as c:
        yield c


def test_session_and_scopes(client, service):
    add_reading(service, reading_payload(event="api-1"))
    dpop = Dpop(client)
    response = dpop.get("/api/v1/scopes")
    assert response.status_code == 200
    scopes = response.json()["scopes"]
    assert len(scopes) == 1
    assert scopes[0]["eligibility"]["eligible"] is True
    assert scopes[0]["comparison"]["available"] is True
    assert scopes[0]["fence"] >= 1
    assert "safe allowance" not in scopes[0]["comparison"]["label"].lower()


def test_scopes_require_dpop(client):
    response = client.get("/api/v1/scopes")
    assert response.status_code == 401
    # a token without a proof is insufficient
    issued = Dpop(client)
    bare = client.get("/api/v1/scopes", headers={"Authorization": f"DPoP {issued.token}"})
    assert bare.status_code == 401


def test_dpop_proof_is_single_use(client):
    dpop = Dpop(client)
    headers = dpop.headers("GET", "/api/v1/scopes")
    assert client.get("/api/v1/scopes", headers=headers).status_code == 200
    assert client.get("/api/v1/scopes", headers=headers).status_code == 401


def test_physician_cannot_mutate(client, service):
    rid, scope = add_reading(service, reading_payload(event="api-2"))
    path = f"/api/v1/scopes/{quote(scope, safe='')}/trigger"
    physician = Dpop(client, role="physician")
    result = physician.post(path, {"event": "T1", "expected_fence": 99})
    assert result.status_code == 403


def test_rso_can_trigger_and_stale_fence_conflicts(client, service):
    rid, scope = add_reading(service, reading_payload(event="api-3"))
    dpop = Dpop(client, role="rso")
    path = f"/api/v1/scopes/{quote(scope, safe='')}/trigger"
    stale = dpop.post(path, {"event": "T1", "expected_fence": 0})
    assert stale.status_code == 409
    ok = dpop.post(path, {"event": "T1"})
    assert ok.status_code == 200
    assert "calculation.invalidated_old_computed_result" in ok.json()["facts"]


def test_part_e_and_audit(client, service):
    add_reading(service, reading_payload(event="api-4"))
    dpop = Dpop(client)
    part_e = dpop.get("/api/v1/part-e")
    assert part_e.status_code == 200
    assert part_e.json()["count"] == 48
    audit = dpop.get("/api/v1/audit")
    assert audit.status_code == 200
    assert audit.json()["facts"]
    verify = dpop.get("/api/v1/audit/verify")
    assert verify.status_code == 200
    assert verify.json()["ok"] is True


def test_ingest_docx(client, service):
    dpop = Dpop(client)
    files = {"file": ("report.docx", make_docx(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
    response = client.post("/api/v1/ingest", headers=dpop.headers("POST", "/api/v1/ingest"), files=files)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provenance"]["sha256"]
    assert body["scope"]
    assert body["result"]["reading_id"]


def test_physician_sees_only_own_person(client, service):
    add_reading(service, reading_payload(event="api-phys", person="Dr. A. Kovač"))
    add_reading(
        service,
        reading_payload(event="api-other", person="Someone Else", badge="B-2",
                        period=("2026-04-01", "2026-06-30")),
    )
    physician = Dpop(client, role="physician")
    scopes = physician.get("/api/v1/scopes").json()["scopes"]
    assert scopes
    assert all(s["person_ref"] == "Dr. A. Kovač" for s in scopes)


def test_aggregate_suppresses_small_cohorts(client, service):
    add_reading(service, reading_payload(event="api-5"))
    dpop = Dpop(client)
    response = dpop.get("/api/v1/aggregates?group_by=placement")
    assert response.status_code == 200
    assert response.json()["buckets"][0]["suppressed"] is True


def test_accounts_login_and_rejections(client, service):
    from radguard.accounts import seed_accounts

    seed_accounts(service.store)
    key = ec.generate_private_key(ec.SECP256R1())
    numbers = key.public_key().public_numbers()
    jwk = {
        "kty": "EC",
        "crv": "P-256",
        "x": b64url(numbers.x.to_bytes(32, "big")),
        "y": b64url(numbers.y.to_bytes(32, "big")),
    }
    ok = client.post(
        "/api/v1/login", json={"username": "rso", "password": "radguard-rso", "public_jwk": jwk}
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["claims"]["role"] == "rso"
    assert ok.json()["account"]["display_name"] == "Radiation Safety Officer"

    bad = client.post(
        "/api/v1/login", json={"username": "rso", "password": "wrong", "public_jwk": jwk}
    )
    assert bad.status_code == 401

    unknown = client.post(
        "/api/v1/login", json={"username": "nobody", "password": "x", "public_jwk": jwk}
    )
    assert unknown.status_code == 401


def test_manual_entry_and_epd_telemetry(client, service):
    from radguard.accounts import seed_accounts

    seed_accounts(service.store)
    rso = Dpop.login(client, "rso", "radguard-rso")

    manual = rso.post(
        "/api/v1/readings",
        {
            "badge_id": "B-MAN",
            "person_ref": "Manual Entry",
            "quantity": "Hp(10)",
            "placement": "chest",
            "period_start": "2026-01-01",
            "period_end": "2026-03-31",
            "value": "0.33",
            "unit": "mSv",
            "provider": "Manual",
            "provider_event_id": "manual-1",
            "dosimeter_serial": "DOS-M",
            "conversion_version": "conv-1",
        },
    )
    assert manual.status_code == 200, manual.text
    assert manual.json()["reading_id"]

    epd = rso.post(
        "/api/v1/ingest/epd",
        {
            "readings": [
                {
                    "badge_id": "B-EPD",
                    "person_ref": "EPD Wearer",
                    "quantity": "Hp(10)",
                    "placement": "chest",
                    "period_start": "2026-01-01",
                    "period_end": "2026-03-31",
                    "value": "0.21",
                    "unit": "mSv",
                    "device_id": "EPD-9001",
                    "sequence": 42,
                }
            ]
        },
    )
    assert epd.status_code == 200, epd.text
    assert epd.json()["accepted"] == 1

    # duplicate telemetry is deduplicated, not double-counted
    again = rso.post(
        "/api/v1/ingest/epd",
        {
            "readings": [
                {
                    "badge_id": "B-EPD",
                    "person_ref": "EPD Wearer",
                    "quantity": "Hp(10)",
                    "placement": "chest",
                    "period_start": "2026-01-01",
                    "period_end": "2026-03-31",
                    "value": "0.21",
                    "unit": "mSv",
                    "device_id": "EPD-9001",
                    "sequence": 42,
                }
            ]
        },
    )
    assert again.json()["results"][0]["dedup"] is True


def test_scope_view_reports_lifetime_cumulative(service):
    service.world.config.career_limit_mSv = Decimal("200")
    add_reading(
        service,
        reading_payload(
            badge="B-CAREER",
            person="Career Person",
            value="0.50",
            event="career-2024",
            period=("2024-01-01", "2024-12-31"),
        ),
    )
    _rid, scope = add_reading(
        service,
        reading_payload(
            badge="B-CAREER",
            person="Career Person",
            value="1.00",
            event="career-2025",
            period=("2025-01-01", "2025-12-31"),
        ),
    )
    add_reading(
        service,
        reading_payload(
            badge="CETI-INT-CAREER",
            person="Career Person",
            value="9.00",
            event="career-internal",
            placement="internal",
            period=("2025-01-01", "2025-12-31"),
        ),
    )
    career = service.scope_view(scope)["career"]
    assert career["cumulative_mSv"] == 1.5
    assert career["years"] == 2
    assert career["limit_mSv"] == "200"
    assert career["fraction"] == pytest.approx(0.0075)


def test_forecast_uses_trained_ml_artifact(client, service):
    scope = None
    for index, value in enumerate(("0.40", "0.50", "0.60")):
        _rid, scope = add_reading(
            service,
            reading_payload(
                badge="B-ML",
                person="ML Person",
                event=f"ml-{index}",
                value=value,
                period=(f"2026-0{index + 1}-01", f"2026-0{index + 1}-28"),
            ),
        )
    service.world.config.forecasts_enabled = True
    dpop = Dpop(client)
    response = dpop.get(f"/api/v1/scopes/{quote(scope, safe='')}/forecast")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True
    assert body["fallback"] is False
    assert body["model_version"] == "ml-dose-v1"
    assert body["validated"] is False
    assert body["c06_open"] is True
    assert body["projection"]["value"] > 0
    assert body["uncertainty"]["label"] == "90% interval"


def test_forecast_returns_deterministic_fallback(client, service, monkeypatch):
    import radguard.forecast as forecast_module

    monkeypatch.setattr(forecast_module, "_load_ml_model", lambda: None)
    scope = None
    for index, value in enumerate(("0.40", "0.50", "0.60")):
        _rid, scope = add_reading(
            service,
            reading_payload(
                badge="B-FC",
                person="Forecast Person",
                event=f"forecast-{index}",
                value=value,
                period=(f"2026-0{index + 1}-01", f"2026-0{index + 1}-28"),
            ),
        )
    service.world.config.forecasts_enabled = True
    dpop = Dpop(client)
    response = dpop.get(f"/api/v1/scopes/{quote(scope, safe='')}/forecast")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True
    assert body["fallback"] is True
    assert body["validated"] is False
    assert body["c06_open"] is True
    assert body["model_version"] == "det-fallback-v1"
    assert body["projection"]["value"] > 0
    assert body["uncertainty"]["label"] == "observed range"
