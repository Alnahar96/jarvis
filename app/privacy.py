"""Egress policy (0.6.0): the one place that decides whether JARVIS may send anything off this computer.

Private mode (spec section 4, mode 5) blocks every outbound path JARVIS has:
- cloud AI providers (chat, vision, speech-to-text, embeddings - all go through ProviderManager.get)
- web fetching, web search, the controlled browser
- external audio transcription, cloud image analysis
- model downloads (embedding / Whisper models load from local files only)
- integrations (0.7.0): every connector request goes through the same gate (local services such as n8n on
  127.0.0.1 stay reachable)
- external processes (0.7.0): MCP servers and plugins are not started, and running ones are stopped, because a
  separate program cannot be held to this gate (unless it is sandboxed without network, where available)
Local model servers on loopback (Ollama on 127.0.0.1) stay allowed; other hosts only if the owner lists them in
JARVIS_PRIVATE_ALLOWED_HOSTS (e.g. an Ollama box on the home network).

Blocking is enforced at JARVIS's own call sites and every refusal is audited. It is NOT a firewall: other programs on
the computer, and services the browser itself provides (e.g. a vendor's cloud speech recognition), are outside
JARVIS's control - the dashboard therefore only offers on-device browser speech and local voices in private mode.
"""

from __future__ import annotations

import ipaddress
import os
import threading
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

# What can leave the computer, and the policy switch that governs it.
KINDS = {
    "cloud_ai": "cloud AI providers (chat, vision, speech, embeddings)",
    "web": "web pages, web search and the controlled browser",
    "external_audio": "audio sent to a cloud speech service",
    "cloud_vision": "screenshots sent to a cloud model",
    "model_download": "downloading models from the internet",
    "network_check": "reachability checks of remote services",
    "integrations": "connected services (Gmail, Microsoft 365, GitHub, REST APIs, webhooks ...)",
    "external_processes": "MCP servers and plugins that run as separate programs",
}


class EgressBlocked(Exception):
    def __init__(self, kind: str, target: str | None = None) -> None:
        super().__init__(f"blocked_by_private_mode: {kind}")
        self.kind = kind
        self.target = target
        self.code = "blocked_by_private_mode"


@dataclass
class PrivacyPolicy:
    cloud_ai: bool = True
    web: bool = True
    external_audio: bool = True
    cloud_vision: bool = True
    model_download: bool = True
    network_check: bool = True
    integrations: bool = True
    external_processes: bool = True
    allowed_hosts: tuple[str, ...] = field(default_factory=tuple)

    @property
    def private(self) -> bool:
        return not any(getattr(self, k) for k in KINDS)

    def public(self) -> dict[str, Any]:
        return {**{k: getattr(self, k) for k in KINDS}, "private": self.private,
                "allowed_local_hosts": list(self.allowed_hosts)}


PRIVATE = PrivacyPolicy(**{k: False for k in KINDS})


def is_local_host(host: str, allowed: tuple[str, ...] = ()) -> bool:
    host = (host or "").strip("[]").lower()
    if not host:
        return False
    if host == "localhost" or host in {h.lower() for h in allowed}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class EgressGuard:
    def __init__(self, audit: Any = None, allowed_hosts: tuple[str, ...] = ()) -> None:
        self._audit = audit
        self._lock = threading.Lock()
        self._policy = PrivacyPolicy(allowed_hosts=allowed_hosts)
        self.blocked = 0

    @property
    def policy(self) -> PrivacyPolicy:
        return self._policy

    @property
    def private(self) -> bool:
        return self._policy.private

    def set_policy(self, policy: PrivacyPolicy) -> None:
        with self._lock:
            self._policy = PrivacyPolicy(**{**{k: getattr(policy, k) for k in KINDS},
                                            "allowed_hosts": policy.allowed_hosts or self._policy.allowed_hosts})
        # Third-party libraries: no telemetry, and no hub downloads while private (read at their import time;
        # JARVIS also passes local_files_only explicitly where the library supports it).
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        os.environ.setdefault("DO_NOT_TRACK", "1")

    def allows(self, kind: str, url_or_host: str | None = None) -> bool:
        policy = self._policy
        if getattr(policy, kind, True):
            return True
        if url_or_host:
            host = urllib.parse.urlsplit(url_or_host).hostname if "://" in url_or_host else url_or_host
            return is_local_host(host or "", policy.allowed_hosts)
        return False

    def check(self, kind: str, url_or_host: str | None = None, *, request_id: str | None = None) -> None:
        """Raise EgressBlocked unless `kind` may leave the computer (local targets always may)."""
        if self.allows(kind, url_or_host):
            return
        self.blocked += 1
        if self._audit is not None:  # the kind only - never the URL (it can contain private data)
            self._audit.record(event_type="egress_blocked", status="refused", request_id=request_id, tool=kind,
                               external=False, error_code="blocked_by_private_mode")
        raise EgressBlocked(kind, url_or_host)

    def status(self) -> dict[str, Any]:
        return {**self._policy.public(), "blocked_since_start": self.blocked,
                "enforced_at": ["provider manager (all AI calls)", "web fetcher", "web search", "controlled browser",
                                "external speech-to-text", "model loading (local files only)",
                                "integrations (every connector request)",
                                "MCP servers and plugins (not started / stopped)"],
                "not_covered": "other programs on this computer; services built into the browser"}


def require(guard: EgressGuard | None, kind: str, target: str | None = None) -> None:
    """For tools: raise the ToolError the engine reports ("blocked_by_private_mode") when egress is not allowed."""
    if guard is None:
        return
    try:
        guard.check(kind, target)
    except EgressBlocked:
        from .tool_errors import ToolError

        raise ToolError("blocked_by_private_mode", what=KINDS.get(kind, kind)) from None
