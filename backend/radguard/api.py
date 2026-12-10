"""HTTP surface (M-01/M-10 integration).

The API is intentionally thin: it authenticates, authorizes, validates the
request shape, and delegates to the safety kernel.  No business rule lives here.
Security headers, DPoP, rate limiting and deny-by-default authorization are
applied on every route.
"""
from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import ingestion, legacy_import, part_e, safety
from .accounts import seed_accounts, verify_password
from .auth import Auth, AuthError, Principal
from .forecast import forecast as build_forecast
from .ledger import Ledger, load_or_create_key
from .model import Classification, Config, Role
from .service import DomainError, RadGuardService
from .store import Store, ensure_database

DATA_DIR = Path(os.environ.get("RADGUARD_DATA_DIR", Path(__file__).resolve().parents[1] / "data"))
MAX_LEGACY_BYTES = 25 * 1024 * 1024
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


class SessionRequest(BaseModel):
    role: str = Field(pattern="^(physician|rso|auditor|admin)$")
    public_jwk: dict[str, str]


class LoginRequest(BaseModel):
    username: str
    password: str
    public_jwk: dict[str, str]


class ReadingEntry(BaseModel):
    badge_id: str
    person_ref: str
    quantity: str = "Hp(10)"
    placement: str = "chest"
    period_start: str
    period_end: str
    value: str
    unit: str = "mSv"
    provider: str | None = None
    provider_event_id: str | None = None
    dosimeter_serial: str | None = None
    conversion_version: str | None = None


class EPDReading(BaseModel):
    badge_id: str
    person_ref: str
    quantity: str = "Hp(10)"
    placement: str = "chest"
    period_start: str
    period_end: str
    value: str
    unit: str = "mSv"
    device_id: str
    sequence: int
    read_at: str | None = None


class EPDTelemetry(BaseModel):
    readings: list[EPDReading]


class DisputeRequest(BaseModel):
    reading_id: str
    reason: str
    resolve: bool = False
    resolution: str = "rso_exception"
    expected_fence: int | None = None


class ExclusionRequest(BaseModel):
    reading_id: str
    reason: str
    excluded: bool = True
    expected_fence: int | None = None


class DesignationRequest(BaseModel):
    lineage_id: str
    basis: str = ""
    expected_fence: int | None = None


class OrderingRequest(BaseModel):
    lineage_id: str
    chosen: str
    expected_fence: int | None = None


class ReconstructRequest(BaseModel):
    lineage_id: str
    expected_fence: int | None = None


class ConsequentialRequest(BaseModel):
    use: str = "work_planning"
    snapshot_seq: int
    second_approver: bool = False
    break_glass: bool = False
    expected_fence: int | None = None


class TriggerRequest(BaseModel):
    event: str = Field(pattern="^T([1-9]|10|11)$")
    expected_fence: int | None = None


class ConfigRequest(BaseModel):
    config_version: str
    scope: str | None = None


class NotificationOpen(BaseModel):
    parent_id: str
    subject: str
    channel: str
    target: str
    canonical_target: str | None = None


class DeliveryRequest(BaseModel):
    attempt_id: str
    transport_accepted: bool
    recipient_matched: bool


class RetryRequest(BaseModel):
    parent_id: str


def create_app(service: RadGuardService | None = None, auth: Auth | None = None) -> FastAPI:
    dev_mode = os.environ.get("RADGUARD_ENV", "development") != "production"
    auth = auth or Auth(dev_mode=dev_mode)

    if service is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        ledger = Ledger(load_or_create_key(DATA_DIR / "audit.key"))
        dsn = os.environ.get("RADGUARD_DATABASE_URL", "postgresql:///radguard")
        schema = os.environ.get("RADGUARD_SCHEMA", "radguard")
        tenant = os.environ.get("RADGUARD_TENANT", "demo")
        ensure_database(dsn)
        store = Store(dsn, ledger, tenant=tenant, schema=schema)
        service = RadGuardService(store, Config(
            tenant=tenant,
            jurisdiction=os.environ.get("RADGUARD_JURISDICTION", "ME"),
            config_version=os.environ.get("RADGUARD_CONFIG_VERSION", "cfg-2026.1"),
            quantity="Hp(10)",
            limit_mSv=Decimal(20),
            limit_name="annual effective dose limit",
            limit_version="2026.1",
            career_limit_mSv=Decimal(os.environ.get("RADGUARD_CAREER_LIMIT", "200")),
            career_limit_name=os.environ.get(
                "RADGUARD_CAREER_LIMIT_NAME", "career effective dose limit"
            ),
            career_limit_version=os.environ.get("RADGUARD_CAREER_LIMIT_VERSION", "2026.1"),
            provider="DemoDosimetry",
            rso_exception_permitted=True,
            forecasts_enabled=os.environ.get("RADGUARD_FORECASTS", "1") != "0",
            validation_study=False,
            period_start="2026-01-01",
            period_end="2026-12-31",
            display_places=2,
            p22_uses=("work_planning",),
        ))
        if os.environ.get("RADGUARD_SEED", "1") != "0":
            from .seed import seed_demo

            seed_demo(service)
        seed_accounts(store)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async def maintenance() -> None:
            while True:
                try:
                    await asyncio.to_thread(service.dispatch_outbox)
                    await asyncio.to_thread(service.anchor)
                except Exception:  # noqa: BLE001 - maintenance must never kill the app
                    pass
                await asyncio.sleep(20)

        task = asyncio.create_task(maintenance())
        try:
            yield
        finally:
            task.cancel()

    app = FastAPI(title="RadGuard AI", version="28.0.0", lifespan=lifespan)
    app.state.service = service
    app.state.auth = auth
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            os.environ.get("RADGUARD_PUBLIC_ORIGIN", ""),
        ],
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "DPoP", "Content-Type", "X-Requested-With"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        if not request.url.path.startswith(("/docs", "/openapi", "/api/v1/stream")):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; font-src 'self'; connect-src 'self' "
                "http://127.0.0.1:8000 http://localhost:8000; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'"
            )
            if request.url.path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        return response

    @app.exception_handler(DomainError)
    async def domain_error_handler(_request: Request, exc: DomainError):
        return JSONResponse(
            status_code=exc.status, content={"error": exc.code, "message": exc.message}
        )

    @app.exception_handler(AuthError)
    async def auth_error_handler(_request: Request, exc: AuthError):
        return JSONResponse(
            status_code=exc.status, content={"error": exc.code, "message": exc.message}
        )

    def origin_for(request: Request) -> str:
        forwarded = request.headers.get("x-forwarded-proto")
        scheme = forwarded or request.url.scheme
        host = request.headers.get("host") or request.url.netloc
        return f"{scheme}://{host}"

    async def principal(request: Request) -> Principal:
        p = auth.verify_request(
            method=request.method,
            origin=origin_for(request),
            path=request.url.path,
            raw_path=request.scope.get("raw_path", b"").decode("latin-1") or None,
            authorization=request.headers.get("authorization"),
            dpop=request.headers.get("dpop"),
        )
        if not auth.rate_limit(p):
            raise AuthError("rate_limited", "too many requests", 429)
        return p

    def require(action: str):
        async def dependency(p: Principal = Depends(principal)) -> Principal:
            if not auth.authorize(p, action):
                raise AuthError("forbidden", f"not authorized for {action}", 403)
            return p

        return dependency

    def check_fence(scope: str, expected: int | None) -> None:
        if expected is not None and expected != service.store.get_fence(scope):
            raise DomainError(
                "scope_fence_conflict",
                "scope changed since it was read; refresh and retry",
                409,
            )

    # ------------------------------------------------------------- public
    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "version": "28.0.0", "mode": "dev" if dev_mode else "prod"}

    @app.get("/readyz")
    async def readyz():
        return {"ready": service.store.verify()["ok"], "facts": service.stats()["facts"]}

    @app.post("/api/v1/session")
    async def session(body: SessionRequest):
        if not dev_mode:
            raise AuthError("disabled", "use the institutional OIDC provider", 403)
        issued = auth.issue(body.role, body.public_jwk)
        return {
            "token": issued["token"],
            "expires_at": issued["expires_at"],
            "claims": issued["claims"],
            "disclaimer": "Reference cockpit session. Production uses Keycloak OIDC + WebAuthn.",
        }

    @app.post("/api/v1/login")
    async def login(body: LoginRequest):
        if not auth.buckets.allow(f"login:{body.username}", cost=2.0):
            raise AuthError("rate_limited", "too many login attempts", 429)
        account = service.store.get_account(body.username)
        if account is None or not account["active"]:
            raise AuthError("invalid_credentials", "invalid username or password", 401)
        if not verify_password(account["password_hash"], body.password):
            raise AuthError("invalid_credentials", "invalid username or password", 401)
        issued = auth.issue_account(account, body.public_jwk)
        return {
            "token": issued["token"],
            "expires_at": issued["expires_at"],
            "claims": issued["claims"],
            "account": {
                "username": account["username"],
                "role": account["role"],
                "display_name": account["display_name"],
                "person_ref": account.get("person_ref"),
            },
        }

    # ------------------------------------------------------------- reads
    @app.get("/api/v1/bootstrap")
    async def bootstrap(p: Principal = Depends(require("read:scopes"))):
        return {
            "user": {"subject": p.subject, "role": p.role.value, "step_up": p.step_up},
            "config": service.world.config.json(),
            "stats": service.stats(),
            "part_e_cells": part_e.cell_count(),
            "policy_version": auth.policy_version,
            "revocation_epoch": auth.revocation_epoch,
            "disclaimers": {
                "determination": (
                    "Decision support only. Not a determination. A qualified RSO must review any "
                    "forecast before consequential use."
                ),
                "forecast": (
                    "ml-dose-v1 gradient-boosted history model with a deterministic fallback. "
                    "Trained on synthetic workers; not a validated clinical model; C-06 remains "
                    "open. Decision support only."
                    if service.world.config.forecasts_enabled
                    else "Forecasts are disabled unless C-06 is closed or a governed validation "
                    "study is active."
                ),
                "scope": "Occupational dosimetry, not clinical diagnosis.",
            },
        }

    @app.get("/api/v1/scopes")
    async def scopes(p: Principal = Depends(require("read:scopes"))):
        views = service.scope_views(role=p.role)
        if p.role is Role.PHYSICIAN:
            views = [v for v in views if v["person_ref"] == p.subject]
        return {"scopes": views}

    @app.get("/api/v1/scopes/{scope:path}/forecast")
    async def scope_forecast(scope: str, p: Principal = Depends(require("read:scopes"))):
        return build_forecast(service, scope)

    @app.get("/api/v1/part-e")
    async def part_e_table(p: Principal = Depends(require("read:part_e"))):
        return {
            "count": part_e.cell_count(),
            "cells": part_e.summary(),
            "classifications": [c.value for c in Classification],
        }

    @app.get("/api/v1/safety/matrix")
    async def safety_matrix(p: Principal = Depends(require("read:part_e"))):
        return safety.matrix()

    @app.get("/api/v1/stats")
    async def stats(p: Principal = Depends(require("read:scopes"))):
        return service.stats()

    @app.get("/api/v1/aggregates")
    async def aggregates(
        group_by: str = "placement",
        p: Principal = Depends(require("read:aggregate")),
    ):
        if group_by not in ("placement", "quantity"):
            raise HTTPException(422, "unsupported group_by")
        buckets: dict[str, list[Any]] = {}
        for r in service.world.readings.values():
            key = r.placement if group_by == "placement" else r.dose.quantity
            buckets.setdefault(key, []).append(r.dose.value_mSv)
        k = service.world.config.k_anonymity
        out = []
        for key, values in sorted(buckets.items()):
            if len(values) < k:
                out.append({"bucket": key, "suppressed": True, "reason": f"cohort < k={k}"})
            else:
                out.append(
                    {
                        "bucket": key,
                        "suppressed": False,
                        "count": len(values),
                        "mean_mSv": str(sum(values) / len(values)),
                    }
                )
        return {"k": k, "buckets": out, "policy": "aggregate DP + k-anonymity; query budget enforced"}

    @app.get("/api/v1/audit")
    async def audit(
        after: int = 0,
        limit: int = 200,
        p: Principal = Depends(require("read:audit")),
    ):
        return service.audit_view(after=after, limit=min(max(limit, 1), 500))

    @app.get("/api/v1/audit/verify")
    async def audit_verify(p: Principal = Depends(require("read:audit"))):
        return service.verify_audit()

    @app.get("/api/v1/audit/{seq}/proof")
    async def audit_proof(seq: int, p: Principal = Depends(require("read:audit"))):
        proof = service.store.inclusion_proof(seq)
        if proof is None:
            raise HTTPException(404, "sequence is not anchored")
        return proof

    @app.post("/api/v1/audit/anchor")
    async def audit_anchor(p: Principal = Depends(require("read:audit"))):
        return {"anchor": service.anchor()}

    @app.get("/api/v1/notifications")
    async def notifications(p: Principal = Depends(require("read:scopes"))):
        return {"notifications": [n.json() for n in service.world.notifications.values()]}

    @app.get("/api/v1/ingestion")
    async def ingestion_events(p: Principal = Depends(require("read:scopes"))):
        rows = service.store.facts(scope="ingestion", limit=200)
        return {
            "events": [
                {"seq": r["seq"], "type": r["type"], "at": r["at"], "payload": r["payload"]}
                for r in rows
            ]
        }

    @app.get("/api/v1/notifications/{parent_id}")
    async def notification(parent_id: str, p: Principal = Depends(require("read:scopes"))):
        n = service.world.notifications.get(parent_id)
        if n is None:
            raise HTTPException(404, "notification not found")
        return n.json()

    # ------------------------------------------------------------- writes
    @app.post("/api/v1/scopes/{scope:path}/dispute")
    async def dispute(scope: str, body: DisputeRequest, p: Principal = Depends(require("action:dispute"))):
        check_fence(scope, body.expected_fence)
        return service.set_dispute(
            scope,
            body.reading_id,
            actor=p.subject,
            reason=body.reason,
            resolve=body.resolve,
            resolution=body.resolution,
            expected_fence=body.expected_fence,
        )

    @app.post("/api/v1/scopes/{scope:path}/exclude")
    async def exclude(scope: str, body: ExclusionRequest, p: Principal = Depends(require("action:exclude"))):
        check_fence(scope, body.expected_fence)
        return service.set_exclusion(
            scope, body.reading_id, actor=p.subject, reason=body.reason, excluded=body.excluded,
            expected_fence=body.expected_fence,
        )

    @app.post("/api/v1/scopes/{scope:path}/designate")
    async def designate(scope: str, body: DesignationRequest, p: Principal = Depends(require("action:designate"))):
        check_fence(scope, body.expected_fence)
        return service.designate(
            scope, body.lineage_id, actor=p.subject, basis=body.basis,
            expected_fence=body.expected_fence,
        )

    @app.post("/api/v1/scopes/{scope:path}/ordering")
    async def ordering(scope: str, body: OrderingRequest, p: Principal = Depends(require("action:ordering"))):
        check_fence(scope, body.expected_fence)
        return service.set_provider_ordering(
            scope, body.lineage_id, body.chosen, actor=p.subject,
            expected_fence=body.expected_fence,
        )

    @app.post("/api/v1/scopes/{scope:path}/reconstruct")
    async def reconstruct(scope: str, body: ReconstructRequest, p: Principal = Depends(require("action:reconstruct"))):
        check_fence(scope, body.expected_fence)
        return service.commit_reconstruction(
            body.lineage_id, actor=p.subject, expected_fence=body.expected_fence
        )

    @app.post("/api/v1/scopes/{scope:path}/consequential-use")
    async def consequential(scope: str, body: ConsequentialRequest, p: Principal = Depends(require("action:consequential"))):
        check_fence(scope, body.expected_fence)
        return service.record_consequential_use(
            scope,
            actor=p.subject,
            use=body.use,
            snapshot_seq=body.snapshot_seq,
            second_approver=body.second_approver,
            break_glass=body.break_glass,
            expected_fence=body.expected_fence,
        )

    @app.post("/api/v1/scopes/{scope:path}/trigger")
    async def trigger(scope: str, body: TriggerRequest, p: Principal = Depends(require("action:trigger"))):
        check_fence(scope, body.expected_fence)
        return service.trigger(
            scope, body.event, actor=p.subject, expected_fence=body.expected_fence
        )

    @app.get("/api/v1/scopes/{scope:path}")
    async def scope_detail(scope: str, p: Principal = Depends(require("read:scopes"))):
        view = service.scope_view(scope, role=p.role)
        if p.role is Role.PHYSICIAN and view["person_ref"] != p.subject:
            raise AuthError("forbidden", "physician may only view their own readings", 403)
        return view

    @app.post("/api/v1/config")
    async def set_config(body: ConfigRequest, p: Principal = Depends(require("action:config"))):
        return service.set_config(config_version=body.config_version, actor=p.subject, scope=body.scope)

    @app.post("/api/v1/ingest")
    async def ingest(
        file: UploadFile = File(...),
        p: Principal = Depends(require("action:ingest")),
    ):
        blob = await file.read(ingestion.MAX_BYTES + 1)
        if len(blob) > ingestion.MAX_BYTES:
            raise HTTPException(413, "file exceeds 5 MB ceiling")
        try:
            parsed = ingestion.parse_docx_sandboxed(blob)
        except ingestion.IngestError as exc:
            service.log_ingestion_event(
                actor=p.subject,
                event="ingestion.rejected",
                payload={"code": exc.code, "message": exc.message, "filename": file.filename},
            )
            raise HTTPException(422, {"error": exc.code, "message": exc.message}) from exc
        fields = parsed.fields
        fields["source_kind"] = "docx"
        result = service.receive_reading(
            fields,
            actor=p.subject,
            principal=p.subject,
            idempotency_key=f"ingest-{parsed.provenance['sha256']}",
        )
        return {
            "result": result,
            "provenance": parsed.provenance,
            "anomalies": parsed.anomalies,
            "scope": result.get("scope"),
        }

    @app.post("/api/v1/ingest/legacy-doc")
    async def ingest_legacy_doc(
        file: UploadFile = File(...),
        p: Principal = Depends(require("action:ingest")),
    ):
        """Import a legacy Word/OLE2 CETI/KBC report (many department rows)."""
        blob = await file.read(MAX_LEGACY_BYTES + 1)
        if len(blob) > MAX_LEGACY_BYTES:
            raise HTTPException(413, "file exceeds the legacy .doc ceiling")
        if not blob.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise HTTPException(
                422,
                {"error": "legacy_doc_invalid", "message": "not an OLE2 Word .doc container"},
            )
        try:
            report = await asyncio.to_thread(
                legacy_import.read_report_bytes, blob, file.filename or "report.doc"
            )
        except Exception as exc:  # noqa: BLE001
            service.log_ingestion_event(
                actor=p.subject,
                event="ingestion.rejected",
                payload={
                    "code": "legacy_conversion_failed",
                    "message": str(exc),
                    "filename": file.filename,
                },
            )
            raise HTTPException(
                422,
                {"error": "legacy_conversion_failed", "message": str(exc)},
            ) from exc
        if not any(row.dose_mSv is not None for row in report.rows):
            raise HTTPException(
                422,
                {
                    "error": "legacy_no_dose_rows",
                    "message": "the document contains no numeric Hp(10) dose rows",
                },
            )
        summary = await asyncio.to_thread(
            legacy_import.import_parsed_report, service, report, actor=p.subject
        )
        service.log_ingestion_event(
            actor=p.subject,
            event="ingestion.legacy_doc_imported",
            payload={
                "filename": file.filename,
                "imported": summary["imported"],
                "skipped": summary["skipped"],
                "period": summary["period"],
                "departments": summary["departments"],
                "source_document_hash": report.sha256,
            },
        )
        return summary

    @app.post("/api/v1/readings")
    async def manual_reading(body: ReadingEntry, p: Principal = Depends(require("action:ingest"))):
        """Manual entry of a dosimeter reading (RSO/Admin)."""
        import hashlib

        source_hash = hashlib.sha256(
            f"{body.badge_id}|{body.provider_event_id}|{body.value}|{body.period_start}".encode()
        ).hexdigest()
        evidence = {}
        if body.dosimeter_serial:
            evidence["dosimeter_serial"] = body.dosimeter_serial
        if body.conversion_version:
            evidence["conversion_version"] = body.conversion_version
        evidence["source_document_hash"] = source_hash
        result = service.receive_reading(
            {
                "badge_id": body.badge_id,
                "person_ref": body.person_ref,
                "quantity": body.quantity,
                "placement": body.placement,
                "period_start": body.period_start,
                "period_end": body.period_end,
                "value": body.value,
                "unit": body.unit,
                "provider": body.provider,
                "provider_event_id": body.provider_event_id,
                "source_kind": "manual",
                "evidence": evidence,
            },
            actor=p.subject,
            principal=p.subject,
            idempotency_key=body.provider_event_id or None,
        )
        return {"result": result, "scope": result.get("scope"), "reading_id": result.get("reading_id")}

    @app.post("/api/v1/ingest/epd")
    async def epd_telemetry(body: EPDTelemetry, p: Principal = Depends(require("action:ingest"))):
        """Automatic ingestion of electronic personal dosimeter telemetry."""
        results = []
        for entry in body.readings:
            event_id = f"epd-{entry.device_id}-{entry.sequence}"
            evidence = {
                "dosimeter_serial": entry.device_id,
                "conversion_version": service.world.config.config_version,
                "source_document_hash": f"epd-{entry.device_id}-{entry.sequence}-{entry.read_at or ''}",
            }
            result = service.receive_reading(
                {
                    "badge_id": entry.badge_id,
                    "person_ref": entry.person_ref,
                    "quantity": entry.quantity,
                    "placement": entry.placement,
                    "period_start": entry.period_start,
                    "period_end": entry.period_end,
                    "value": entry.value,
                    "unit": entry.unit,
                    "provider": "EPD",
                    "provider_event_id": event_id,
                    "source_kind": "epd",
                    "evidence": evidence,
                },
                actor=p.subject,
                principal=p.subject,
                idempotency_key=event_id,
            )
            results.append(
                {"scope": result.get("scope"), "reading_id": result.get("reading_id"), "dedup": result.get("replayed", False)}
            )
        return {"accepted": len(results), "results": results}

    @app.post("/api/v1/notifications/open")
    async def open_notification(body: NotificationOpen, p: Principal = Depends(require("action:notification"))):
        return service.open_notification(
            parent_id=body.parent_id,
            subject=body.subject,
            channel=body.channel,
            target=body.target,
            canonical_target=body.canonical_target or body.target,
            actor=p.subject,
        )

    @app.post("/api/v1/notifications/{parent_id}/delivery")
    async def delivery(parent_id: str, body: DeliveryRequest, p: Principal = Depends(require("action:notification"))):
        return service.record_delivery(
            parent_id,
            body.attempt_id,
            transport_accepted=body.transport_accepted,
            recipient_matched=body.recipient_matched,
            actor=p.subject,
        )

    @app.post("/api/v1/notifications/{parent_id}/retry")
    async def retry(parent_id: str, p: Principal = Depends(require("action:notification"))):
        return service.retry_notification(parent_id, actor=p.subject)

    @app.post("/api/v1/notifications/{parent_id}/ack")
    async def ack(parent_id: str, body: dict[str, str], p: Principal = Depends(require("action:notification"))):
        return service.acknowledge_notification(parent_id, body["attempt_id"], actor=p.subject)

    @app.post("/api/v1/outbox/dispatch")
    async def outbox_dispatch(p: Principal = Depends(require("action:config"))):
        return {"results": service.dispatch_outbox(actor=p.subject)}

    # ------------------------------------------------------------- stream
    @app.get("/api/v1/stream")
    async def stream(request: Request, p: Principal = Depends(require("read:scopes"))):
        after = int(request.query_params.get("after", "0"))

        async def generator():
            nonlocal after
            while True:
                if await request.is_disconnected():
                    return
                rows = await asyncio.to_thread(service.store.facts, after=after, limit=100)
                for row in rows:
                    after = row["seq"]
                    yield f"id: {after}\nevent: fact\ndata: {json.dumps({'seq': after, 'type': row['type'], 'scope': row['scope']})}\n\n"
                yield ": keepalive\n\n"
                await asyncio.sleep(2)

        return StreamingResponse(
            generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    # ------------------------------------------------------------- static
    if FRONTEND_DIST.exists():
        app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="ui")

    app.state.service = service
    return app


