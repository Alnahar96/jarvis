"""First-run setup in the browser (0.5, requirement 9): /setup

For a non-technical owner: choose and test the AI provider (Gemini key / local Ollama / offline), test the
microphone (in the browser - nothing is recorded or sent), authorize folders, check desktop automation, finish.
The API key goes from the setup page to this local server only (127.0.0.1, session cookie + CSRF), is written
to the private .env (backup kept), registered for log redaction and never returned or logged.
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .errors import AppError

RECOMMENDED_OLLAMA = {"light": ["qwen2.5:3b", "llama3.2:3b", "gemma3:4b"], "standard": ["qwen2.5:7b", "llama3.1:8b"]}


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProviderSetup(_Model):
    provider: Literal["gemini", "ollama", "fake"]
    api_key: str | None = Field(default=None, min_length=20, max_length=200)
    model: str | None = Field(default=None, max_length=100, pattern=r"^[A-Za-z0-9._:\-/]+$")


class DesktopCheck(_Model):
    launch_test: bool = False


def env_path(settings: Any) -> Path:
    from .config import PROJECT_ROOT

    return Path(getattr(settings, "env_path", None) or PROJECT_ROOT / ".env")


def setup_done_marker(settings: Any) -> Path:
    return settings.resolved_data_dir / ".setup-done"


def suggested_folders() -> list[dict[str, str]]:
    home = Path.home()
    names = ["Documents", "Desktop", "Downloads", "Dokumente", "Schreibtisch", "OneDrive"]
    found = []
    for name in names:
        path = home / name
        if path.is_dir() and not any(f["path"] == str(path) for f in found):
            found.append({"name": name, "path": str(path)})
    return found


def register_setup_routes(app: FastAPI, services: Any, rid: Any) -> None:
    def svc(request: Request) -> Any:
        return services(request)

    @app.get("/api/setup/status")
    def setup_status(request: Request) -> dict[str, Any]:
        s = svc(request)
        settings = s.settings
        hub = s.hub
        return {
            "done": setup_done_marker(settings).exists(),
            "profile": settings.profile,
            "mode": hub.modes.state()["current"] if getattr(hub, "modes", None) is not None else None,
            "provider": s.providers.active_name,
            "gemini_key": bool(settings.api_key("gemini")),
            "folders": [f.public() | {"path": None} for f in hub.folders.list() if not f.managed],
            "suggested_folders": suggested_folders(),
            "voice": s.voice.config(),
            "desktop": hub.desktop.status() if settings.feature_desktop else {"available": False,
                                                                              "reason": "switched off"},
            "platform": sys.platform,
            "recommended_ollama_models": RECOMMENDED_OLLAMA.get(settings.profile, []),
        }

    @app.get("/api/setup/ollama")
    async def setup_ollama(request: Request) -> dict[str, Any]:
        from .setup import ollama_models

        settings = svc(request).settings
        models = await asyncio.to_thread(ollama_models, str(settings.ollama_url))
        return {"reachable": bool(models), "models": models,
                "recommended": RECOMMENDED_OLLAMA.get(settings.profile, []),
                "note": None if models else "Ollama is not running or has no models. Install it from ollama.com, "
                                            "then run: ollama pull " + RECOMMENDED_OLLAMA["light"][0]}

    @app.post("/api/setup/provider")
    async def setup_provider(payload: ProviderSetup, request: Request) -> dict[str, Any]:
        from .security import register_secret
        from .setup import read_env, set_env, write_env

        s = svc(request)
        settings = s.settings
        path = env_path(settings)
        lines = read_env(path) or read_env(path.parent / ".env.example")
        if payload.provider == "gemini":
            key = payload.api_key or ""
            if not key and not settings.api_key("gemini"):
                raise AppError(422, "api_key_required")
            if key:
                if re.search(r"\s", key) or not key.isprintable():
                    raise AppError(422, "api_key_invalid")
                register_secret(key)
                lines = set_env(lines, "JARVIS_GEMINI_API_KEY", key)
                settings.gemini_api_key = SecretStr(key)
        if payload.provider == "ollama":
            if not payload.model:
                raise AppError(422, "model_required")
            lines = set_env(lines, "JARVIS_OLLAMA_MODEL", payload.model)
            settings.ollama_model = payload.model
            models = {m.strip() for m in str(settings.ollama_models or "").split(",") if m.strip()} | {payload.model}
            settings.ollama_models = ",".join(sorted(models))
        lines = set_env(lines, "JARVIS_PROVIDER", payload.provider)
        await asyncio.to_thread(write_env, path, lines)
        s.providers._cache.clear()  # rebuild with the new key/model
        try:
            s.providers.select(payload.provider, payload.model if payload.provider != "fake" else None)
        except Exception as exc:  # noqa: BLE001 - selection policy (e.g. paid tier) explains itself
            raise AppError(409, "provider_not_allowed", detail=str(getattr(exc, "reason", exc))[:200]) from None
        check: dict[str, Any] = {"reachable": True}
        if payload.provider != "fake":
            try:
                check = await s.providers.check(payload.provider)
            except Exception as exc:  # noqa: BLE001
                check = {"reachable": False, "error_code": getattr(exc, "code", type(exc).__name__)}
        s.audit.record(event_type="setup_provider", status="ok" if check.get("reachable") else "error",
                       request_id=rid(request), provider=payload.provider, external=payload.provider == "gemini")
        return {"provider": payload.provider, "saved_to": ".env", "check": check}

    @app.post("/api/setup/desktop-check")
    async def setup_desktop(payload: DesktopCheck, request: Request) -> dict[str, Any]:
        s = svc(request)
        hub = s.hub
        if not s.settings.feature_desktop:
            return {"available": False, "reason": "desktop control is switched off (JARVIS_FEATURE_DESKTOP=false)"}
        status = await asyncio.to_thread(hub.desktop.status)
        result: dict[str, Any] = {"available": status["available"], "backend": status["backend"],
                                  "ui_automation": status["ui_automation"], "reason": status.get("reason")}
        if not status["available"]:
            return result
        windows = await asyncio.to_thread(hub.desktop.windows)
        result["windows_visible"] = len(windows)
        if payload.launch_test:  # the owner pressed "Try it": start Notepad and verify its window appears

            class _Ctx:
                run_id = "setup-check"
                cancel = None

            try:
                launched = await asyncio.to_thread(hub.desktop.launch, _Ctx(), "notepad", None)
                result["launch_test"] = {"ok": bool(launched.get("verified")), "window": (launched.get("window") or {})
                                         .get("title")}
            except Exception as exc:  # noqa: BLE001 - reported, not raised: this is a check
                result["launch_test"] = {"ok": False, "error": getattr(exc, "code", type(exc).__name__)}
            finally:
                hub.desktop.end("setup-check")
        s.audit.record(event_type="setup_desktop_check", status="ok", request_id=rid(request))
        return result

    @app.post("/api/setup/finish")
    def setup_finish(request: Request) -> dict[str, Any]:
        s = svc(request)
        marker = setup_done_marker(s.settings)
        marker.parent.mkdir(parents=True, exist_ok=True)  # effect-ok: JARVIS's own data folder
        marker.write_text("ok\n", encoding="utf-8")  # effect-ok: setup marker in JARVIS's own data folder
        s.audit.record(event_type="setup_finished", status="ok", request_id=rid(request))
        return {"done": True}
