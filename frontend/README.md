# RadGuard AI — cockpit

React 19 + TypeScript + Vite reference cockpit for the RadGuard AI safety
kernel. This is a **clinical instrument UI**, not a generic admin template:
dark graphite canvas, warm ivory text, amber/teal signals, and red reserved for
genuine threshold breaches.

## Run

```bash
npm install            # or: npm_config_cache=/tmp/npm-cache npm install
npm run dev -- --host 127.0.0.1   # http://127.0.0.1:5173
npm run build          # tsc --noEmit && vite build -> dist/
```

The dev server talks to the API at `http://127.0.0.1:8000` (override with
`VITE_API_BASE`). Every request is a DPoP proof-of-possession; sessions are
created by the dev issuer at `POST /api/v1/session` and re-bound on each reload.

## Auth model

- A fresh P-256 keypair is generated per session; the private key is never
  persisted, only the access token (sessionStorage) and role (localStorage).
- Each request signs `htm`/`htu`/`iat`/`jti`/`ath` over the token; the server
  rejects reused `jti`, mismatched `htu`, and missing/bad `ath`.
- **`htu` is signed in its decoded form** for scope paths: the server compares
  against the decoded ASGI path, so `|` in a scope key is signed as `|` while
  the request URL carries `%7C`. See `lib/api.ts#proofUrl`.

## Role switching

Physician → read-only, own person only. RSO → mutate scope state + read audit
(step-up). Auditor → read-only, audit with step-up. Admin → configuration.
Deny-by-default; the API returns 403 for any disallowed action.

## DPoP smoke probe

```bash
node scripts/dpop-smoke.mjs [base]   # default http://127.0.0.1:8000
```

Requires Node 20+ (WebCrypto ECDSA). Verifies session issuance, DPoP replay
rejection, `htu`/`ath` binding, role authorization, 48-cell count and scope
count against a running backend.

## Notes

- The Part E matrix shows the 7 normative event classifications plus
  `CombinationImpossible` (an invariant marker, not a domain event).
- Forecasts are disabled by default; the Physician view renders
  "model not applicable" with the deterministic limit comparison rather than
  inventing a projection.
- No emojis, no chart library, no component framework — hand-built SVG and CSS
  with WCAG 2.2 AA intent, keyboard operability and `prefers-reduced-motion`.
