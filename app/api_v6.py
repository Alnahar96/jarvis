"""0.6.0 API: operating modes, hardware profile, resources, privacy status, voice mute and metrics.

All mutations go through the app's CSRF middleware like every other endpoint. Nothing here changes permissions,
scopes, approvals or autonomy.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import FastAPI, Request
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


class ClientReport(BaseModel):
    audio_inputs: int | None = Field(default=None, ge=0, le=64)
    audio_outputs: int | None = Field(default=None, ge=0, le=64)
    input_labels: list[str] = Field(default_factory=list, max_length=16)
    output_labels: list[str] = Field(default_factory=list, max_length=16)
    labels_visible: bool = False
    screen: dict[str, float] | None = None


class MuteBody(BaseModel):
    muted: bool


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
