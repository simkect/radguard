# RadGuard AI — reference implementation

**Dose tracking, eligibility and deterministic-calculation kernel for occupational
radiation safety, with a clinical-grade cockpit.**

This repository is the implementation companion to the *RadGuard AI Consolidated
Master Specification v28.0*. It is a **reference implementation of the safety
kernel**, not a certified medical device and not a deployment candidate. The
open claims in the specification (notably C-06 forecast accuracy) remain open
and the software enforces that: the reference demo shows a clearly labelled
**deterministic fallback** and the UI says *not a validated clinical model*
rather than inventing a number. Set `RADGUARD_FORECASTS=0` to disable it.

---

## What is actually implemented

| Module | Status | Where |
|---|---|---|
| **M-03 Dose Domain Core** — independent validity/disposition/supersession/quarantine dimensions, provider event graph, active-node rule, cross-lineage selection, designation, older-reading ban, eligibility snapshots | implemented + tested | `backend/radguard/model.py`, `graph.py`, `eligibility.py`, `world.py` |
| **M-04 Calculation State Machine** — the 48-cell Part E table as data, 7 event classifications, attempt-bound recalculation, impossible-combination audit | implemented + tested (97 tests) | `backend/radguard/part_e.py`, `service.py` |
| **M-05 Audit Ledger** — hash chain, Ed25519 per-fact signatures, Merkle anchors, inclusion proofs, tamper/truncation detection, replay rebuild | implemented + tested | `backend/radguard/ledger.py`, `store.py` |
| **M-06 Scope Fence** — fenced single transaction (fence → facts → fence bump → outbox), post-commit re-check, committed-but-not-executed | implemented + tested | `backend/radguard/store.py`, `service.py` |
| **M-08 Notification** — parent/episode/attempt model, same-attempt recipient match, invalidation recovery, retries as new attempts, endpoint-scoped suppression | implemented + tested | `backend/radguard/model.py`, `service.py` |
| **M-02 Ingestion** — pre-parse gates, decompression caps, macro rejection, defused XML, sandboxed parse, provenance, anomaly facts; legacy `.doc` imports external and internal dosimeter rows as separate scopes | implemented + tested | `backend/radguard/ingestion.py` |
| **M-01 Identity & Access** — DPoP proof-of-possession sessions, deny-by-default policy, step-up, revocation epoch, rate limiting | implemented for the reference cockpit | `backend/radguard/auth.py` |
| **M-07 Forecasting** — trained `ml-dose-v1` gradient-boosted history model with a grouped split-conformal 90% interval; deterministic fallback; hierarchical log-normal study path | implemented; synthetic-corpus model, C-06 open; see [docs/ML-MODEL.md](docs/ML-MODEL.md) | `backend/radguard/forecast.py`, `backend/radguard/ml_train.py` |
| **M-10 Frontend Cockpit** — command deck, physician view, 48-cell matrix, audit explorer, ingestion | implemented | `frontend/` |
| **M-09 Privacy / M-11 Observability** | design + partial (k-anonymity, no per-subject DP budgeting persistence, no OpenTelemetry collector) | see "Not implemented" |

> **How it was built, and what every file does:** see
> [README-BUILD.md](README-BUILD.md) for the build process, the technology
> choices (and an honest “best available?” assessment), the complete file map
> and how the modules connect.

The design review that precedes the implementation — with 24 concrete defects
and security/performance fixes adopted — is [docs/DESIGN-REVIEW.md](docs/DESIGN-REVIEW.md).
The architecture and the exact deviations from the paper specification are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## Run it

Requirements: Python 3.12+, Node 20+.

```bash
# from the project root (this directory)

# backend
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/python -m pytest -q                      # 96 tests (root pytest.ini sets pythonpath=backend)

# start the API + built UI on http://127.0.0.1:8000 (PostgreSQL required)
cd backend && ../.venv/bin/python -m radguard.run

# frontend dev server (separate terminal, from the project root)
cd frontend
npm install
npm run dev -- --host 127.0.0.1                    # http://127.0.0.1:5173
```

The store is **PostgreSQL** (psycopg3). On first start the app creates the
target database and schema if they don't exist (requires a local Postgres with
CREATEDB; `RADGUARD_DATABASE_URL` and `RADGUARD_SCHEMA` below). Tests run against
a `radguard_test` database with one schema per test.

The backend seeds a deterministic demo on first start: an authoritative chain
(Kovač), an intra-lineage quarantine (Petrović), competing lineages (Jovanović),
an excluded + disputed reading (Marković), a pending recalculation (Ilić), a
notification that first reaches the wrong recipient then succeeds, and an
ingestion anomaly.

### Legacy batch import (CETI / KBC reports)

`backend/radguard/legacy_import.py` imports the laboratory's legacy `.doc`
dosimetry reports (seven department tables, Hp(10), cumulative dose) into the
same fenced kernel. It preserves the report metadata, external/internal pairs,
`Procjena` estimates and skipped rows as evidence, and is idempotent.

```bash
cd backend
../.venv/bin/python -m radguard.legacy_import --path "/path/to/reports" --glob "*.doc"
../.venv/bin/python -m radguard.legacy_import --path "one.doc" --dry-run
```

The **Ingestion screen** also accepts a `.doc` file directly: drop it on the
same panel (RSO/Admin only). The server checks the OLE2 magic and size, converts
it in a sandboxed subprocess, imports every department row and returns a summary
(period, departments, imported/skipped counts, errors). The 25 MiB ceiling is
separate from the 5 MiB `.docx` gate.

See [docs/LEGACY-IMPORT.md](docs/LEGACY-IMPORT.md) for the field mapping, edge
cases, batching advice and forecast behaviour. Restart the backend after an
import so the in-memory projection is rebuilt.

### Accounts

Sign-in uses real accounts (Argon2id password hashes, DPoP-bound sessions). The
first page is an inviting sign-in screen; the cockpit has **dark and light**
themes (toggle in the top bar / settings). Seeded demo accounts:

| Username | Password | Role |
|---|---|---|
| `admin` | `radguard-admin` | Admin |
| `rso` | `radguard-rso` | RSO |
| `physician` | `radguard-physician` | Physician (Dr. A. Kovač) |
| `auditor` | `radguard-auditor` | Auditor |

### Data intake

The Ingestion screen supports three intake paths: **manual entry** (a form that
records a reading), **automatic EPD telemetry** (a simulated "Read dosimeter"
action that posts a telemetry envelope — the backend deduplicates by device id +
sequence), and **`.docx` upload** (hardened container gate). All three flow
through the same `receive_reading` kernel and appear as audit facts.

Environment:

| Variable | Default | Meaning |
|---|---|---|
| `RADGUARD_DATABASE_URL` | `postgresql:///radguard` | PostgreSQL DSN for the fact log |
| `RADGUARD_SCHEMA` | `radguard` | schema holding the `facts`/`fences`/`outbox`/`commands`/`anchors` tables |
| `RADGUARD_TENANT` | `demo` | tenant label on facts |
| `RADGUARD_DATA_DIR` | `backend/data` | audit signing key file only (the fact log is PostgreSQL) |
| `RADGUARD_JURISDICTION` | `ME` | demo jurisdiction (P-01 unresolved in reality) |
| `RADGUARD_ENV` | `development` | `production` disables the dev session endpoint |
| `RADGUARD_SEED` | `1` | set `0` to start with an empty fact log (no demo seed); batch imports use `0` |
| `RADGUARD_FORECASTS` | `1` | set `0` to disable the deterministic fallback and return “model not applicable” |
| `RADGUARD_PORT` | `8000` | API port |
| `VITE_API_BASE` | `http://127.0.0.1:8000` | browser API base, must match DPoP `htu` |

---

## Safety model in one page

Every command is planned against a deep copy of the projection and committed as
one transaction:

```
authorize → fence check → fact(s) + audit chain + outbox + idempotency record → fence bump
```

The projection is rebuilt from facts on startup (replay contract), so the
database is the source of truth and the UI/read models are disposable.

Five independent reading dimensions are **never collapsed** (a v28.0 defect,
DR-01): validity, disposition, disputed flag, historical supersession
annotation, and lineage quarantine / reconstruction state. The *displayed* state
is derived. Eligibility is evaluated at the moment of use against a snapshot
whose local sequence is at or after every relevant domain fact; a stale snapshot
fails closed (`read_barrier`).

A reading is selectable only when it is the unique graph candidate, its lineage
is not quarantined, it is validated, active, not disputed, committed, in a
non-competing scope, commensurate with the configured limit, and not an older
reading banned by a newer record. Designation selects a **lineage**, never a
sibling node, and cannot cure intra-lineage ambiguity or clear quarantine.

The 48-cell Part E table is data in `part_e.py`. Tests enumerate every cell and
every variant and assert the exact audit fact set, target state and transaction
boundary. `Computed` rows never contain a bound-input test; `T11` failures are
`DesignationRejected`; pending completions are bound to an `attempt_id` (DR-03).

---

## Security posture

- **DPoP-bound sessions** — access tokens are not bearer tokens; every request
  proves possession of the session key and is bound to method, URL and token
  hash. Proofs are single-use.
- **Deny-by-default authorization** — explicit policy, step-up for high-impact
  actions, writes always evaluated live, reads cacheable only within a
  revocation epoch (DR-15).
- **Signed, anchored audit** — every fact is Ed25519-signed; anchors are Merkle
  roots with inclusion proofs, so truncation and payload rewrites are detectable
  (DR-13).
- **Fenced commits and outbox re-check** — an external effect can be cancelled
  after a scope change, but the committed action is never revoked; no materially
  different effect is ever dispatched (7.24).
- **Hardened ingestion** — size, magic byte, compression ratio, entry count,
  macro and DTD checks happen before any XML is parsed; optional resource-limited
  subprocess (`RADGUARD_SANDBOX=1`).
- **Recipient mismatch cannot become success** — transport acceptance alone never
  marks a notification successful; a target differing from the canonical target
  forces `recipient_matched = false`.
- **Physician least privilege** — physicians see only their own person record;
  the API returns 403 for other scopes rather than silently hiding them.

Production gaps are listed honestly in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#production-gaps):
Keycloak/WebAuthn instead of the dev issuer, SPIRE/Vault, PostgreSQL RLS
policies, OPA sidecars, real WORM anchoring, Timescale retention, and a
registered ML model. The reference does not claim those are done.

---

## Test evidence

```
$ .venv/bin/python -m pytest -q
86 passed
```

Coverage highlights:

- `tests/test_part_e.py` — 48 cells / every variant / classification exclusivity /
  no bound-input test in `Computed` / attempt binding / atomic audit facts.
- `tests/test_graph.py` — D.10.1–D.10.8 chain, fork, cardinality, replacement,
  cycle and two-candidate cases.
- `tests/test_scenarios.py` — D.1, D.2, D.3, D.4, D.5, D.6, D.7, D.8, D.9, D.11,
  D.12, D.13, D.16, D.17, D.19, D.20 end-to-end.
- `tests/test_store.py` — fences, idempotency scoping, outbox cancel/dispatch,
  tamper and truncation detection, replay equivalence, inclusion proofs.
- `tests/test_concurrency.py` — one winner under a fence race; no double compute.
- `tests/test_api.py` — real DPoP proof signing, replay rejection, role denial,
  stale fence, 48-cell endpoint, audit verification, ingest.
- `tests/test_ingestion.py` — oversized, macro, compression-bomb, XXE, missing
  field reporting.
- `tests/test_safety.py` — control ladder, detectability never lowers a control,
  residual path only where the matrix allows it.

Part D scenarios D.14 and D.18 are covered structurally (D.14 by
`test_store.py`/outbox tests, D.18 by the 48-cell matrix tests). D.10.5's
no-current-successor and unknown-edge sub-cases are covered by unit tests, not
by an end-to-end ingestion path, because the demo provider feed does not carry
`replaces` facts.

---

## Repository map

```
radguard/
├── backend/
│   ├── radguard/
│   │   ├── model.py        domain types, orthogonal dimensions, notifications
│   │   ├── graph.py        provider edge semantics (pure)
│   │   ├── eligibility.py  12-condition predicate + signed limit comparison
│   │   ├── part_e.py       48-cell executable table + classifier
│   │   ├── ledger.py       hash chain, Ed25519, Merkle proofs
│   │   ├── store.py        PostgreSQL transaction boundary, fences, outbox, anchors
│   │   ├── world.py        projections + replay
│   │   ├── service.py      commands, planning, atomic commit
│   │   ├── auth.py         DPoP, policy, step-up, revocation epoch
│   │   ├── ingestion.py    hardened docx gate/parser
│   │   ├── forecast.py     fallback + optional hierarchical forecaster
│   │   ├── safety.py       control ladder
│   │   ├── seed.py         deterministic demo
│   │   ├── api.py          HTTP surface
│   │   └── run.py          entrypoint
│   └── tests/              86 tests
├── frontend/               React 19 + TypeScript cockpit
├── docs/
│   ├── DESIGN-REVIEW.md    24 findings + adopted fixes
│   ├── ARCHITECTURE.md     implementation architecture, deviations, gaps
│   ├── API.md              API and DPoP contract
│   └── TRACEABILITY.md     SR/D-scenario → test mapping
└── scripts/                dev + test helpers
```

---

## Non-claims

This document does not claim that the system is unhackable, that the test corpus
establishes real-world completeness, that the audit chain is tamper-proof, or
that forecasts are validated. It claims bounded blast radius, detection,
attribution, recovery, fail-closed behavior, validated *structure*, and
reproducible tests. The safety case, domain review (P-19), parameter register
(P-01…P-46) and the named approvals (P-41) remain release gates outside this
repository.
