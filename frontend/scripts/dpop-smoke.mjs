// DPoP smoke test / shape probe against a running RadGuard backend.
// Usage: node scripts/dpop-smoke.mjs [base]
// Verifies: session bootstrap, GET with proof, jti replay rejection, htu mismatch
// rejection, missing ath rejection, 48-cell count, scope count.
const BASE = (process.argv[2] || "http://127.0.0.1:8000").replace(/\/$/, "");

const enc = new TextEncoder();
const b64url = (buf) =>
  Buffer.from(buf).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const b64urlStr = (s) => b64url(enc.encode(s));

async function newKey() {
  const kp = await crypto.subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" },
    true,
    ["sign", "verify"],
  );
  const jwk = await crypto.subtle.exportKey("jwk", kp.publicKey);
  return { kp, jwk: { kty: jwk.kty, crv: jwk.crv, x: jwk.x, y: jwk.y } };
}

async function session(role, key) {
  const res = await fetch(`${BASE}/api/v1/session`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ role, public_jwk: key.jwk }),
  });
  if (!res.ok) throw new Error(`session ${res.status} ${await res.text()}`);
  return res.json();
}

async function proof(key, token, htm, urlPath, overrides = {}) {
  const header = { typ: "dpop+jwt", alg: "ES256", jwk: key.jwk };
  const payload = {
    htm,
    htu: BASE + urlPath,
    iat: Math.floor(Date.now() / 1000),
    jti: crypto.randomUUID(),
    ath: b64url(await crypto.subtle.digest("SHA-256", enc.encode(token))),
    ...overrides,
  };
  const h = b64urlStr(JSON.stringify(header));
  const p = b64urlStr(JSON.stringify(payload));
  const sig = await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" },
    key.kp.privateKey,
    enc.encode(`${h}.${p}`),
  );
  return { jwt: `${h}.${p}.${b64url(sig)}`, payload, header };
}

async function call(key, token, method, path, { body, htu, ath, jti } = {}) {
  const p = await proof(key, token, method, htu ?? path.split("?")[0], {
    ...(ath !== undefined ? { ath } : {}),
    ...(jti ? { jti } : {}),
  });
  const headers = { authorization: `DPoP ${token}`, dpop: p.jwt };
  if (body !== undefined) headers["content-type"] = "application/json";
  const res = await fetch(`${BASE}${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let json = null;
  try { json = JSON.parse(text); } catch { /* non-json */ }
  return { status: res.status, json, text, proofPayload: p.payload, proofJwt: p.jwt };
}

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  — " + detail : ""}`);
}

const key = await newKey();
const sess = await session("rso", key);
check("session issued", Boolean(sess.token), `claims.role=${sess.claims?.role}`);

const boot = await call(key, sess.token, "GET", "/api/v1/bootstrap");
check("GET /bootstrap", boot.status === 200, `status=${boot.status}`);
const scopes = await call(key, sess.token, "GET", "/api/v1/scopes");
check("GET /scopes", scopes.status === 200, `rows=${scopes.json?.scopes?.length}`);
const partE = await call(key, sess.token, "GET", "/api/v1/part-e");
check("GET /part-e count=48", partE.status === 200 && partE.json?.count === 48, `count=${partE.json?.count}`);
const audit = await call(key, sess.token, "GET", "/api/v1/audit?after=0&limit=20");
check("GET /audit", audit.status === 200, `facts=${audit.json?.facts?.length}`);

// replay: reuse a proof verbatim
const replayProof = (await proof(key, sess.token, "GET", "/api/v1/stats")).jwt;
const r1 = await fetch(`${BASE}/api/v1/stats`, {
  headers: { authorization: `DPoP ${sess.token}`, dpop: replayProof },
});
const r2 = await fetch(`${BASE}/api/v1/stats`, {
  headers: { authorization: `DPoP ${sess.token}`, dpop: replayProof },
});
check("jti replay rejected", r1.status === 200 && r2.status === 401, `first=${r1.status} second=${r2.status}`);

const badHtu = await call(key, sess.token, "GET", "/api/v1/stats", { htu: "/api/v1/scopes" });
check("htu mismatch rejected", badHtu.status === 401, `status=${badHtu.status} ${badHtu.json?.error}`);
const badAth = await call(key, sess.token, "GET", "/api/v1/stats", { ath: b64urlStr("wrong") });
check("missing/bad ath rejected", badAth.status === 401, `status=${badAth.status} ${badAth.json?.error}`);

// auditor cannot mutate, physician cannot mutate, auditor read:audit works
const audKey = await newKey();
const audSess = await session("auditor", audKey);
const audAudit = await call(audKey, audSess.token, "GET", "/api/v1/audit");
check("auditor reads audit", audAudit.status === 200, `status=${audAudit.status}`);
const scopeKey = scopes.json.scopes[0].key;
const audWrite = await call(audKey, audSess.token, "POST", `/api/v1/scopes/${encodeURIComponent(scopeKey)}/exclude`, {
  body: { reading_id: "x", reason: "test", excluded: true },
});
check("auditor mutation forbidden", audWrite.status === 403, `status=${audWrite.status} ${audWrite.json?.error}`);

const physKey = await newKey();
const physSess = await session("physician", physKey);
const physWrite = await call(physKey, physSess.token, "POST", `/api/v1/scopes/${encodeURIComponent(scopeKey)}/exclude`, {
  body: { reading_id: "x", reason: "test", excluded: true },
});
check("physician mutation forbidden", physWrite.status === 403, `status=${physWrite.status} ${physWrite.json?.error}`);
const physAudit = await call(physKey, physSess.token, "GET", "/api/v1/audit");
check("physician audit forbidden", physAudit.status === 403, `status=${physAudit.status} ${physAudit.json?.error}`);

// dump shapes
const fs = await import("node:fs");
fs.writeFileSync(
  "/tmp/radguard-shapes.json",
  JSON.stringify(
    {
      bootstrap: boot.json,
      scopes: scopes.json,
      part_e: partE.json,
      audit: audit.json,
      verify: (await call(key, sess.token, "GET", "/api/v1/audit/verify")).json,
      forecast: (await call(key, sess.token, "GET", `/api/v1/scopes/${encodeURIComponent(scopeKey)}/forecast`)).json,
      analytics: (await call(key, sess.token, "GET", "/api/v1/aggregates?group_by=placement")).json,
    },
    null,
    2,
  ),
);
console.log("\nshapes written to /tmp/radguard-shapes.json");
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length ? 1 : 0);
