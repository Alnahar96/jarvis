"""0.6.0 API: operating modes, hardware profile, resources, privacy status, voice mute and metrics, screen
monitors, screen privacy (excluded apps, sensitive regions), screenshot comparison and the owner-started watch.

All mutations go through the app's CSRF middleware like every other endpoint. Nothing here changes permissions,
scopes, approvals or autonomy.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .errors import AppError
from .modes import ModeError


class ModeSelect(BaseModel):
    mode: str = Field(min_length=2, max_length=32)


class ProfileSave(BaseModel):
    name: str = Field(min_length=2, max_length=32)
    label: str | None = Field(default=None, max_length=40)
    base: str = Field(min_length=3, max_length=16)
    overrides: dict[str, Any] = Field(default_factory=dict)


class BasePrivacy(BaseModel):
    cloud_ai: bool = True
    web: bool = True
    external_audio: bool = True
    cloud_vision: bool = True
    model_download: bool = True
    network_check: bool = True
    integrations: bool = True
    external_processes: bool = True


class ClientReport(BaseModel):
    audio_inputs: int | None = Field(default=None, ge=0, le=64)
    audio_outputs: int | None = Field(default=None, ge=0, le=64)
    input_labels: list[str] = Field(default_factory=list, max_length=16)
    output_labels: list[str] = Field(default_factory=list, max_length=16)
    labels_visible: bool = False
    screen: dict[str, float] | None = None


class MuteBody(BaseModel):
    muted: bool


class Region(BaseModel):
    x: int = Field(ge=-20000, le=20000)
    y: int = Field(ge=-20000, le=20000)
    w: int = Field(gt=0, le=20000)
    h: int = Field(gt=0, le=20000)
    label: str = Field(default="", max_length=60)


class ScreenPrivacy(BaseModel):
    excluded_apps: list[str] | None = Field(default=None, max_length=50)
    sensitive_regions: list[Region] | None = Field(default=None, max_length=20)


class CompareBody(BaseModel):
    before: str = Field(pattern=r"^shot_[0-9a-f]{12}$")
    after: str = Field(pattern=r"^shot_[0-9a-f]{12}$")


class WatchBody(BaseModel):
    target: Literal["screen", "monitor", "window", "active_window"] = "screen"
    monitor: int | None = Field(default=None, ge=0, le=15)
    window: str | None = Field(default=None, min_length=1, max_length=120)
    until: Literal["change", "error", "text"] = "change"
    text: str | None = Field(default=None, max_length=200)
    interval_s: float = Field(default=3.0, ge=1, le=60)
    duration_s: float = Field(default=300.0, ge=5, le=1800)
    min_change_percent: float = Field(default=1.0, ge=0.1, le=100)


def _screen_error(exc: Exception) -> AppError:
    code = str(exc)
    status = 404 if code in ("screenshot_not_found", "window_not_found", "monitor_not_found") else 409 if code in (
        "emergency_stop_active", "watch_already_running", "screen_monitoring_off", "ocr_unavailable",
        "protected_window", "no_display") else 422
    return AppError(status, code)


class SpeakBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    lang: str = Field(default="en", pattern="^(ar|de|en)$")
    engine: str | None = Field(default=None, pattern="^(espeak|windows_sapi)$")


class MetricBody(BaseModel):
    kind: str = Field(max_length=32)
    value: float
    engine: str | None = Field(default=None, max_length=32)


def _mode_error(exc: ModeError) -> AppError:
    status = 404 if exc.code == "unknown_mode" else 422 if exc.code != "private_mode_is_manual" else 409
    return AppError(status, exc.code, detail=exc.detail)


def register_v6_routes(app: FastAPI, services: Any, rid: Any) -> None:
    def hub(request: Request) -> Any:
        return services(request).hub

    # ------------------------------------------------------------------ modes
    @app.get("/api/modes")
    def modes_state(request: Request) -> dict[str, Any]:
        h = hub(request)
        return {**h.modes.state(), "privacy": h.privacy.status(), "comparison": h.modes.comparison()}

    @app.put("/api/modes/current")
    def modes_select(payload: ModeSelect, request: Request) -> dict[str, Any]:
        h = hub(request)
        try:
            state = h.modes.select(payload.mode, by="owner")
        except ModeError as exc:
            raise _mode_error(exc) from None
        return {**state, "privacy": h.privacy.status()}

    @app.get("/api/modes/recommendation")
    def modes_recommendation(request: Request) -> dict[str, Any]:
        choice, reasons = hub(request).modes.recommend()
        return {"mode": choice, "reasons": reasons,
                "note": "a recommendation only; Auto mode applies it, other modes stay as you chose"}

    @app.post("/api/modes/profiles")
    def profiles_save(payload: ProfileSave, request: Request) -> dict[str, Any]:
        try:
            return hub(request).modes.save_profile(payload.name, payload.label, payload.base, payload.overrides)
        except ModeError as exc:
            raise _mode_error(exc) from None

    @app.delete("/api/modes/profiles/{name}")
    def profiles_delete(name: str, request: Request) -> dict[str, Any]:
        try:
            hub(request).modes.delete_profile(name)
        except ModeError as exc:
            raise _mode_error(exc) from None
        return {"deleted": name}

    @app.put("/api/modes/base-privacy")
    def base_privacy(payload: BasePrivacy, request: Request) -> dict[str, Any]:
        """The owner's privacy settings for all non-private modes (Auto keeps them; it never relaxes them)."""
        s = services(request)
        saved = dict(s.store.get("modes", {}) or {})
        saved["base_privacy"] = payload.model_dump()
        s.store.set("modes", saved)
        s.audit.record(event_type="privacy_settings", status="ok", request_id=rid(request))
        return {**s.hub.modes.apply(), "privacy": s.hub.privacy.status()}

    # ------------------------------------------------------------------ hardware and resources
    @app.get("/api/system/hardware")
    async def hardware(request: Request) -> dict[str, Any]:
        return await asyncio.to_thread(hub(request).hardware.profile)

    @app.post("/api/system/hardware/refresh")
    async def hardware_refresh(request: Request) -> dict[str, Any]:
        h = hub(request)
        return await asyncio.to_thread(lambda: h.hardware.profile(refresh=True))

    @app.post("/api/system/client")
    def client_report(payload: ClientReport, request: Request) -> dict[str, Any]:
        """What the dashboard's browser can see: audio devices (labels only after microphone permission) and its
        screen. Kept in memory only."""
        hub(request).hardware.client_report(payload.model_dump())
        return {"ok": True}

    @app.get("/api/system/resources")
    def resources(request: Request) -> dict[str, Any]:
        h = hub(request)
        return {**h.resources.status(), "mode": h.modes.current}

    @app.post("/api/system/network-check")
    async def network_check(request: Request) -> dict[str, Any]:
        """On request only: TCP connect time to the selected AI provider (never in private mode)."""
        s = services(request)
        from .privacy import EgressBlocked

        name = s.providers.active_name
        host = {"gemini": "generativelanguage.googleapis.com", "openai": "api.openai.com"}.get(name)
        target = s.settings.ollama_url if name == "ollama" else (f"https://{host}" if host else None)
        if target is None:
            return {"provider": name, "checked": False, "reason": "the selected provider needs no network"}
        try:
            s.hub.privacy.check("network_check", target, request_id=rid(request))
        except EgressBlocked:
            raise AppError(409, "blocked_by_private_mode") from None
        return await asyncio.to_thread(_tcp_latency, target)

    # ------------------------------------------------------------------ desktop shell (0.6)
    @app.get("/api/desktop")
    def desktop_shell(request: Request) -> dict[str, Any]:
        shell = hub(request).extras.get("shell")
        return shell.status() if shell is not None else {"tray": {"running": False}, "hotkeys": {"bindings": []}}

    # ------------------------------------------------------------------ screen (0.6)
    from .tool_errors import ToolError

    @app.get("/api/screen/monitors")
    async def screen_monitors(request: Request) -> dict[str, Any]:
        mons = await asyncio.to_thread(hub(request).vision.monitors)
        return {"monitors": mons}

    @app.get("/api/screen/privacy")
    def screen_privacy(request: Request) -> dict[str, Any]:
        return hub(request).vision.privacy_config()

    @app.put("/api/screen/privacy")
    def screen_privacy_set(payload: ScreenPrivacy, request: Request) -> dict[str, Any]:
        regions = None if payload.sensitive_regions is None else [r.model_dump() for r in payload.sensitive_regions]
        try:
            return hub(request).vision.set_privacy(excluded_apps=payload.excluded_apps, sensitive_regions=regions)
        except ToolError as exc:
            raise _screen_error(exc) from None

    @app.post("/api/screen/compare")
    def screen_compare(payload: CompareBody, request: Request) -> dict[str, Any]:
        try:
            return hub(request).vision.compare(payload.before, payload.after)
        except ToolError as exc:
            raise _screen_error(exc) from None

    @app.get("/api/screen/watch")
    def screen_watch(request: Request) -> dict[str, Any]:
        return hub(request).vision.watch.status()

    @app.post("/api/screen/watch")
    async def screen_watch_start(payload: WatchBody, request: Request) -> dict[str, Any]:
        h = hub(request)
        try:
            return await asyncio.to_thread(lambda: h.vision.watch.start(**payload.model_dump()))
        except ToolError as exc:
            raise _screen_error(exc) from None

    @app.delete("/api/screen/watch")
    def screen_watch_stop(request: Request) -> dict[str, Any]:
        return hub(request).vision.watch.stop()

    # ------------------------------------------------------------------ voice: mute and measurements
    @app.put("/api/voice/mute")
    def voice_mute(payload: MuteBody, request: Request) -> dict[str, Any]:
        return services(request).voice.set_muted(payload.muted)

    @app.post("/api/voice/metrics")
    def voice_metric(payload: MetricBody, request: Request) -> dict[str, Any]:
        services(request).voice.record_metric(payload.kind, payload.value, payload.engine)
        return {"ok": True}

    @app.get("/api/voice/metrics")
    def voice_metrics(request: Request) -> dict[str, Any]:
        return services(request).voice.metrics()

    @app.post("/api/voice/speak")
    async def voice_speak(payload: SpeakBody, request: Request) -> Response:
        """Server text-to-speech (local engines only) -> WAV for the dashboard's audio element."""
        voice = services(request).voice
        wav = await asyncio.to_thread(voice.speak, payload.text, payload.lang, payload.engine)
        return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.websocket("/api/voice/wake")
    async def voice_wake(ws: WebSocket) -> None:
        """Local wake-word stream: the dashboard sends 16 kHz PCM16 frames, the server answers {"wake": ...}.
        Same protection as the HTTP API (loopback, host, origin, session cookie) plus the CSRF token as the first
        message. Audio is processed in memory and dropped; nothing is stored or forwarded."""
        await _wake_stream(ws)


def _tcp_latency(url: str) -> dict[str, Any]:
    import socket
    import time
    import urllib.parse

    parts = urllib.parse.urlsplit(url)
    host, port = parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80)
    results = []
    for _ in range(3):
        started = time.monotonic()
        try:
            with socket.create_connection((host, port), timeout=3):
                results.append(round((time.monotonic() - started) * 1000, 1))
        except OSError as exc:
            return {"host": host, "reachable": False, "error": type(exc).__name__}
    return {"host": host, "reachable": True, "connect_ms": results, "median_ms": sorted(results)[1],
            "note": "TCP connect time only (a proxy in between changes what this measures)"}


async def _wake_stream(ws: WebSocket) -> None:
    import json
    import time

    from .security import COOKIE_NAME, is_loopback

    s = ws.app.state.services
    auth = s.auth
    client = ws.client.host if ws.client else None
    if (not is_loopback(client) or ws.headers.get("host", "") not in auth.allowed_hosts
            or ws.headers.get("origin") not in auth.allowed_origins
            or not auth.check_session(ws.cookies.get(COOKIE_NAME))):
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        first = await asyncio.wait_for(ws.receive_text(), timeout=5)
        token = json.loads(first).get("csrf")
    except (asyncio.TimeoutError, ValueError, AttributeError, WebSocketDisconnect):
        await ws.close(code=1008)
        return
    if not auth.check_csrf(token):
        await ws.close(code=1008)
        return
    voice = s.voice

    def refusal() -> str | None:
        if not s.settings.feature_voice:
            return "feature_disabled"
        if voice.muted:
            return "microphone_muted"
        if not voice.policy.get("wake_word"):
            return "wake_word_not_allowed"
        return voice.wake.availability() and "voice_engine_unavailable"

    reason = refusal()
    if reason:
        await ws.send_json({"error": reason, "detail": voice.wake.availability()})
        await ws.close(code=1000)
        return
    detector = await asyncio.to_thread(voice.wake.detector)
    s.audit.record(event_type="wake_stream", status="started", tool="hey_jarvis")
    threshold, cooldown_until, started, frames = voice.wake.threshold, 0.0, time.monotonic(), 0
    await ws.send_json({"ready": True, "threshold": threshold})
    try:
        while time.monotonic() - started < 3600:  # the dashboard reconnects after an hour
            message = await ws.receive()
            if message.get("type") == "websocket.disconnect":
                break
            data = message.get("bytes")
            if not data:
                continue
            if len(data) > 64_000 or len(data) % 2:
                await ws.send_json({"error": "invalid_audio"})
                break
            reason = refusal()
            if reason:  # e.g. muted from the tray while listening
                await ws.send_json({"error": reason})
                break
            scores = await asyncio.to_thread(detector.process, data)
            frames += len(scores)
            best = max(scores) if scores else 0.0
            now = time.monotonic()
            if best >= threshold and now >= cooldown_until:
                cooldown_until = now + 2.0
                await ws.send_json({"wake": True, "score": round(best, 3)})
    except WebSocketDisconnect:
        pass
    finally:
        s.audit.record(event_type="wake_stream", status="stopped", tool="hey_jarvis", item_count=frames)
        try:
            await ws.close()
        except RuntimeError:
            pass
