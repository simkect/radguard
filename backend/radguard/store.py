"""Durable store: facts, fences, idempotency keys, outbox, anchored audit chain.

Backend is PostgreSQL (psycopg3).  The transaction boundary is the safety
property: fence check -> facts + audit chain -> fence bump -> outbox row -> commit
all happen in a single transaction.  A Postgres advisory lock serializes fact
appends so the hash chain stays strictly ordered even with concurrent writers.

Reads run in autocommit mode (single statements); writes open an explicit
transaction.  The in-process RLock keeps the reference single-process app safe
when the async maintenance loop and request threads interleave.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

import psycopg
from psycopg.rows import dict_row

from .ledger import GENESIS, Ledger, fact_hash, merkle_proof, merkle_root, verify_proof

# Arbitrary bigint used to serialize fact appends across processes.
ADVISORY_LOCK_KEY = 80_122_071

_SAFE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class FenceConflict(RuntimeError):
    def __init__(self, current: int):
        super().__init__(f"scope fence conflict: current={current}")
        self.current = current


@dataclass
class AppendResult:
    seqs: list[int]
    fence: int
    facts: list[dict[str, Any]]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_database(dsn: str) -> None:
    """Create the target database if it does not exist (requires CREATEDB)."""
    info = psycopg.conninfo.conninfo_to_dict(dsn)
    dbname = info.get("dbname") or "radguard"
    admin_info = {k: v for k, v in info.items() if v not in (None, "") and k != "dbname"}
    admin_dsn = psycopg.conninfo.make_conninfo(dbname="postgres", **admin_info)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname=%s", (dbname,)
        ).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{dbname}"')


class Store:
    def __init__(
        self,
        dsn: str,
        ledger: Ledger,
        tenant: str = "demo",
        schema: str = "public",
    ):
        self.dsn = dsn
        self.ledger = ledger
        self.tenant = tenant
        self.schema = schema
        if not _SAFE_IDENT.match(schema):
            raise ValueError(f"unsafe schema name: {schema!r}")
        self._lock = threading.RLock()
        self.conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)
        self._prepare_schema()
        self._create_schema()

    def _prepare_schema(self) -> None:
        if self.schema != "public":
            self.conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.schema}"')
        self.conn.execute(f"SET search_path TO {self.schema}")

    def _create_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS facts (
                seq BIGINT PRIMARY KEY,
                tenant TEXT NOT NULL,
                scope TEXT,
                type TEXT NOT NULL,
                payload TEXT NOT NULL,
                actor TEXT NOT NULL,
                at TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                hash TEXT NOT NULL,
                sig TEXT NOT NULL
            )
            """
        )
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_facts_scope ON facts(scope, seq)")
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fences (
                scope TEXT PRIMARY KEY,
                value BIGINT NOT NULL,
                epoch BIGINT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS commands (
                key TEXT PRIMARY KEY,
                tenant TEXT NOT NULL,
                principal TEXT NOT NULL,
                action TEXT NOT NULL,
                request_hash TEXT NOT NULL,
                result TEXT NOT NULL,
                seq BIGINT,
                created_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS outbox (
                id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                scope TEXT NOT NULL,
                action_id TEXT NOT NULL,
                action_type TEXT NOT NULL,
                payload TEXT NOT NULL,
                expected_fence BIGINT NOT NULL,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS anchors (
                id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                first_seq BIGINT NOT NULL,
                last_seq BIGINT NOT NULL,
                count BIGINT NOT NULL,
                root TEXT NOT NULL,
                signature TEXT NOT NULL,
                prev_anchor TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                username TEXT PRIMARY KEY,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL,
                display_name TEXT NOT NULL,
                person_ref TEXT,
                active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TEXT NOT NULL
            )
            """
        )

    @staticmethod
    def _todict(row: Any) -> dict[str, Any]:
        return dict(row)

    # ------------------------------------------------------------------ reads
    def last_seq(self) -> int:
        with self._lock:
            row = self.conn.execute("SELECT COALESCE(MAX(seq),0) AS s FROM facts").fetchone()
            return int(row["s"])

    def head(self) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM facts ORDER BY seq DESC LIMIT 1").fetchone()
            return self._row(row) if row else None

    def get_fence(self, scope: str) -> int:
        with self._lock:
            row = self.conn.execute("SELECT value FROM fences WHERE scope=%s", (scope,)).fetchone()
            return int(row["value"]) if row else 0

    def ensure_fence(self, scope: str) -> int:
        with self._lock:
            self.conn.execute(
                "INSERT INTO fences(scope,value,epoch,updated_at) VALUES(%s,0,0,%s)"
                " ON CONFLICT(scope) DO NOTHING",
                (scope, _now()),
            )
            row = self.conn.execute("SELECT value FROM fences WHERE scope=%s", (scope,)).fetchone()
            return int(row["value"]) if row else 0

    def facts(
        self,
        *,
        after: int = 0,
        limit: int = 500,
        scope: str | None = None,
        types: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            sql = "SELECT * FROM facts WHERE seq>%s"
            args: list[Any] = [after]
            if scope is not None:
                sql += " AND scope=%s"
                args.append(scope)
            if types:
                type_list = list(types)
                sql += " AND type IN (" + ",".join(["%s"] * len(type_list)) + ")"
                args.extend(type_list)
            sql += " ORDER BY seq ASC LIMIT %s"
            args.append(limit)
            rows = self.conn.execute(sql, args).fetchall()
            return [self._row(r) for r in rows]

    def all_facts(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM facts ORDER BY seq ASC").fetchall()
            return [self._row(r) for r in rows]

    @staticmethod
    def _row(row: dict[str, Any]) -> dict[str, Any]:
        d = dict(row)
        d["payload"] = json.loads(d["payload"])
        return d

    def max_scope_seq(self, scope: str) -> int:
        with self._lock:
            row = self.conn.execute(
                "SELECT COALESCE(MAX(seq),0) AS s FROM facts WHERE scope=%s", (scope,)
            ).fetchone()
            return int(row["s"])

    # ----------------------------------------------------------------- writes
    def append_facts(
        self,
        *,
        scope: str,
        facts: list[dict[str, Any]],
        actor: str,
        expected_fence: int | None = None,
        bump: bool = True,
        outbox: dict[str, Any] | None = None,
        command: dict[str, Any] | None = None,
    ) -> AppendResult:
        if not facts:
            raise ValueError("append_facts requires at least one fact")
        with self._lock:
            self.conn.execute("BEGIN")
            try:
                self.conn.execute("SELECT pg_advisory_xact_lock(%s)", (ADVISORY_LOCK_KEY,))
                row = self.conn.execute(
                    "SELECT value FROM fences WHERE scope=%s FOR UPDATE", (scope,)
                ).fetchone()
                current = int(row["value"]) if row else 0
                if expected_fence is not None and current != expected_fence:
                    raise FenceConflict(current)

                last = self.conn.execute(
                    "SELECT seq, hash FROM facts ORDER BY seq DESC LIMIT 1"
                ).fetchone()
                seq = int(last["seq"]) if last else 0
                prev = last["hash"] if last else GENESIS
                at = _now()
                seqs: list[int] = []
                written: list[dict[str, Any]] = []
                for fact in facts:
                    seq += 1
                    ftype = fact["type"]
                    payload = fact.get("payload", {})
                    h = fact_hash(prev, seq, ftype, payload, actor, at)
                    sig = self.ledger.sign(h)
                    self.conn.execute(
                        "INSERT INTO facts(seq,tenant,scope,type,payload,actor,at,prev_hash,hash,sig)"
                        " VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (
                            seq,
                            self.tenant,
                            scope,
                            ftype,
                            json.dumps(payload, sort_keys=True, default=str),
                            actor,
                            at,
                            prev,
                            h,
                            sig,
                        ),
                    )
                    written.append(
                        {
                            "seq": seq,
                            "type": ftype,
                            "payload": payload,
                            "scope": scope,
                            "actor": actor,
                            "at": at,
                            "prev_hash": prev,
                            "hash": h,
                            "sig": sig,
                        }
                    )
                    seqs.append(seq)
                    prev = h

                new_fence = current + (1 if bump else 0)
                if bump:
                    self.conn.execute(
                        "INSERT INTO fences(scope,value,epoch,updated_at) VALUES(%s,%s,1,%s)"
                        " ON CONFLICT(scope) DO UPDATE SET value=EXCLUDED.value,"
                        " epoch=fences.epoch+1, updated_at=EXCLUDED.updated_at",
                        (scope, new_fence, at),
                    )
                else:
                    self._ensure_fence_tx(scope, at)

                if outbox:
                    self.conn.execute(
                        "INSERT INTO outbox(scope,action_id,action_type,payload,expected_fence,"
                        "status,attempts,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,'pending',0,%s,%s)",
                        (
                            scope,
                            outbox["action_id"],
                            outbox["action_type"],
                            json.dumps(outbox.get("payload", {}), sort_keys=True),
                            new_fence,
                            at,
                            at,
                        ),
                    )
                if command:
                    self.conn.execute(
                        "INSERT INTO commands(key,tenant,principal,action,request_hash,result,seq,created_at)"
                        " VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                        (
                            command["key"],
                            self.tenant,
                            command["principal"],
                            command["action"],
                            command["request_hash"],
                            json.dumps(command.get("result"), sort_keys=True, default=str),
                            seqs[0] if seqs else None,
                            at,
                        ),
                    )
                self.conn.execute("COMMIT")
                return AppendResult(seqs=seqs, fence=new_fence, facts=written)
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def _ensure_fence_tx(self, scope: str, at: str) -> None:
        self.conn.execute(
            "INSERT INTO fences(scope,value,epoch,updated_at) VALUES(%s,0,0,%s)"
            " ON CONFLICT(scope) DO NOTHING",
            (scope, at),
        )

    # ------------------------------------------------------------ idempotency
    @staticmethod
    def command_key(tenant: str, principal: str, action: str, key: str) -> str:
        return f"{tenant}|{principal}|{action}|{key}"

    def lookup_command(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM commands WHERE key=%s", (key,)).fetchone()
            return dict(row) if row else None

    # ------------------------------------------------------------- accounts
    def create_account(
        self,
        username: str,
        password_hash: str,
        role: str,
        display_name: str,
        person_ref: str | None = None,
        active: bool = True,
    ) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO accounts(username,password_hash,role,display_name,person_ref,active,created_at)"
                " VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (username) DO NOTHING",
                (username, password_hash, role, display_name, person_ref, active, _now()),
            )

    def get_account(self, username: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM accounts WHERE username=%s", (username,)
            ).fetchone()
            return dict(row) if row else None

    def list_accounts(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT username, role, display_name, person_ref, active, created_at"
                " FROM accounts ORDER BY username"
            ).fetchall()
            return [dict(r) for r in rows]

    # ----------------------------------------------------------------- outbox
    def pending_outbox(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM outbox WHERE status='pending' ORDER BY id ASC LIMIT %s", (limit,)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["payload"] = json.loads(d["payload"])
                out.append(d)
            return out

    def resolve_outbox(self, outbox_id: int, status: str) -> dict[str, Any]:
        """Post-commit re-check (7.24).  Cancels external execution only."""
        with self._lock:
            self.conn.execute("BEGIN")
            try:
                row = self.conn.execute(
                    "SELECT * FROM outbox WHERE id=%s FOR UPDATE", (outbox_id,)
                ).fetchone()
                if row is None:
                    raise KeyError(outbox_id)
                row = dict(row)
                if row["status"] != "pending":
                    self.conn.execute("COMMIT")
                    return row
                fence_row = self.conn.execute(
                    "SELECT value FROM fences WHERE scope=%s", (row["scope"],)
                ).fetchone()
                fence_now = int(fence_row["value"]) if fence_row else 0
                changed = fence_now != int(row["expected_fence"])
                final = (
                    "cancelled"
                    if (changed and status == "dispatch")
                    else ("dispatched" if status == "dispatch" else status)
                )
                self.conn.execute(
                    "UPDATE outbox SET status=%s, attempts=attempts+1, updated_at=%s WHERE id=%s",
                    (final, _now(), outbox_id),
                )
                self.conn.execute("COMMIT")
                return {**row, "status": final, "fence_now": fence_now}
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------------ audit
    def anchor(self) -> dict[str, Any] | None:
        with self._lock:
            self.conn.execute("BEGIN")
            try:
                last = self.conn.execute(
                    "SELECT * FROM anchors ORDER BY id DESC LIMIT 1"
                ).fetchone()
                after = int(last["last_seq"]) if last else 0
                rows = self.conn.execute(
                    "SELECT seq, hash FROM facts WHERE seq>%s ORDER BY seq ASC", (after,)
                ).fetchall()
                if not rows:
                    self.conn.execute("COMMIT")
                    return None
                leaves = [bytes.fromhex(r["hash"]) for r in rows]
                root = merkle_root(leaves).hex()
                sig = self.ledger.sign(root)
                prev_root = last["root"] if last else None
                anchor_id = self.conn.execute(
                    "INSERT INTO anchors(first_seq,last_seq,count,root,signature,prev_anchor,created_at)"
                    " VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                    (
                        int(rows[0]["seq"]),
                        int(rows[-1]["seq"]),
                        len(rows),
                        root,
                        sig,
                        prev_root,
                        _now(),
                    ),
                ).fetchone()["id"]
                self.conn.execute("COMMIT")
                return {
                    "id": anchor_id,
                    "first_seq": int(rows[0]["seq"]),
                    "last_seq": int(rows[-1]["seq"]),
                    "count": len(rows),
                    "root": root,
                    "signature": sig,
                    "prev_anchor": prev_root,
                }
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def anchors(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM anchors ORDER BY id ASC").fetchall()
            return [dict(r) for r in rows]

    def verify(self) -> dict[str, Any]:
        with self._lock:
            errors: list[str] = []
            facts = self.all_facts()
            prev = GENESIS
            for f in facts:
                expected = fact_hash(prev, f["seq"], f["type"], f["payload"], f["actor"], f["at"])
                if f["prev_hash"] != prev:
                    errors.append(f"seq {f['seq']}: prev_hash mismatch")
                if f["hash"] != expected:
                    errors.append(f"seq {f['seq']}: hash mismatch")
                if not self.ledger.verify(f["hash"], f["sig"]):
                    errors.append(f"seq {f['seq']}: signature invalid")
                prev = f["hash"]
            by_seq = {f["seq"]: f for f in facts}
            anchor_list = self.anchors()
            for a in anchor_list:
                leaves = [
                    bytes.fromhex(by_seq[s]["hash"])
                    for s in range(a["first_seq"], a["last_seq"] + 1)
                    if s in by_seq
                ]
                if len(leaves) != a["count"]:
                    errors.append(f"anchor {a['id']}: missing facts for range")
                    continue
                if merkle_root(leaves).hex() != a["root"]:
                    errors.append(f"anchor {a['id']}: root mismatch")
                if not self.ledger.verify(a["root"], a["signature"]):
                    errors.append(f"anchor {a['id']}: signature invalid")
            return {
                "ok": not errors,
                "errors": errors,
                "facts": len(facts),
                "head": facts[-1]["hash"] if facts else GENESIS,
                "anchors": len(anchor_list),
                "last_anchored_seq": anchor_list[-1]["last_seq"] if anchor_list else 0,
                "public_key": self.ledger.public_key_b64(),
            }

    def inclusion_proof(self, seq: int) -> dict[str, Any] | None:
        with self._lock:
            anchors = self.anchors()
            target = next((a for a in anchors if a["first_seq"] <= seq <= a["last_seq"]), None)
            if target is None:
                return None
            facts = self.facts(after=target["first_seq"] - 1, limit=target["count"])
            hashes = [f["hash"] for f in facts]
            idx = seq - target["first_seq"]
            proof = merkle_proof([bytes.fromhex(h) for h in hashes], idx)
            head = next((f for f in facts if f["seq"] == seq), None)
            return {
                "anchor_id": target["id"],
                "root": target["root"],
                "leaf": head["hash"] if head else None,
                "proof": proof,
                "valid": bool(head) and verify_proof(head["hash"], proof, target["root"]),
            }

    def close(self) -> None:
        with self._lock:
            self.conn.close()
