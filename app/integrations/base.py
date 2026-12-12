"""Connector interface (0.7.0). A connector declares:
- who it talks to (hosts allowlist - a connector cannot be pointed anywhere else),
- how it authenticates (oauth2 | token | api_key | basic | none) and which secrets it needs,
- its non-secret configuration (a pydantic model),
- its actions: each with a typed parameter model, a kind (read | write | send | delete) and, for anything that is
  not a read, a preview that shows exactly what will be sent/changed before the owner approves,
- a cheap health check that proves the credentials work,
- how far it has been verified (mocked / live) - shown in the UI, never inflated.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict

from .errors import IntegrationError
from .http import HttpClient
from .oauth import OAuthConfig

KINDS = ("read", "write", "send", "delete")


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NoConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class Action:
    name: str
    description: str
    kind: str
    params: type[BaseModel]
    run: Callable[[CallContext, Any], dict[str, Any]]
    preview: Callable[[Any], dict[str, Any]] | None = None
    untrusted: bool = True  # results contain text written by others (mail, issues, files ...)

    def schema(self) -> dict[str, Any]:
        schema = self.params.model_json_schema()
        return {"name": self.name, "kind": self.kind, "description": self.description,
                "params": {k: v for k, v in schema.items() if k in ("properties", "required")}}


@dataclass
class CallContext:
    connector: Connector
    config: dict[str, Any]
    client: HttpClient
    token: Callable[[], str]
    secret: Callable[[str], Any]
    idempotency_key: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def bearer(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token()}"}

    def call(self, method: str, url: str, **kw: Any) -> Any:
        headers = {**self.connector.auth_headers(self), **kw.pop("headers", {})}
        return self.client.json(method, url, headers=headers, **kw)

    def raw(self, method: str, url: str, **kw: Any) -> Any:
        headers = {**self.connector.auth_headers(self), **kw.pop("headers", {})}
        return self.client.request(method, url, headers=headers, **kw)


class Connector:
    id: str = ""
    title: str = ""
    group: str = "generic"
    auth: str = "none"
    hosts: tuple[str, ...] = ()
    config_model: type[BaseModel] = NoConfig
    secret_kinds: tuple[str, ...] = ()        # required secrets
    optional_secrets: tuple[str, ...] = ()    # accepted, not required (e.g. a GitHub token)
    redirect_hosts: tuple[str, ...] = ()      # hosts a redirect may lead to (download servers)
    per_minute: float = 60.0
    redirect_host: str = "127.0.0.1"         # OAuth redirect: http://<this>:<port>/oauth/callback
    setup: str = ""
    verification: str = "mocked: tested against a local imitation of the service API, not the real service"

    # ------------------------------------------------------------------ configuration
    def allowed_hosts(self, config: dict[str, Any]) -> tuple[str, ...]:
        return self.hosts

    def oauth_config(self, config: dict[str, Any], secret: Callable[[str], Any]) -> OAuthConfig | None:
        return None

    def auth_headers(self, ctx: CallContext) -> dict[str, str]:
        if self.auth == "oauth2":
            return ctx.bearer()
        if self.auth == "token":
            token = ctx.secret("token")
            if not token:
                raise IntegrationError("auth_required", "no token saved")
            return {"Authorization": f"Bearer {token}"}
        return {}

    def missing(self, config: dict[str, Any], has_secret: Callable[[str], bool], connected: bool) -> str | None:
        """None when ready; otherwise what the owner still has to do."""
        for kind in self.secret_kinds:
            if not has_secret(kind):
                return f"save the {kind.replace('_', ' ')}"
        if self.auth == "oauth2" and not connected:
            return "connect the account"
        return None

    # ------------------------------------------------------------------ behaviour
    def actions(self) -> dict[str, Action]:
        return {}

    def health(self, ctx: CallContext) -> dict[str, Any]:
        return {"ok": True, "detail": "no check available"}

    def describe(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "group": self.group, "auth": self.auth, "setup": self.setup,
                "verification": self.verification, "secret_kinds": list(self.secret_kinds),
                "optional_secrets": list(self.optional_secrets),
                "config_schema": self.config_model.model_json_schema().get("properties", {}),
                "actions": [a.schema() for a in self.actions().values()]}


def preview_fields(**fields: Any) -> dict[str, Any]:
    """Uniform preview: only fields with a value; long text cut for the dialog (the full text is still sent)."""
    out = {}
    for key, value in fields.items():
        if value in (None, "", [], {}):
            continue
        if isinstance(value, str) and len(value) > 1500:
            value = value[:1500] + f"... ({len(value)} characters in total)"
        out[key] = value
    return out
