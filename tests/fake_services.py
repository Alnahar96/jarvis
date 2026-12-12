"""Local imitations of external service APIs for the 0.7.0 integration tests.

A FakeServices object is an HttpClient transport: it routes (method, host, path) to handlers and records every
request (method, URL, headers, body). Nothing leaves the process. These imitations follow the public API
documentation of each service for the requests JARVIS makes; they are NOT proof that the real services accept them.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.integrations.errors import IntegrationError
from app.integrations.http import Response


@dataclass
class Seen:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes | None

    @property
    def host(self) -> str:
        return urllib.parse.urlsplit(self.url).hostname or ""

    @property
    def path(self) -> str:
        return urllib.parse.urlsplit(self.url).path

    @property
    def query(self) -> dict[str, list[str]]:
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.url).query)

    def q(self, name: str) -> str | None:
        values = self.query.get(name)
        return values[0] if values else None

    def json(self) -> Any:
        return json.loads((self.body or b"null").decode("utf-8"))

    def form(self) -> dict[str, str]:
        return dict(urllib.parse.parse_qsl((self.body or b"").decode("ascii")))

    def header(self, name: str) -> str | None:
        for key, value in self.headers.items():
            if key.lower() == name.lower():
                return value
        return None


def reply(status: int = 200, data: Any = None, headers: dict[str, str] | None = None, raw: bytes | None = None
          ) -> Response:
    if raw is None:
        raw = b"" if data is None else json.dumps(data).encode("utf-8")
        headers = {"content-type": "application/json", **(headers or {})}
    return Response(status, {k.lower(): v for k, v in (headers or {}).items()}, raw)


@dataclass
class FakeServices:
    routes: list[tuple[str, str, re.Pattern[str], Callable[..., Response]]] = field(default_factory=list)
    seen: list[Seen] = field(default_factory=list)
    fail_next: list[Any] = field(default_factory=list)  # Response or IntegrationError, consumed first

    def on(self, method: str, host: str, path: str, handler: Callable[..., Response] | Response | dict | list
           ) -> FakeServices:
        if not callable(handler):
            value = handler
            handler = (lambda req, m: value) if isinstance(value, Response) else (lambda req, m: reply(200, value))
        self.routes.append((method.upper(), host, re.compile(path + r"$"), handler))
        return self

    def __call__(self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float,
                 max_bytes: int) -> Response:
        req = Seen(method, url, dict(headers), body)
        self.seen.append(req)
        if self.fail_next:
            item = self.fail_next.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        for m, host, pattern, handler in self.routes:
            if m == method and host == req.host:
                match = pattern.match(req.path)
                if match:
                    return handler(req, match)
        return reply(404, {"error": {"message": f"no fake route for {method} {req.host}{req.path}"}})

    def last(self, host: str | None = None, method: str | None = None) -> Seen:
        for req in reversed(self.seen):
            if (host is None or req.host == host) and (method is None or req.method == method):
                return req
        raise AssertionError(f"no request to {host} {method}")

    def to(self, host: str) -> list[Seen]:
        return [r for r in self.seen if r.host == host]


def unreachable() -> IntegrationError:
    return IntegrationError("unreachable", "ConnectionRefusedError")


class TokenServer:
    """An OAuth 2.0 token endpoint: authorization_code (with PKCE check) and refresh_token grants."""

    def __init__(self, fake: FakeServices, host: str, path: str, *, code: str = "auth-code-1",
                 refresh_ok: bool = True) -> None:
        self.code = code
        self.refresh_ok = refresh_ok
        self.issued = 0
        self.challenges: dict[str, str] = {}
        fake.on("POST", host, path, self._handle)

    def _handle(self, req: Seen, _m: Any) -> Response:
        form = req.form()
        if form.get("grant_type") == "authorization_code":
            if form.get("code") != self.code or not form.get("code_verifier"):
                return reply(400, {"error": "invalid_grant"})
            self.issued += 1
            return reply(200, {"access_token": f"access-{self.issued}-xyzxyzxyz", "expires_in": 3600,
                               "refresh_token": "refresh-original-abcdefgh", "token_type": "Bearer"})
        if form.get("grant_type") == "refresh_token":
            if not self.refresh_ok:
                return reply(400, {"error": "invalid_grant"})
            self.issued += 1
            return reply(200, {"access_token": f"access-{self.issued}-xyzxyzxyz", "expires_in": 3600})
        return reply(400, {"error": "unsupported_grant_type"})
