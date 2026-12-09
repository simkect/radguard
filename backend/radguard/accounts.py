"""Account management: Argon2id password hashing and demo account seeding.

Production replaces the password path with the institutional IdP (Keycloak OIDC
+ WebAuthn, §6.4); Argon2id is the reference fallback, exactly as specified.
"""
from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError

from .store import Store

_PH = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)

DEMO_ACCOUNTS = [
    # username, password, role, display_name, person_ref
    ("admin", "radguard-admin", "admin", "Site Administrator", None),
    ("rso", "radguard-rso", "rso", "Radiation Safety Officer", None),
    ("physician", "radguard-physician", "physician", "Dr. A. Kovač", "Dr. A. Kovač"),
    ("auditor", "radguard-auditor", "auditor", "Compliance Auditor", None),
]


def hash_password(password: str) -> str:
    return _PH.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _PH.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def seed_accounts(store: Store) -> None:
    for username, password, role, display_name, person_ref in DEMO_ACCOUNTS:
        store.create_account(
            username=username,
            password_hash=hash_password(password),
            role=role,
            display_name=display_name,
            person_ref=person_ref,
        )
