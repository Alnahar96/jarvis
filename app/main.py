"""FastAPI application: API boundary, static UI, error handling."""

from __future__ import annotations

import json
import logging
import re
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
    provider: Literal["fake", "gemini", "openai"]
    model: str | None = Field(default=None, max_length=80, pattern=r"^[A-Za-z0-9._\-]+$")


class ProviderCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["fake", "gemini", "openai"]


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
    clock: Clock

    @property
    def provider(self) -> Provider:
        return self.providers.active()


def _services(request: Request) -> Services:
    return request.app.state.services


def _rid(request: Request) -> str:
    return getattr(request.state, "request_id", None) or "req_unknown"


def create_app(
    settings: Settings | None = None,
    *,
    provider: Provider | None = None,
    registry: ToolRegistry | None = None,
    clock: Clock | None = None,
    transport: Transport | None = None,
    whisper_factory: Any | None = None,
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
    services = Services(
        settings=settings, db=db, auth=auth, registry=registry, providers=providers, store=store,
        audit=audit, approvals=approvals, budget=budget, usage=usage,
        rate_limiter=RateLimiter(settings.rate_limit_per_minute),
        orchestrator=Orchestrator(
            settings=settings, db=db, registry=registry, providers=providers, audit=audit,
            approvals=approvals, budget=budget, usage=usage, clock=clock,
        ),
        voice=VoiceService(settings, store, providers, budget, usage, audit, whisper_factory=whisper_factory),
        clock=clock,
    )

    app = FastAPI(title="JARVIS", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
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
        return JSONResponse(error_payload("internal_error", _rid(request)), status_code=500)

    install_security_middleware(app, auth)

    # ---------------------------------------------------------------- UI
    @app.get("/", include_in_schema=False)
    def index() -> HTMLResponse:
        html = index_template.replace("{{CSRF_TOKEN}}", auth.csrf_token)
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

        request_hash = sha256_hex(canonical_json({"m": payload.message, "s": payload.session_id}))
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
        try:
            outcome = await s.orchestrator.run_turn(
                session_id=session_id, request_id=rid, user_message=payload.message,
                history=history, idempotency_key=idempotency_key,
                reply_language=None if reply_language in (None, "auto") else reply_language,
            )
        except ProviderFailure as failure:
            raise AppError(failure.http_status, failure.code) from None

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
        return JSONResponse(body)

    # ---------------------------------------------------------------- approvals
    @app.post("/api/approvals/{approval_id}")
    def decide_approval(approval_id: ApprovalId, payload: ApprovalDecisionRequest, request: Request) -> dict[str, Any]:
        s = _services(request)
        rid = _rid(request)
        _rate_limit(s, rid)
        outcome = s.approvals.decide(
            approval_id=approval_id, session_id=payload.session_id, decision=payload.decision, request_id=rid,
        )
        cleared = outcome.tool == "clear_history" and outcome.action_status == "ok"
        if not cleared:
            with s.db.transaction() as conn:
                if session_exists(conn, outcome.session_id):
                    add_message(conn, session_id=outcome.session_id, role="assistant", content=outcome.reply,
                                source="system", request_id=rid, clock=s.clock)
        return {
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

    # ---------------------------------------------------------------- providers & usage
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

    @app.post("/api/voice/transcribe")
    async def voice_transcribe(
        request: Request,
        language: Annotated[str, Query(pattern="^(auto|ar|de|en)$")] = "auto",
        engine: Annotated[str | None, Query(pattern="^(local_whisper|gemini)$")] = None,
    ) -> dict[str, Any]:
        s = _services(request)
        rid = _rid(request)
        _rate_limit(s, rid)
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type not in ("audio/wav", "audio/x-wav", "audio/wave"):
            raise AppError(415, "unsupported_audio_format")
        audio = await request.body()  # size already bounded by the security middleware
        transcript, duration = await s.voice.transcribe(
            audio, language=None if language == "auto" else language, engine_name=engine, request_id=rid,
        )
        del audio  # raw audio is never stored
        return {
            "request_id": rid,
            "text": transcript.text,
            "language": transcript.language,
            "confidence": transcript.confidence,
            "engine": transcript.engine,
            "external": transcript.external,
            "duration_s": duration,
        }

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

    return app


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
