# RadGuard AI v28.0 — Independent Design Review

**Reviewer:** Design Authority review pass (implementation owner)
**Scope:** Consolidated Master Specification v28.0, Books I–IX
**Verdict:** The safety architecture is unusually strong for a v1 design: the
state model is explicit, the Part E matrix is finite and testable, and the
"no permissive fallback / no hidden reading" rules are the right shape. It is
**not** implementation-ready as written. This review records the defects that
must be corrected before the 48-cell matrix can be called authoritative, plus
the security and performance changes adopted in this implementation.

Each finding has an ID (`DR-nn`), a severity, the specification clause it
touches, and the resolution taken in code (or the request for a spec change
where code must not silently diverge from the approved document).

---

## A. Correctness defects in the normative model

### DR-01 — §8.1 conflates five independent dimensions into one "validity state" (High)

§8.1 claims reading validity is "exactly one at any time" but then lists
`Superseded`, `Disputed`, and `Excluded` as validity states, while §1.3 and
§8.3 correctly define supersession, disposition, and quarantine as
**independent** dimensions. `Excluded` is explicitly a disposition, not a
validity. The table therefore cannot be implemented literally and §8.1
contradicts itself.

**Resolution (adopted):** the implementation keeps four orthogonal fields —
`validity ∈ {Provisional, ValidatedProvider, ValidatedRSOException, Incomplete}`,
`disposition ∈ {Active, Excluded}`, `disputed: bool`, `superseded_historical: bool`
— plus lineage-scoped `quarantine` and `newly_ingested`. The UI display state is
**derived** from the tuple, never stored. This preserves the intent of §8.1
(every reading has one visible state) without corrupting the data model.
Spec change requested for §8.1 in v28.1.

### DR-02 — §9.8 and §8.4 condition 5 contradict each other (High)

§9.8 says a historical supersession fact "does not by itself make the
superseded reading permanently excluded from active selection", and D.17
requires a historically-flagged reading to be selectable when it is the
current graph candidate. But §8.4 condition 5 says "Not superseded" without
qualification, which would make D.17 impossible.

**Resolution (adopted):** "superseded" for eligibility means **currently
superseded by the current provider graph** (the reading is the target of a
current `successor → reading` edge), not "has ever been flagged". The
historical flag is an audit annotation and is displayed separately
(`historical_supersession` in the API). This is the only reading consistent
with §9.8 and D.17.

### DR-03 — `PendingRecalculation` has no attempt identity (High)

Part E rows P-T1 (affected + selectable) say the state stays
`PendingRecalculation` **and** invalidates the pending attempt **and** enqueues
a replacement. After that transaction there are two conceptual attempts but
the state carries no identifier. H-84/H-91 (race-safe completion) cannot be
verified without knowing which attempt a `W1a`/`W1b` completes. As written an
old worker's success can be bound to the new attempt.

**Resolution (adopted):** the state is `PendingRecalculation(attempt_id)`; every
calculation fact carries `attempt_id`; worker events must name the attempt, and
a completion for an invalidated/superseded attempt is rejected as
`calculation.trigger_rejected(reason="attempt no longer pending")` and audited.
The 48 cells are unchanged in count and disposition; attempt identity is an
additional invariant, not a new row.

### DR-04 — §8.1 "no reading is hidden" conflicts with §7.6/§12 authorization (Medium)

"Present values are displayed with their status; absence with the reason. No
reading is hidden." Taken literally, a physician must see colleagues' readings.
§7.6 and §7.13 clearly restrict access.

**Resolution (adopted):** the no-suppression rule is **within the viewer's
authorized scope**. The API returns `not_authorized` scopes explicitly (count
and reason, no values) so the absence is explained rather than silent.
Spec wording change requested: "no *authorized* reading is hidden".

### DR-05 — SR-87 is self-contradictory (Medium)

SR-87 first states "unique eligible node with **no outgoing** edges", then says
that rule was superseded and the canonical rule is "**no incoming** edges".
Two different algorithms are normative in one row.

**Resolution (adopted):** the canonical rule is **indegree = 0** under
`A → B` = "A supersedes B"; SR-87's historical sentence is removed. Verified
by D.10.1/D.10.2 chain tests.

### DR-06 — D.1 "expected facts" is not the event-order fact set (Medium)

D.1's narrative lists `forecast.superseded` and `notification.invalidated`,
but "Expected facts" omits them. A harness that asserts "exactly these facts"
would fail a conforming implementation; one that asserts "at least these"
would not catch a missing notification invalidation (H-15).

**Resolution (adopted):** expected fact sets are split into `required`,
`forbidden`, and `allowed_extra`. The D.1 test asserts
`notification.invalidated` is required; `calculation.bound_input_test` is
forbidden. Spec correction requested for D.1, D.3, D.8.

### DR-07 — Part E "T3 unaffected is impossible" is only true for some configuration changes (Medium)

P-T3 hard-codes `unaffected` as an impossible combination because "configuration
change always affects bound configuration input". That is only true if the
configuration **version** changes. A change to an unrelated constant (e.g., a
notification template) does not affect a calculation whose bound inputs did not
include it. The invariant is really "the configuration-version component of the
bound-input fingerprint changes".

**Resolution (adopted):** the implementation computes a **bound-input
fingerprint** (active reading version, config version, designation version,
provider-ordering version, fence value) and treats T3 as affected iff the
config component is in the bound set. The Part E cell is retained for the
normative "configuration input is bound" case; a separate unit test covers a
T3 event whose bound inputs do not include the changed config (recorded as
`calculation.combination_impossible` only when the combination is truly
impossible). Spec clarification requested.

### DR-08 — T9 is `NotApplicable` in `PendingRecalculation` (Medium)

T9 (stale snapshot detected) is exactly the event a long-running recalculation
should handle; marking it N/A in Pending leaves H-45 (recalculation uses stale
snapshot) resting only on the worker bind-check. If the worker never completes,
staleness is never detected.

**Resolution (adopted):** Part E keeps P-T9 N/A (the table is authoritative and
the 48-cell count is a release gate), but the service adds an independent
**staleness watchdog** that evaluates the bound-input fingerprint on a timer and
emits `W1b`-equivalent invalidation for a pending attempt whose fingerprint no
longer matches. The watchdog is tested and audited; it is not a new trigger cell.

### DR-09 — `DesignationRejected` vs `ValidationFailed` precedence is undefined (Medium)

NC-T11 failure is `DesignationRejected`, while NC-T1 failure is
`ValidationFailed`. What if a T11 command fails both trigger validation and
designation validation? The classification model (§7.28) says exactly one
classification applies but does not order them.

**Resolution (adopted):** precedence is **`DesignationRejected` > `ValidationFailed` >
`CalcRejected` > `CalcAccepted*`** for T11, implemented explicitly and tested.
Spec should state this in §7.28.

### DR-10 — "Residual risk accepted" vs "no residual" is ambiguous at matrix edges (Low)

The S1/L4–L5 cells allow "3 **or** joint residual" while S1/L1–L3 require
"3, no residual". The specification does not say whether detectability
elevation can turn a "no residual" cell into a residual-eligible cell. §4.1
says detectability never lowers a control; it does not say it cannot raise a
cell into a residual-eligible band.

**Resolution (adopted):** residual eligibility is a property of the **final
elevated cell**, and elevation can only move a cell to a stricter row. A
"No residual" cell that elevates remains "No residual". Encoded in
`backend/radguard/safety.py` and tested against the v28 matrix.

### DR-11 — Duplicate Part/Book numbering and stale references (Low)

"Part C" is cited for the parameter register (actually Part 5); "Part 14" and
"Book IV Part 10" are cited for materials in different books; Book IX
re-numbers the eleven modules (M-01..M-11) as "Module 1..9" with different
contents (Module 4 = Audit vs M-04 = Calculation). An implementer cannot tell
which decomposition is normative.

**Resolution (adopted):** Part 15's M-01..M-11 is treated as normative; Book IX
is treated as a non-normative duplicate. All code and traceability use
M-01..M-11. Spec should delete Book IX or renumber it.

### DR-12 — "Additional safe years" survives in §12.2 (Low)

§3.3 removes the prescriptive "additional safe years" metric; §12.2 still names
it as the What-If hero metric. This is a safety-relevant UX contradiction
(prescriptive metric under a different label).

**Resolution (adopted):** the cockpit shows a **scenario comparison** (dose
under assumption A vs B, with explicit assumptions), never "safe years".

---

## B. Security improvements adopted

### DR-13 — Hash chain without per-event signatures is rewritable by a DB-level attacker (High)

The chain is "tamper-evident" only relative to the last external anchor. An
attacker with database write access can recompute every hash after the last
anchor and truncate events; detection then depends entirely on anchor cadence
and on someone comparing heads. H-08 is rated S1, so this gap matters.

**Adopted:** (a) every fact hash is signed with an Ed25519 **event key**
(HSM-held in production; file key in this reference implementation);
(b) anchors are **Merkle roots** over batches with inclusion proofs, not a
single head hash, so any event's inclusion is independently verifiable;
(c) the anchor record includes `(first_seq, last_seq, count, root, signature)`
and a monotonic chain ID, which makes truncation detectable;
(d) `GET /api/v1/audit/verify` recomputes chain + signature + inclusion proof.
The reference implementation uses `cryptography` Ed25519; key custody is
documented as a deployment obligation (P-15).

### DR-14 — Access tokens are bearer-only (Medium)

SPIFFE/JWT audience scoping is good for service-to-service, but browser tokens
are bearer tokens: a leaked token is usable until expiry, defeating the
"every human is a trust boundary" principle.

**Adopted:** DPoP-style proof-of-possession for the browser API
(`Authorization: DPoP <jwt>` + `DPoP: <proof>`), with `htm`/`htu`/`jti`/`iat`
binding, server-side `jti` replay cache, and a 60 s proof window. Demo tokens
are still accepted in `RADGUARD_DEV_MODE` only, and the API refuses to start in
production mode without DPoP enabled.

### DR-15 — Authorization decision caching has no revocation epoch (Medium)

§7.4 allows cached read decisions up to P-11 but does not define how a
revocation invalidates them across replicas. Time-based expiry alone means a
revoked RSO keeps reading for up to the cache age.

**Adopted:** a `revocation_epoch` is part of the policy bundle; every cached
decision key includes it; a revocation increments the epoch globally (published
via the policy bundle), and caches are keyed by
`(principal, action, resource, policy_version, revocation_epoch)`. Reads may
use the cache; **writes always evaluate live**. Emergency reads verify the
signed bundle (Ed25519) and reject stale bundles.

### DR-16 — Notification retry storm / amplification (Medium)

P-26 retries plus escalation can fan out to many channels for the same event,
and a wrong-recipient loop can repeatedly contact the wrong person. H-27 is a
privacy hazard.

**Adopted:** per-parent token-bucket with exponential backoff + full jitter,
hard cap on attempts per episode, a circuit breaker per endpoint, and
recipient re-validation **before** each send. Exhaustion is terminal and
visible; it never silently reopens a closed attempt.

### DR-17 — Document parser: size/ratio checks are not a sandbox (High)

The pre-parse gate is good but a 5 MB docx can expand to gigabytes, and
`python-docx`/lxml parsing still runs in-process with whatever XML features the
library enables. `vbaProject.bin` rejection is necessary but not sufficient.

**Adopted:** (a) decompressed-size ceiling and per-entry ratio limit computed
before any XML parse; (b) `defusedxml` for every XML part we parse ourselves;
(c) parse in a **separate process** with `RLIMIT_AS`/`RLIMIT_CPU` on POSIX and
a wall-clock kill; (d) no network egress (enforced by deployment, asserted in
the parser contract); (e) magic-byte and content-type agreement; (f) every
rejection and every anomaly is a fact — anomalies are flagged, never silently
dropped (H-06/H-11).

### DR-18 — Idempotency keys are not scoped and can be replayed across tenants (Medium)

P-37 defines persistence/retention but not the key namespace. A global key
namespace lets one tenant's key collide with or probe another's, and a leaked
key can replay an action after retention expiry.

**Adopted:** keys are scoped by `(tenant, principal, action_class, key)` and
stored with the canonical request hash. Same key + same hash returns the
original result; same key + different hash is `409 idempotency_key_reuse`.
Post-expiry replay is prevented by a durable domain-level dedup key
(`(scope, action, resource_version)`) in addition to the command key. This is
the P-37/P-46 "retention-bounded at-most-once" honest claim.

### DR-19 — Aggregate DP does not cover repeated per-subject queries (Medium)

DP on aggregates is specified, but an authorized user can query a small
aggregate repeatedly and infer one person. The spec limits access but not query
volume.

**Adopted:** per-principal query budget on aggregate endpoints, minimum
cohort size `k` (default 11), and refusal to answer cohorts below `k`
(`aggregate.suppressed_small_cohort`). Individual forecasts are noise-free as
required (SR-04) and never aggregate-DP'd.

### DR-20 — Retention vs immutable audit (Medium)

Legal erasure (P-07) conflicts with an append-only ledger. The spec does not
say how.

**Adopted:** **crypto-shredding**: subject-linked payloads are encrypted with a
per-subject data key; erasure destroys the key and records
`retention.subject_erased`; audit hashes/structural facts remain, payload
becomes unreadable. Hash protection remains per §7.13. This is documented as a
deployment procedure, not automated in the demo.

---

## C. Performance improvements adopted

### DR-21 — Part E and eligibility are computed on every request (Medium)

Recomputing graph + eligibility per API call is fine at demo scale and wrong at
department scale.

**Adopted:** immutable **eligibility snapshots** are cached per
`(reading, scope_version)` and invalidated by the scope fence. The fence is the
cache epoch: any committed scope action bumps it, so a cached snapshot can never
outlive a state change. This reuses the safety mechanism as a performance
mechanism instead of adding a second consistency story.

### DR-22 — Audit chain serializes all writes (Medium)

A single hash-chain row per fact serializes the write path. At scale this is
the bottleneck.

**Adopted:** per-scope sub-chains with periodic cross-scope Merkle checkpoints
(the global chain is the checkpoint sequence, not every fact). The reference
implementation keeps one chain for simplicity but isolates chain computation in
`ledger.py` behind a batching interface, and documents the sub-chain design as
the production path.

### DR-23 — Polling the cockpit (Low)

The spec does not say how the UI stays fresh; polling every reading is wasteful.

**Adopted:** `GET /api/v1/stream` (SSE) emits fact-sequence deltas; the client
falls back to 15 s polling with `ETag`/`If-None-Match`. Chart rendering is
memoized; the 48-cell matrix is virtualized (only visible rows rendered).

### DR-24 — Over-engineered forecasting model for short individual series (Medium)

TFT on a handful of badge readings per person will be poorly calibrated; the
model card would have to admit it. A hierarchical Bayesian model with explicit
priors and conformal intervals is more honest and cheaper.

**Adopted:** the reference forecaster is a **hierarchical log-normal /
empirical-Bayes** model with conformalized residual intervals and an explicit
`insufficient_history` unavailability state. TFT is retained as an optional
model behind the same signed-model interface; the fallback and disclosure
requirements are unchanged.

---

## D. Residual specification risks (not code defects)

1. **C-06 forecast accuracy** remains open until a preregistered study exists;
   the implementation therefore ships a **labelled deterministic fallback**
   (weighted mean + observed range) rather than a validated model; setting
   `RADGUARD_FORECASTS=0` restores the "model not applicable" behaviour.
2. **P-02 provider semantics** are unset by design; the implementation accepts a
   deployment-configured semantics and refuses to select a reading when it is
   unset (fail-closed), rather than assuming a default.
3. **Clinical/occupational framing**: P-35 must resolve whether occupational
   health is the governing domain; the UI says "occupational dose", not
   "clinical dose".
4. **Human-factors evidence** (C-08) cannot be produced by code; the cockpit
   implements the specified labels and keyboard/contrast behavior, but Part 12.4
   testing remains a release gate.

---

## E. Changes adopted in this implementation (summary)

| Area | Spec defect resolved | Implementation |
|---|---|---|
| Dimensions | DR-01 | `model.py`: orthogonal `Validity`/`Disposition`/flags; derived display state |
| Supersession | DR-02, DR-05 | `graph.py`: current-graph indegree; historical flag separate |
| Recalc attempts | DR-03 | `PendingRecalculation(attempt_id)`; worker events bound to attempt |
| Access vs display | DR-04 | authorized-scope responses include explicit `hidden` reasons |
| Test semantics | DR-06 | D-scenario tests assert required/forbidden fact sets |
| T3 bound inputs | DR-07 | bound-input fingerprint with config component |
| T9 watchdog | DR-08 | stale-attempt watchdog emits invalidation |
| Classification | DR-09 | explicit precedence; tested |
| Matrix | DR-10 | `safety.py` ladder evaluation; no-lowering invariant |
| Numbering | DR-11 | M-01..M-11 normative; Book IX ignored |
| UX | DR-12 | scenario comparison, no "safe years" |
| Audit | DR-13 | Ed25519-signed facts + Merkle anchors + proofs |
| Browser auth | DR-14 | DPoP proof-of-possession + jti replay cache |
| Authz cache | DR-15 | revocation epoch in cache key; writes live |
| Notifications | DR-16 | jittered backoff, caps, breaker, recipient re-check |
| Ingestion | DR-17 | decompression caps, defusedxml, subprocess limits, content sniffing |
| Idempotency | DR-18 | tenant/principal/action-scoped keys + canonical hash |
| Aggregates | DR-19 | k-anonymity and query budget |
| Erasure | DR-20 | crypto-shredding design |
| Eligibility perf | DR-21 | fence-versioned snapshot cache |
| Audit perf | DR-22 | batching interface / sub-chain design |
| UI freshness | DR-23 | SSE + ETag fallback |
| Forecasting | DR-24 | hierarchical log-normal + conformal intervals |

The code in this repository is a **reference implementation of the safety
kernel** (domain core, Part E, fence, audit, notifications, ingestion gates,
cockpit). It is not a certified medical device and does not claim any of the
open C-claims in Part 4.3.
