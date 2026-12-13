"""0.3 dashboard API: folders, file explorer/search/upload, permissions, runs/timeline, emergency stop,
computer control, system, screen, web sources, action history, capabilities.

All routes inherit the security middleware (loopback, session cookie, CSRF + Origin for mutations). Owner
actions taken here are explicit and authenticated; the model can never call these endpoints.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Callable
from typing import Any, Literal

from fastapi import FastAPI, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .errors import AppError
from .files.analysis import extractive_summary, key_terms
from .files.extract import kind_for
from .permissions.paths import FolderError
from .tool_errors import ToolError
from .untrusted import injection_signals

_NAME_RE = re.compile(r"^[^\\/:*?\"<>|\x00-\x1f]{1,200}$")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FolderCreate(_Model):
    path: str = Field(min_length=1, max_length=1024)
    label: str | None = Field(default=None, max_length=32)
    access: Literal["read", "readwrite"] = "read"
    external_ai: bool = False
    index_enabled: bool = True
    watch: bool = False
    trusted_code: bool = False  # 0.5: owner's own code - tests may run (not isolated)


class FolderPatch(_Model):
    access: Literal["read", "readwrite"] | None = None
    external_ai: bool | None = None
    index_enabled: bool | None = None
    watch: bool | None = None
    trusted_code: bool | None = None  # 0.5: owner's own code - tests may run (not isolated)


class ToolPatch(_Model):
    tool: str = Field(min_length=2, max_length=60, pattern=r"^[a-z_]+$")
    mode: Literal["inherit", "ask", "off"]


class ScopePatch(_Model):
    scope: str = Field(min_length=3, max_length=40)
    mode: Literal["off", "ask", "allow"]


class SessionDecision(_Model):
    session_id: str = Field(min_length=8, max_length=80)
    decision: Literal["approve", "reject"]


class AppPatch(_Model):
    id: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_\-]+$")
    enabled: bool | None = None
    path: str | None = Field(default=None, max_length=1024)
    name: str | None = Field(default=None, max_length=80)
    process: str | None = Field(default=None, max_length=80)
    accepts: Literal["file", "folder", "folder_or_file", "none"] = "file"
    aumid: str | None = Field(default=None, max_length=300)  # 0.7.0: Store app (AppUserModelID)


class CaptureRequest(_Model):
    target: Literal["active_window", "screen", "monitor", "window"] = "screen"
    monitor: int | None = Field(default=None, ge=0, le=15)
    window: str | None = Field(default=None, min_length=1, max_length=120)


class UndoRequest(_Model):
    batch_id: str = Field(pattern=r"^b_[0-9a-f]{12}$")


def _tool_error(exc: ToolError) -> AppError:
    status = 404 if exc.code in ("not_found", "screenshot_not_found", "window_not_found", "monitor_not_found") \
        else 409 if exc.code in ("target_exists", "emergency_stop_active", "protected_window") else 422
    return AppError(status, exc.code)


class SessionOnly(_Model):
    session_id: str = Field(min_length=8, max_length=80)


def _check_run_id(run_id: str) -> None:
    if not re.fullmatch(r"run_[0-9a-f]{16}", run_id):
        raise AppError(404, "not_found")


async def emergency_stop_all(h: Any, source: str, request_id: str | None = None) -> dict[str, Any]:
    """Emergency STOP (0.5: two-phase), shared by the dashboard, the quick window, the tray and the hotkey (0.6).
    Requested: every token cancelled, side effects revoked, child processes killed, hooks run, a screen watch
    ended. Confirmed: every worker thread has really ended (waited up to cancel_grace_s)."""
    active = h.stop.active_runs()
    result = h.stop.stop(source)
    watch = getattr(getattr(h, "vision", None), "watch", None)
    if watch is not None:
        watch.stop("emergency_stop")
    workers = h.workers.request_cancel_run(None, "emergency_stop")
    runs = {r.split(":")[0] for r in active if r.startswith("run_")}
    for run_id in runs:
        h.runs.request_cancel(run_id, "emergency_stop")
    still = await h.workers.wait_ended_async(workers, h.settings.cancel_grace_s)
    for _ in range(int(h.settings.cancel_grace_s / 0.05)):  # let the driving request segments finish
        if all(h.workers.idle(r) for r in runs):
            break
        await asyncio.sleep(0.05)
    for run_id in runs:
        h.confirm_if_stopping(run_id)
    h.audit.record(event_type="emergency_stop", status="ok" if not still else "partial", request_id=request_id,
                   tool=source, item_count=result["cancelled_runs"])
    return {**result, "status": h.stop.status(), "workers_signalled": len(workers),
            "confirmed": not still and all(h.workers.idle(r) for r in runs),
            "still_running": [w.public() for w in still],
            "runs": {r: h.runs.state(r) for r in runs}}


def register_v3_routes(app: FastAPI, services: Callable[[Request], Any], rid: Callable[[Request], str],
                       rate_limit: Callable[[Any, str], None]) -> None:
    def hub(request: Request) -> Any:
        return services(request).hub

    # ---------------------------------------------------------------- capabilities and stop
    @app.get("/api/capabilities")
    def capabilities(request: Request) -> dict[str, Any]:
        h = hub(request)
        return {**h.capabilities(), "stop": h.stop.status(), "platform": os.name}

    @app.get("/api/stop")
    def stop_status(request: Request) -> dict[str, Any]:
        return hub(request).stop.status()

    @app.post("/api/stop")
    async def emergency_stop(request: Request) -> dict[str, Any]:
        return await emergency_stop_all(hub(request), "ui_stop", rid(request))

    @app.post("/api/stop/rearm")
    def rearm(request: Request) -> dict[str, Any]:
        h = hub(request)
        h.stop.rearm()
        h.audit.record(event_type="automation_rearmed", status="ok", request_id=rid(request))
        return h.stop.status()

    # ---------------------------------------------------------------- runs
    @app.get("/api/runs")
    def runs_list(request: Request, session_id: str | None = Query(default=None, max_length=80),
                  limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        return {"runs": hub(request).runs.recent(session_id, limit)}

    @app.get("/api/runs/active")
    def run_active(request: Request, session_id: str = Query(min_length=8, max_length=80)) -> dict[str, Any]:
        return {"run": hub(request).runs.active(session_id)}

    @app.get("/api/runs/{run_id}")
    def run_get(run_id: str, request: Request) -> dict[str, Any]:
        if not re.fullmatch(r"run_[0-9a-f]{16}", run_id):
            raise AppError(404, "not_found")
        run = hub(request).runs.get(run_id)
        if run is None:
            raise AppError(404, "not_found")
        return run

    @app.post("/api/runs/{run_id}/cancel")
    async def run_cancel(run_id: str, request: Request) -> dict[str, Any]:
        """Two-phase cancel (0.5). The response says whether the stop is confirmed (all workers of the run ended)
        or only requested (a worker is still running; it can no longer change anything - see SECURITY.md)."""
        h = hub(request)
        _check_run_id(run_id)
        if h.runs.state(run_id) is None:
            raise AppError(404, "not_found")
        signalled = h.stop.cancel_run(run_id)
        workers = h.workers.request_cancel_run(run_id, "cancelled_by_user")
        with h.db.transaction() as conn:
            rejected = conn.execute("UPDATE pending_actions SET status = 'rejected', decided_at = ? WHERE run_id = ?"
                                    " AND status = 'pending'", (h.clock().isoformat(), run_id)).rowcount
        h.runs.request_cancel(run_id, "cancelled_by_user")
        still = await h.workers.wait_ended_async(workers, h.settings.cancel_grace_s)
        for _ in range(int(h.settings.cancel_grace_s / 0.05)):
            if h.workers.idle(run_id):
                break
            await asyncio.sleep(0.05)
        h.confirm_if_stopping(run_id)
        state = h.runs.state(run_id)
        h.audit.record(event_type="run_cancelled", status="ok" if state == "cancelled" else "requested",
                       request_id=rid(request), item_count=rejected)
        return {"run_id": run_id, "signalled": signalled, "approvals_rejected": rejected, "state": state,
                "cancel_requested": True, "cancel_confirmed": state == "cancelled",
                "still_running": [w.public() for w in still]}

    @app.get("/api/diagnostics")
    async def diagnostics_export(request: Request) -> Any:
        """0.5: the sanitized diagnostic report as a zip download (no keys, names, paths or contents)."""
        from fastapi.responses import Response

        from .diagnose import export

        h = hub(request)
        path, _ = await asyncio.to_thread(export, h.settings)
        h.audit.record(event_type="diagnostics_exported", status="ok", request_id=rid(request))
        return Response(path.read_bytes(), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{path.name}"',
                                 "X-Content-Type-Options": "nosniff"})

    @app.get("/api/workers")
    def workers_list(request: Request) -> dict[str, Any]:
        """Tool executions that are running right now (including ones whose stop is not yet confirmed)."""
        return {"workers": [w.public() for w in hub(request).workers.alive()]}

    @app.post("/api/runs/{run_id}/decide-all")
    async def run_decide_all(run_id: str, payload: SessionDecision, request: Request) -> dict[str, Any]:
        """Task-specific authorization: decide every pending action of ONE run (each still bound to its exact
        arguments, session and expiry). The run then continues once, with all real results."""
        s = services(request)
        rate_limit(s, rid(request))
        with s.db.read() as conn:
            ids = [r["id"] for r in conn.execute("SELECT id FROM pending_actions WHERE run_id = ? AND status = 'pending'"
                                                 " ORDER BY created_at", (run_id,))]
        results = []
        for approval_id in ids:
            try:
                outcome = await asyncio.to_thread(s.approvals.decide, approval_id=approval_id,
                                                  session_id=payload.session_id, decision=payload.decision,
                                                  request_id=rid(request))
                results.append({"approval_id": approval_id, "status": outcome.status, "action": outcome.action_status,
                                "reply": outcome.reply})
            except AppError as exc:
                results.append({"approval_id": approval_id, "status": "refused", "error_code": exc.code})
        body: dict[str, Any] = {"run_id": run_id, "results": results}
        if ids and any(r["status"] != "refused" for r in results):
            body.update(await continue_run(s, run_id, rid(request), payload.session_id))
        body["state"] = s.hub.runs.state(run_id)
        return body

    @app.post("/api/runs/{run_id}/pause")
    def run_pause(run_id: str, request: Request) -> dict[str, Any]:
        """Pause at the next safe point (between steps). Nothing that already started is interrupted."""
        h = hub(request)
        _check_run_id(run_id)
        state = h.runs.state(run_id)
        if state is None:
            raise AppError(404, "not_found")
        if state == "awaiting_approval":
            h.runs.pause(run_id, "paused_by_owner")
            requested = True
        else:
            requested = h.runs.request_pause(run_id)
        if not requested:
            raise AppError(409, "run_not_running")
        h.audit.record(event_type="run_pause", status="ok", request_id=rid(request))
        return {"run_id": run_id, "pause_requested": True, "state": h.runs.state(run_id)}

    @app.post("/api/runs/{run_id}/resume")
    async def run_resume(run_id: str, payload: SessionOnly, request: Request) -> dict[str, Any]:
        """Continue a paused or interrupted run (also after an application restart)."""
        s = services(request)
        rate_limit(s, rid(request))
        _check_run_id(run_id)
        from .resources import Busy

        try:  # 0.6: a resumed task needs a free slot like a new one; refused = it simply stays paused
            async with s.hub.resources.slot():
                outcome, state = await s.orchestrator.resume(run_id, reason="owner", request_id=rid(request),
                                                             session_id=payload.session_id)
        except Busy as busy:
            raise AppError(503, "busy", detail=f"{busy.running} task(s) running; this mode allows "
                                               f"{busy.capacity} at a time") from None
        active = s.providers.active()
        from .sessions import add_message, session_exists

        with s.db.transaction() as conn:
            if session_exists(conn, payload.session_id):
                add_message(conn, session_id=payload.session_id, role="assistant", content=outcome.reply,
                            source=active.name if outcome.reply_source == "provider" else "system",
                            request_id=rid(request), clock=s.clock)
        s.audit.record(event_type="run_resume", status="ok", request_id=rid(request))
        from .providers import describe

        return {"run_id": run_id, "run_state": state, "reply": outcome.reply, "reply_source": outcome.reply_source,
                "provider": describe(active),
                "actions": [a.public() for a in outcome.actions], "awaiting_approval": outcome.awaiting,
                "paused": outcome.paused, "partial": outcome.partial, "error_code": outcome.error_code}

    @app.get("/api/runs/{run_id}/report")
    def run_report(run_id: str, request: Request) -> dict[str, Any]:
        _check_run_id(run_id)
        run = hub(request).runs.get(run_id)
        if run is None:
            raise AppError(404, "not_found")
        return {"run_id": run_id, "state": run["state"], "report": run.get("report")}

    # ---------------------------------------------------------------- permissions
    @app.get("/api/permissions")
    def permissions(request: Request, lang: str = Query(default="en", pattern="^(en|de|ar)$")) -> dict[str, Any]:
        s = services(request)
        overrides = s.hub.tool_modes.modes() if s.hub.tool_modes is not None else {}
        tools = []
        for name in s.registry.names():
            spec = s.registry.get(name)
            tools.append({"tool": name, "permission": spec.permission.value, "scopes": sorted(spec.scopes),
                          "category": spec.category, "override": overrides.get(name, "inherit")})
        return {"scopes": s.hub.scopes.public(lang), "tools": tools}

    @app.patch("/api/permissions/tools")
    def tool_permission_patch(payload: ToolPatch, request: Request) -> dict[str, Any]:
        s = services(request)
        if s.registry.get(payload.tool) is None:
            raise AppError(404, "unknown_tool")
        s.hub.tool_modes.set(payload.tool, payload.mode)
        s.audit.record(event_type="permission_changed", status="ok", request_id=rid(request), tool=payload.tool,
                       error_code=f"tool:{payload.mode}")
        return {"tool": payload.tool, "override": payload.mode}

    @app.patch("/api/permissions")
    def permissions_patch(payload: ScopePatch, request: Request) -> dict[str, Any]:
        h = hub(request)
        try:
            h.scopes.set(payload.scope, payload.mode)
        except KeyError:
            raise AppError(404, "unknown_scope") from None
        except ValueError:
            raise AppError(422, "mode_not_allowed_for_scope") from None
        h.audit.record(event_type="permission_changed", status="ok", request_id=rid(request), tool=payload.scope,
                       error_code=payload.mode)
        return {"scopes": h.scopes.public()}

    # ---------------------------------------------------------------- folders
    @app.get("/api/folders")
    def folders(request: Request) -> dict[str, Any]:
        h = hub(request)
        return {"folders": [f.public() for f in h.folders.list()], "index": h.index.stats()}

    @app.post("/api/folders")
    def folder_add(payload: FolderCreate, request: Request) -> dict[str, Any]:
        h = hub(request)
        try:
            folder = h.folders.add(path=payload.path, label=payload.label, access=payload.access,
                                   external_ai=payload.external_ai, index_enabled=payload.index_enabled)
            if payload.watch:
                folder = h.folders.update(folder.id, watch=True)
            if payload.trusted_code:
                folder = h.folders.update(folder.id, trusted_code=True)
        except FolderError as exc:
            raise AppError(422, exc.code) from None
        h.audit.record(event_type="folder_authorized", status="ok", request_id=rid(request), tool=folder.label,
                       error_code=folder.access)
        return {"folder": folder.public()}

    @app.patch("/api/folders/{folder_id}")
    def folder_patch(folder_id: int, payload: FolderPatch, request: Request) -> dict[str, Any]:
        h = hub(request)
        try:
            folder = h.folders.update(folder_id, **payload.model_dump())
        except FolderError as exc:
            raise AppError(404 if exc.code == "folder_not_found" else 422, exc.code) from None
        h.audit.record(event_type="folder_changed", status="ok", request_id=rid(request), tool=folder.label)
        return {"folder": folder.public()}

    @app.delete("/api/folders/{folder_id}")
    def folder_delete(folder_id: int, request: Request) -> dict[str, Any]:
        h = hub(request)
        if not h.folders.remove(folder_id):
            raise AppError(404, "folder_not_found_or_managed")
        h.audit.record(event_type="folder_revoked", status="ok", request_id=rid(request))
        return {"removed": True}

    @app.post("/api/folders/{folder_id}/index")
    async def folder_index(folder_id: int, request: Request) -> dict[str, Any]:
        h = hub(request)
        folder = h.folders.get(folder_id)
        if folder is None:
            raise AppError(404, "folder_not_found")
        report = await asyncio.to_thread(h.index.refresh_folder, folder)
        return report.public()

    # ---------------------------------------------------------------- files (local view, never sent to a model)
    @app.get("/api/files/list")
    def files_list(request: Request, path: str = Query(min_length=1, max_length=1024)) -> dict[str, Any]:
        h = hub(request)
        try:
            base = h.guard.resolve(path, kind="dir")
        except ToolError as exc:
            raise _tool_error(exc) from None
        entries = []
        try:
            items = sorted(os.scandir(base.path), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
        except OSError:
            items = []
        for entry in items[:500]:
            if not h.guard.is_listable(entry, base.folder):
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
            try:
                stat = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            entries.append({"name": entry.name, "path": f"{base.virtual}/{entry.name}", "type": "dir" if is_dir else "file",
                            "size": None if is_dir else stat.st_size, "kind": None if is_dir else kind_for(entry.name),
                            "modified": stat.st_mtime})
        return {"path": base.virtual, "folder": base.folder.public(), "entries": entries}

    @app.get("/api/files/search")
    async def files_search(request: Request, q: str = Query(default="", max_length=300),
                           folder: str | None = Query(default=None, max_length=1024),
                           mode: Literal["auto", "name", "content", "semantic"] = "auto") -> dict[str, Any]:
        h = hub(request)
        try:
            folders = [h.guard.resolve(folder, kind="dir").folder] if folder else h.folders.list()
        except ToolError as exc:
            raise _tool_error(exc) from None
        for f in folders:
            if f.index_enabled:
                await asyncio.to_thread(h.index.refresh_folder, f, time_budget_s=20)
        hits = h.index.search(q, folder_ids=[f.id for f in folders], mode=mode, limit=30)
        return {"results": hits}

    @app.get("/api/files/document")
    async def files_document(request: Request, path: str = Query(min_length=1, max_length=1024)) -> dict[str, Any]:
        h = hub(request)
        try:
            resolved = h.guard.resolve(path, kind="file")
            doc = await asyncio.to_thread(h.index.ensure, resolved)
        except ToolError as exc:
            raise _tool_error(exc) from None
        chunks = [dict(c) for c in h.index.chunks(doc["id"])]
        text = "\n".join(c["text"] for c in chunks if c["kind"] == "text")
        return {"document": doc, "summary": extractive_summary(chunks, max_sentences=5), "key_terms": key_terms(text, 12),
                "injection_signals": injection_signals(text[:200_000])}

    @app.get("/api/files/download")
    def files_download(request: Request, path: str = Query(min_length=1, max_length=1024)) -> Response:
        """0.4: download a file from an authorized folder (e.g. a report JARVIS generated). Always served as an
        attachment with a neutral type, so nothing from a folder is ever rendered or executed in JARVIS's origin."""
        h = hub(request)
        try:
            resolved = h.guard.resolve(path, kind="file")
        except ToolError as exc:
            raise _tool_error(exc) from None
        size = os.path.getsize(resolved.path)
        if size > h.settings.file_max_mb * 1024 * 1024:
            raise AppError(413, "file_too_large")
        with open(resolved.path, "rb") as fh:
            data = fh.read()
        name = os.path.basename(resolved.path)
        ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", name)[:120] or "download"
        from urllib.parse import quote

        h.audit.record(event_type="file_download", status="ok", request_id=rid(request), item_count=1)
        return Response(data, media_type="application/octet-stream", headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @app.post("/api/files/upload")
    async def files_upload(request: Request, name: str = Query(min_length=1, max_length=200)) -> dict[str, Any]:
        h = hub(request)
        settings = h.settings
        if not _NAME_RE.fullmatch(name) or name.startswith(".") or name.strip() != name:
            raise AppError(422, "invalid_file_name")
        if kind_for(name) is None:
            raise AppError(422, "unsupported_type")
        body = await request.body()
        if len(body) > settings.upload_max_mb * 1024 * 1024:
            raise AppError(413, "payload_too_large")
        if not body:
            raise AppError(422, "empty_file")
        folder = h.folders.by_label("uploads")
        if folder is None:
            raise AppError(503, "uploads_folder_unavailable")
        stem, dot, ext = name.rpartition(".")
        candidate, n = name, 2
        while os.path.lexists(os.path.join(folder.path, candidate)):
            candidate = f"{stem} ({n}).{ext}" if dot else f"{name} ({n})"
            n += 1
        target = h.guard.resolve(f"uploads/{candidate}", write=True, must_exist=False)
        from .execution import write_new_file

        try:
            write_new_file(target.path, target.virtual, body)  # the owner's own upload into the uploads folder
        except ToolError as exc:
            raise _tool_error(exc) from None
        try:
            doc = await asyncio.to_thread(h.index.ensure, target)
        except ToolError as exc:
            raise _tool_error(exc) from None
        chunks = [dict(c) for c in h.index.chunks(doc["id"])]
        h.audit.record(event_type="file_uploaded", status="ok", request_id=rid(request), tool=doc["kind"])
        return {"document": doc, "summary": extractive_summary(chunks, max_sentences=5)}

    @app.get("/api/files/history")
    def files_history(request: Request) -> dict[str, Any]:
        return {"operations": hub(request).files.history(80)}

    @app.post("/api/files/undo")
    async def files_undo(payload: UndoRequest, request: Request) -> dict[str, Any]:
        h = hub(request)
        try:
            result = await asyncio.to_thread(h.files.undo, payload.batch_id)
        except ToolError as exc:
            raise _tool_error(exc) from None
        h.audit.record(event_type="file_undo", status="ok", request_id=rid(request), item_count=len(result["results"]))
        return result

    # ---------------------------------------------------------------- computer, system, screen
    @app.get("/api/computer")
    async def computer(request: Request) -> dict[str, Any]:
        h = hub(request)
        status = h.desktop.status()
        windows = None
        if h.desktop.available:
            try:
                windows = await asyncio.to_thread(h.desktop.windows)
            except ToolError:
                windows = None
        return {"status": status, "apps": h.desktop.apps(), "windows": windows, "history": list(h.desktop.history)[:50]}

    @app.get("/api/computer/apps/discover")
    def computer_apps_discover(request: Request) -> dict[str, Any]:
        """0.7.0: suggestions from the Start Menu, App Paths and Store apps. Nothing is added or started."""
        return {"suggestions": hub(request).desktop.discover_apps()}

    @app.patch("/api/computer/apps")
    def computer_apps(payload: AppPatch, request: Request) -> dict[str, Any]:
        h = hub(request)
        try:
            apps = h.desktop.configure_app(payload.id, enabled=payload.enabled, path=payload.path, name=payload.name,
                                           process=payload.process, accepts=payload.accepts, aumid=payload.aumid)
        except ToolError as exc:
            raise _tool_error(exc) from None
        h.audit.record(event_type="app_allowlist_changed", status="ok", request_id=rid(request), tool=payload.id)
        return {"apps": apps}

    @app.get("/api/system")
    async def system(request: Request) -> dict[str, Any]:
        return await asyncio.to_thread(hub(request).extras["system"].snapshot)

    @app.get("/api/screen")
    def screen(request: Request) -> dict[str, Any]:
        h = hub(request)
        return {"status": h.vision.status(), "shots": h.vision.recent()}

    @app.post("/api/screen/capture")
    async def screen_capture(payload: CaptureRequest, request: Request) -> dict[str, Any]:
        h = hub(request)

        class _Ctx:
            run_id = None
            request_id = rid(request)
            cancel = None

        try:
            shot = await asyncio.to_thread(lambda: h.vision.capture(_Ctx(), payload.target, None,
                                                                    monitor=payload.monitor, window_ref=payload.window))
        except ToolError as exc:
            raise _tool_error(exc) from None
        return shot

    @app.get("/api/screen/{shot_id}.png")
    def screen_image(shot_id: str, request: Request) -> Response:
        if not re.fullmatch(r"shot_[0-9a-f]{12}", shot_id):
            raise AppError(404, "not_found")
        try:
            png = hub(request).vision.image_bytes(shot_id, max_px=1600)
        except ToolError as exc:
            raise _tool_error(exc) from None
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.delete("/api/screen/{shot_id}")
    def screen_delete(shot_id: str, request: Request) -> dict[str, Any]:
        if not re.fullmatch(r"shot_[0-9a-f]{12}", shot_id):
            raise AppError(404, "not_found")
        return {"deleted": hub(request).vision.delete(shot_id)}

    # ---------------------------------------------------------------- web and actions
    @app.get("/api/web/sources")
    def web_sources(request: Request, run_id: str | None = Query(default=None, max_length=40)) -> dict[str, Any]:
        return {"sources": hub(request).web.sources(run_id)}

    @app.get("/api/actions")
    def actions(request: Request, limit: int = Query(default=60, ge=1, le=300)) -> dict[str, Any]:
        h = hub(request)
        with h.db.read() as conn:
            rows = conn.execute("SELECT timestamp, event_type, status, tool, agent, error_code, request_id FROM audit_events"
                                " WHERE event_type IN ('tool_call', 'approval_decision', 'screen_capture', 'emergency_stop',"
                                " 'external_transfer', 'file_undo', 'folder_authorized', 'permission_changed',"
                                " 'run_cancelled', 'automation_rearmed', 'file_uploaded')"
                                " ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return {"actions": [dict(r) for r in rows], "desktop": list(h.desktop.history)[:30],
                "files": h.files.history(30)}


async def continue_run(s: Any, run_id: str, rid: str, session_id: str) -> dict[str, Any]:
    """0.4: after a decision, continue the run once nothing is pending; the continuation reply is stored in the
    conversation like any other reply."""
    continuation, state = await s.orchestrator.continue_after_decision(run_id, request_id=rid)
    result: dict[str, Any] = {"run_id": run_id, "run_state": state}
    if continuation is not None:
        active = s.providers.active()
        from .sessions import add_message, session_exists

        with s.db.transaction() as conn:
            if session_exists(conn, session_id):
                add_message(conn, session_id=session_id, role="assistant", content=continuation.reply,
                            source=active.name if continuation.reply_source == "provider" else "system",
                            request_id=rid, clock=s.clock)
        from .providers import describe

        result["continuation"] = {
            "reply": continuation.reply, "reply_source": continuation.reply_source, "provider": describe(active),
            "actions": [a.public() for a in continuation.actions], "run_state": state,
            "awaiting_approval": continuation.awaiting, "paused": continuation.paused,
            "partial": continuation.partial, "error_code": continuation.error_code,
        }
    return result
