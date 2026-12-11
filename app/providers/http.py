"""Minimal JSON-over-HTTPS transport (standard library only) with bounded, explicit retries.

Provider calls only *propose* actions, so retrying them is safe; retries are still capped
(JARVIS_PROVIDER_MAX_RETRIES, default 1) and honour Retry-After. Request bodies, responses and
headers are never logged (they can contain API keys and private data).
"""

from __future__ import annotations

import asyncio
import http.client
import json
import time
import urllib.error
import urllib.request
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .base import ProviderError


@dataclass
class HttpResponse:
    status: int
    body: Any = None
    headers: dict[str, str] = field(default_factory=dict)


Transport = Callable[[str, str, dict[str, str], bytes | None, float], Awaitable[HttpResponse]]


_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _is_loopback(url: str) -> bool:
    import ipaddress
    import urllib.parse

    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _blocking_request(method: str, url: str, headers: dict[str, str], data: bytes | None, timeout: float) -> HttpResponse:
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    # 0.5: a local model server (Ollama on 127.0.0.1) is reached directly, never through a system proxy
    opener = _DIRECT.open if _is_loopback(url) else urllib.request.urlopen
    try:
        with opener(request, timeout=timeout) as resp:  # noqa: S310 - fixed https URLs or loopback
            raw = resp.read()
            status = resp.status
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as err:
        raw = err.read() or b""
        status = err.code
        resp_headers = {k.lower(): v for k, v in (err.headers or {}).items()}
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as err:
        # HTTPException covers cut-off bodies (IncompleteRead) and broken status lines (BadStatusLine)
        raise ProviderError("provider_unreachable", retryable=True) from err
    try:
        body = json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        body = None
    return HttpResponse(status=status, body=body, headers=resp_headers)


async def urllib_transport(method: str, url: str, headers: dict[str, str], data: bytes | None,
                           timeout: float) -> HttpResponse:
    return await asyncio.to_thread(_blocking_request, method, url, headers, data, timeout)


def classify(response: HttpResponse) -> ProviderError | None:
    """Map an HTTP response to a ProviderError (None means success)."""
    status = response.status
    if 200 <= status < 300:
        return None
    retry_after = None
    if "retry-after" in response.headers:
        try:
            retry_after = float(response.headers["retry-after"])
        except ValueError:
            retry_after = None
    if status == 429:
        return ProviderError("provider_rate_limited", retryable=True, retry_after=retry_after)
    if status in (401, 403):
        return ProviderError("provider_auth_failed")
    if status == 404:
        return ProviderError("provider_model_not_found")
    if status == 400:
        return ProviderError("provider_bad_request")
    if status >= 500:
        return ProviderError("provider_unavailable", retryable=True, retry_after=retry_after)
    return ProviderError("provider_error")


async def request_json(
    transport: Transport,
    method: str,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any] | None,
    *,
    timeout: float,
    max_retries: int,
    max_backoff: float = 8.0,
) -> Any:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    started = time.monotonic()
    attempt = 0
    while True:
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            raise ProviderError("provider_timeout")
        try:
            response = await transport(method, url, headers, data, remaining)
            error = classify(response)
        except ProviderError as exc:
            error, response = exc, None
        if error is None:
            assert response is not None
            if not isinstance(response.body, dict):
                raise ProviderError("provider_malformed_response")
            return response.body
        if not error.retryable or attempt >= max_retries:
            raise error
        attempt += 1
        delay = min(max_backoff, error.retry_after if error.retry_after is not None else 0.5 * attempt)
        if time.monotonic() - started + delay >= timeout:
            raise error  # waiting would exceed our own deadline: fail fast instead
        await asyncio.sleep(delay)
