"""0.7.0 API: integrations (configuration, secrets, OAuth, health, webhooks).

Secrets: entered in the dashboard and passed straight to the OS credential store; never returned by any endpoint,
never logged, never written to the database or .env. Status endpoints report only which secret kinds are saved.
"""

from __future__ import annotations

import html
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .errors import AppError

ID = r"^[a-z][a-z0-9_]{1,39}$"

_STATUS = {"not_configured": 409, "disabled": 409, "auth_required": 409, "auth_expired": 409, "forbidden": 403,
           "not_found": 404, "bad_request": 422, "invalid_params": 422, "unknown_action": 404,
           "blocked_by_private_mode": 409, "credential_store_unavailable": 503, "too_large": 413,
           "rate_limited": 429, "rate_limited_local": 429, "host_not_allowed": 422}


class ConfigureBody(BaseModel):
    enabled: bool | None = None
    config: dict[str, Any] | None = None


class SecretBody(BaseModel):
    kind: str = Field(pattern=r"^[a-z][a-z0-9_:-]{1,60}$")
    value: str = Field(min_length=1, max_length=8192)


class TestCallBody(BaseModel):
    action: str = Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")
    params: dict[str, Any] = Field(default_factory=dict)


class HookBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)


def integration_error(exc: Any) -> AppError:
    return AppError(_STATUS.get(exc.code, 502), f"integration_{exc.code}", detail=(exc.detail or None))


def register_v7_routes(app: FastAPI, services: Any, rid: Any) -> None:
    from .integrations.errors import IntegrationError

    def manager(request: Request) -> Any:
        m = getattr(services(request).hub, "integrations", None)
        if m is None:
            raise AppError(404, "feature_disabled", detail="JARVIS_FEATURE_INTEGRATIONS is off")
        return m

    def port(request: Request) -> int:
        return int(services(request).settings.port)

    @app.get("/api/integrations")
    def integrations_list(request: Request) -> dict[str, Any]:
        m = manager(request)
        return {"integrations": m.statuses(), "credential_store": m.credentials.status(),
                "webhooks": m.list_hooks(), "private": bool(m.guard is not None and m.guard.private)}

    @app.put("/api/integrations/{cid}")
    def integrations_configure(cid: str, payload: ConfigureBody, request: Request) -> dict[str, Any]:
        try:
            return manager(request).configure(cid, enabled=payload.enabled, config=payload.config)
        except IntegrationError as exc:
            raise integration_error(exc) from None

    @app.post("/api/integrations/{cid}/secret")
    def integrations_secret(cid: str, payload: SecretBody, request: Request) -> dict[str, Any]:
        try:
            return manager(request).set_secret(cid, payload.kind, payload.value)
        except IntegrationError as exc:
            raise integration_error(exc) from None

    @app.delete("/api/integrations/{cid}/secrets")
    def integrations_disconnect(cid: str, request: Request) -> dict[str, Any]:
        try:
            return manager(request).clear_secrets(cid)
        except IntegrationError as exc:
            raise integration_error(exc) from None

    @app.post("/api/integrations/{cid}/connect")
    def integrations_connect(cid: str, request: Request) -> dict[str, Any]:
        m = manager(request)
        try:
            connector = m.get(cid)
            redirect = f"http://{connector.redirect_host}:{port(request)}/oauth/callback"
            url = m.oauth_start(cid, redirect)
        except IntegrationError as exc:
            raise integration_error(exc) from None
        return {"authorize_url": url, "redirect_uri": redirect,
                "note": "Opens the provider's own sign-in page; JARVIS never sees your password."}

    @app.post("/api/integrations/{cid}/health")
    def integrations_health(cid: str, request: Request) -> dict[str, Any]:
        try:
            return manager(request).health(cid)
        except IntegrationError as exc:
            raise integration_error(exc) from None

    @app.post("/api/integrations/{cid}/preview")
    def integrations_preview(cid: str, payload: TestCallBody, request: Request) -> dict[str, Any]:
        """What an action would send (nothing is sent). The dashboard uses it to explain actions."""
        try:
            return manager(request).preview(cid, payload.action, payload.params)
        except IntegrationError as exc:
            raise integration_error(exc) from None

    # ------------------------------------------------------------------ OAuth redirect target (no session)
    @app.get("/oauth/callback", response_class=HTMLResponse)
    def oauth_callback(request: Request, state: str = "", code: str | None = None,
                       error: str | None = None) -> HTMLResponse:
        m = manager(request)
        try:
            cid = m.oauth_complete(state[:200], (code or "")[:4096] or None, (error or "")[:100] or None)
            title, body, status = "Connected", f"{html.escape(m.get(cid).title)} is connected. You can close this tab.", 200
        except IntegrationError as exc:
            title, body, status = "Not connected", html.escape(f"The connection was not completed ({exc.code}). "
                                                                "Start again from JARVIS > Integrations."), 400
        page = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>JARVIS - {title}</title></head>"
                f"<body><h1>{title}</h1><p>{body}</p></body></html>")
        return HTMLResponse(page, status_code=status, headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------------ inbound webhooks
    @app.post("/api/webhooks")
    def webhooks_create(payload: HookBody, request: Request) -> dict[str, Any]:
        try:
            hook = manager(request).create_hook(payload.name)
        except IntegrationError as exc:
            raise integration_error(exc) from None
        hook["url"] = f"http://127.0.0.1:{port(request)}{hook['path']}"
        return hook

    @app.delete("/api/webhooks/{hook_id}")
    def webhooks_delete(hook_id: str, request: Request) -> dict[str, Any]:
        if not manager(request).delete_hook(hook_id[:40]):
            raise AppError(404, "not_found")
        return {"deleted": hook_id}

    @app.get("/api/webhooks/events")
    def webhooks_events(request: Request, limit: int = 50) -> dict[str, Any]:
        return {"events": manager(request).events(max(1, min(limit, 200)))}

    @app.post("/hooks/{hook_id}/{token}")
    async def webhook_receive(hook_id: str, token: str, request: Request) -> dict[str, Any]:
        m = manager(request)
        body = await request.body()
        headers = {k.lower(): v for k, v in request.headers.items()}
        try:
            event_id = m.receive(hook_id[:40], token[:200], headers, body)
        except IntegrationError as exc:
            # same answer for unknown hook and wrong token: nothing to probe
            code = "not_found" if exc.code in ("not_found", "forbidden") and "signature" not in exc.detail else exc.code
            raise AppError(_STATUS.get(code, 400), f"webhook_{code}") from None
        return {"received": True, "event": event_id}
