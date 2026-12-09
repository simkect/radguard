"""Tamper-evident audit ledger: hash chain + Ed25519 signatures + Merkle anchors.

Why not a bare hash chain (DR-13)?  A database-level attacker can recompute a
truncated chain.  Each fact is therefore signed with an Ed25519 key held outside
the database in production, and anchors are Merkle roots over fact ranges so any
single fact can be proven included without trusting the database head.  The
chain remains *tamper-evident*, never "tamper-proof" (18.2).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

GENESIS = "0" * 64


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def fact_hash(prev_hash: str, seq: int, fact_type: str, payload: Any, actor: str, at: str) -> str:
    material = "|".join(
        [prev_hash, str(seq), fact_type, canonical_json(payload), actor, at]
    ).encode("utf-8")
    return hashlib.sha256(material).hexdigest()


# ---------------------------------------------------------------------------
# Merkle tree
# ---------------------------------------------------------------------------


def _leaf_bytes(fact_hash_hex: str) -> bytes:
    return bytes.fromhex(fact_hash_hex)


def _pair(a: bytes, b: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + a + b).digest()


def merkle_root(leaves: list[bytes]) -> bytes:
    if not leaves:
        return hashlib.sha256(b"empty").digest()
    level = list(leaves)
    while len(level) > 1:
        nxt: list[bytes] = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left  # promote duplicate
            nxt.append(_pair(left, right))
        level = nxt
    return level[0]


def merkle_proof(leaves: list[bytes], index: int) -> list[dict[str, str]]:
    if not leaves:
        raise ValueError("empty tree")
    if index < 0 or index >= len(leaves):
        raise IndexError(index)
    level = list(leaves)
    idx = index
    proof: list[dict[str, str]] = []
    while len(level) > 1:
        if idx % 2 == 0:
            sibling = level[idx + 1] if idx + 1 < len(level) else level[idx]
            proof.append({"position": "right", "hash": sibling.hex()})
        else:
            sibling = level[idx - 1]
            proof.append({"position": "left", "hash": sibling.hex()})
        nxt = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left
            nxt.append(_pair(left, right))
        level = nxt
        idx //= 2
    return proof


def verify_proof(leaf_hash_hex: str, proof: Iterable[dict[str, str]], root_hex: str) -> bool:
    node = _leaf_bytes(leaf_hash_hex)
    for step in proof:
        sibling = _leaf_bytes(step["hash"])
        node = _pair(node, sibling) if step["position"] == "right" else _pair(sibling, node)
    return node.hex() == root_hex


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------


def load_or_create_key(path: str | os.PathLike[str]) -> Ed25519PrivateKey:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        raw = p.read_bytes()
        if len(raw) != 32:
            raise ValueError("audit key file must contain 32 raw bytes")
        return Ed25519PrivateKey.from_private_bytes(raw)
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    p.write_bytes(raw)
    try:
        p.chmod(0o600)
    except OSError:  # pragma: no cover
        pass
    return key


@dataclass
class Signed:
    hash: str
    prev_hash: str
    signature: str


class Ledger:
    def __init__(self, key: Ed25519PrivateKey):
        self.key = key
        self.public = key.public_key()

    def sign(self, hash_hex: str) -> str:
        return base64.b64encode(self.key.sign(bytes.fromhex(hash_hex))).decode("ascii")

    def verify(self, hash_hex: str, signature_b64: str) -> bool:
        try:
            self.public.verify(base64.b64decode(signature_b64), bytes.fromhex(hash_hex))
            return True
        except Exception:
            return False

    def public_key_b64(self) -> str:
        raw = self.public.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return base64.b64encode(raw).decode("ascii")

    @staticmethod
    def public_from_b64(value: str) -> Ed25519PublicKey:
        return Ed25519PublicKey.from_public_bytes(base64.b64decode(value))
