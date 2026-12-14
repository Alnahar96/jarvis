"""FastAPI application: API boundary, static UI, error handling."""

from __future__ import annotations

import asyncio

import json
import logging
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Header, Path as PathParam, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .approvals import ApprovalService
from .audit import AuditLog, install_log_redaction, register_secret
from .budget import DailyBudget, RateLimiter, RateLimitExceeded, UsageTracker
from .config import Settings, get_settings
from .db import Database
from .errors import AppError, error_payload
from .hub import build_hub
from .memory.service import MemoryService
from .memory.store import MemoryRefused
from .orchestrator import Orchestrator, ProviderFailure
from .providers import describe
from .providers.base import Provider, ProviderError
from .providers.http import Transport
from .providers.manager import ProviderManager, ProviderSelectionError
from .schemas import ApprovalDecisionRequest, ChatRequest, VoiceSettingsPatch
from .security import COOKIE_NAME, LocalAuth, install_security_middleware
from .sessions import (
    add_message,
    create_session,
    delete_session,
    list_messages,
    load_history,
    session_exists,
)
from .settings_store import SettingsStore
from .tools import build_default_registry
from .tools.notes import fetch_notes
from .tools.registry import ToolRegistry
from .tools.tasks import fetch_tasks
from .voice.service import VoiceService
from .util import (
    APPROVAL_ID_PATTERN,
    IDEMPOTENCY_KEY_PATTERN,
    SESSION_ID_PATTERN,
    Clock,
    canonical_json,
    iso,
    sha256_hex,
    utc_now,
)

log = logging.getLogger("jarvis")
STATIC_DIR = Path(__file__).resolve().parent / "static"
_IDEMPOTENCY_RE = re.compile(IDEMPOTENCY_KEY_PATTERN)

SessionId = Annotated[str, PathParam(pattern=SESSION_ID_PATTERN)]
ApprovalId = Annotated[str, PathParam(pattern=APPROVAL_ID_PATTERN)]


class ProviderSelectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["fake", "gemini", "openai", "ollama"]
    model: str | None = Field(default=None, max_length=80, pattern=r"^[A-Za-z0-9._:\-/]+$")


class ProviderCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["fake", "gemini", "openai", "ollama"]


MemoryCategory = Literal["conversation", "preference", "semantic", "episodic", "project", "task"]
MemoryId = Annotated[int, PathParam(ge=1, le=2_147_483_647)]


class MemoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=1000)
    category: Literal["preference", "semantic", "episodic", "project", "task"] = "semantic"
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    allow_external: bool | None = None
    consent: bool = False


class MemoryPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str | None = Field(default=None, min_length=1, max_length=1000)
    category: MemoryCategory | None = None
    importance: float | None = Field(default=None, ge=0.0, le=1.0)
    allow_external: bool | None = None
    consent: bool = False


class MemoryShare(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allow_external: bool


class SettingsPatch(BaseModel):
    """Runtime preferences the UI may change. Safety limits and secrets are env-only."""

    model_config = ConfigDict(extra="forbid")
    reply_language: Literal["auto", "ar", "de", "en"] | None = None
    ui_language: Literal["en", "de", "ar"] | None = None


@dataclass
class Services:
    settings: Settings
    db: Database
    auth: LocalAuth
    registry: ToolRegistry
    providers: ProviderManager
    store: SettingsStore
    audit: AuditLog
    approvals: ApprovalService
    budget: DailyBudget
    usage: UsageTracker
    rate_limiter: RateLimiter
    orchestrator: Orchestrator
    voice: VoiceService
    memory: MemoryService
    clock: Clock
    hub: Any = None  # 0.3 ServiceHub

    @property
    def provider(self) -> Provider:
        return self.providers.active()


def _services(request: Request) -> Services:
    return request.app.state.services


def _rid(request: Request) -> str:
    return getattr(request.state, "request_id", None) or "req_unknown"


def _run_slot(s: Any, run_id: str) -> Any:
    """0.6: a task may start only when the operating mode allows another one (backpressure, not a pile-up).
    A task that waited too long is refused as busy and marked failed - it never ran anything."""
    import contextlib

    from .resources import Busy

    @contextlib.asynccontextmanager
    async def slot():  # type: ignore[no-untyped-def]
        try:
            async with s.hub.resources.slot():
                yield
        except Busy as busy:
            s.hub.runs.transition(run_id, "failed", error_code="busy", strict=False)
            raise AppError(503, "busy", detail=f"{busy.running} task(s) running; this mode allows "
                                               f"{busy.capacity} at a time") from None

    return slot()


def create_app(
    settings: Settings | None = None,
    *,
    provider: Provider | None = None,
    registry: ToolRegistry | None = None,
    clock: Clock | None = None,
    transport: Transport | None = None,
    whisper_factory: Any | None = None,
    tray_factory: Any | None = None,
    hotkey_backend: Any | None = None,
    desktop_backend: Any | None = None,
    browser_factory: Any | None = None,
    search_transport: Any | None = None,
    capture_backend: Any | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    clock = clock or utc_now
    install_log_redaction()
    for name in ("gemini", "openai"):
        register_secret(settings.api_key(name))

    db = Database(settings.resolved_db_path)
    db.migrate()
    registry = registry or build_default_registry()
    store = SettingsStore(db, clock)
    providers = ProviderManager(settings, store, transport=transport, override=provider)
    audit = AuditLog(db, clock)
    approvals = ApprovalService(db, registry, settings, audit, clock)
    budget = DailyBudget(db, settings, clock)
    usage = UsageTracker(db, settings, budget, clock)
    auth = LocalAuth(settings.port)
    memory = MemoryService(db, settings, clock)
    retention = memory.apply_retention()  # no background jobs: retention runs at startup and on demand
    if any(retention.values()):
        audit.record(event_type="retention_applied", status="ok", item_count=sum(retention.values()))
    hub = build_hub(settings, db, clock, providers=providers, budget=budget, usage=usage, audit=audit,
                    desktop_backend=desktop_backend, browser_factory=browser_factory,
                    search_transport=search_transport, capture_backend=capture_backend)
    approvals.hub = hub
    # 0.5: operations a crash interrupted are reconciled against the disk before anything else runs
    hub.recover_operations(lambda tool: bool(registry.get(tool) is not None and registry.get(tool).transactional))
    services = Services(
        settings=settings, db=db, auth=auth, registry=registry, providers=providers, store=store,
        audit=audit, approvals=approvals, budget=budget, usage=usage,
        rate_limiter=RateLimiter(settings.rate_limit_per_minute),
        orchestrator=Orchestrator(
            settings=settings, db=db, registry=registry, providers=providers, audit=audit,
            approvals=approvals, budget=budget, usage=usage, clock=clock, memory=memory, hub=hub,
        ),
        memory=memory,
        voice=VoiceService(settings, store, providers, budget, usage, audit, whisper_factory=whisper_factory),
        clock=clock,
        hub=hub,
    )

    from contextlib import asynccontextmanager

    # 0.6: operating modes. Applied before anything runs; never touches permissions or approvals.
    import time as _time

    from .modes import ModeManager

    services.voice.privacy = hub.privacy
    hub.vision.store = store
    hub.modes = ModeManager(settings, store, hub, audit=audit, providers=providers, voice=services.voice,
                            clock=_time.time)
    hub.resources.idle_checks["speech recognition"] = services.voice.unload_if_idle
    hub.modes.apply()
    from .desktop.shell import DesktopShell

    hub.extras["shell"] = DesktopShell(settings, hub, services.voice, store, tray_factory=tray_factory,
                                       hotkey_backend=hotkey_backend)
    # 0.7.0: workflow engine (persistent queue; resumes after a restart; started with the server)
    loop_ref: dict[str, Any] = {}
    if settings.feature_workflows:
        from .workflows.agent_runner import make_agent_runner
        from .workflows.engine import WorkflowEngine

        hub.workflows = WorkflowEngine(
            db=db, registry=registry, hub=hub, settings=settings, audit=audit,
            agent_runner=make_agent_runner(services, loop_ref), capacity=hub.resources.parallel_capacity,
            hidden_tools=services.orchestrator._hidden_tools, clock=clock)
        hub.stop.add_hook("workflows", hub.workflows.emergency_stop)
        if hub.integrations is not None:
            hub.integrations.hook_listeners.append(hub.workflows.on_webhook)

    @asynccontextmanager
    async def lifespan(_: FastAPI):  # type: ignore[no-untyped-def]
        # 0.4: re-indexing folders the owner marked "watch" (off when interval is 0)
        # 0.6: the resource sampler (interval from the operating mode; no thread work when it is 0)
        watcher = hub.extras.get("watcher")
        if watcher is not None:
            watcher.start()
        hub.resources.start()
        shell = hub.extras["shell"]
        shell.start(asyncio.get_running_loop())  # 0.6: optional tray + global hotkeys (Windows)
        loop_ref["loop"] = asyncio.get_running_loop()
        if hub.workflows is not None:
            hub.workflows.start_background()
        try:
            yield
        finally:
            loop_ref.pop("loop", None)
            if hub.workflows is not None:
                hub.workflows.shutdown()
            shell.stop()
            hub.resources.stop()
            if watcher is not None:
                watcher.stop()
            if hub.browser is not None:
                hub.browser.close()
            if hub.external is not None:  # 0.7.0: no MCP server outlives JARVIS
                hub.external.stop_all("shutdown")

    app = FastAPI(title="JARVIS", version=__version__, docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.services = services
    index_template = (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    # ---------------------------------------------------------------- errors
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        extra = {"detail": exc.detail} if exc.detail else {}
        return JSONResponse(error_payload(exc.code, _rid(request), **extra), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Report field locations and error types only - never echo the submitted values.
        fields = [{"loc": [str(part) for part in err.get("loc", ())], "type": err.get("type")}
                  for err in exc.errors()]
        return JSONResponse(error_payload("invalid_input", _rid(request), fields=fields), status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "invalid_input")
        return JSONResponse(error_payload(code, _rid(request)), status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error in %s %s", request.method, request.url.path)
        from .crash import write_report

        route = request.scope.get("route")
        where = f"http {request.method} {getattr(route, 'path', request.url.path)}"  # template, never the query
        report = write_report(type(exc), exc, exc.__traceback__, where=where, settings=settings)
        payload = error_payload("internal_error", _rid(request))
        if report is not None:
            payload["error"]["detail"] = f"crash report {report.name} (data/crash, secrets removed)"
        return JSONResponse(payload, status_code=500)

    install_security_middleware(app, auth, upload_limit=settings.upload_max_mb * 1024 * 1024)

    # ---------------------------------------------------------------- UI
    @app.get("/", include_in_schema=False)
    def index() -> HTMLResponse:
        html = index_template.replace("{{CSRF_TOKEN}}", auth.csrf_token)
        response = HTMLResponse(html, headers={"Cache-Control": "no-store"})
        response.set_cookie(COOKIE_NAME, auth.session_token, httponly=True, samesite="strict", path="/")
        return response

    setup_template = (STATIC_DIR / "setup.html").read_text(encoding="utf-8")

    quick_template = (STATIC_DIR / "quick.html").read_text(encoding="utf-8")

    @app.get("/quick", include_in_schema=False)
    def quick_page() -> HTMLResponse:
        """0.6: compact window (tray / Ctrl+Alt+J): mode, microphone mute, one command, STOP."""
        html = quick_template.replace("{{CSRF_TOKEN}}", auth.csrf_token)
        response = HTMLResponse(html, headers={"Cache-Control": "no-store"})
        response.set_cookie(COOKIE_NAME, auth.session_token, httponly=True, samesite="strict", path="/")
        return response

    @app.get("/setup", include_in_schema=False)
    def setup_page() -> HTMLResponse:
        """0.5: first-run wizard (same session and CSRF protection as the main UI)."""
        html = setup_template.replace("{{CSRF_TOKEN}}", auth.csrf_token)
        response = HTMLResponse(html, headers={"Cache-Control": "no-store"})
        response.set_cookie(COOKIE_NAME, auth.session_token, httponly=True, samesite="strict", path="/")
        return response

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    # ---------------------------------------------------------------- health
    @app.get("/health")
    def health() -> JSONResponse:
        ok = db.ping()
        active = providers.active()
        body = {
            "status": "ok" if ok else "degraded",
            "version": __version__,
            "mode": active.kind,
            "provider": describe(active),
            "timezone": settings.timezone,
            "schema_version": db.schema_version() if ok else None,
        }
        return JSONResponse(body, status_code=200 if ok else 503)

    # ---------------------------------------------------------------- chat
    @app.post("/api/chat")
    async def chat(
        payload: ChatRequest,
        request: Request,
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> JSONResponse:
        s = _services(request)
        rid = _rid(request)
        _rate_limit(s, rid)
        if len(payload.message) > s.settings.max_message_chars:
            raise AppError(422, "message_too_long")
        if idempotency_key is not None and not _IDEMPOTENCY_RE.fullmatch(idempotency_key):
            raise AppError(422, "invalid_input")

        request_hash = sha256_hex(canonical_json({
            "m": payload.message, "s": payload.session_id, "u": payload.untrusted_input,
        }))
        chat_key = f"chat:{idempotency_key}" if idempotency_key else None
        if chat_key is not None:
            with s.db.read() as conn:
                cached = conn.execute(
                    "SELECT request_hash, result FROM idempotency_keys WHERE key = ?", (chat_key,)
                ).fetchone()
            if cached is not None:
                if cached["request_hash"] != request_hash:
                    raise AppError(409, "idempotency_conflict")
                return JSONResponse(json.loads(cached["result"]), headers={"Idempotent-Replay": "true"})

        with s.db.transaction() as conn:
            session_id = payload.session_id
            if session_id is None:
                session_id = create_session(conn, s.clock)
            elif not session_exists(conn, session_id):
                raise AppError(404, "session_not_found")
            add_message(conn, session_id=session_id, role="user", content=payload.message,
                        source="voice" if payload.input_mode == "voice" else "user", request_id=rid, clock=s.clock)
        if payload.input_mode == "voice":
            engine = payload.stt_engine or "browser"
            s.audit.record(event_type="voice_input", status="ok", request_id=rid, tool=engine,
                           external=engine in ("browser", "gemini"))

        history = load_history(s.db, session_id, s.settings.history_messages, s.settings.history_max_chars)
        reply_language = payload.language if payload.language not in (None, "auto") else \
            s.store.get("reply_language", "auto")
        runs = s.hub.runs
        run_id = "run_" + secrets.token_hex(8)
        runs.create(run_id, session_id=session_id, request_id=rid, goal=payload.message, input_mode=payload.input_mode,
                    language=None if reply_language in (None, "auto") else reply_language)
        token = s.hub.stop.token(run_id)
        try:
            async with _run_slot(s, run_id):
                with s.hub.workers.driving(run_id):
                    outcome = await s.orchestrator.run_turn(
                        session_id=session_id, request_id=rid, user_message=payload.message,
                        history=history, idempotency_key=idempotency_key,
                        reply_language=None if reply_language in (None, "auto") else reply_language,
                        run_id=run_id, cancel=token, untrusted_input=payload.untrusted_input,
                    )
        except ProviderFailure as failure:
            runs.transition(run_id, "failed", error_code=failure.code, strict=False)
            s.orchestrator.store_report(run_id, None)
            raise AppError(failure.http_status, failure.code) from None
        except Exception:
            runs.transition(run_id, "failed", error_code="internal_error", strict=False)
            raise
        finally:
            s.hub.stop.release(run_id)
            s.hub.desktop.end(run_id)
        run_state = s.orchestrator.finalize(run_id, outcome, token)

        active = s.providers.active()
        source = active.name if outcome.reply_source == "provider" else "system"
        body: dict[str, Any] = {
            "session_id": session_id,
            "request_id": rid,
            "reply": outcome.reply,
            "reply_source": outcome.reply_source,
            "provider": describe(active),
            "actions": [action.public() for action in outcome.actions],
            "partial": outcome.partial,
            "error_code": outcome.error_code,
            "agents": outcome.agents,
            "route": outcome.route,
            "memories_used": outcome.memories_used,
            "run_id": run_id,
            "run_state": run_state,
            "awaiting_approval": outcome.awaiting,
            "paused": outcome.paused,
        }
        with s.db.transaction() as conn:
            if session_exists(conn, session_id):
                add_message(conn, session_id=session_id, role="assistant", content=outcome.reply,
                            source=source, request_id=rid, clock=s.clock)
            if chat_key is not None:
                conn.execute(
                    "INSERT OR IGNORE INTO idempotency_keys (key, request_hash, result, created_at)"
                    " VALUES (?, ?, ?, ?)",
                    (chat_key, request_hash, canonical_json(body), iso(s.clock())),
                )
        await _maybe_summarize(s, session_id, rid)
        return JSONResponse(body)

    # ---------------------------------------------------------------- approvals
    @app.post("/api/approvals/{approval_id}")
    async def decide_approval(approval_id: ApprovalId, payload: ApprovalDecisionRequest,
                              request: Request) -> dict[str, Any]:
        s = _services(request)
        rid = _rid(request)
        _rate_limit(s, rid)
        outcome = await asyncio.to_thread(
            s.approvals.decide, approval_id=approval_id, session_id=payload.session_id, decision=payload.decision,
            request_id=rid,
        )
        cleared = outcome.tool == "clear_history" and outcome.action_status == "ok"
        if not cleared:
            with s.db.transaction() as conn:
                if session_exists(conn, outcome.session_id):
                    add_message(conn, session_id=outcome.session_id, role="assistant", content=outcome.reply,
                                source="system", request_id=rid, clock=s.clock)
        body: dict[str, Any] = {
            "request_id": rid,
            "approval_id": outcome.approval_id,
            "session_id": outcome.session_id,
            "status": outcome.status,
            "reply": outcome.reply,
            "reply_source": "system",
            "action": {
                "tool": outcome.tool,
                "status": outcome.action_status,
                "result": outcome.output,
                "error_code": outcome.error_code,
            },
        }
        run_id = s.approvals.run_of(outcome.approval_id)
        if run_id and not cleared:
            from .api_v3 import continue_run

            body.update(await continue_run(s, run_id, rid, outcome.session_id))
        return body

    # ---------------------------------------------------------------- providers & usage    # ---------------------------------------------------------------- providers & usage
    @app.get("/api/providers")
    def get_providers(request: Request) -> dict[str, Any]:
        return _services(request).providers.status()

    @app.post("/api/providers/select")
    def select_provider(payload: ProviderSelectRequest, request: Request) -> dict[str, Any]:
        s = _services(request)
        try:
            s.providers.select(payload.provider, payload.model)
        except ProviderSelectionError as exc:
            s.audit.record(event_type="provider_select", status="refused", request_id=_rid(request),
                           provider=payload.provider, error_code="provider_not_allowed")
            raise AppError(409, "provider_not_allowed", detail=exc.reason) from None
        except ProviderError as exc:
            raise AppError(409, "provider_not_allowed", detail=exc.code) from None
        s.audit.record(event_type="provider_select", status="ok", request_id=_rid(request),
                       provider=payload.provider, external=payload.provider != "fake")
        return s.providers.status()

    @app.post("/api/providers/check")
    async def check_provider(payload: ProviderCheckRequest, request: Request) -> dict[str, Any]:
        s = _services(request)
        rid = _rid(request)
        _rate_limit(s, rid)
        try:
            result = await s.providers.check(payload.provider)
        except ProviderSelectionError as exc:
            raise AppError(409, "provider_not_allowed", detail=exc.reason) from None
        except ProviderError as exc:
            s.audit.record(event_type="provider_check", status="error", request_id=rid,
                           provider=payload.provider, external=True, error_code=exc.code)
            return {"provider": payload.provider, "reachable": False, "error_code": exc.code}
        s.audit.record(event_type="provider_check", status="ok", request_id=rid, provider=payload.provider,
                       external=payload.provider != "fake")
        return {"provider": payload.provider, **result}

    @app.get("/api/usage")
    def get_usage(request: Request) -> dict[str, Any]:
        return _services(request).usage.dashboard()

    @app.get("/api/settings")
    def get_runtime_settings(request: Request) -> dict[str, Any]:
        s = _services(request)
        return {"reply_language": s.store.get("reply_language", "auto"),
                "ui_language": s.store.get("ui_language", "en"), "timezone": s.settings.timezone}

    @app.patch("/api/settings")
    def patch_runtime_settings(payload: SettingsPatch, request: Request) -> dict[str, Any]:
        s = _services(request)
        for key, value in payload.model_dump(exclude_none=True).items():
            s.store.set(key, value)
        return get_runtime_settings(request)

    # ---------------------------------------------------------------- agents
    @app.get("/api/agents")
    def get_agents(request: Request) -> dict[str, Any]:
        from .agents.definitions import AGENTS

        s = _services(request)
        with s.db.read() as conn:
            rows = conn.execute(
                "SELECT request_id, event_type, agent, tool, status, error_code, item_count, timestamp"
                " FROM audit_events WHERE agent IS NOT NULL AND event_type IN ('agent_route', 'agent_run')"
                " ORDER BY id DESC LIMIT 50").fetchall()
        return {
            "agents": [spec.public() for spec in AGENTS.values()],
            "limits": {
                "router": s.settings.router,
                "max_delegations": s.settings.agents_max_delegations,
                "max_provider_calls_per_turn": s.settings.agents_max_provider_calls,
                "max_tool_rounds_per_agent": s.settings.max_tool_rounds,
                "parallel_execution": False,
                "recursion": False,
            },
            "recent_runs": [dict(r) for r in rows],
        }

    # ---------------------------------------------------------------- memory
    @app.get("/api/memories")
    def list_memories(
        request: Request,
        query: Annotated[str | None, Query(max_length=200)] = None,
        category: Annotated[MemoryCategory | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    ) -> dict[str, Any]:
        s = _services(request)
        return s.memory.browse(query=query or None, category=category, limit=limit, offset=offset) | {
            "stats": s.memory.stats()}

    @app.post("/api/memories")
    def create_memory(payload: MemoryCreate, request: Request) -> dict[str, Any]:
        s = _services(request)
        try:
            result = s.memory.create(content=payload.content, category=payload.category,
                                     importance=payload.importance, allow_external=payload.allow_external,
                                     consent=payload.consent)
        except MemoryRefused as exc:
            raise _memory_refusal(exc, payload.content) from None
        s.audit.record(event_type="memory_write", status="ok", request_id=_rid(request), tool="ui_create",
                       item_count=0 if result["duplicate"] else 1)
        return result | {"memory": s.memory.get(result["memory_id"])}

    @app.patch("/api/memories/{memory_id}")
    def update_memory(memory_id: MemoryId, payload: MemoryPatch, request: Request) -> dict[str, Any]:
        s = _services(request)
        try:
            updated = s.memory.update(memory_id, content=payload.content, category=payload.category,
                                      importance=payload.importance, allow_external=payload.allow_external,
                                      consent=payload.consent)
        except MemoryRefused as exc:
            raise _memory_refusal(exc, payload.content or "") from None
        if updated is None:
            raise AppError(404, "not_found")
        s.audit.record(event_type="memory_update", status="ok", request_id=_rid(request), tool="ui_edit")
        return updated

    @app.delete("/api/memories/{memory_id}")
    def delete_memory(memory_id: MemoryId, request: Request) -> dict[str, Any]:
        s = _services(request)
        if not s.memory.delete(memory_id):
            raise AppError(404, "not_found")
        s.audit.record(event_type="memory_delete", status="ok", request_id=_rid(request), tool="ui_delete")
        return {"memory_id": memory_id, "status": "deleted"}

    @app.post("/api/memories/share")
    def share_memories(payload: MemoryShare, request: Request) -> dict[str, Any]:
        s = _services(request)
        changed = s.memory.share_all(payload.allow_external)
        s.audit.record(event_type="memory_share", status="ok" if payload.allow_external else "revoked",
                       request_id=_rid(request), item_count=changed)
        return {"changed": changed, "allow_external": payload.allow_external,
                "note": "Sensitive memories are never included in bulk sharing."}

    @app.post("/api/memories/retention")
    def run_retention(request: Request) -> dict[str, Any]:
        s = _services(request)
        counts = s.memory.apply_retention()
        s.audit.record(event_type="retention_applied", status="ok", request_id=_rid(request),
                       item_count=sum(counts.values()))
        return {"deleted": counts}

    @app.get("/api/memories/export")
    def export_data(request: Request) -> JSONResponse:
        s = _services(request)
        s.audit.record(event_type="data_export", status="ok", request_id=_rid(request))
        return JSONResponse(s.memory.export(), headers={
            "Content-Disposition": 'attachment; filename="jarvis-export.json"'})

    # ---------------------------------------------------------------- voice
    @app.get("/api/voice/config")
    def voice_config(request: Request) -> dict[str, Any]:
        return _services(request).voice.config()

    @app.patch("/api/voice/settings")
    def voice_settings(payload: VoiceSettingsPatch, request: Request) -> dict[str, Any]:
        patch = payload.model_dump(exclude_none=True)
        if "voices" in patch:
            patch["voices"] = {k: v for k, v in patch["voices"].items() if v is not None}
        return _services(request).voice.update(patch)

    @app.post("/api/voice/live-token")
    async def voice_live_token(request: Request) -> dict[str, Any]:
        s = _services(request)
        rid = _rid(request)
        _rate_limit(s, rid)
        return await s.voice.create_live_token(rid)

    @app.post("/api/voice/transcribe")
    async def voice_transcribe(
        request: Request,
        language: Annotated[str, Query(pattern="^(auto|ar|de|en)$")] = "auto",
        engine: Annotated[str | None, Query(pattern="^(local_whisper|gemini)$")] = None,
        purpose: Annotated[str, Query(pattern="^(command|wake)$")] = "command",
        handsfree: bool = False,
    ) -> dict[str, Any]:
        s = _services(request)
        rid = _rid(request)
        _rate_limit(s, rid)
        if handsfree and engine not in (None, "local_whisper"):
            # 0.6: hands-free hears whatever is said near the microphone (TV, other people): it never uploads audio
            # to a cloud service - push-to-talk is the way to use cloud recognition
            raise AppError(409, "hands_free_needs_local_engine")
        if handsfree and engine is None:
            engine = "local_whisper"
        if purpose == "wake":
            # 0.6: activation phrases in any language - only ever with LOCAL recognition (no audio to the cloud
            # while JARVIS is merely listening for its name)
            if engine not in (None, "local_whisper"):
                raise AppError(409, "wake_phrase_needs_local_engine")
            engine = "local_whisper"
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type not in ("audio/wav", "audio/x-wav", "audio/wave"):
            raise AppError(415, "unsupported_audio_format")
        audio = await request.body()  # size already bounded by the security middleware
        transcript, duration = await s.voice.transcribe(
            audio, language=None if language == "auto" else language, engine_name=engine, request_id=rid,
        )
        del audio  # raw audio is never stored
        body = {
            "request_id": rid,
            "text": transcript.text,
            "language": transcript.language,
            "confidence": transcript.confidence,
            "engine": transcript.engine,
            "external": transcript.external,
            "duration_s": duration,
        }
        if purpose == "wake":
            from .voice.wakeword import match_phrase

            matched, command = match_phrase(transcript.text, s.voice.wake_phrases())
            body.update(wake=matched, command=command)
        return body

    # ---------------------------------------------------------------- data
    @app.get("/api/tasks")
    def get_tasks(request: Request, status: Annotated[str | None, Query(pattern="^(open|done)$")] = None) -> dict[str, Any]:
        with _services(request).db.read() as conn:
            tasks = fetch_tasks(conn, status)
        return {"tasks": tasks, "count": len(tasks)}

    @app.get("/api/notes")
    def get_notes(request: Request) -> dict[str, Any]:
        with _services(request).db.read() as conn:
            notes = fetch_notes(conn)
        return {"notes": notes, "count": len(notes)}

    @app.get("/api/sessions/{session_id}/messages")
    def get_messages(session_id: SessionId, request: Request) -> dict[str, Any]:
        s = _services(request)
        with s.db.read() as conn:
            if not session_exists(conn, session_id):
                raise AppError(404, "session_not_found")
        return {"session_id": session_id, "messages": list_messages(s.db, session_id)}

    @app.delete("/api/sessions/{session_id}")
    def clear_session(session_id: SessionId, request: Request) -> dict[str, Any]:
        s = _services(request)
        deleted = delete_session(s.db, session_id)
        if deleted is None:
            raise AppError(404, "session_not_found")
        s.audit.record(event_type="session_cleared", status="ok", request_id=_rid(request))
        return {"session_id": session_id, "status": "cleared", "deleted_messages": deleted}

    @app.get("/api/audit")
    def get_audit(request: Request, limit: Annotated[int, Query(ge=1, le=500)] = 100) -> dict[str, Any]:
        s = _services(request)
        return {"events": s.audit.recent(limit), "summary": s.audit.summary(), "usage_today": s.budget.usage_today()}

    from .api_v6 import register_v6_routes

    # 0.6 first: its fixed paths (e.g. DELETE /api/screen/watch) must win over 0.3 patterns (/api/screen/{shot_id})
    register_v6_routes(app, _services, _rid)
    from .api_v3 import register_v3_routes

    register_v3_routes(app, _services, _rid, _rate_limit)
    from .api_setup import register_setup_routes

    register_setup_routes(app, _services, _rid)
    from .api_v7 import register_v7_external_routes, register_v7_routes, register_v7_workflow_routes

    register_v7_routes(app, _services, _rid)
    register_v7_external_routes(app, _services)
    register_v7_workflow_routes(app, _services)

    return app


def _memory_refusal(exc: MemoryRefused, content: str) -> AppError:
    from .memory.sensitivity import classify

    if exc.code == "consent_required":
        return AppError(409, "consent_required", detail=classify(content).category or "sensitive")
    return AppError(422, exc.code)


async def _maybe_summarize(s: Services, session_id: str, request_id: str) -> None:
    """Fold old messages into a conversation summary (extractive by default; provider if configured)."""
    pending = s.memory.pending_summary(session_id)
    if pending is None:
        return
    messages, existing = pending
    summary = None
    if s.settings.summarizer == "provider":
        transcript = "\n".join(f"{m['role']}: {m['content'][:500]}" for m in messages)[:6000]
        summary = await s.orchestrator.summarize_text(transcript, existing["content"] if existing else None,
                                                      request_id)
    if summary is None:
        summary = s.memory.extractive_summary(messages, existing["content"] if existing else None)
    s.memory.store_summary(session_id, summary, messages[-1]["id"])
    s.audit.record(event_type="memory_summary", status="ok", request_id=request_id, item_count=len(messages))


def _rate_limit(s: Services, request_id: str) -> None:
    try:
        s.rate_limiter.check()
    except RateLimitExceeded:
        s.audit.record(event_type="rate_limited", status="denied", request_id=request_id,
                       error_code="rate_limited")
        raise AppError(429, "rate_limited") from None


def __getattr__(name: str) -> Any:
    # `uvicorn app.main:app` imports the module attribute lazily, so importing app.main for tests
    # does not create a database from the developer's .env.
    if name == "app":
        application = create_app()
        globals()["app"] = application
        return application
    raise AttributeError(name)
