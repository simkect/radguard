# Architecture — RadGuard AI reference implementation

This document describes what was built, why it differs from a literal reading of
v28.0, and what must change before any production deployment. The normative
design is the specification; this is an implementation of its safety kernel.

---

## 1. Shape of the system

```
                        ┌────────────────────────────────────────────┐
                        │ React 19 cockpit (M-10)                    │
                        │ Command Deck · Physician · Part E · Audit  │
                        └───────────────▲────────────────────────────┘
                                        │ DPoP-bound HTTPS/JSON + SSE
                        ┌───────────────┴────────────────────────────┐
                        │ FastAPI surface (M-01 edge)                │
                        │ authz · step-up · rate limit · CSP headers  │
                        └───────────────▲────────────────────────────┘
                                        │ commands (planned, fenced)
        ┌───────────────────────────────┴───────────────────────────────┐
        │ Service layer (M-03/M-04/M-06/M-08)                           │
        │  plan on deep-copied World → commit facts + audit + outbox    │
        └───────┬───────────────────────┬───────────────────────┬───────┘
                │                       │                       │
      ┌─────────▼─────────┐   ┌─────────▼─────────┐   ┌─────────▼─────────┐
      │ Store (PostgreSQL)│   │ Ledger            │   │ Ingestion (M-02)  │
      │ facts, fences,    │   │ Ed25519 + Merkle  │   │ gates + sandbox   │
      │ outbox, commands, │   │ anchors           │   │ provenance        │
      │ anchors           │   └───────────────────┘   └───────────────────┘
      └───────────────────┘
```

The projection (`World`) is **disposable**. On startup it is rebuilt by replaying
facts in local-sequence order. Commands never mutate the authoritative state in
place; they plan a copy, append facts atomically, then swap the projection.

The store is PostgreSQL (psycopg3) with a single advisory-lock-serialized transaction. Production adds PostgreSQL RLS, a connection pool, and moves the file-held Ed25519 key to an HSM
key, the in-process policy map with OPA, and the single process with services
behind SPIFFE identities. The transaction boundary and fact vocabulary stay the
same.

---

## 2. Fact taxonomy

| Class | Examples | Authority |
|---|---|---|
| **Commands** | `reading.receive`, `reading.dispute`, `designation.change`, `config.version_change` | accepted only once, idempotency-keyed |
| **Authoritative facts** | `reading.validated_provider`, `reading.superseded`, `reading.excluded`, `lineage.quarantine_set`, `provider.supersedes_recorded`, `provider.replaces_recorded`, `designation.selection_only`, `reading.consequential_use` | immutable, signed |
| **Durable workflow facts** | `calculation.pending_recalculation`, `calculation.invalidated_pending_attempt`, `calculation.computed`, `notification.attempt_opened`, `notification.fact_invalidated`, `committed_external_cancelled` | immutable, signed |
| **Derived projections** | active reading, eligibility snapshot, aggregation status, audit index, UI view | recomputable, never authoritative |

`calculation.*` facts are the **atomic fact set** of the matched Part E row. The
audit chain is written inside the same transaction, so `audit facts == atomic
facts`. Tests assert this equality.

---

## 3. The commit protocol

```
lock
  expected_fence = store.fence(scope)            # pre-bump
  world' = deepcopy(world)
  plan facts against world'                       # pure, no I/O
  BEGIN IMMEDIATE
    verify expected_fence                        # fence may have moved
    verify idempotency key + canonical request hash
    assign local sequence numbers
    hash-chain + sign each fact
    bump fence, enqueue outbox row
    record command result
  COMMIT
  world = world'
```

Properties:

- **Exactly-once acceptance** within the retention window: same key + same
  request hash returns the original result; same key + different request is a
  409.
- **At-least-once downstream**: the outbox row is durable; dispatch re-checks
  the fence. A changed fence cancels *external execution*, never the committed
  action.
- **Crash recovery**: replay facts; projections rebuild. The authoritative store
  is the fact log, not the projection.
- **Per-dimension concurrency**: the fence is per scope. Actions on different
  scopes proceed independently; actions on the same scope serialize on the
  fence and one loser receives `scope_fence_conflict`.

The in-process lock is an optimization. Correctness in production comes from the
`BEGIN IMMEDIATE` / `SERIALIZABLE` transaction plus the fence check, which is
why the fence is stored in the same database, not in memory.

---

## 4. Provider graph and selection

Direction is fixed: `A → B` means **A supersedes B**.

| Semantics | Rule | Rejection |
|---|---|---|
| `single_predecessor` | out-degree ≤ 1 per node, acyclic | cardinality → `provider.fact_rejected_cardinality` + quarantine |
| `multi_predecessor` | acyclic DAG, out-degree unbounded | cycle → rejected + quarantine |

- **Candidate** = node with indegree 0 (structural tip). Computed regardless of
  quarantine, so the audit can show *what the graph says* separately from *what
  is selectable*.
- **Selectable** = exactly one candidate ∧ lineage not quarantined ∧ reading
  validated/active/undisputed/committed ∧ scope not competing.
- **Replacement** = an explicit provider `replaces` fact naming the current
  successor edge. A new `supersedes` link never retracts an existing edge.
- **Historical supersession** is an annotation. Eligibility uses the *current*
  graph indegree (DR-02), so a corrected graph can restore a previously
  superseded node (D.17) without rewriting history.
- **Cross-lineage** discovery atomically clears the active reading and records
  `reading.invalidated_by_competing_lineage`; restoration requires a later
  reconstruction commit and, if used, a lineage-level designation.

Graph code is pure (`graph.py`) and is tested directly against D.10.1–D.10.8,
including the two-candidate case (D.10.7) where the fact is *accepted* but the
lineage is quarantined and nothing is selectable.

---

## 5. Part E as data

`part_e.py` builds 48 `Cell` objects: 11 source states × 11 triggers, plus 4
worker events under `PendingRecalculation`. Each cell contains one or more
`Variant`s with:

```
validation ∈ {pass, fail, n/a}
selectable ∈ {true, false, any}
affected   ∈ {true, false, any}      # pending only
classification ∈ 7 normative values
target state | same
exact facts
```

`evaluate(source, event, context)` matches the first variant and returns an
`Outcome`. If no variant matches, the result is `CombinationImpossible` with an
audit fact and **no transition** — fail closed, not a silent default.

Implementation decisions beyond the paper table:

- `PendingRecalculation` carries `attempt_id`; worker completions must name the
  current attempt, otherwise a rejection fact is written and the state is
  unchanged (DR-03, H-84/H-91).
- `_plan_trigger` computes `affected` from a bound-input fingerprint
  `{reading_id, reading_version, config_version, designation_version,
  ordering_version}`. The fence is a serialization mechanism, not part of the
  equality fingerprint, otherwise every concurrent action would invalidate every
  pending attempt.
- T9 in `PendingRecalculation` remains `NotApplicable` per the authoritative
  table, but a **stale watchdog** (`stale_watchdog`) detects drift and completes
  the attempt through the worker-detected-change path (W1b), preserving 48 cells
  while closing H-45 (DR-08).
- Impossible combinations are enumerated for the variants the specification
  names and fail closed for any other unmatched context.
- Classification precedence for T11 is `DesignationRejected` before
  `ValidationFailed` (DR-09).

---

## 6. Eligibility

`eligibility.py` evaluates twelve ordered conditions against a snapshot:

1. selectable active
2. validity (`Validated_Provider` or permitted `Validated_RSO_Exception`)
3. disposition active
4. not disputed
5. not currently superseded
6. lineage not quarantined
7. reconstruction committed
8. no unresolved competing lineages
9. commensurate quantity/unit/placement/conversion
10. older-reading restriction
11. consequential policy (use in P-22, RSO review, second approver for an
    exception, break-glass never sufficient)
12. read barrier (`snapshot_seq >= max relevant seq`), and **no snapshot means
    fail closed for consequential use**

The result includes every check, the failed condition, graph version, config
version, candidate list, attempt id and the decision inputs. It is written to
the audit chain on consequential use and on blocked attempts.

Limit comparison is signed (`limit − dose`), computed with `Decimal`, rounded
only for display, labelled with jurisdiction/version/classification, and never
called an allowance. `unavailable — <reason>` is returned when the reading is
ineligible or the deployment limit is unset.

---

## 7. Audit and anchoring

Each fact is hashed over
`prev_hash | seq | type | canonical_payload | actor | at`, then signed with
Ed25519. Anchors are Merkle roots over `[first_seq, last_seq]`; the anchor row
contains the root, signature, count and previous root. Verification recomputes
the chain, every signature, and every anchor root; any modification, deletion or
reordering is reported.

This is tamper-**evident**, not tamper-proof. It closes the "rewrite the chain
after the last anchor" gap relative to a bare hash chain because facts cannot be
re-signed without the key, and truncation breaks the anchor range. Key custody
(HSM, dual control, rotation) remains a deployment obligation (P-15).

The reference keeps one global chain for clarity. Production should use
per-scope sub-chains with cross-scope checkpoints (DR-22); `Store` isolates the
chain write in one place so this is a schema-level change, not a domain change.

---

## 8. Notifications

`Notification` owns episodes and attempts:

- Success requires `transport_accepted` **and** `recipient_matched` **in the same
  attempt**, whose target equals its canonical target. A caller cannot assert a
  match on a mismatched address; the service overrides it to `false`.
- Retries create new attempt ids; closed attempts are never reopened.
- Invalidating a fact recomputes the aggregate; a closed episode with no current
  success is `Exhausted`, and a retry opens a new episode.
- Acknowledgment is retained historically but never promotes an invalidated
  attempt to current success.
- External-send suppression is only claimed when the endpoint contract is
  actually tested; the reference logs `committed_external_cancelled` rather than
  claiming provider-side exactly-once.

---

## 9. Ingestion

The gate runs before any XML parser:

1. size ≤ 5 MiB;
2. ZIP magic bytes;
3. entry count ≤ 500;
4. macro/ActiveX/embedding parts rejected;
5. per-entry and total uncompressed ceilings, per-entry compression ratio;
6. `defusedxml` parse of `word/document.xml` and `word/styles.xml`;
7. only then `python-docx` field extraction;
8. provenance SHA-256, parser version, anomalies, and evidence fields.

`RADGUARD_SANDBOX=1` runs extraction in a subprocess with a wall-clock timeout;
the worker is intended to run under gVisor with no egress in production. Any
missing/unknown field is returned as an anomaly and, where it prevents
validation, the reading is visible as `Incomplete`, never dropped.

---

## 10. Security

| Control | Implementation |
|---|---|
| Session binding | DPoP ES256 proof over method, URL, token hash, timestamp, jti |
| Replay | jti cache, 60 s window, single use |
| Authorization | explicit `POLICY` map, deny-by-default, step-up flags |
| Cache safety | reads keyed by policy version + **revocation epoch**; writes live |
| Rate limit | token bucket per principal |
| Transport | HSTS (HTTPS), strict CSP, no-store on API, frame deny |
| Audit | per-fact signature + Merkle anchor + inclusion proofs |
| Least privilege | physicians only their own person record; auditor read-only |
| Injection | Pydantic models, no SQL string interpolation, canonical JSON |
| Secrets | audit key file (0600) in dev; HSM/Vault documented for prod |

The dev session endpoint exists only in `RADGUARD_ENV=development`; production
must use OIDC + WebAuthn. The policy map is a stand-in for OPA/Rego; the decision
cache already carries the two values a distributed OPA deployment needs (policy
version and revocation epoch).

---

## 11. Performance choices

- **Fence as cache epoch** — eligibility snapshots can be cached per
  `(reading, scope_version)`; any committed action bumps the fence and therefore
  invalidates the snapshot. One consistency mechanism, not two (DR-21).
- **Single writer + advisory lock** — writes serialize on a Postgres advisory
  transaction lock and a per-scope fence `FOR UPDATE`; reads run in autocommit.
  Production adds row-level security and a connection pool.
- **Projection replay** — O(facts) startup, O(1) reads. The UI never joins
  tables; the service returns a view.
- **SSE + ETag** — the cockpit receives fact deltas instead of polling every
  card; fallback polling is 15 s.
- **Merkle batching** — anchoring cost is per batch, and inclusion proofs are
  O(log n).
- **No per-request ML** — the demo returns a deterministic fallback (weighted
  mean + observed range); a governed validation study can enable the simple
  log-normal model, whose interval is explicit. `RADGUARD_FORECASTS=0` disables.
- **k-anonymity** on aggregate endpoints (default 11) prevents single-person
  inference from small cohorts.

---

## 12. Deviations from the literal specification

| # | Specification | Implementation | Why |
|---|---|---|---|
| 1 | §8.1 treats superseded/disputed/excluded as validity states | orthogonal dimensions, derived display state | internal contradiction, DR-01 |
| 2 | §8.4 condition 5 "not superseded" | "not currently superseded" | needed for §9.8 / D.17, DR-02 |
| 3 | `PendingRecalculation` has no attempt identity | attempt-bound state and facts | H-84/H-91, DR-03 |
| 4 | "no reading is hidden" | no *authorized* reading hidden; 403 + reason for others | §7.6 access control, DR-04 |
| 5 | T3 pending "unaffected impossible" | impossible only when the config version is a bound input | DR-07 |
| 6 | T9 pending N/A | N/A cell retained + stale watchdog using W1b | DR-08 |
| 7 | T11 failure classification | designation rejection takes precedence | DR-09 |
| 8 | SR-87 "no outgoing edges" then "no incoming" | indegree 0 is canonical | DR-05 |
| 9 | Book IX module numbering | M-01…M-11 from Part 15 is normative | DR-11 |
| 10 | "additional safe years" in §12.2 | scenario comparison only | §3.3 / DR-12 |
| 11 | bare hash chain | Ed25519 + Merkle anchors | DR-13 |
| 12 | bearer tokens | DPoP proof-of-possession | DR-14 |
| 13 | time-only authz cache | revocation epoch in cache key | DR-15 |
| 14 | retry policy only | jittered caps/breaker + recipient re-check | DR-16 |
| 15 | docx size/ratio checks | decompression caps + subprocess limits | DR-17 |
| 16 | global idempotency keys | tenant/principal/action scoped + request hash | DR-18 |
| 17 | DP on aggregates | k-anonymity on aggregate API | DR-19 |
| 18 | retention vs immutability | crypto-shredding design (not automated) | DR-20 |

Deviations 1–10 are correctness fixes; 11–18 are security/performance
hardening. Each is recorded in `DESIGN-REVIEW.md` with the hazard it touches.

---

## 13. Production gaps

These are **not** implemented and must not be inferred from the demo:

1. **Keycloak OIDC + WebAuthn**, account recovery, break-glass workflow and
   privileged-session limits. The dev issuer is a reference only.
2. **SPIFFE/SPIRE workload identity**, mTLS, Vault dynamic credentials.
3. **OPA/Rego** policy bundles, signed emergency-read bundles and outage drills.
4. **PostgreSQL RLS policies**, Timescale continuous aggregates, retention jobs.
5. **Real WORM anchoring** (S3 Object Lock / Azure Immutable Blob), HSM key
   custody, dual control, independent restore/recovery tests.
6. **Multi-tenant** isolation; the schema carries a tenant column but the demo
   is single-tenant.
7. **Notification delivery adapters**, endpoint idempotency contracts (P-46),
   delivery evidence and escalation.
8. **Forecast validation** (C-06), model signing/SLSA/AIBOM, subgroup
   calibration, drift monitoring. The reference model is not a validated model.
9. **Differential privacy** on aggregates (only k-anonymity is implemented), and
   a persistent per-principal query budget.
10. **Crypto-shredding** erasure automation, legal retention enforcement.
11. **Accessibility and usability evidence** (C-07/C-08): the cockpit targets
    WCAG 2.2 AA, but no assistive-technology test has been run in this repo.
12. **Safety-case approvals** (P-41): no signature in this repository constitutes
    one.

The seeding data is synthetic. It contains no real person or dosimetry record.

---

## 14. What would make this deployment-ready

In order, and without shortcuts:

1. Resolve P-01…P-46 with named approvers and evidence.
2. Replace the dev identity path with the institutional IdP and OPA bundles;
   run the outage, revocation and DPoP replay drills.
3. Apply PostgreSQL RLS and verify the fence transaction under
   `SERIALIZABLE`, and run the crash/restart matrix.
4. Wire a real WORM anchor and run the P-45 backlog fault model.
5. Execute the full D.1–D.20 suite against the integrated system, including the
   provider conformance corpus (P-38) and `replaces` facts.
6. Close C-06 with a preregistered study or keep forecasts permanently disabled.
7. Run C-07/C-08 usability and accessibility testing with RSOs and physicians.
8. Sign the safety case, parameter register and residual-risk acceptance.

Until then the correct claim is: **the safety kernel is implemented, tested and
fail-closed; the deployment is not approved.**
