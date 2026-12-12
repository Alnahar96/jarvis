"""OAuth 2.0 authorization code flow with PKCE for a desktop app (RFC 8252 / RFC 7636), 0.7.0.

1. The owner clicks "Connect" in the dashboard: JARVIS creates a one-time `state` and a PKCE verifier and returns
   the provider's authorize URL (opened in the owner's browser).
2. The provider redirects to http://127.0.0.1:<port>/oauth/callback?state=...&code=... - the JARVIS server itself
   (loopback redirect; nothing listens on the network). The state must match a pending flow, is single-use and
   expires after 10 minutes.
3. JARVIS exchanges the code (+ verifier) at the token endpoint and stores the tokens in the credential store.
Access tokens are refreshed automatically shortly before they expire; a refused refresh ("invalid_grant") marks
the connection as needing authorization again. The owner registers their own OAuth app (client ID) - JARVIS ships
no client secrets.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .credentials import CredentialStore
from .errors import IntegrationError
from .http import HttpClient

FLOW_TTL_S = 600
REFRESH_MARGIN_S = 90


@dataclass
class OAuthConfig:
    authorize_url: str
    token_url: str
    scopes: list[str]
    client_id: str
    client_secret: str | None = None
    extra_params: dict[str, str] = field(default_factory=dict)
    scope_separator: str = " "


def pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode("ascii")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    return verifier, challenge


class OAuthManager:
    def __init__(self, credentials: CredentialStore, client_factory: Callable[[str, tuple[str, ...]], HttpClient],
                 clock: Callable[[], float] = time.time) -> None:
        self.credentials = credentials
        self.client_factory = client_factory
        self.clock = clock
        self._pending: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def start(self, connector_id: str, config: OAuthConfig, redirect_uri: str) -> str:
        verifier, challenge = pkce_pair()
        state = secrets.token_urlsafe(24)
        with self._lock:
            now = self.clock()
            self._pending = {k: v for k, v in self._pending.items() if now - v["created"] < FLOW_TTL_S}
            self._pending[state] = {"connector": connector_id, "verifier": verifier, "created": now,
                                    "redirect_uri": redirect_uri, "config": config}
        params = {"response_type": "code", "client_id": config.client_id, "redirect_uri": redirect_uri,
                  "scope": config.scope_separator.join(config.scopes), "state": state,
                  "code_challenge": challenge, "code_challenge_method": "S256", **config.extra_params}
        return f"{config.authorize_url}?{urllib.parse.urlencode(params)}"

    def pending_connector(self, state: str) -> str | None:
        with self._lock:
            flow = self._pending.get(state)
            return flow["connector"] if flow else None

    def complete(self, state: str, code: str | None, error: str | None = None) -> str:
        with self._lock:
            flow = self._pending.pop(state, None)  # single use, even when it fails below
        if flow is None or self.clock() - flow["created"] > FLOW_TTL_S:
            raise IntegrationError("auth_required", "unknown or expired authorization request - start again")
        if error:
            raise IntegrationError("forbidden", f"the provider reported: {error[:100]}")
        if not code:
            raise IntegrationError("auth_required", "no authorization code")
        config: OAuthConfig = flow["config"]
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": flow["redirect_uri"],
                "client_id": config.client_id, "code_verifier": flow["verifier"]}
        if config.client_secret:
            form["client_secret"] = config.client_secret
        tokens = self._token_request(flow["connector"], config, form)
        self._store(flow["connector"], tokens, previous=None)
        return flow["connector"]

    def _token_request(self, connector_id: str, config: OAuthConfig, form: dict[str, str]) -> dict[str, Any]:
        host = urllib.parse.urlsplit(config.token_url).hostname or ""
        client = self.client_factory(connector_id, (host,))
        secrets_list = [v for k, v in form.items() if k in ("code", "code_verifier", "client_secret", "refresh_token")]
        resp = client.request("POST", config.token_url, data=urllib.parse.urlencode(form).encode("ascii"),
                              headers={"Content-Type": "application/x-www-form-urlencoded"},
                              idempotency_key=None, secrets=secrets_list)
        tokens = resp.json()
        if not isinstance(tokens, dict) or "access_token" not in tokens:
            raise IntegrationError("invalid_response", "no access token in the answer")
        return tokens

    def _store(self, connector_id: str, tokens: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
        record = {"access_token": tokens["access_token"],
                  "refresh_token": tokens.get("refresh_token") or (previous or {}).get("refresh_token"),
                  "expires_at": self.clock() + float(tokens.get("expires_in") or 3600),
                  "scope": tokens.get("scope") or (previous or {}).get("scope"),
                  "token_type": tokens.get("token_type", "Bearer")}
        self.credentials.set(connector_id, "oauth", record)
        return record

    def access_token(self, connector_id: str, config: OAuthConfig) -> str:
        record = self.credentials.get(connector_id, "oauth")
        if not record:
            raise IntegrationError("auth_required")
        if float(record.get("expires_at", 0)) - REFRESH_MARGIN_S > self.clock():
            return str(record["access_token"])
        if not record.get("refresh_token"):
            raise IntegrationError("auth_expired", "no refresh token - connect again")
        form = {"grant_type": "refresh_token", "refresh_token": record["refresh_token"], "client_id": config.client_id}
        if config.client_secret:
            form["client_secret"] = config.client_secret
        try:
            tokens = self._token_request(connector_id, config, form)
        except IntegrationError as exc:
            if exc.code in ("bad_request", "auth_expired", "forbidden"):  # invalid_grant: revoked or expired
                record["refresh_failed"] = True
                self.credentials.set(connector_id, "oauth", record)
                raise IntegrationError("auth_expired", "the provider refused the refresh - connect again") from exc
            raise
        return str(self._store(connector_id, tokens, previous=record)["access_token"])

    def disconnect(self, connector_id: str) -> None:
        self.credentials.delete(connector_id, "oauth")
