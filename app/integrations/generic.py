"""Generic REST APIs and outbound webhooks (0.7.0).

REST: the owner configures named APIs (base URL, authentication, allowed methods and path prefixes). The model can
only pick one of those names and a relative path under an allowed prefix - never a free URL. Reads (GET) use
INTEGRATION_READ; anything else is a write that always asks, with the exact method, URL and body in the preview.
Secrets per API (token / key / password) live in the credential store under `api:<name>`.

Outbound webhooks: named target URLs configured by the owner; `send` posts a JSON payload, optionally signed
(HMAC-SHA256 in X-JARVIS-Signature) with a secret saved as `hook:<name>`. Always asks.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import urllib.parse
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .base import Action, CallContext, Connector, Params, preview_fields
from .errors import IntegrationError

NAME = r"^[a-z0-9][a-z0-9_-]{0,39}$"


class ApiDef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=NAME)
    base_url: str = Field(max_length=300)
    auth: Literal["none", "bearer", "header", "query", "basic"] = "none"
    auth_name: str = Field(default="", max_length=60)   # header or query parameter name for "header"/"query"
    username: str = Field(default="", max_length=120)    # for "basic" (password is the secret)
    methods: list[Literal["GET", "POST", "PUT", "PATCH", "DELETE"]] = Field(default_factory=lambda: ["GET"])
    path_prefixes: list[str] = Field(default_factory=lambda: ["/"])
    rate_per_minute: float = Field(default=30, ge=1, le=600)

    @field_validator("base_url")
    @classmethod
    def _url(cls, value: str) -> str:
        parts = urllib.parse.urlsplit(value)
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.query:
            raise ValueError("https://host/path without credentials or query")
        return value.rstrip("/")


class RestConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    apis: list[ApiDef] = Field(default_factory=list, max_length=20)


def _safe_path(path: str, prefixes: list[str]) -> str:
    if not path.startswith("/"):
        path = "/" + path
    if "://" in path or "\\" in path or ".." in path.split("?")[0].split("/") or "#" in path or "@" in path:
        raise IntegrationError("host_not_allowed", "relative paths under the API only")
    clean = path.split("?", 1)[0]
    if not any(clean == p.rstrip("/") or clean.startswith(p if p.endswith("/") else p + "/") or p == "/"
               for p in prefixes):
        raise IntegrationError("host_not_allowed", "path not allowed for this API")
    return path


class RestGet(Params):
    api: str = Field(pattern=NAME)
    path: str = Field(min_length=1, max_length=500)
    query: dict[str, str | int | float | bool] = Field(default_factory=dict)


class RestSend(Params):
    api: str = Field(pattern=NAME)
    method: Literal["POST", "PUT", "PATCH", "DELETE"]
    path: str = Field(min_length=1, max_length=500)
    body: Any = None
    query: dict[str, str | int | float | bool] = Field(default_factory=dict)


class RestConnector(Connector):
    id = "rest"
    title = "REST APIs"
    group = "automation"
    auth = "per_api"
    config_model = RestConfig
    setup = "Add each API with its base URL, authentication and the methods and paths JARVIS may use."

    def _api(self, config: dict[str, Any], name: str) -> ApiDef:
        for api in RestConfig.model_validate(config).apis:
            if api.name == name:
                return api
        raise IntegrationError("not_configured", f"no API named {name!r}")

    def allowed_hosts(self, config: dict[str, Any]) -> tuple[str, ...]:
        return tuple(sorted({urllib.parse.urlsplit(a.base_url).hostname or "" for a in
                             RestConfig.model_validate(config).apis}))

    def missing(self, config: dict[str, Any], has_secret: Any, connected: bool) -> str | None:
        apis = RestConfig.model_validate(config).apis
        if not apis:
            return "add an API"
        for api in apis:
            if api.auth != "none" and not has_secret(f"api:{api.name}"):
                return f"save the secret for {api.name}"
        return None

    def auth_headers(self, ctx: CallContext) -> dict[str, str]:
        return {}

    def _request(self, ctx: CallContext, api: ApiDef, method: str, path: str, query: dict[str, Any],
                 body: Any = None) -> dict[str, Any]:
        if method not in api.methods:
            raise IntegrationError("forbidden", f"{method} is not allowed for {api.name}")
        path = _safe_path(path, api.path_prefixes)
        headers: dict[str, str] = {}
        params = dict(query)
        secret = ctx.secret(f"api:{api.name}") if api.auth != "none" else None
        if api.auth != "none" and not secret:
            raise IntegrationError("auth_required", f"no secret saved for {api.name}")
        if api.auth == "bearer":
            headers["Authorization"] = f"Bearer {secret}"
        elif api.auth == "header":
            headers[api.auth_name or "X-API-Key"] = str(secret)
        elif api.auth == "query":
            params[api.auth_name or "api_key"] = str(secret)
        elif api.auth == "basic":
            headers["Authorization"] = "Basic " + base64.b64encode(f"{api.username}:{secret}".encode()).decode()
        ctx.client.per_minute = api.rate_per_minute
        resp = ctx.client.request(method, api.base_url + path, params=params or None,
                                  json_body=body if method != "GET" else None, headers=headers,
                                  idempotency_key=ctx.idempotency_key if method != "GET" else None,
                                  secrets=[str(secret)] if secret else None)
        content_type = resp.headers.get("content-type", "")
        data: Any = resp.json() if "json" in content_type else resp.text()[:20000]
        return {"status": resp.status, "data": data}

    def actions(self) -> dict[str, Action]:
        def get(ctx: CallContext, p: RestGet) -> dict[str, Any]:
            return self._request(ctx, self._api(ctx.config, p.api), "GET", p.path, p.query)

        def send(ctx: CallContext, p: RestSend) -> dict[str, Any]:
            return self._request(ctx, self._api(ctx.config, p.api), p.method, p.path, p.query, p.body)

        def preview(p: RestSend) -> dict[str, Any]:
            return preview_fields(request=f"{p.method} <{p.api}>{p.path}", query=p.query,
                                  body=json.dumps(p.body, ensure_ascii=False, indent=1) if p.body is not None else None)

        return {"get": Action("get", "GET a path of a configured API", "read", RestGet, get),
                "send": Action("send", "POST/PUT/PATCH/DELETE on a configured API (asks first)", "write", RestSend,
                               send, preview)}

    def health(self, ctx: CallContext) -> dict[str, Any]:
        apis = RestConfig.model_validate(ctx.config).apis
        return {"ok": bool(apis), "detail": f"{len(apis)} APIs configured (each is checked when used)"}


class HookDef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=NAME)
    url: str = Field(max_length=500)
    signed: bool = False

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        parts = urllib.parse.urlsplit(value)
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username:
            raise ValueError("http(s) URL without credentials")
        return value


class WebhookConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outbound: list[HookDef] = Field(default_factory=list, max_length=30)


class HookSend(Params):
    hook: str = Field(pattern=NAME)
    payload: dict[str, Any]


class WebhookConnector(Connector):
    id = "webhooks"
    title = "Webhooks"
    group = "automation"
    auth = "none"
    config_model = WebhookConfig
    setup = "Outbound: name + URL of each target. Inbound: create a webhook below; only senders on this computer " \
            "(for example a local n8n) can reach JARVIS."

    def _hook(self, config: dict[str, Any], name: str) -> HookDef:
        for hook in WebhookConfig.model_validate(config).outbound:
            if hook.name == name:
                return hook
        raise IntegrationError("not_configured", f"no outbound webhook named {name!r}")

    def allowed_hosts(self, config: dict[str, Any]) -> tuple[str, ...]:
        return tuple(sorted({urllib.parse.urlsplit(h.url).hostname or "" for h in
                             WebhookConfig.model_validate(config).outbound}))

    def missing(self, config: dict[str, Any], has_secret: Any, connected: bool) -> str | None:
        for hook in WebhookConfig.model_validate(config).outbound:
            if hook.signed and not has_secret(f"hook:{hook.name}"):
                return f"save the signing secret for {hook.name}"
        return None

    def actions(self) -> dict[str, Action]:
        def send(ctx: CallContext, p: HookSend) -> dict[str, Any]:
            hook = self._hook(ctx.config, p.hook)
            body = json.dumps(p.payload, ensure_ascii=False).encode("utf-8")
            headers = {"Content-Type": "application/json"}
            if hook.signed:
                secret = str(ctx.secret(f"hook:{hook.name}") or "")
                headers["X-JARVIS-Signature"] = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
            resp = ctx.client.request("POST", hook.url, data=body, headers=headers,
                                      idempotency_key=ctx.idempotency_key)
            return {"status": resp.status, "answer": resp.text()[:2000]}

        def preview(p: HookSend) -> dict[str, Any]:
            return preview_fields(target=f"webhook <{p.hook}>",
                                  payload=json.dumps(p.payload, ensure_ascii=False, indent=1))

        return {"send": Action("send", "POST a JSON payload to a configured webhook (asks first)", "send", HookSend,
                               send, preview, untrusted=True)}


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", value.lower()).strip("-")[:40] or "item"
