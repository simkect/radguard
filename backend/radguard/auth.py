"""Browser authentication (DPoP), authorization policy and rate limiting.

Production replaces the dev session endpoint with Keycloak OIDC + WebAuthn; the
DPoP verification and the authorization/step-up rules are the same.  The dev
issuer exists so the reference cockpit can demonstrate proof-of-possession
without an external IdP, and refuses to run when ``RADGUARD_ENV=production``.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from .model import Role


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    pad = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + pad)


def jwk_thumbprint(jwk: dict[str, str]) -> str:
    canonical = json.dumps(
        {"crv": jwk["crv"], "kty": jwk["kty"], "x": jwk["x"], "y": jwk["y"]},
        separators=(",", ":"),
        sort_keys=True,
    )
    return b64url(hashlib.sha256(canonical.encode()).digest())


def key_from_jwk(jwk: dict[str, str]) -> ec.EllipticCurvePublicKey:
    if jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
        raise ValueError("only EC P-256 DPoP keys are accepted")
    x = int.from_bytes(b64url_decode(jwk["x"]), "big")
    y = int.from_bytes(b64url_decode(jwk["y"]), "big")
    return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()


def verify_es256(signing_input: bytes, signature: bytes, jwk: dict[str, str]) -> bool:
    if len(signature) != 64:
        return False
    r = int.from_bytes(signature[:32], "big")
    s = int.from_bytes(signature[32:], "big")
    der = encode_dss_signature(r, s)
    try:
        key_from_jwk(jwk).verify(der, signing_input, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError):
        return False


@dataclass
class Principal:
    subject: str
    role: Role
    token_hash: str
    step_up: bool = False
    amr: tuple[str, ...] = ()
    tenant: str = "demo"


@dataclass
class AuthError(Exception):
    code: str
    message: str
    status: int = 401


class ReplayCache:
    def __init__(self, ttl: int = 120):
        self.ttl = ttl
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def check_and_add(self, jti: str, now: float | None = None) -> bool:
        now = now or time.time()
        with self._lock:
            expired = [k for k, t in self._seen.items() if t < now - self.ttl]
            for k in expired:
                del self._seen[k]
            if jti in self._seen:
                return False
            self._seen[jti] = now
            return True


class TokenBucket:
    def __init__(self, capacity: int, refill_per_second: float):
        self.capacity = capacity
        self.refill = refill_per_second
        self._state: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, cost: float = 1.0) -> bool:
        now = time.monotonic()
        with self._lock:
            tokens, last = self._state.get(key, (float(self.capacity), now))
            tokens = min(self.capacity, tokens + (now - last) * self.refill)
            if tokens < cost:
                self._state[key] = (tokens, now)
                return False
            self._state[key] = (tokens - cost, now)
            return True


@dataclass(frozen=True)
class PolicyRule:
    roles: frozenset[Role]
    step_up: bool = False
    write: bool = False


POLICY: dict[str, PolicyRule] = {
    "read:scopes": PolicyRule(frozenset({Role.PHYSICIAN, Role.RSO, Role.AUDITOR, Role.ADMIN})),
    "read:audit": PolicyRule(frozenset({Role.AUDITOR, Role.RSO, Role.ADMIN}), step_up=True),
    "read:aggregate": PolicyRule(frozenset({Role.RSO, Role.AUDITOR, Role.ADMIN})),
    "read:part_e": PolicyRule(frozenset({Role.PHYSICIAN, Role.RSO, Role.AUDITOR, Role.ADMIN})),
    "action:dispute": PolicyRule(frozenset({Role.RSO, Role.ADMIN}), step_up=True, write=True),
    "action:exclude": PolicyRule(frozenset({Role.RSO, Role.ADMIN}), step_up=True, write=True),
    "action:designate": PolicyRule(frozenset({Role.RSO, Role.ADMIN}), step_up=True, write=True),
    "action:ordering": PolicyRule(frozenset({Role.RSO, Role.ADMIN}), step_up=True, write=True),
    "action:reconstruct": PolicyRule(frozenset({Role.RSO, Role.ADMIN}), write=True),
    "action:ingest": PolicyRule(frozenset({Role.RSO, Role.ADMIN}), write=True),
    "action:consequential": PolicyRule(frozenset({Role.RSO, Role.ADMIN}), step_up=True, write=True),
    "action:notification": PolicyRule(frozenset({Role.RSO, Role.ADMIN}), write=True),
    "action:config": PolicyRule(frozenset({Role.ADMIN}), step_up=True, write=True),
    "action:trigger": PolicyRule(frozenset({Role.RSO, Role.ADMIN}), write=True),
}


class Auth:
    def __init__(self, secret: bytes | None = None, *, dev_mode: bool = True):
        self.secret = secret or secrets.token_bytes(32)
        self.dev_mode = dev_mode
        self.replay = ReplayCache()
        self.revocation_epoch = 0
        self.policy_version = "policy-v1"
        self._cache: dict[tuple, bool] = {}
        self._lock = threading.Lock()
        self.buckets = TokenBucket(capacity=240, refill_per_second=4.0)

    # --------------------------------------------------------------- sessions
    def _sign(self, body: str) -> str:
        return b64url(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())

    def issue(self, role: str, public_jwk: dict[str, str], subject: str | None = None) -> dict[str, Any]:
        if not self.dev_mode:
            raise AuthError("disabled", "dev session issuance is disabled in production", 403)
        if subject is None and role == "physician":
            subject = "Dr. A. Kovač"
        sub = subject or f"dev-{role}-{secrets.token_hex(4)}"
        amr = ["passkey", "hwk"] if role in ("rso", "admin", "auditor") else ["passkey"]
        return self._issue(role, public_jwk, sub, amr=amr)

    def issue_account(self, account: dict[str, Any], public_jwk: dict[str, str]) -> dict[str, Any]:
        role = account["role"]
        amr = ["password"] if role == "physician" else ["password", "hwk"]
        return self._issue(role, public_jwk, account["username"], amr=amr)

    def _issue(
        self,
        role: str,
        public_jwk: dict[str, str],
        subject: str,
        *,
        amr: list[str],
    ) -> dict[str, Any]:
        try:
            thumb = jwk_thumbprint(public_jwk)
            key_from_jwk(public_jwk)
        except Exception as exc:  # noqa: BLE001
            raise AuthError("invalid_key", f"invalid DPoP public key: {exc}", 422) from exc
        now = int(time.time())
        payload = {
            "sub": subject,
            "role": role,
            "cnf": thumb,
            "iat": now,
            "exp": now + 3600,
            "amr": amr,
            "step_up": role in ("rso", "admin", "auditor"),
            "tenant": "demo",
        }
        body = b64url(json.dumps(payload, separators=(",", ":")).encode())
        return {"token": f"{body}.{self._sign(body)}", "expires_at": payload["exp"], "claims": payload}

    def _verify_token(self, token: str) -> dict[str, Any]:
        try:
            body, sig = token.split(".")
        except ValueError as exc:
            raise AuthError("invalid_token", "malformed token") from exc
        if not hmac.compare_digest(self._sign(body), sig):
            raise AuthError("invalid_token", "bad token signature")
        try:
            claims = json.loads(b64url_decode(body))
        except Exception as exc:
            raise AuthError("invalid_token", "bad token payload") from exc
        if int(claims.get("exp", 0)) < time.time():
            raise AuthError("token_expired", "session expired")
        return claims

    def verify_request(
        self,
        *,
        method: str,
        origin: str,
        path: str,
        authorization: str | None,
        dpop: str | None,
        raw_path: str | None = None,
    ) -> Principal:
        if not authorization or not authorization.startswith("DPoP "):
            raise AuthError("dpop_required", "DPoP authorization required")
        if not dpop:
            raise AuthError("dpop_required", "DPoP proof required")
        token = authorization[5:].strip()
        claims = self._verify_token(token)
        try:
            header_b64, payload_b64, sig_b64 = dpop.split(".")
            header = json.loads(b64url_decode(header_b64))
            proof = json.loads(b64url_decode(payload_b64))
            signature = b64url_decode(sig_b64)
        except Exception as exc:
            raise AuthError("invalid_dpop", "malformed DPoP proof") from exc
        if header.get("typ") != "dpop+jwt" or header.get("alg") != "ES256":
            raise AuthError("invalid_dpop", "DPoP proof must be ES256")
        jwk = header.get("jwk")
        if not isinstance(jwk, dict):
            raise AuthError("invalid_dpop", "DPoP proof missing jwk")
        if jwk_thumbprint(jwk) != claims.get("cnf"):
            raise AuthError("invalid_dpop", "DPoP key does not match token binding")
        if proof.get("htm") != method.upper():
            raise AuthError("invalid_dpop", "DPoP htm mismatch")
        expected = {f"{origin}{path}", f"{origin}{path.rstrip('/')}"}
        if raw_path:
            expected.add(f"{origin}{raw_path}")
            expected.add(f"{origin}{raw_path.rstrip('/')}")
        if proof.get("htu") not in expected:
            raise AuthError("invalid_dpop", "DPoP htu mismatch")
        try:
            iat = int(proof.get("iat", 0))
        except Exception:  # noqa: BLE001
            raise AuthError("invalid_dpop", "DPoP iat invalid")
        if abs(time.time() - iat) > 60:
            raise AuthError("invalid_dpop", "DPoP proof outside 60s window")
        ath = b64url(hashlib.sha256(token.encode()).digest())
        if proof.get("ath") != ath:
            raise AuthError("invalid_dpop", "DPoP ath does not bind the access token")
        jti = proof.get("jti")
        if not jti or not self.replay.check_and_add(jti):
            raise AuthError("invalid_dpop", "DPoP proof replayed")
        signing_input = f"{header_b64}.{payload_b64}".encode()
        if not verify_es256(signing_input, signature, jwk):
            raise AuthError("invalid_dpop", "DPoP signature invalid")
        try:
            role = Role(claims["role"])
        except Exception as exc:
            raise AuthError("invalid_token", "unknown role") from exc
        return Principal(
            subject=claims["sub"],
            role=role,
            token_hash=ath,
            step_up=bool(claims.get("step_up")),
            amr=tuple(claims.get("amr", [])),
            tenant=claims.get("tenant", "demo"),
        )

    # ------------------------------------------------------------ authorization
    def authorize(self, principal: Principal, action: str) -> bool:
        rule = POLICY.get(action)
        if rule is None:
            return False
        if principal.role not in rule.roles:
            return False
        if rule.step_up and not principal.step_up:
            return False
        if rule.write:
            return True  # writes always evaluate live
        key = (
            principal.subject,
            principal.role.value,
            action,
            self.policy_version,
            self.revocation_epoch,
        )
        with self._lock:
            if key in self._cache:
                return self._cache[key]
            self._cache[key] = True
            return True

    def revoke(self) -> int:
        with self._lock:
            self.revocation_epoch += 1
            self._cache.clear()
            return self.revocation_epoch

    def rate_limit(self, principal: Principal, cost: float = 1.0) -> bool:
        return self.buckets.allow(principal.subject, cost)
