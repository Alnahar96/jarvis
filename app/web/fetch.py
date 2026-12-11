"""Safe HTTP(S) fetching for research and downloads.

- http/https only, no credentials in URLs, at most 5 redirects (each hop re-checked).
- Host names are resolved first; loopback, private, link-local, multicast and reserved addresses are refused
  (unless JARVIS_WEB_ALLOW_PRIVATE_HOSTS=true), and the connection is pinned to the checked address so a DNS
  answer cannot change between the check and the request. With a system proxy the proxy does the connecting,
  so only the DNS check applies (documented limitation).
- Size cap while streaming, timeout, content-type reported. No cookies, no JavaScript, no auth headers.
"""

from __future__ import annotations

import http.client
import ipaddress
import os
import socket
import ssl
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from ..tool_errors import ToolError

USER_AGENT = "JARVIS-Research/0.5 (personal desktop assistant; fetches only pages the user asked for)"


def domain_policy(url: str, settings: Any) -> None:
    """0.4 network restrictions by the owner: JARVIS_WEB_BLOCKED_DOMAINS always wins; if
    JARVIS_WEB_ALLOWED_DOMAINS is set, every other domain is refused (applies to fetcher, search and browser)."""
    host = (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")

    def matches(items: str | None) -> bool:
        for raw in (items or "").split(","):
            item = raw.strip().lower().lstrip(".")
            if item and (host == item or host.endswith("." + item)):
                return True
        return False

    if matches(getattr(settings, "web_blocked_domains", None)):
        raise ToolError("domain_blocked_by_owner")
    allowed = getattr(settings, "web_allowed_domains", None)
    if allowed and allowed.strip() and not matches(allowed):
        raise ToolError("domain_not_in_allowlist")


def user_agent(contact: str | None) -> str:
    """Wikimedia's User-Agent policy asks API clients for contact details (e-mail or URL); compliant clients get
    higher rate limits. The owner can set JARVIS_WEB_CONTACT; nothing else about them is sent."""
    if contact and contact.strip():
        safe = "".join(ch for ch in contact.strip() if 32 < ord(ch) < 127 and ch not in "()\"")[:120]
        return f"JARVIS-Research/0.4 (personal desktop assistant; contact: {safe})"
    return USER_AGENT
Transport = Callable[[str, dict[str, str], float, int], "RawResponse"]


@dataclass
class RawResponse:
    status: int
    headers: dict[str, str]
    body: bytes
    truncated: bool = False


@dataclass
class FetchResult:
    url: str
    final_url: str
    status: int
    content_type: str
    body: bytes
    truncated: bool
    redirects: int
    headers: dict[str, str] | None = None

    @property
    def text(self) -> str:
        charset = "utf-8"
        if "charset=" in self.content_type:
            charset = self.content_type.split("charset=")[-1].split(";")[0].strip() or "utf-8"
        try:
            return self.body.decode(charset, "replace")
        except LookupError:
            return self.body.decode("utf-8", "replace")


def _ssl_context() -> ssl.SSLContext:
    try:
        import truststore  # OS certificate store (Windows/macOS) when available

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        return ssl.create_default_context()


def check_url(url: str) -> urllib.parse.SplitResult:
    if not isinstance(url, str) or len(url) > 2048 or any(ord(c) < 33 for c in url):
        raise ToolError("invalid_url")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ToolError("url_scheme_not_allowed")
    if parts.username or parts.password or "@" in parts.netloc:
        raise ToolError("url_credentials_not_allowed")
    if not parts.hostname:
        raise ToolError("invalid_url")
    return parts


def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return not (addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_reserved
                or addr.is_unspecified or (isinstance(addr, ipaddress.IPv4Address) and addr in ipaddress.ip_network("100.64.0.0/10")))


def resolve_host(host: str, port: int, allow_private: bool) -> str:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise ToolError("dns_failed") from None
    addresses = sorted({info[4][0] for info in infos})
    if not addresses:
        raise ToolError("dns_failed")
    if not allow_private and not all(is_public_ip(a) for a in addresses):
        raise ToolError("private_address_blocked")
    return addresses[0]


class _Pinned(http.client.HTTPSConnection):
    def __init__(self, host: str, ip: str, port: int, timeout: float, context: ssl.SSLContext) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._ip = ip

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _PinnedHttp(http.client.HTTPConnection):
    def __init__(self, host: str, ip: str, port: int, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


def _proxy_for(scheme: str) -> str | None:
    return urllib.request.getproxies().get(scheme)


def direct_transport(allow_private: bool) -> Transport:
    context = _ssl_context()

    def send(url: str, headers: dict[str, str], timeout: float, max_bytes: int) -> RawResponse:
        parts = check_url(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if _proxy_for(parts.scheme) and not urllib.request.proxy_bypass(parts.hostname or ""):
            resolve_host(parts.hostname or "", port, allow_private)  # best effort with a proxy
            request = urllib.request.Request(url, headers=headers, method="GET")
            opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=context))
            try:
                response = opener.open(request, timeout=timeout)
            except urllib.error.HTTPError as exc:
                response = exc
            body = response.read(max_bytes + 1)
            return RawResponse(response.status if hasattr(response, "status") else response.code,
                               {k.lower(): v for k, v in response.headers.items()}, body[:max_bytes], len(body) > max_bytes)
        ip = resolve_host(parts.hostname or "", port, allow_private)
        conn: http.client.HTTPConnection
        if parts.scheme == "https":
            conn = _Pinned(parts.hostname or "", ip, port, timeout, context)
        else:
            conn = _PinnedHttp(parts.hostname or "", ip, port, timeout)
        path = urllib.parse.urlunsplit(("", "", parts.path or "/", parts.query, ""))
        try:
            conn.request("GET", path, headers={"Host": parts.netloc, **headers})
            response = conn.getresponse()
            body = response.read(max_bytes + 1)
            return RawResponse(response.status, {k.lower(): v for k, v in response.getheaders()}, body[:max_bytes],
                               len(body) > max_bytes)
        finally:
            conn.close()

    return send


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:  # we follow redirects ourselves
        return None


class SafeFetcher:
    def __init__(self, settings: Any, transport: Transport | None = None) -> None:
        self.settings = settings
        self.transport = transport or direct_transport(settings.web_allow_private_hosts)
        self.privacy: Any = None  # 0.6: EgressGuard (private mode)

    def get(self, url: str, *, max_bytes: int | None = None, accept: str = "text/html,application/xhtml+xml,*/*;q=0.5",
            extra_headers: dict[str, str] | None = None) -> FetchResult:
        limit = max_bytes or self.settings.web_max_page_kb * 1024
        current = url
        for hop in range(6):
            check_url(current)
            from ..privacy import require

            require(self.privacy, "web", current)  # every hop: a redirect may not leave in private mode
            domain_policy(current, self.settings)
            headers = {"User-Agent": user_agent(getattr(self.settings, "web_contact", None)), "Accept": accept,
                       "Accept-Language": "en,de;q=0.8,ar;q=0.6"}
            headers.update(extra_headers or {})
            try:
                raw = self.transport(current, headers, self.settings.web_timeout_s, limit)
            except ToolError:
                raise
            except (TimeoutError, socket.timeout):
                raise ToolError("fetch_timeout") from None
            except (OSError, http.client.HTTPException) as exc:
                raise ToolError(f"fetch_failed:{type(exc).__name__}") from None
            if raw.status in (301, 302, 303, 307, 308) and raw.headers.get("location"):
                current = urllib.parse.urljoin(current, raw.headers["location"])
                continue
            return FetchResult(url, current, raw.status, raw.headers.get("content-type", ""), raw.body, raw.truncated, hop,
                               headers={k: v for k, v in raw.headers.items() if k in ("last-modified", "date")})
        raise ToolError("too_many_redirects")

    def get_json(self, url: str, headers: dict[str, str] | None = None) -> Any:
        import json

        result = self.get(url, accept="application/json", extra_headers=headers, max_bytes=2_000_000)
        if result.status != 200:
            raise ToolError(f"http_{result.status}")
        try:
            return json.loads(result.body.decode("utf-8", "replace"))
        except ValueError:
            raise ToolError("invalid_json_response") from None


def allowed_private(settings: Any) -> bool:
    return bool(settings.web_allow_private_hosts) or os.environ.get("JARVIS_TEST_ALLOW_PRIVATE") == "1"
