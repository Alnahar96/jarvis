"""Local authentication and request guards (blueprint section 04, "Local authentication").

- A random session token is generated at launch and delivered as an HttpOnly, SameSite=Strict cookie
  when the UI page is loaded. It never appears in URLs, HTML or logs.
- A random CSRF token is embedded in the page and required (X-CSRF-Token) on every mutation.
- Mutations also require an allowed Origin header. Unknown Host/Origin values are rejected.
- Only loopback peers are served (defense in depth for NFR-01). No CORS headers are ever sent.
"""

from __future__ import annotations

import hmac
import ipaddress
import secrets

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .audit import register_secret
from .errors import error_payload
from .util import new_request_id

COOKIE_NAME = "jarvis_session"
CSRF_HEADER = "x-csrf-token"
MAX_BODY_BYTES = 64 * 1024
VOICE_PATH = "/api/voice/transcribe"
VOICE_MAX_BODY_BYTES = 4 * 1024 * 1024  # 60 s of 16 kHz mono 16-bit WAV is ~1.9 MB
UPLOAD_PATH = "/api/files/upload"  # 0.3 document upload (raw body, size from JARVIS_UPLOAD_MAX_MB)
OAUTH_CALLBACK = "/oauth/callback"  # 0.7.0
HOOKS_PREFIX = "/hooks/"  # 0.7.0 inbound webhooks: token in the path instead of the session (loopback only)
HOOK_MAX_BODY_BYTES = 256 * 1024
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; "
        "connect-src 'self' wss://generativelanguage.googleapis.com; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
        "form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def _eq(a: str | None, b: str) -> bool:
    if not a:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class LocalAuth:
    def __init__(self, port: int) -> None:
        self.session_token = secrets.token_urlsafe(32)
        self.csrf_token = secrets.token_urlsafe(32)
        register_secret(self.session_token)
        register_secret(self.csrf_token)
        self.allowed_hosts = frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})
        self.allowed_origins = frozenset({f"http://127.0.0.1:{port}", f"http://localhost:{port}"})

    def check_session(self, value: str | None) -> bool:
        return _eq(value, self.session_token)

    def check_csrf(self, value: str | None) -> bool:
        return _eq(value, self.csrf_token)


def _reject(status: int, code: str, request_id: str) -> JSONResponse:
    response = JSONResponse(error_payload(code, request_id), status_code=status)
    _decorate(response, request_id, api=True)
    return response


def _decorate(response, request_id: str, *, api: bool) -> None:  # type: ignore[no-untyped-def]
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    response.headers["X-Request-ID"] = request_id
    if api:
        response.headers["Cache-Control"] = "no-store"


def install_security_middleware(app: FastAPI, auth: LocalAuth, upload_limit: int = 25 * 1024 * 1024) -> None:
    @app.middleware("http")
    async def guard(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = new_request_id()
        request.state.request_id = request_id
        path = request.url.path
        is_api = path.startswith("/api/")

        client_host = request.client.host if request.client else None
        if not is_loopback(client_host):
            return _reject(403, "non_loopback_client", request_id)
        if request.headers.get("host", "") not in auth.allowed_hosts:
            return _reject(400, "invalid_host", request_id)
        origin = request.headers.get("origin")
        if origin is not None and origin not in auth.allowed_origins:
            return _reject(403, "invalid_origin", request_id)
        if request.headers.get("sec-fetch-site") == "cross-site" and not (
                path == OAUTH_CALLBACK and request.method == "GET"):
            # 0.7.0 exception: the identity provider sends the browser back here (a top-level GET). It needs no
            # session: the single-use, short-lived OAuth state is what is checked, and nothing else is reachable.
            return _reject(403, "cross_site_request", request_id)

        length = request.headers.get("content-length")
        is_hook = path.startswith(HOOKS_PREFIX)
        limit = VOICE_MAX_BODY_BYTES if path == VOICE_PATH else (upload_limit if path == UPLOAD_PATH else (
            HOOK_MAX_BODY_BYTES if is_hook else MAX_BODY_BYTES))
        if length is not None:
            try:
                if int(length) > limit:
                    return _reject(413, "payload_too_large", request_id)
            except ValueError:
                return _reject(400, "invalid_input", request_id)
        elif (path in (VOICE_PATH, UPLOAD_PATH) or is_hook) and request.method == "POST":
            return _reject(411, "length_required", request_id)

        if is_api:
            if not auth.check_session(request.cookies.get(COOKIE_NAME)):
                return _reject(401, "unauthenticated", request_id)
            if request.method in MUTATING_METHODS:
                if origin is None:
                    return _reject(403, "origin_required", request_id)
                if not auth.check_csrf(request.headers.get(CSRF_HEADER)):
                    return _reject(403, "csrf_failed", request_id)

        response = await call_next(request)
        _decorate(response, request_id, api=is_api)
        return response
