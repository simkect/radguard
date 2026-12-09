# RadGuard AI — how it was built, and a map of every file

This document explains **how the application was assembled**, **which
technologies were used and why**, and **what every file does and how the files
connect**. It is the companion to the top-level `README.md` (which covers
running the app) and to `docs/ARCHITECTURE.md` (which records deviations from
the v28.0 specification).

The short version: RadGuard AI is a **reference implementation of a safety
kernel** for occupational dosimetry, wrapped in a real HTTP API and a hand-built
React cockpit. It is deliberately conservative: PostgreSQL is the source of
truth, every command is one fenced transaction, every fact is signed and
hash-chained, and the UI never invents a number the kernel did not produce.

---

## 1. How it was built

The work followed the shape of the specification rather than a generic CRUD
app:

1. **Read the specification and review the design first.** `docs/DESIGN-REVIEW.md`
   lists 24 concrete defects and the fixes adopted before implementation
   (collapsed reading dimensions, ambiguous supersession, missing attempt
   binding, bare hash chains, unbounded ingestion, etc.).
2. **Build the kernel as pure, testable modules.** Domain types (`model.py`),
   the provider graph (`graph.py`), eligibility (`eligibility.py`), the 48-cell
   state table (`part_e.py`), the hazard ladder (`safety.py`), and forecasting
   (`forecast.py`) contain the rules and no HTTP or database code.
3. **Wrap the kernel in a command/transaction layer.** `service.py` plans a
   command against a deep copy of the projection, then `store.py` commits the
   facts, audit chain, fence bump and outbox row in **one PostgreSQL
   transaction**. `world.py` rebuilds projections from facts on startup.
4. **Expose a thin HTTP surface.** `api.py` authenticates, authorizes, validates
   request shapes and delegates. No business rule lives in the routes.
5. **Add durable security primitives.** Argon2id accounts (`accounts.py`),
   DPoP proof-of-possession and deny-by-default policy (`auth.py`), Ed25519
   facts and Merkle anchors (`ledger.py`), hardened `.docx` ingestion
   (`ingestion.py`, `docx_worker.py`).
6. **Build the cockpit as an instrument, not a dashboard.** React 19 + TypeScript
   with no component/chart library: hand-built SVG, CSS variables for dark/light,
   WCAG-oriented focus/keyboard behaviour, English/Montenegrin i18n, and role-
   based hiding of anything an account is not allowed to see.
7. **Verify the rules with tests.** `backend/tests/` contains 92 pytest tests
   (last run: `96 passed`) covering the graph, eligibility, all 48 Part E cells,
   the fence/concurrency contract, ingestion gates, the audit ledger, the seed
   and the HTTP surface.

---

## 2. Technology choices — and an honest answer to “best available?”

| Layer | Choice | Why it was chosen | Verdict |
|---|---|---|---|
| API | **FastAPI** | Small, typed, async, good dependency-injection for auth/policy, minimal ceremony for a thin surface | Excellent fit; mature and widely deployed |
| Validation/serialization | **Pydantic v2** | Runtime validation, typed request/response models, fast core | Current best-in-class for Python |
| Database | **PostgreSQL 16 + psycopg3** | Real transactions, serializable isolation, advisory locks, JSONB, strong durability | The right choice for a fenced fact log |
| DB access | **Raw SQL (no ORM)** | Keeps the transaction boundary, ordering and fence logic visible; no hidden lazy writes | Deliberate; an ORM would obscure the safety property. Missing: Alembic migrations |
| Passwords | **Argon2id** (`argon2-cffi`) | Memory-hard, current recommendation | Best available for a local credential fallback |
| Signatures | **Ed25519** (`cryptography`) | Small, fast, deterministic signatures; key held outside the DB | Modern and appropriate |
| Session proof | **DPoP** (ES256, WebCrypto) | Sender-constrained tokens; not bearer tokens; replay-resistant | Modern; production would pair with an OIDC IdP |
| Frontend | **React 19 + TypeScript 5.9 + Vite 7** | Current stable stack, fast HMR/build, strict typing | Current and appropriate |
| UI | **Hand-written CSS + SVG, no component/chart library** | Zero supply-chain surface, full control of accessibility and the instrument aesthetic, tiny runtime | Right for this product; more code than a library |
| State | **React state/effects, no Redux/Zustand/TanStack Query** | Small, single-page instrument; server is the source of truth | Fine at this size; a larger product would benefit from a query cache/router |
| i18n | **Custom tiny dictionary + context** | ~300 strings, two locales, no runtime dependency | Appropriate; a larger product could use `i18next`/FormatJS |
| Tests | **pytest + httpx/FastAPI TestClient** | Direct, fast, real Postgres per test schema | Right tool |

**So: “best available”?** For a **reference safety kernel**, yes — this is a
current, conservative, well-supported stack, and the security primitives are
the modern ones. It is **not** a production-certified stack, and the gap is
explicit:

- no institutional IdP (Keycloak OIDC + WebAuthn) — Argon2id/dev DPoP is the
  reference fallback;
- no HSM/KMS for the signing key, no WORM object storage for anchors;
- no OPA/Cedar policy engine, no SPIFFE/mTLS service identity;
- no OpenTelemetry collector, no metrics/tracing pipeline;
- no Alembic migrations or schema versioning;
- no gVisor sandbox by default (the resource-limited subprocess is optional);
- C-06 remains open: the demo shows a deterministic fallback (weighted mean +
  observed range), explicitly labelled as not a validated clinical model;
  `RADGUARD_FORECASTS=0` disables it.

Those are deliberate “reference implementation, not certified device” choices,
documented in `docs/ARCHITECTURE.md`.

---

## 3. Architecture at a glance

```
                    Browser
                       │
        frontend/src/main.tsx
        ErrorBoundary → LanguageProvider → App
                       │
      ┌────────────────┼──────────────────────────┐
      │                │                          │
  LoginView        TopBar + Rail              App (state)
                       │                          │
                       └──────── views ───────────┘
                       │
              frontend/src/lib/api.ts
        (DPoP JWT per request, sessionStorage)
                       │  HTTP + SSE
                       ▼
                 backend/radguard/api.py
        (auth.py policy, rate limit, validation)
                       │
                       ▼
             service.py  RadGuardService
        (plan against a copy of the projection)
             │            │             │
     graph.py /      part_e.py /    ingestion.py
     eligibility.py  safety.py      (+ docx_worker.py)
     forecast.py     model.py
             │
             ▼
             store.py   ── PostgreSQL 16
        facts · fences · commands · outbox · anchors · accounts
             │
             └── ledger.py (Ed25519 + hash chain + Merkle)
             │
             ▼
             world.py (projections rebuilt from facts)
```

**Direction of dependency:** `run.py → api.py → {auth, accounts, service, seed,
store, ledger, forecast, ingestion, part_e, safety}`. `service.py → {model,
world, graph, eligibility, part_e, store}`. `store.py → ledger.py`.
`world.py → model.py`. The kernel modules do not import FastAPI or psycopg.

---

## 4. The five runtime flows

### 4.1 Startup
`run.py` calls `create_app()` in `api.py`. The lifespan:
`ensure_database()` creates the database/schema if needed → `Store` connects →
the audit key is loaded/created (`ledger.load_or_create_key`) → facts are
replayed into a `World` → `seed.py` inserts the deterministic demo if the log is
empty → `StaticFiles` serves `frontend/dist` when it exists.

### 4.2 Login
`POST /api/v1/login` → `accounts.verify_password` (Argon2id) → `auth.issue_account`
creates a DPoP-bound session (ES256 key thumbprint, role, step-up, revocation
epoch). The browser keeps the access token in `sessionStorage` and the role in
`localStorage`; every API call signs `htm`/`htu`/`iat`/`jti`/`ath` with the
session key (`frontend/src/lib/api.ts`).

### 4.3 Read path
`GET /api/v1/bootstrap` (config, limit, stats, disclaimers), `/scopes`,
`/scopes/{scope}`, `/part-e`, `/audit`, `/audit/verify`, `/audit/{seq}/proof`,
`/notifications`, `/ingestion`, `/stream` (SSE). Reads are shaped by
`model.py`/`world.py` projections and the caller's role policy.

### 4.4 Command path
`POST /api/v1/scopes/{scope}/dispute|exclude|designate|ordering|reconstruct|
consequential-use|trigger` → `auth` policy check (role + step-up) →
`RadGuardService`:
1. take the writer lock,
2. deep-copy the `World`,
3. plan the fact set against the copy (graph/eligibility/part_e/safety rules),
4. `store.append_facts` in **one transaction**: fence check → facts → hash chain
   + signatures → fence bump → outbox row → idempotency record → commit,
5. swap in the planned projection and return the fact ids + new fence.

A stale `expected_fence` returns `409 scope_fence_conflict`; the drawer reloads.

### 4.5 Ingestion
Three intake paths converge on the same kernel:
- **manual entry** (`POST /api/v1/readings`),
- **EPD telemetry** (`POST /api/v1/ingest/epd`, deduplicated by device + sequence),
- **`.docx` upload** (`POST /api/v1/ingest`): size/magic/ratio/entry/macro checks
  happen before any XML parse; parsing uses `defusedxml` and optionally the
  resource-limited subprocess `docx_worker.py`.

Every rejection/anomaly becomes an audit fact; the client-side `zip.ts` mirrors
the gate for advisory pre-checks only.

### 4.6 Audit
`ledger.py` signs each fact (Ed25519), links it to the previous hash, and builds
Merkle roots for anchors. `/api/v1/audit/verify` recomputes the chain;
`/api/v1/audit/{seq}/proof` returns an inclusion proof; `/api/v1/audit/anchor`
creates a new root. The UI renders the chain, a fact detail panel, verification
and proof status.

---

## 5. Backend file map (`backend/radguard/`)

| File | Responsibility |
|---|---|
| `__init__.py` | Package marker. |
| `run.py` | Development entrypoint: `uvicorn` on `127.0.0.1:8000`, serving the API and the built cockpit. |
| `api.py` | FastAPI app factory. Security headers, DPoP/authorization hooks, all routes (health, login, bootstrap, scopes, part-e, safety, stats/aggregates, audit, notifications, ingestion, commands, config, SSE), static mount, lifespan seeding. |
| `auth.py` | DPoP verification (method/URL/token hash, single-use `jti`), session issuance, deny-by-default `POLICY` map, step-up, revocation epoch, rate limiting. |
| `accounts.py` | Argon2id password hashing/verification and idempotent demo-account seeding. |
| `model.py` | Core domain types and enums (Config, ScopeState, Reading/Lineage, Notification, Classification, Trigger, WorkerEvent, CalcStatus, Role, `utcnow`). No I/O. |
| `graph.py` | Provider event graph: normative `A → B` (“A supersedes B”), predecessors/successors, unique indegree-0 candidate, single/multi-predecessor semantics. |
| `eligibility.py` | The 12 ordered eligibility checks and derived display state; returns an immutable snapshot and the full check map. |
| `part_e.py` | The 48-cell executable state-transition table (4 sources × 11 triggers + 4 worker events), 7 event classifications, attempt-bound targets, impossible-combination rows. |
| `safety.py` | Hazard control ladder: severity, detectability elevation, residual-risk acceptance, strictness monotonicity. |
| `forecast.py` | Deterministic fallback + hierarchical log-normal/conformal interval when enabled; refuses to project when disabled/insufficient/ ineligible. |
| `ingestion.py` | Hardened `.docx` container gate (size, magic, ratio, entries, macro/DTD) and parse orchestration; anomaly collection. |
| `docx_worker.py` | Optional isolated parser subprocess with `RLIMIT_AS`/`RLIMIT_CPU`, stdin JSON → stdout JSON. |
| `world.py` | Immutable-fact projections: `rebuild`, `apply_fact`, and lookups used by service/API. Replay contract. |
| `service.py` | `RadGuardService`: command planning on a copy, all domain commands, fence/idempotency/outbox orchestration, seed helpers; `DomainError`/`FenceConflict`. |
| `store.py` | PostgreSQL store (psycopg3): `facts`, `fences`, `commands`, `outbox`, `anchors`, `accounts`; `ensure_database`; one-transaction append with `pg_advisory_xact_lock` and manual sequence assignment. |
| `ledger.py` | Ed25519 fact signatures, hash chain, Merkle root/proof/verify, key load-or-create outside the DB. |
| `seed.py` | Deterministic idempotent demo: authoritative chain, quarantine, competing lineages, excluded/disputed, pending recalculation, notification retry, ingestion anomaly. |
| `legacy_import.py` | Batch importer for legacy CETI/KBC `.doc` reports: textutil/LibreOffice conversion, HTML table parsing, metadata/evidence mapping, stable provider-event dedup, recalculation completion. |

### Backend tests (`backend/tests/`)

| File | What it verifies |
|---|---|
| `conftest.py` | Creates `radguard_test` and a fresh schema per test; app/client fixtures. |
| `test_api.py` | HTTP surface, auth/roles, accounts/login, manual readings, EPD dedup, bootstrap/scope shapes. |
| `test_part_e.py` | Every one of the 48 cells and 147 variants: target state, exact fact set, attempt binding. |
| `test_eligibility.py` | The 12 checks, snapshot barrier, competing/quarantine cases. |
| `test_graph.py` | Edge direction, candidate rule, single/multi-predecessor semantics, reconstruction. |
| `test_concurrency.py` | Fence conflicts, single-writer/transaction behaviour, idempotency. |
| `test_ingestion.py` | Size/magic/ratio/entry/macro/DTD rejections, anomaly facts, provenance. |
| `test_safety.py` | Hazard ladder monotonicity and residual-risk gates. |
| `test_scenarios.py` | End-to-end demo scenarios and state transitions. |
| `test_seed.py` | Seed idempotency and expected demo states. |
| `test_legacy_import.py` | CETI/KBC report parsing, metadata/evidence mapping and import → limited-history/3-period forecast. |
| `test_store.py` | Store semantics: append, fence, commands, anchors, replay, account CRUD. |

---

## 6. Frontend file map (`frontend/src/`)

| File | Responsibility |
|---|---|
| `main.tsx` | React root; wraps `App` in `ErrorBoundary` and `LanguageProvider`; imports the stylesheet. |
| `App.tsx` | Orchestrator: session gate (`LoginView`), bootstrap/scopes/audit loading, SSE subscription + polling fallback, view routing, role-based view fallback, theme/language, scope/settings drawers, toasts, error banner. |
| `types.ts` | TypeScript mirrors of the API models (Bootstrap, ScopeView, PartEResponse, AuditResponse, ForecastResponse, SessionInfo, Role, ViewKey, …). |
| `lib/api.ts` | DPoP-bound fetch client: per-session P-256 key, ES256 proofs (`htm`, `htu`, `jti`, `ath`, `jwk`), token/session storage, `login`, typed helpers, stream handle. |
| `lib/format.ts` | Label/tone helpers: role labels, display states, calc labels, classification metadata, comparison label translation, dose/period/percent formatting, `canMutate`/`canIngest`/`canReadAudit`/`canView`. |
| `lib/i18n.tsx` | English/Montenegrin dictionary (~300 strings), `t()` interpolation, `LanguageProvider`, `useLanguage`, `?lang=`/localStorage persistence. |
| `lib/theme.ts` | Dark/light preference storage and `data-theme`/`theme-color` application. |
| `lib/useDialog.ts` | Focus trap, Escape-to-close, focus restoration for drawers/modals. |
| `lib/zip.ts` | Minimal ZIP central-directory reader for the client-side ingestion pre-check. |
| `styles.css` | The design system: dark/light tokens, layout grid, rail/top bar, panels, tables, forms, modal/drawer, matrix, arc, severity colours, responsive rules, reduced motion. |
| `index.html` | App shell: `color-scheme`, theme-color, meta description, inline SVG favicon, `#root`. |

### Components (`frontend/src/components/`)

| File | Responsibility |
|---|---|
| `LoginView.tsx` | Inviting sign-in screen, demo-account fill chips, theme/language controls, error handling. |
| `TopBar.tsx` | Brand, config/policy pills, chain-status pill (hidden without audit read), stream state, user chip, language/theme buttons, sign-out. |
| `Rail.tsx` | Sectioned navigation filtered by role, badges, role/API-base footer; keyboard arrow navigation. |
| `CommandDeck.tsx` | Operational picture: KPI strip (audit KPI hidden when audit is forbidden), `AnomaliesPanel`, `ScopeTable`. |
| `ScopeTable.tsx` | Searchable/filterable scope list with avatar, badge, period/placement, dose, state, calc, eligibility, fence; opens the drawer. |
| `ScopeDrawer.tsx` | Scope detail: dose hero, verbatim limit comparison, grouped metadata, validity flags, eligibility, calculation/bound inputs, lineage graph, notifications, role-gated actions, and the action modal. |
| `LineageGraph.tsx` | Hand-built SVG graph of the current lineage, edges and node states. |
| `EligibilityList.tsx` | The 12 checks with pass/fail pills, hints and snapshot metadata. |
| `AnomaliesPanel.tsx` | Combines audit-derived and scope-derived anomalies; links to facts/scopes (guarded by role). |
| `AuditView.tsx` | Append-only ledger: search/filter, verify chain, anchor, fact list, fact detail (hash, previous hash, payload, inclusion proof). |
| `PartEMatrix.tsx` | The 48-cell matrix, classification legend/filter, worker events, invariant notes, selected-cell variants and exact fact set. |
| `PhysicianView.tsx` | Person picker, cumulative dose, lifetime depletion arc, limit comparison, deterministic A/B scenario, forecast (decision-support only), person scope table. |
| `IngestView.tsx` | Manual reading form, EPD telemetry action, `.docx` dropzone + gate checklist + result; hidden entirely for roles without ingest. |
| `SettingsDrawer.tsx` | Account, appearance, configuration and disclaimers. |
| `Modal.tsx` | Accessible dialog shell (title, eyebrow, close, footer) used by the action dialogs. |
| `LanguageButton.tsx` | EN/ME globe toggle in the top bar and login screen. |
| `Kpi.tsx` | KPI card/strip with meter. |
| `StatusChip.tsx` | Status pill with optional dot and tone. |
| `EmptyState.tsx` | Reusable empty/error placeholder with action. |
| `InlineBanner.tsx` | Inline alert with tone, retry/dismiss. |
| `Skeleton.tsx` | Loading skeletons for panels, tables and blocks. |
| `ErrorBoundary.tsx` | Isolates a failing panel/view and offers reset. |
| `Toast.tsx` | Transient success/error notifications. |
| `Icons.tsx` | Hand-drawn inline SVG icon set (no icon package, no emoji). |

### Frontend support files

| File | Responsibility |
|---|---|
| `frontend/package.json` | Scripts (`dev`, `build`, `preview`, `smoke`) and the only runtime deps: React/React DOM. |
| `frontend/vite.config.ts` | React plugin; dev host `127.0.0.1:5173`; build to `dist/` without source maps. |
| `frontend/tsconfig.json` | Strict TypeScript configuration. |
| `frontend/scripts/dpop-smoke.mjs` | Node 20+ WebCrypto smoke probe: session issuance, DPoP replay rejection, `htu`/`ath`, role authorization, 48-cell/scope counts. |
| `frontend/README.md` | Cockpit-specific run/auth/DPoP notes. |

---

## 7. Docs, scripts and configuration

| File | Responsibility |
|---|---|
| `README.md` | Main setup, accounts, data intake, environment, safety and security overview. |
| `README-BUILD.md` | This document: build process, stack verdict, file map, wiring. |
| `docs/API.md` | Endpoint reference (request/response shapes, roles, DPoP). |
| `docs/ARCHITECTURE.md` | Architecture, deviations from the paper spec, production gaps. |
| `docs/DESIGN-REVIEW.md` | The 24 defects found in the specification and the fixes adopted. |
| `docs/TRACEABILITY.md` | Requirement → module/test traceability. |
| `docs/LEGACY-IMPORT.md` | Legacy CETI/KBC `.doc` batch import: mapping, edges, batching and forecasts. |
| `scripts/dev.sh` | Creates the venv/deps if needed, starts API + Vite together. |
| `scripts/test.sh` | Runs the pytest suite, then the frontend build if `node_modules` exists. |
| `pytest.ini` | `pythonpath = backend`, `testpaths = backend/tests`, quiet output. |
| `backend/requirements.txt` | FastAPI, uvicorn, Pydantic, python-docx, defusedxml, cryptography, psycopg, argon2-cffi, pytest, httpx, python-multipart. |
| `backend/data/audit.key` | Ed25519 signing key for the reference deployment (outside the DB). |

---

## 8. How the pieces connect (dependency rules)

- **Kernel is pure.** `model.py`, `graph.py`, `eligibility.py`, `part_e.py`,
  `safety.py`, `forecast.py` import only the standard library and each other
  (mostly `model.py`). They never import FastAPI, psycopg or the service.
- **Service owns commands.** `service.py` imports the kernel, `world.py` and
  `store.py`. It is the only place that plans facts and decides a command's
  outcome.
- **Store owns durability.** `store.py` imports `ledger.py`; it knows nothing
  about HTTP or domain commands beyond fact payloads.
- **API is thin.** `api.py` imports `auth.py`, `service.py`, `store.py`,
  `accounts.py`, `seed.py`, `ingestion.py`, `part_e.py`, `safety.py`,
  `forecast.py` and `ledger.py`. It validates and delegates.
- **Frontend talks only to the API.** Components import `lib/api.ts`,
  `lib/format.ts`, `lib/i18n.tsx`; `App.tsx` owns data and view state. No
  component talks to PostgreSQL or the kernel directly.
- **One source of truth.** Facts in PostgreSQL are authoritative; `world.py`
  projections and every UI read model are disposable and rebuilt on startup.

---

## 9. Security model (one paragraph)

Authentication is DPoP sender-constrained (ES256 key per session; proofs are
single-use and bound to method, URL and token hash). Authorization is
deny-by-default via an explicit `POLICY` map with step-up for high-impact
actions and live evaluation for writes. Every fact is Ed25519-signed, linked to
the previous hash, and covered by Merkle anchors with inclusion proofs, so
tampering/truncation is detectable (not “tamper-proof”). Commands are fenced:
one transaction commits facts + chain + fence bump + outbox + idempotency, and a
post-commit outbox re-check prevents a materially different effect. Ingestion
gates run before any XML parse. Notifications cannot turn a recipient mismatch
into success. Physicians are limited to their own person record, and the UI
hides role-prohibited navigation, buttons, actions and modals.

---

## 10. Build, run, test

```bash
# from the project root
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/python -m pytest -o addopts=''     # 96 passed (PostgreSQL required)

# API + built UI
cd backend && ../.venv/bin/python -m radguard.run   # http://127.0.0.1:8000

# Frontend dev server (separate terminal)
cd frontend
npm install
npm run dev -- --host 127.0.0.1                     # http://127.0.0.1:5173

# production bundle
cd frontend && npm run build                        # dist/
```

PostgreSQL is required (`RADGUARD_DATABASE_URL`, default
`postgresql:///radguard`; schema `radguard`; tests use `radguard_test`).

---

## 11. Honest limits

- C-06 remains open: the demo enables a deterministic fallback (weighted mean +
  observed range) and labels it as not a validated clinical model. It is a
  descriptive range, not a confidence interval, and not a determination.
- No WORM storage, HSM/KMS, OPA/Cedar, SPIFFE/mTLS, OpenTelemetry or Alembic
  migrations in this reference.
- The UI has no router/query cache; it is intentionally a single instrument
  surface with in-memory view state.
- The 48-cell table, 12 checks and audit maths are tested; the visual layer is
  verified by build + targeted DOM checks, not by a full visual regression
  suite.
- This is **decision support**, not a certified medical device and not a
  determination.

---

## 12. Where to start reading

1. `docs/DESIGN-REVIEW.md` — why the kernel looks the way it does.
2. `backend/radguard/model.py` → `graph.py` → `eligibility.py` → `part_e.py` —
   the rules.
3. `backend/radguard/service.py` + `store.py` — the transaction/fence contract.
4. `backend/radguard/api.py` — the surface and the policy wiring.
5. `frontend/src/App.tsx` → `CommandDeck.tsx` → `ScopeDrawer.tsx` — the cockpit.
6. `backend/tests/test_part_e.py` + `test_concurrency.py` — the invariants that
   must never regress.
