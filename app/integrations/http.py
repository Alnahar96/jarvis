"""HTTP for integrations (0.7.0): one client per connector with an allowlist of hosts, the egress gate, timeouts,
bounded retries with backoff (idempotent requests only, Retry-After honoured), a local rate limit, a response size
cap, cancellation (emergency STOP) and structured errors. Request/response bodies and headers are never logged.
"""

from __future__ import annotations

import json
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .errors import IntegrationError

IDEMPOTENT = {"GET", "HEAD", "OPTIONS", "PUT", "DELETE"}
RETRY_STATUS = {429, 500, 502, 503, 504}


@dataclass
class Response:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    def json(self) -> Any:
        if not self.body:
            return None
        try:
            return json.loads(self.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise IntegrationError("invalid_response", "not JSON", status=self.status) from exc

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


Transport = Callable[[str, str, dict[str, str], "bytes | None", float, int], Response]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are returned to HttpClient, which checks every target against the host allowlist."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]  # noqa: ANN001
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)  # environment proxies still apply


def urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float,
                     max_bytes: int) -> Response:
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with _OPENER.open(request, timeout=timeout) as resp:  # noqa: S310 - scheme checked by the client
            data = resp.read(max_bytes + 1)
            return Response(resp.status, {k.lower(): v for k, v in resp.headers.items()}, data)
    except urllib.error.HTTPError as exc:
        data = exc.read(min(max_bytes, 65536) + 1) if exc.fp else b""
        return Response(exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, data)
    except TimeoutError as exc:
        raise IntegrationError("timeout") from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, TimeoutError) or "timed out" in str(reason):
            raise IntegrationError("timeout") from exc
        raise IntegrationError("unreachable", type(reason).__name__) from exc
    except OSError as exc:
        raise IntegrationError("unreachable", type(exc).__name__) from exc


class RateLimiter:
    """Token bucket per key (requests per minute), shared by all callers of one connector."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> None:
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._buckets: dict[str, list[float]] = {}  # key -> [tokens, last, rate_per_s, burst]

    def acquire(self, key: str, per_minute: float, *, max_wait_s: float = 10.0) -> None:
        if per_minute <= 0:
            return
        rate = per_minute / 60.0
        burst = max(1.0, min(per_minute, 10.0))
        deadline = self._clock() + max_wait_s
        while True:
            with self._lock:
                now = self._clock()
                tokens, last, _r, _b = self._buckets.get(key, [burst, now, rate, burst])
                tokens = min(burst, tokens + (now - last) * rate)
                if tokens >= 1.0:
                    self._buckets[key] = [tokens - 1.0, now, rate, burst]
                    return
                self._buckets[key] = [tokens, now, rate, burst]
                wait = (1.0 - tokens) / rate
            if self._clock() + wait > deadline:
                raise IntegrationError("rate_limited_local", f"{per_minute:g} requests per minute")
            self._sleep(min(wait, 1.0))


def host_allowed(host: str, allowed: tuple[str, ...]) -> bool:
    host = (host or "").lower().rstrip(".")
    for pattern in allowed:
        pattern = pattern.lower()
        if pattern.startswith("*.") and (host.endswith(pattern[1:]) or host == pattern[2:]):
            return True
        if host == pattern:
            return True
    return False


def _redact_detail(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret and len(secret) >= 6:
            text = text.replace(secret, "[REDACTED]")
    return text


class HttpClient:
    def __init__(self, connector_id: str, *, allowed_hosts: tuple[str, ...], guard: Any = None,
                 transport: Transport | None = None, limiter: RateLimiter | None = None, per_minute: float = 60.0,
                 timeout_s: float = 20.0, max_retries: int = 2, max_bytes: int = 10 * 1024 * 1024,
                 sleep: Callable[[float], None] = time.sleep, cancel_check: Callable[[], None] | None = None,
                 allow_http_hosts: tuple[str, ...] = (), redirect_hosts: tuple[str, ...] = (),
                 idempotency_honoured: bool = False, egress_kind: str = "integrations") -> None:
        self.connector_id = connector_id
        self.allowed_hosts = allowed_hosts
        self.guard = guard
        self.transport = transport or urllib_transport
        self.limiter = limiter or RateLimiter()
        self.per_minute = per_minute
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.max_bytes = max_bytes
        self.sleep = sleep
        self.cancel_check = cancel_check
        self.allow_http_hosts = allow_http_hosts
        self.redirect_hosts = redirect_hosts  # extra hosts a redirect may lead to (e.g. download servers)
        # Most services ignore an Idempotency-Key header. Only when the service is known to honour it may a POST be
        # repeated after a failure; otherwise a retry could send an e-mail or create an issue twice.
        self.idempotency_honoured = idempotency_honoured
        self.egress_kind = egress_kind  # privacy switch that governs this client ("external_processes" for MCP)
        self.calls = 0

    def _check_url(self, url: str, extra: tuple[str, ...] = ()) -> str:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme not in ("https", "http") or not host:
            raise IntegrationError("host_not_allowed", "only http(s) URLs")
        if parts.username or parts.password:
            raise IntegrationError("host_not_allowed", "credentials in URLs are not allowed")
        if not host_allowed(host, self.allowed_hosts + extra):
            raise IntegrationError("host_not_allowed", host)
        if parts.scheme == "http":
            from ..privacy import is_local_host

            if not (is_local_host(host) or host_allowed(host, self.allow_http_hosts)):
                raise IntegrationError("host_not_allowed", "plain http only for this computer")
        return host

    def _egress(self, url: str) -> None:
        if self.guard is None:
            return
        from ..privacy import EgressBlocked

        try:
            self.guard.check(self.egress_kind, url)
        except EgressBlocked:
            raise IntegrationError("blocked_by_private_mode") from None

    def _cancelled(self) -> None:
        if self.cancel_check is not None:
            try:
                self.cancel_check()
            except Exception as exc:  # noqa: BLE001 - CancelledError or ToolError
                raise IntegrationError("cancelled") from exc

    def request(self, method: str, url: str, *, params: dict[str, Any] | None = None, json_body: Any = None,
                data: bytes | None = None, headers: dict[str, str] | None = None,
                idempotency_key: str | None = None, secrets: list[str] | None = None) -> Response:
        method = method.upper()
        if params:
            query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)
            url = f"{url}{'&' if '?' in url else '?'}{query}" if query else url
        self._check_url(url)
        self._egress(url)
        body = data
        hdrs = {"Accept": "application/json", "User-Agent": "JARVIS-personal-assistant/0.7"}
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if idempotency_key:
            hdrs["Idempotency-Key"] = idempotency_key
        hdrs.update(headers or {})
        retry_ok = method in IDEMPOTENT or (idempotency_key is not None and self.idempotency_honoured)
        attempt = 0
        redirects = 0
        first_host = urllib.parse.urlsplit(url).hostname
        while True:
            self._cancelled()
            self.limiter.acquire(self.connector_id, self.per_minute)
            self.calls += 1
            try:
                resp = self.transport(method, url, hdrs, body, self.timeout_s, self.max_bytes)
            except IntegrationError as exc:
                if exc.code in ("unreachable", "timeout") and retry_ok and attempt < self.max_retries:
                    attempt += 1
                    self.sleep(min(8.0, 0.5 * 2 ** attempt + random.random() * 0.2))
                    continue
                raise
            if resp.status in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                redirects += 1
                if redirects > 3:
                    raise IntegrationError("invalid_response", "too many redirects", status=resp.status)
                url = urllib.parse.urljoin(url, resp.headers["location"])
                self._check_url(url, self.redirect_hosts)
                self._egress(url)
                if urllib.parse.urlsplit(url).hostname != first_host:  # never hand credentials to another host
                    hdrs = {k: v for k, v in hdrs.items() if k.lower() not in ("authorization", "cookie",
                                                                                "x-api-key", "x-n8n-api-key")}
                if resp.status == 303 or (resp.status in (301, 302) and method == "POST"):
                    method, body = "GET", None
                    hdrs.pop("Content-Type", None)
                continue
            if len(resp.body) > self.max_bytes:
                raise IntegrationError("too_large", f"more than {self.max_bytes // 1024 // 1024} MB", status=resp.status)
            if resp.status in RETRY_STATUS and retry_ok and attempt < self.max_retries:
                attempt += 1
                wait = _retry_after(resp.headers.get("retry-after")) or min(8.0, 0.5 * 2 ** attempt)
                if wait > 30:
                    raise IntegrationError("rate_limited", f"retry after {int(wait)} s", status=resp.status,
                                           retry_after=wait)
                self.sleep(wait)
                continue
            if resp.status >= 400:
                raise _status_error(resp, secrets or [])
            return resp

    def json(self, method: str, url: str, **kw: Any) -> Any:
        return self.request(method, url, **kw).json()


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        from email.utils import parsedate_to_datetime

        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError):
            return None


def _status_error(resp: Response, secrets: list[str]) -> IntegrationError:
    detail = ""
    try:
        payload = resp.json()
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or err.get("code") or "")
            elif isinstance(err, str):
                detail = str(payload.get("error_description") or err)
            else:
                detail = str(payload.get("message") or "")
    except IntegrationError:
        detail = resp.text()[:200]
    from .credentials import known_secrets

    detail = _redact_detail(detail, secrets + known_secrets())
    code = {400: "bad_request", 401: "auth_expired", 403: "forbidden", 404: "not_found", 409: "conflict",
            412: "conflict", 413: "too_large", 422: "bad_request", 429: "rate_limited"}.get(
        resp.status, "service_error" if resp.status >= 500 else "bad_request")
    return IntegrationError(code, detail, status=resp.status, retry_after=_retry_after(resp.headers.get("retry-after")))
