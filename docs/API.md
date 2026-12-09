# RadGuard API contract (v28.0 reference implementation)

Base URL, development: `http://127.0.0.1:8000`. All `/api/v1/*` routes require
a DPoP-bound session. Responses are JSON. Errors are
`{"error": "<code>", "message": "<human>"}` with 4xx/5xx status.

## Session and DPoP

1. Generate an ECDSA P-256 key pair in the browser:
   ```js
   const kp = await crypto.subtle.generateKey(
     { name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
   const publicJwk = await crypto.subtle.exportKey("jwk", kp.publicKey);
   ```
2. `POST /api/v1/session` with `{"role":"rso","public_jwk":{"kty":"EC","crv":"P-256","x":"…","y":"…"}}`.
   Response: `{"token":"…","expires_at":…,"claims":{…}}`.
3. Every API request sends:
   - `Authorization: DPoP <token>`
   - `DPoP: <proof>`
   Proof is a compact JWT `base64url(header).base64url(payload).base64url(signature)`:
   - header: `{"typ":"dpop+jwt","alg":"ES256","jwk":<publicJwk>}`
   - payload: `{"htm":"GET","htu":"http://127.0.0.1:8000/api/v1/scopes","iat":<unix seconds>,"jti":<random>,"ath":base64url(sha256(token))}`
   - sign `ASCII(headerB64 + "." + payloadB64)` with ECDSA SHA-256. WebCrypto
     returns the 64-byte raw `r||s` signature; base64url it.
   - `htu` must be the exact origin + path (no query), and must match the
     request `Host`; dev origin is `http://127.0.0.1:8000`. Production uses
     `window.location.origin`.
   - proofs are single-use; reuse is rejected.

The dev session endpoint issues `rso`/`admin` tokens with step-up; production
replaces it with Keycloak OIDC + WebAuthn.

## Read routes

- `GET /api/v1/bootstrap` → `{user, config, stats, part_e_cells, policy_version, disclaimers}`.
- `GET /api/v1/scopes` → `{scopes: ScopeView[]}`.
- `GET /api/v1/scopes/{encodeURIComponent(scopeKey)}` → ScopeView.
- `GET /api/v1/scopes/{scope}/forecast` → forecast or deterministic fallback.
- `GET /api/v1/part-e` → `{count:48, cells:[{id,source,event,variants:[…]}],classifications:[…]}`.
- `GET /api/v1/safety/matrix`.
- `GET /api/v1/stats`.
- `GET /api/v1/aggregates?group_by=placement` (k-anonymity).
- `GET /api/v1/audit?after=0&limit=200` → `{facts:[{seq,type,scope,actor,at,hash,prev_hash,payload}],next,anchor}`.
- `GET /api/v1/audit/verify` → `{ok,errors,facts,head,anchors,last_anchored_seq,public_key}`.
- `GET /api/v1/audit/{seq}/proof`.
- `GET /api/v1/notifications/{parentId}`.

### ScopeView

```json
{
  "key": "B-1042|Hp(10)|chest|2026-01-01|2026-03-31",
  "badge_id": "B-1042",
  "person_ref": "Dr. A. Kovač",
  "active_reading": { "id": "...", "dose": {"value":"0.51","quantity":"Hp(10)","unit":"mSv"},
                       "placement":"chest", "period":{"start":"...","end":"..."},
                       "validity":"validated_provider", "disposition":"active",
                       "disputed":false, "superseded_historical":true, "version":1,
                       "provider":"DemoDosimetry", "source_kind":"docx" },
  "active_reading_id": "...",
  "display_state": "authoritative",
  "candidates": ["..."],
  "selection_reason": null,
  "lineage": { "id":"lin-…","semantics":"single_predecessor","edges":[["R2","R1"]],
               "quarantine":false,"ordering_choice":null,"reconstruction_version":2 },
  "lineages": [ ... ],
  "competing": false,
  "designated_lineage": null,
  "calc": {"status":"Computed","reading_id":"...","attempt_id":null,"reason":null,
           "value":"0.51","bound_inputs":{...},"computed_at":"..."},
  "eligibility": {"eligible":true,"failed_condition":null,"checks":{...},"snapshot":{...}},
  "comparison": {"available":true,"value":"19.49","sign":"below","label":"Comparison with …",
                 "classification":"regulatory_limit","unit":"mSv"},
  "fence": 7,
  "notification": null,
  "hidden": null
}
```

`display_state` ∈ `authoritative | provisional | incomplete | excluded | disputed |
quarantine | superseded_current | validated_historical_superseded |
validated_rso_exception | scope_ambiguous`.

`calc.status` ∈ `NotComputed | Computed | Unavailable | PendingRecalculation`.

## Write routes

All take JSON and optional `expected_fence`; a stale fence returns `409
scope_fence_conflict`. Path scope is encoded. Server validates authorization and
step-up.

- `POST /api/v1/scopes/{scope}/dispute`
  `{"reading_id":"…","reason":"…","resolve":false,"resolution":"rso_exception","expected_fence":7}`
- `POST /api/v1/scopes/{scope}/exclude`
  `{"reading_id":"…","reason":"…","excluded":true,"expected_fence":7}`
- `POST /api/v1/scopes/{scope}/designate`
  `{"lineage_id":"…","basis":"…","expected_fence":7}`
- `POST /api/v1/scopes/{scope}/ordering`
  `{"lineage_id":"…","chosen":"<reading id>","expected_fence":7}`
- `POST /api/v1/scopes/{scope}/reconstruct`
  `{"lineage_id":"…","expected_fence":7}`
- `POST /api/v1/scopes/{scope}/consequential-use`
  `{"use":"work_planning","snapshot_seq":123,"second_approver":false,"break_glass":false,"expected_fence":7}`
  → 409 `read_barrier_failed` / `ineligible` if blocked (a blocked fact is still written).
- `POST /api/v1/scopes/{scope}/trigger`
  `{"event":"T1"…"T11","expected_fence":7}`
- `POST /api/v1/config` `{"config_version":"cfg-2026.2","scope":null}` (admin+step-up)
- `POST /api/v1/ingest` multipart `file=@report.docx` (rso/admin; hardened `.docx` gate)
- `POST /api/v1/ingest/legacy-doc` multipart `file=@report.doc` (rso/admin; OLE2 `.doc`, multi-row summary)
- `POST /api/v1/notifications/open`
  `{"parent_id":"…","subject":"<scope>","channel":"email","target":"…"}`
- `POST /api/v1/notifications/{parent}/delivery`
  `{"attempt_id":"…","transport_accepted":true,"recipient_matched":false}`
- `POST /api/v1/notifications/{parent}/retry`
- `POST /api/v1/notifications/{parent}/ack` `{"attempt_id":"…"}`
- `POST /api/v1/outbox/dispatch` (admin)
- `POST /api/v1/audit/anchor`

Writes return `{facts:[type…], seqs:[…], fence:<new>, scope}` plus action
specific fields.

## SSE

`GET /api/v1/stream?after=<seq>` returns `text/event-stream`; events are
`event: fact` with `{seq,type,scope}`. Auth uses the same DPoP headers
(EventSource cannot set headers — use `fetch` streaming, not `EventSource`).

## Demo roles

`physician | rso | auditor | admin`. Auditor can read audit (step-up); RSO can
mutate dose state; admin can change configuration. Deny-by-default.

## Accounts, manual entry and EPD telemetry

- `POST /api/v1/login` `{"username":"rso","password":"…","public_jwk":{…}}`
  → `{token, expires_at, claims, account:{username, role, display_name, person_ref}}`.
  Passwords are Argon2id-hashed; login is rate-limited. `401 invalid_credentials`
  on bad credentials. Seeded demo accounts: `admin/rso/physician/auditor` with
  password `radguard-<role>`.
- `POST /api/v1/readings` (RSO/Admin) — manual reading entry:
  `{badge_id, person_ref, quantity, placement, period_start, period_end, value,
  unit, provider?, provider_event_id?, dosimeter_serial?, conversion_version?}`
  → `{result, scope, reading_id}`.
- `POST /api/v1/ingest/epd` (RSO/Admin) — automatic telemetry:
  `{"readings":[{"badge_id","person_ref","quantity","placement","period_start",
  "period_end","value","unit","device_id","sequence","read_at?"}]}`
  → `{accepted, results:[{scope, reading_id, dedup}]}`. Deduplicated by
  `device_id` + `sequence`; re-posting the same sequence is `dedup:true`, never
  a double count.

## Theme

The SPA ships dark and light themes (`document.documentElement[data-theme]`),
persisted in `localStorage` and defaulting to `prefers-color-scheme`. Toggle is
available on the sign-in screen and in the cockpit top bar / settings.
