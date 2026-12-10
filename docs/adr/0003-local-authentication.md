# ADR 0003 — Local authentication: per-launch cookie + CSRF + Origin/Host checks

Status: accepted (2026-12-10)

## Decision
- At launch, generate a random session token and CSRF token (`secrets.token_urlsafe(32)`).
- `GET /` sets the session token as an `HttpOnly; SameSite=Strict; Path=/` cookie and embeds only the CSRF token
  in a `<meta>` tag. All `/api/*` routes require the cookie (401 otherwise).
- Mutations (POST/PUT/PATCH/DELETE) additionally require an allow-listed `Origin` and a matching `X-CSRF-Token`.
- Every request must carry an allow-listed `Host` (`127.0.0.1:<port>`, `localhost:<port>`) and come from a
  loopback peer. `Sec-Fetch-Site: cross-site` is rejected. No CORS headers are ever emitted.
- Tokens are registered with the log redaction filter.
- `/health` stays unauthenticated but exposes only status, version, mode, provider kind, timezone, schema version.

## Consequences
+ Blocks cross-site requests, DNS rebinding and LAN access without user setup or passwords.
− Any same-user local process can obtain a session by loading `/` (documented limitation, docs/THREAT_MODEL.md).
− Restarting the server invalidates open tabs (the UI shows a reload banner).
