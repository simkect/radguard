// DPoP-bound API client for RadGuard AI.
//
// Every /api/v1 request is a fresh proof-of-possession:
//   Authorization: DPoP <token>
//   DPoP: <ES256 compact JWT with typ=dpop+jwt, htm, htu, iat, jti, ath, jwk>
//
// The server's htu check uses the decoded ASGI path, so an encoded scope path
// ("|" -> %7C) must be signed in its decoded form while the request URL stays
// percent-encoded. This mismatch is documented in frontend/README.md.

import type {
  ActionResponse,
  ApiErrorPayload,
  PublicJwk,
  Role,
  SessionClaims,
  SessionInfo,
} from "../types";

const envBase = import.meta.env.VITE_API_BASE as string | undefined;
const configured = (envBase ?? "").trim().replace(/\/+$/, "");
const devDefault = "http://127.0.0.1:8000";

/** Origin used for both fetches and DPoP `htu` values. */
export const API_BASE =
  configured.length > 0
    ? configured
    : import.meta.env.DEV
      ? devDefault
      : window.location.origin;

const SESSION_STORAGE_KEY = "radguard.token";
const ROLE_STORAGE_KEY = "radguard.role";
const PRIVATE_JWK_STORAGE_KEY = "radguard.role"; // role only; keys are always regenerated

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly payload: unknown;

  constructor(status: number, code: string, message: string, payload?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.payload = payload;
  }
}

interface ActiveSession {
  info: SessionInfo;
  privateKey: CryptoKey;
  publicJwk: PublicJwk;
}

let active: ActiveSession | null = null;
let signInPromise: Promise<SessionInfo> | null = null;
let signInRole: Role | null = null;

const textEncoder = new TextEncoder();

export function storedRole(): Role {
  const role = localStorage.getItem(ROLE_STORAGE_KEY);
  return role === "physician" || role === "rso" || role === "auditor" || role === "admin"
    ? role
    : "rso";
}

export function currentSession(): SessionInfo | null {
  return active?.info ?? null;
}

function toB64Url(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function utf8B64Url(value: string): string {
  return toB64Url(textEncoder.encode(value));
}

export function b64UrlBytes(bytes: ArrayBuffer | Uint8Array): string {
  return toB64Url(bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes));
}

async function sha256B64Url(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", textEncoder.encode(value));
  return toB64Url(new Uint8Array(digest));
}

function pathOnly(path: string): string {
  const query = path.indexOf("?");
  return query === -1 ? path : path.slice(0, query);
}

/**
 * DPoP htu. The API compares against the decoded ASGI path, so encoded scope
 * keys must be decoded here (the request URL remains encoded).
 */
export function proofUrl(path: string): string {
  const raw = pathOnly(path);
  let decoded = raw;
  try {
    decoded = decodeURIComponent(raw);
  } catch {
    decoded = raw;
  }
  return `${API_BASE}${decoded}`;
}

function randomId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

async function buildProof(
  method: string,
  path: string,
  token: string,
): Promise<string> {
  if (!active) throw new ApiError(0, "no_session", "no DPoP session is active");
  const header = {
    typ: "dpop+jwt",
    alg: "ES256",
    jwk: active.publicJwk,
  };
  const payload = {
    htm: method.toUpperCase(),
    htu: proofUrl(path),
    iat: Math.floor(Date.now() / 1000),
    jti: randomId(),
    ath: await sha256B64Url(token),
  };
  const headerB64 = utf8B64Url(JSON.stringify(header));
  const payloadB64 = utf8B64Url(JSON.stringify(payload));
  const signature = await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" },
    active.privateKey,
    textEncoder.encode(`${headerB64}.${payloadB64}`),
  );
  return `${headerB64}.${payloadB64}.${b64UrlBytes(signature)}`;
}

function parseErrorBody(status: number, body: unknown): { code: string; message: string } {
  const fallback = `HTTP ${status}`;
  if (body && typeof body === "object") {
    const payload = body as ApiErrorPayload;
    if (typeof payload.error === "string") {
      return {
        code: payload.error,
        message: typeof payload.message === "string" ? payload.message : payload.error,
      };
    }
    if (typeof payload.detail === "string") {
      return { code: `http_${status}`, message: payload.detail };
    }
    if (payload.detail && typeof payload.detail === "object") {
      const detail = payload.detail as { error?: unknown; message?: unknown };
      if (typeof detail.error === "string") {
        return {
          code: detail.error,
          message: (typeof detail.message === "string" ? detail.message : detail.error) || fallback,
        };
      }
      return { code: `http_${status}`, message: JSON.stringify(payload.detail) };
    }
  }
  if (typeof body === "string" && body.trim().length > 0) {
    return { code: `http_${status}`, message: body.slice(0, 400) };
  }
  return { code: `http_${status}`, message: fallback };
}

async function readBody(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

/** Force a fresh keypair + dev session. Called on load and on role switch. */
export async function signIn(role: Role): Promise<SessionInfo> {
  if (signInPromise && signInRole === role) return signInPromise;
  signInRole = role;
  signInPromise = (async () => {
    const keyPair = await crypto.subtle.generateKey(
      { name: "ECDSA", namedCurve: "P-256" },
      true,
      ["sign", "verify"],
    );
    const exported = await crypto.subtle.exportKey("jwk", keyPair.publicKey);
    const publicJwk: PublicJwk = {
      kty: "EC",
      crv: "P-256",
      x: exported.x ?? "",
      y: exported.y ?? "",
    };
    const response = await fetch(`${API_BASE}/api/v1/session`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role, public_jwk: publicJwk }),
    });
    const body = await readBody(response);
    if (!response.ok) {
      const parsed = parseErrorBody(response.status, body);
      throw new ApiError(response.status, parsed.code, parsed.message, body);
    }
    const info = body as SessionInfo;
    if (!info || typeof info.token !== "string") {
      throw new ApiError(0, "invalid_session", "session endpoint returned no token");
    }
    const claims = (info.claims ?? {}) as SessionClaims;
    active = {
      info: { ...info, claims },
      privateKey: keyPair.privateKey,
      publicJwk,
    };
    localStorage.setItem(ROLE_STORAGE_KEY, role);
    sessionStorage.setItem(SESSION_STORAGE_KEY, info.token);
    try {
      // The keypair is intentionally not persisted: a reload always re-binds.
      sessionStorage.removeItem(PRIVATE_JWK_STORAGE_KEY);
    } catch {
      /* storage may be unavailable; memory-only session still works */
    }
    return active.info;
  })();
  try {
    return await signInPromise;
  } finally {
    signInPromise = null;
    signInRole = null;
  }
}

async function ensureSession(): Promise<SessionInfo> {
  if (active) {
    const expiresAt = active.info.expires_at || active.info.claims.exp || 0;
    if (expiresAt - Date.now() / 1000 > 90) return active.info;
    clearSession();
  }
  throw new ApiError(401, "no_session", "sign in required");
}

export interface LoginResult {
  info: SessionInfo;
  account: {
    username: string;
    role: Role;
    display_name: string;
    person_ref: string | null;
  } | null;
}

/** Authenticate with a real account (username + password) and bind a DPoP key. */
export async function login(username: string, password: string): Promise<LoginResult> {
  const keyPair = await crypto.subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" },
    true,
    ["sign", "verify"],
  );
  const exported = await crypto.subtle.exportKey("jwk", keyPair.publicKey);
  const publicJwk: PublicJwk = {
    kty: "EC",
    crv: "P-256",
    x: exported.x ?? "",
    y: exported.y ?? "",
  };
  const response = await fetch(`${API_BASE}/api/v1/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password, public_jwk: publicJwk }),
  });
  const body = await readBody(response);
  if (!response.ok) {
    const parsed = parseErrorBody(response.status, body);
    throw new ApiError(response.status, parsed.code, parsed.message, body);
  }
  const info = body as SessionInfo & { account?: LoginResult["account"] };
  if (!info || typeof info.token !== "string") {
    throw new ApiError(0, "invalid_session", "login returned no token");
  }
  const claims = (info.claims ?? {}) as SessionClaims;
  active = {
    info: { ...info, claims },
    privateKey: keyPair.privateKey,
    publicJwk,
  };
  localStorage.setItem(ROLE_STORAGE_KEY, claims.role);
  sessionStorage.setItem(SESSION_STORAGE_KEY, info.token);
  return { info: active.info, account: info.account ?? null };
}

export function clearSession(): void {
  active = null;
  sessionStorage.removeItem(SESSION_STORAGE_KEY);
}

interface RequestOptions {
  signal?: AbortSignal;
}

async function request<T>(
  method: "GET" | "POST",
  path: string,
  body?: unknown,
  options: RequestOptions = {},
  retryOnExpiry = true,
): Promise<T> {
  const session = await ensureSession();
  const headers: Record<string, string> = {
    Authorization: `DPoP ${session.token}`,
    DPoP: await buildProof(method, path, session.token),
  };
  if (body !== undefined) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: options.signal,
      credentials: "omit",
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(
      0,
      "network_error",
      `cannot reach the RadGuard API at ${API_BASE}`,
      error,
    );
  }

  const parsed = await readBody(response);
  if (!response.ok) {
    const { code, message } = parseErrorBody(response.status, parsed);
    if (
      retryOnExpiry &&
      response.status === 401 &&
      (code === "token_expired" || code === "invalid_token" || code === "dpop_required")
    ) {
      await signIn(session.claims.role);
      return request<T>(method, path, body, options, false);
    }
    throw new ApiError(response.status, code, message, parsed);
  }
  return parsed as T;
}

export interface UploadProgress {
  loaded: number;
  total: number;
  fraction: number | null;
}

/** Multipart upload with real XHR progress (fetch cannot report upload progress). */
export async function upload<T>(
  path: string,
  file: File,
  onProgress?: (progress: UploadProgress) => void,
): Promise<T> {
  const session = await ensureSession();
  const proof = await buildProof("POST", path, session.token);
  const form = new FormData();
  form.append("file", file, file.name);

  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}${path}`);
    xhr.setRequestHeader("Authorization", `DPoP ${session.token}`);
    xhr.setRequestHeader("DPoP", proof);
    xhr.responseType = "text";

    xhr.upload.onprogress = (event) => {
      if (!onProgress) return;
      const fraction = event.lengthComputable && event.total > 0 ? event.loaded / event.total : null;
      onProgress({ loaded: event.loaded, total: event.total, fraction });
    };
    xhr.onerror = () => {
      reject(new ApiError(0, "network_error", `upload failed: cannot reach ${API_BASE}`));
    };
    xhr.onload = () => {
      let body: unknown = null;
      try {
        body = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        body = xhr.responseText;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(body as T);
        return;
      }
      const { code, message } = parseErrorBody(xhr.status, body);
      reject(new ApiError(xhr.status, code, message, body));
    };
    xhr.send(form);
  });
}

export interface FactEvent {
  seq: number;
  type: string;
  scope: string;
}

export interface StreamHandle {
  close: () => void;
}

/**
 * SSE over fetch with DPoP headers (EventSource cannot set headers). Frames are
 * `event: fact` with JSON data. Keepalive comments are ignored.
 */
export function openFactStream(
  after: number,
  handlers: {
    onOpen?: () => void;
    onFact?: (event: FactEvent) => void;
    onError?: (error: ApiError | Error) => void;
  },
): StreamHandle {
  const controller = new AbortController();
  let closedByCaller = false;

  void (async () => {
    try {
      const session = await ensureSession();
      const path = `/api/v1/stream?after=${encodeURIComponent(String(after))}`;
      const proof = await buildProof("GET", path, session.token);
      const response = await fetch(`${API_BASE}${path}`, {
        headers: {
          Authorization: `DPoP ${session.token}`,
          DPoP: proof,
          Accept: "text/event-stream",
        },
        signal: controller.signal,
        credentials: "omit",
      });
      if (!response.ok) {
        const body = await readBody(response);
        const { code, message } = parseErrorBody(response.status, body);
        throw new ApiError(response.status, code, message, body);
      }
      if (!response.body) {
        throw new ApiError(0, "stream_unavailable", "SSE response had no body");
      }
      handlers.onOpen?.();
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let boundary = buffer.indexOf("\n\n");
        while (boundary !== -1) {
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const lines = frame.split("\n");
          let eventName = "message";
          const data: string[] = [];
          for (const line of lines) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("data:")) data.push(line.slice(5).trim());
          }
          if (eventName === "fact" && data.length > 0) {
            try {
              const parsed = JSON.parse(data.join("\n")) as FactEvent;
              if (typeof parsed.seq === "number") handlers.onFact?.(parsed);
            } catch {
              /* malformed frame: keep the stream alive, do not crash the app */
            }
          }
          boundary = buffer.indexOf("\n\n");
        }
      }
      if (!closedByCaller) {
        handlers.onError?.(new ApiError(0, "stream_closed", "SSE stream closed by server"));
      }
    } catch (error) {
      if (closedByCaller) return;
      if (error instanceof DOMException && error.name === "AbortError") return;
      handlers.onError?.(error instanceof Error ? error : new Error(String(error)));
    }
  })();

  return {
    close: () => {
      closedByCaller = true;
      controller.abort();
    },
  };
}

export const api = {
  base: API_BASE,
  get: <T>(path: string, options?: RequestOptions) => request<T>("GET", path, undefined, options),
  post: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>("POST", path, body, options),
  upload,
  stream: openFactStream,
  login,
  session: {
    signIn,
    current: currentSession,
    storedRole,
    clear: clearSession,
  },
};

export function scopePath(scope: string, suffix = ""): string {
  return `/api/v1/scopes/${encodeURIComponent(scope)}${suffix}`;
}

export function scopeActionPath(scope: string, action: string): string {
  return scopePath(scope, `/${action}`);
}

export type { ActionResponse };
