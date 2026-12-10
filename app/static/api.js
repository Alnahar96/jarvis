// Same-origin JSON API client: cookie auth (HttpOnly), CSRF header on mutations, idempotency keys.
const CSRF = document.querySelector('meta[name="csrf-token"]').content;

export class ApiError extends Error {
  constructor(status, code, message, requestId, detail) {
    super(message);
    this.status = status; this.code = code; this.requestId = requestId; this.detail = detail;
  }
}

let onSessionEnded = () => {};
export function setSessionEndedHandler(fn) { onSessionEnded = fn; }

export function newKey() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export async function api(method, path, body, { idempotencyKey, raw, contentType } = {}) {
  const headers = { Accept: "application/json" };
  if (method !== "GET") headers["X-CSRF-Token"] = CSRF;
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
  let payload;
  if (raw !== undefined) { payload = raw; headers["Content-Type"] = contentType; }
  else if (body !== undefined) { payload = JSON.stringify(body); headers["Content-Type"] = "application/json"; }
  let res;
  try {
    res = await fetch(path, { method, headers, body: payload, credentials: "same-origin", cache: "no-store" });
  } catch (_) {
    throw new ApiError(0, "network_error", "JARVIS is not reachable. Is the server running?");
  }
  let data = null;
  try { data = await res.json(); } catch (_) { /* non-JSON */ }
  if (!res.ok) {
    const err = (data && data.error) || {};
    if (res.status === 401 || err.code === "csrf_failed") onSessionEnded();
    throw new ApiError(res.status, err.code || `http_${res.status}`, err.message || res.statusText,
      data && data.request_id, err.detail);
  }
  return data;
}
