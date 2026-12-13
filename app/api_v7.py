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


# ---------------------------------------------------------------------------------------------- MCP servers, plugins
class ServerBody(BaseModel):
    id: str
    name: str
    transport: str = "stdio"
    command: str = ""
    args: list[str] = Field(default_factory=list)
    url: str = ""
    env_secrets: list[str] = Field(default_factory=list)
    network: str = "allowed"
    timeout_s: float = 60


class ServerUpdate(BaseModel):
    enabled: bool | None = None
    network: str | None = None
    timeout_s: float | None = None


class EnvSecretBody(BaseModel):
    name: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,63}$")
    value: str = Field(min_length=1, max_length=8192)


class ApproveBody(BaseModel):
    confirm_each_call: bool = True


class PluginPath(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    upgrade: bool = False


_EXT_STATUS = {"not_found": 404, "conflict": 409, "disabled": 409, "invalid_config": 422, "invalid_plugin": 422,
               "blocked_by_private_mode": 409, "plugin_modified": 409, "unknown_tool": 404, "not_approved": 403,
               "changed_since_approval": 409, "invalid_arguments": 422}


def register_v7_external_routes(app: FastAPI, services: Any) -> None:
    from pathlib import Path

    from .extensions.manager import ExternalError

    def ext(request: Request) -> Any:
        m = getattr(services(request).hub, "external", None)
        if m is None:
            raise AppError(404, "feature_disabled", detail="JARVIS_FEATURE_EXTERNAL_TOOLS is off")
        return m

    def fail(exc: ExternalError) -> AppError:
        return AppError(_EXT_STATUS.get(exc.code, 502), f"external_{exc.code}", detail=exc.detail or None)

    @app.get("/api/external")
    def external_status(request: Request) -> dict[str, Any]:
        from .extensions.manager import network_sandbox

        m = ext(request)
        return {"servers": m.statuses(), "plugins": m.plugins(), "network_sandbox": network_sandbox() is not None,
                "private": bool(m.guard is not None and m.guard.private)}

    @app.post("/api/external/servers")
    def external_add(payload: ServerBody, request: Request) -> dict[str, Any]:
        try:
            return ext(request).add_server(payload.model_dump())
        except ExternalError as exc:
            raise fail(exc) from None

    @app.put("/api/external/servers/{sid}")
    def external_update(sid: str, payload: ServerUpdate, request: Request) -> dict[str, Any]:
        try:
            return ext(request).update_server(sid, enabled=payload.enabled, network=payload.network,
                                              timeout_s=payload.timeout_s)
        except ExternalError as exc:
            raise fail(exc) from None

    @app.delete("/api/external/servers/{sid}")
    def external_remove(sid: str, request: Request) -> dict[str, Any]:
        try:
            ext(request).remove_server(sid)
        except ExternalError as exc:
            raise fail(exc) from None
        return {"removed": sid}

    @app.post("/api/external/servers/{sid}/secret")
    def external_secret(sid: str, payload: EnvSecretBody, request: Request) -> dict[str, Any]:
        try:
            return ext(request).set_env_secret(sid, payload.name, payload.value)
        except ExternalError as exc:
            raise fail(exc) from None

    @app.post("/api/external/servers/{sid}/discover")
    def external_discover(sid: str, request: Request) -> dict[str, Any]:
        try:
            return ext(request).discover(sid)
        except ExternalError as exc:
            raise fail(exc) from None

    @app.post("/api/external/servers/{sid}/stop")
    def external_stop(sid: str, request: Request) -> dict[str, Any]:
        return {"stopped": ext(request).stop(sid)}

    @app.put("/api/external/servers/{sid}/tools/{tool}")
    def external_approve(sid: str, tool: str, payload: ApproveBody, request: Request) -> dict[str, Any]:
        try:
            return ext(request).approve_tool(sid, tool, confirm=payload.confirm_each_call)
        except ExternalError as exc:
            raise fail(exc) from None

    @app.delete("/api/external/servers/{sid}/tools/{tool}")
    def external_revoke(sid: str, tool: str, request: Request) -> dict[str, Any]:
        try:
            return ext(request).revoke_tool(sid, tool)
        except ExternalError as exc:
            raise fail(exc) from None

    @app.post("/api/plugins/discover")
    def plugins_discover(payload: PluginPath, request: Request) -> dict[str, Any]:
        try:
            return {"candidates": ext(request).candidates(Path(payload.path).expanduser())}
        except ExternalError as exc:
            raise fail(exc) from None

    @app.post("/api/plugins/install")
    def plugins_install(payload: PluginPath, request: Request) -> dict[str, Any]:
        try:
            return ext(request).install_plugin(Path(payload.path).expanduser(), upgrade=payload.upgrade)
        except ExternalError as exc:
            raise fail(exc) from None

    @app.post("/api/plugins/{pid}/activate")
    def plugins_activate(pid: str, request: Request) -> dict[str, Any]:
        try:
            return ext(request).activate_plugin(pid)
        except ExternalError as exc:
            raise fail(exc) from None

    @app.post("/api/plugins/{pid}/deactivate")
    def plugins_deactivate(pid: str, request: Request) -> dict[str, Any]:
        try:
            return ext(request).deactivate_plugin(pid)
        except ExternalError as exc:
            raise fail(exc) from None

    @app.delete("/api/plugins/{pid}")
    def plugins_remove(pid: str, request: Request) -> dict[str, Any]:
        try:
            ext(request).remove_plugin(pid)
        except ExternalError as exc:
            raise fail(exc) from None
        return {"removed": pid}


# ---------------------------------------------------------------------------------------------- workflows
class WorkflowBody(BaseModel):
    definition: dict[str, Any]
    enabled: bool = True


class EnabledBody(BaseModel):
    enabled: bool


class DecisionBody(BaseModel):
    approve: bool


class ResolveBody(BaseModel):
    action: str = Field(pattern=r"^(retry|skip|cancel)$")


_WF_STATUS = {"not_found": 404, "invalid_workflow": 422, "already_running": 409, "rate_limited": 429,
              "disabled": 409, "not_waiting": 409, "invalid_action": 422}


def register_v7_workflow_routes(app: FastAPI, services: Any) -> None:
    from .workflows.engine import WorkflowError

    def engine(request: Request) -> Any:
        e = getattr(services(request).hub, "workflows", None)
        if e is None:
            raise AppError(404, "feature_disabled", detail="JARVIS_FEATURE_WORKFLOWS is off")
        return e

    def fail(exc: WorkflowError) -> AppError:
        return AppError(_WF_STATUS.get(exc.code, 400), f"workflow_{exc.code}", detail=exc.detail or None)

    @app.get("/api/workflows")
    def workflows_list(request: Request) -> dict[str, Any]:
        e = engine(request)
        return {"workflows": e.workflows(), "active_runs": e.runs(active_only=True)}

    @app.post("/api/workflows")
    def workflows_create(payload: WorkflowBody, request: Request) -> dict[str, Any]:
        try:
            return engine(request).save(payload.definition, enabled=payload.enabled)
        except WorkflowError as exc:
            raise fail(exc) from None

    @app.put("/api/workflows/{wid}")
    def workflows_update(wid: str, payload: WorkflowBody, request: Request) -> dict[str, Any]:
        try:
            return engine(request).save(payload.definition, workflow_id=wid, enabled=payload.enabled)
        except WorkflowError as exc:
            raise fail(exc) from None

    @app.put("/api/workflows/{wid}/enabled")
    def workflows_enable(wid: str, payload: EnabledBody, request: Request) -> dict[str, Any]:
        try:
            return engine(request).set_enabled(wid, payload.enabled)
        except WorkflowError as exc:
            raise fail(exc) from None

    @app.delete("/api/workflows/{wid}")
    def workflows_delete(wid: str, request: Request) -> dict[str, Any]:
        try:
            engine(request).delete(wid)
        except WorkflowError as exc:
            raise fail(exc) from None
        return {"deleted": wid}

    @app.post("/api/workflows/{wid}/run")
    def workflows_run(wid: str, request: Request) -> dict[str, Any]:
        try:
            run_id = engine(request).start(wid, trigger="manual")
        except WorkflowError as exc:
            raise fail(exc) from None
        return {"run_id": run_id}

    @app.get("/api/workflow-runs")
    def runs_list(request: Request, limit: int = 30, workflow_id: str | None = None) -> dict[str, Any]:
        return {"runs": engine(request).runs(workflow_id=workflow_id, limit=max(1, min(limit, 200)))}

    @app.get("/api/workflow-runs/{rid}")
    def runs_get(rid: str, request: Request) -> dict[str, Any]:
        try:
            return engine(request).run(rid)
        except WorkflowError as exc:
            raise fail(exc) from None

    @app.post("/api/workflow-runs/{rid}/cancel")
    def runs_cancel(rid: str, request: Request) -> dict[str, Any]:
        try:
            return engine(request).cancel_run(rid)
        except WorkflowError as exc:
            raise fail(exc) from None

    @app.post("/api/workflow-runs/{rid}/tasks/{tid}/decision")
    def runs_decide(rid: str, tid: str, payload: DecisionBody, request: Request) -> dict[str, Any]:
        try:
            return engine(request).decide(rid, tid, payload.approve)
        except WorkflowError as exc:
            raise fail(exc) from None

    @app.post("/api/workflow-runs/{rid}/tasks/{tid}/resolve")
    def runs_resolve(rid: str, tid: str, payload: ResolveBody, request: Request) -> dict[str, Any]:
        try:
            return engine(request).resolve(rid, tid, payload.action)
        except WorkflowError as exc:
            raise fail(exc) from None
