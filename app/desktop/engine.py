"""Computer Control Engine: bounded, verified, stoppable desktop automation.

Safety rules enforced here (in addition to the permission scopes and approvals):
- Only allowlisted applications can be launched, only with an authorized folder/file as argument.
- Keyboard/mouse input is only sent while the foreground window belongs to an allowlisted application and
  never to terminals, credential prompts, UAC, password managers or security settings.
- Windows-key shortcuts (Win+R etc.) and a few dangerous combinations are refused.
- A per-run action budget, per-action timeouts and repetition detection stop runaway loops.
- Consequential actions are verified by re-reading the UI state (window appeared, focused, state changed).
- STOP (UI, overlay window, API) latches a global stop: held keys/buttons are released, the overlay closes,
  every further automation call is refused until the owner re-arms automation.
- Moving the mouse into the top-left screen corner during automation triggers the same stop (fail-safe).
"""

from __future__ import annotations

import collections
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..config import PROJECT_ROOT, Settings
from ..settings_store import SettingsStore
from ..tool_errors import ToolError
from .base import BackendError, WindowInfo

DEFAULT_APPS: dict[str, dict[str, Any]] = {
    "vscode": {"name": "Visual Studio Code", "process": "Code.exe", "accepts": "folder_or_file",
               "paths": [r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe", r"%ProgramFiles%\Microsoft VS Code\Code.exe"]},
    "notepad": {"name": "Notepad", "process": "notepad.exe", "accepts": "file",
                "paths": [r"%SystemRoot%\System32\notepad.exe"]},
    "explorer": {"name": "File Explorer", "process": "explorer.exe", "accepts": "folder",
                 "paths": [r"%SystemRoot%\explorer.exe"]},
    "calculator": {"name": "Calculator", "process": "CalculatorApp.exe", "accepts": "none",
                   "paths": [r"%SystemRoot%\System32\calc.exe"]},
    "word": {"name": "Microsoft Word", "process": "WINWORD.EXE", "accepts": "file",
             "paths": [r"%ProgramFiles%\Microsoft Office\root\Office16\WINWORD.EXE",
                       r"%ProgramFiles(x86)%\Microsoft Office\root\Office16\WINWORD.EXE"]},
    "excel": {"name": "Microsoft Excel", "process": "EXCEL.EXE", "accepts": "file",
              "paths": [r"%ProgramFiles%\Microsoft Office\root\Office16\EXCEL.EXE",
                        r"%ProgramFiles(x86)%\Microsoft Office\root\Office16\EXCEL.EXE"]},
    "powerpoint": {"name": "Microsoft PowerPoint", "process": "POWERPNT.EXE", "accepts": "file",
                   "paths": [r"%ProgramFiles%\Microsoft Office\root\Office16\POWERPNT.EXE",
                             r"%ProgramFiles(x86)%\Microsoft Office\root\Office16\POWERPNT.EXE"]},
}
# Never type into, click into or focus-and-control these (case-insensitive process names).
PROTECTED_PROCESSES = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "wt.exe", "conhost.exe", "openconsole.exe",
    "bash.exe", "wsl.exe", "mintty.exe", "consent.exe", "logonui.exe", "credentialuibroker.exe", "lsass.exe",
    "sechealthui.exe", "securityhealthsystray.exe", "keepass.exe", "keepassxc.exe", "1password.exe",
    "bitwarden.exe", "regedit.exe", "mmc.exe", "taskmgr.exe", "msiexec.exe", "systemsettings.exe",
    "gnome-terminal", "xterm", "konsole", "terminal",
}
BLOCKED_COMBOS = [{"win"}, {"ctrl", "alt", "delete"}, {"ctrl", "shift", "esc"}, {"alt", "f4"}]
SAFE_OPEN_EXTS = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".txt", ".md", ".csv", ".png", ".jpg",
                  ".jpeg", ".gif", ".odt", ".ods", ".odp", ".rtf", ".json", ".xml", ".yaml", ".yml", ".mp3", ".mp4",
                  ".wav", ".webp", ".svg"}


def _expand(path: str) -> str:
    return os.path.expandvars(path)


class ComputerControl:
    def __init__(self, settings: Settings, hub: Any, backend: Any = None) -> None:
        self.settings = settings
        self.hub = hub
        self.store = SettingsStore(hub.db, hub.clock)
        # 0.5 (light mode): the Windows UI Automation stack (pywinauto/comtypes) is loaded on first use, not at
        # startup; mock/off are cheap and resolved now.
        self._load_lock = threading.Lock()
        self._backend: Any = backend
        self._loaded = backend is not None or settings.desktop_backend in ("off", "mock")
        if self._loaded and backend is None:
            self._backend = self._load_backend()
        self.history: collections.deque[dict[str, Any]] = collections.deque(maxlen=200)
        self._lock = threading.Lock()
        self._sessions: dict[str, dict[str, Any]] = {}
        self._overlay: subprocess.Popen[str] | None = None
        self.last_error: str | None = None
        self.launch_wait_s = 20.0  # how long a started application may take to show its window

    # ------------------------------------------------------------------ setup
    def _load_backend(self) -> Any:
        mode = self.settings.desktop_backend
        if mode == "off":
            return None
        if mode == "mock":
            from .mock import MockDesktop

            return MockDesktop()
        if sys.platform == "win32" and mode in ("auto", "windows"):
            try:
                from .windows import WindowsDesktop

                return WindowsDesktop()
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"windows_backend_failed:{type(exc).__name__}"
        return None

    @property
    def backend(self) -> Any:
        if not self._loaded:
            with self._load_lock:
                if not self._loaded:
                    self._backend = self._load_backend()
                    self._loaded = True
        return self._backend

    @backend.setter
    def backend(self, value: Any) -> None:
        self._backend = value
        self._loaded = True

    @property
    def available(self) -> bool:
        return self.backend is not None

    def status(self) -> dict[str, Any]:
        with self._lock:
            sessions = [{"run_id": k, "actions": v["actions"], "started": v["started"]} for k, v in self._sessions.items()]
        return {
            "available": self.available, "backend": getattr(self.backend, "name", None),
            "reason": None if self.available else (self.last_error or (
                "desktop control is implemented for Windows; this platform has no backend" if sys.platform != "win32"
                else "disabled")),
            "ui_automation": bool(getattr(self.backend, "uia", self.backend is not None)),
            "active": bool(sessions), "sessions": sessions, "stopped": self.hub.stop.latched,
            "max_actions_per_task": self.settings.desktop_max_actions_per_task,
            "action_timeout_s": self.settings.desktop_action_timeout_s,
            "overlay": self._overlay is not None and self._overlay.poll() is None,
        }

    # ------------------------------------------------------------------ allowlist
    def apps(self) -> list[dict[str, Any]]:
        config = self.store.get("desktop_apps", {}) or {}
        apps = []
        for app_id, info in {**DEFAULT_APPS, **config.get("custom", {})}.items():
            enabled = config.get("enabled", {}).get(app_id, app_id in ("vscode", "notepad", "explorer", "calculator"))
            exe = self._resolve_exe(app_id, info, config.get("paths", {}).get(app_id))
            apps.append({"id": app_id, "name": info["name"], "process": info["process"], "accepts": info["accepts"],
                         "enabled": bool(enabled), "installed": exe is not None,
                         "custom": app_id in config.get("custom", {})})
        return apps

    def configure_app(self, app_id: str, *, enabled: bool | None = None, path: str | None = None,
                      name: str | None = None, process: str | None = None, accepts: str = "file",
                      aumid: str | None = None) -> list[dict[str, Any]]:
        """Owner-only (API/UI). Custom apps need an existing absolute .exe path."""
        config = self.store.get("desktop_apps", {}) or {}
        config.setdefault("enabled", {})
        config.setdefault("custom", {})
        config.setdefault("paths", {})
        if app_id not in DEFAULT_APPS and app_id not in config["custom"] and aumid:
            # 0.7.0: a Store app, started via explorer.exe shell:AppsFolder\<AppUserModelID>
            if not re.fullmatch(r"[A-Za-z0-9._\-]+_[a-z0-9]{13}![A-Za-z0-9._\-]+", aumid):
                raise ToolError("invalid_app_id")
            if process and process.lower() in PROTECTED_PROCESSES:
                raise ToolError("protected_application")
            config["custom"][app_id] = {"name": name or app_id, "process": process or "", "accepts": "none",
                                        "aumid": aumid, "paths": []}
        elif app_id not in DEFAULT_APPS and app_id not in config["custom"]:
            if not (path and name and process):
                raise ToolError("custom_app_needs_name_path_process")
            if not os.path.isabs(path) or not os.path.isfile(path) or not path.lower().endswith(".exe"):
                raise ToolError("invalid_executable")
            if process.lower() in PROTECTED_PROCESSES or Path(path).name.lower() in PROTECTED_PROCESSES:
                raise ToolError("protected_application")
            config["custom"][app_id] = {"name": name, "process": process, "accepts": accepts, "paths": [path]}
        elif path:
            if not os.path.isfile(path) or not path.lower().endswith(".exe"):
                raise ToolError("invalid_executable")
            config["paths"][app_id] = path
        if enabled is not None:
            config["enabled"][app_id] = enabled
        self.store.set("desktop_apps", config)
        return self.apps()

    def _resolve_exe(self, app_id: str, info: dict[str, Any], override: str | None = None) -> str | None:
        if info.get("aumid"):
            return "explorer.exe"  # Store app: launched through the shell
        if getattr(self.backend, "name", "") == "mock":
            return f"C:/Mock/{info['process']}"
        for candidate in ([override] if override else []) + list(info.get("paths", [])):
            path = _expand(candidate)
            if os.path.isfile(path):
                return path
        return None

    def _app(self, app_id: str) -> tuple[dict[str, Any], str]:
        app = next((a for a in self.apps() if a["id"] == app_id), None)
        if app is None:
            raise ToolError("app_not_allowlisted")
        if not app["enabled"]:
            raise ToolError("app_disabled")
        config = self.store.get("desktop_apps", {}) or {}
        info = {**DEFAULT_APPS, **config.get("custom", {})}[app_id]
        exe = self._resolve_exe(app_id, info, config.get("paths", {}).get(app_id))
        if exe is None:
            raise ToolError("app_not_installed")
        return {**app, **info}, exe

    # ------------------------------------------------------------------ sessions, indicator, limits
    def _session(self, run_id: str | None) -> dict[str, Any]:
        key = run_id or "adhoc"
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                session = {"actions": 0, "started": time.time(), "recent": collections.deque(maxlen=6)}
                self._sessions[key] = session
                self._start_overlay()
            return session

    def end(self, run_id: str | None) -> None:
        with self._lock:
            self._sessions.pop(run_id or "adhoc", None)
            empty = not self._sessions
        if empty:
            self._stop_overlay()

    def _start_overlay(self) -> None:
        if not self.settings.desktop_overlay or getattr(self.backend, "name", "") in ("mock", None):
            return
        if self._overlay is not None and self._overlay.poll() is None:
            return
        try:
            self._overlay = subprocess.Popen(  # noqa: S603 - our own module, no shell
                [sys.executable, "-m", "app.desktop.overlay"], cwd=str(PROJECT_ROOT),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError:
            self._overlay = None
            return
        proc = self._overlay

        def watch() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                if line.strip() == "STOP":
                    self.hub.stop.stop("overlay_stop")
                    return

        threading.Thread(target=watch, daemon=True).start()

    def _stop_overlay(self) -> None:
        proc, self._overlay = self._overlay, None
        if proc is not None and proc.poll() is None:
            proc.terminate()

    def emergency_release(self) -> None:
        if self._loaded and self._backend is not None:  # never load the backend just to stop it
            try:
                self._call(self.backend.release_all, timeout=3.0)
            except ToolError:
                pass
        with self._lock:
            self._sessions.clear()
        self._stop_overlay()

    def _check(self, ctx: Any, name: str, signature: str, *, consequential: bool) -> dict[str, Any]:
        if self.backend is None:
            raise ToolError("desktop_unavailable")
        if self.hub.stop.latched:
            raise ToolError("emergency_stop_active")
        if ctx is not None and ctx.cancel is not None:
            ctx.cancel.raise_if_cancelled()
        session = self._session(getattr(ctx, "run_id", None))
        if session["actions"] >= self.settings.desktop_max_actions_per_task:
            raise ToolError("action_budget_exhausted")
        recent = session["recent"]
        if consequential and list(recent).count(signature) >= 3:
            raise ToolError("repetition_detected")
        if consequential and getattr(self.backend, "name", "") == "windows":
            x, y = self._call(self.backend.mouse_position, timeout=2.0)
            if x <= 2 and y <= 2:  # fail-safe corner
                self.hub.stop.stop("failsafe_corner")
                raise ToolError("emergency_stop_active")
        session["actions"] += 1
        recent.append(signature)
        return session

    def _call(self, fn: Callable[..., Any], *args: Any, timeout: float | None = None) -> Any:
        result: dict[str, Any] = {}

        def target() -> None:
            if sys.platform == "win32":
                try:
                    import ctypes

                    ctypes.windll.ole32.CoInitializeEx(None, 0x2)
                except Exception:  # noqa: BLE001
                    pass
            try:
                result["value"] = fn(*args)
            except BaseException as exc:  # noqa: BLE001 - re-raised in the caller's thread
                result["error"] = exc

        worker = threading.Thread(target=target, daemon=True)
        worker.start()
        worker.join(timeout or self.settings.desktop_action_timeout_s)
        if worker.is_alive():
            raise ToolError("action_timeout")
        if "error" in result:
            error = result["error"]
            if isinstance(error, BackendError):
                raise ToolError(error.code)
            if isinstance(error, ToolError):
                raise error
            raise ToolError(f"backend_error:{type(error).__name__}")
        return result.get("value")

    def _act(self, action: str, target: str, fn: Callable[..., Any], *args: Any, timeout: float | None = None) -> Any:
        """A desktop side effect (input, launch, window change): refused after cancellation, logged before and
        after (0.5). Its outcome after a crash cannot be checked from outside, so it is 'unknown' then."""
        from ..execution import perform

        return perform("desktop_input", {"action": action, "target": str(target)[:120]},
                       lambda: self._call(fn, *args, timeout=timeout))

    def _log(self, ctx: Any, action: str, target: str, status: str, verified: bool | None, detail: str = "") -> None:
        self.history.appendleft({"at": time.time(), "run_id": getattr(ctx, "run_id", None), "action": action,
                                 "target": target[:120], "status": status, "verified": verified, "detail": detail[:200]})

    def _wait(self, ctx: Any, predicate: Callable[[list[WindowInfo]], WindowInfo | None], seconds: float
              ) -> WindowInfo | None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if ctx is not None and ctx.cancel is not None and ctx.cancel.cancelled:
                return None
            if self.hub.stop.latched:
                return None
            found = predicate(self._call(self.backend.list_windows))
            if found is not None:
                return found
            time.sleep(0.1)
        return None

    # ------------------------------------------------------------------ read-only observation
    def windows(self) -> list[dict[str, Any]]:
        if self.backend is None:
            raise ToolError("desktop_unavailable")
        return [w.public() for w in self._call(self.backend.list_windows)]

    def active_window(self) -> dict[str, Any] | None:
        if self.backend is None:
            raise ToolError("desktop_unavailable")
        win = self._call(self.backend.foreground)
        return win.public() if win else None

    def find_window(self, target: str | int) -> WindowInfo:
        windows = self._call(self.backend.list_windows)
        if isinstance(target, int) or (isinstance(target, str) and target.isdigit()):
            found = next((w for w in windows if w.handle == int(target)), None)
        else:
            needle = str(target).lower()
            found = next((w for w in windows if needle in w.title.lower() or needle == w.process.lower()), None)
        if found is None:
            raise ToolError("window_not_found")
        return found

    def elements(self, target: str | int, *, limit: int = 120) -> dict[str, Any]:
        if self.backend is None:
            raise ToolError("desktop_unavailable")
        win = self.find_window(target)
        items = self._call(self.backend.ui_elements, win.handle)
        return {"window": win.public(), "elements": [e.public() for e in items[:limit]],
                "method": "UI Automation tree" if getattr(self.backend, "uia", True) else "unavailable"}

    # ------------------------------------------------------------------ actions
    def launch(self, ctx: Any, app_id: str, target_path: str | None) -> dict[str, Any]:
        app, exe = self._app(app_id)
        argv = [exe, f"shell:AppsFolder\\{app['aumid']}"] if app.get("aumid") else [exe]
        if target_path:
            resolved = self.hub.guard.resolve(target_path)
            if app["accepts"] == "none":
                raise ToolError("app_takes_no_path")
            if app["accepts"] == "folder" and not resolved.path.is_dir():
                raise ToolError("app_expects_folder")
            if app["accepts"] == "file" and not resolved.path.is_file():
                raise ToolError("app_expects_file")
            argv.append(str(resolved.path))
        self._check(ctx, "launch", f"launch:{app_id}:{target_path}", consequential=True)
        before = {w.handle for w in self._call(self.backend.list_windows)}
        pid = self._act("launch", app["name"], self.backend.launch, argv, None)
        folder_name = Path(argv[1]).name.lower() if len(argv) > 1 and not app.get("aumid") else None
        proc = (app["process"] or "").lower()

        def appeared(windows: list[WindowInfo]) -> WindowInfo | None:
            for w in windows:
                if w.handle in before or w.process.lower() != proc:
                    continue
                if folder_name is None or folder_name in w.title.lower():
                    return w
            # Single-instance apps (VS Code, Explorer) may reuse an existing window and retitle it.
            for w in windows:
                if w.process.lower() == proc and folder_name and folder_name in w.title.lower():
                    return w
            return None

        window = self._wait(ctx, appeared, self.launch_wait_s)
        verified = window is not None
        self._log(ctx, "launch", app["name"], "ok" if verified else "unverified", verified)
        return {"app": app["name"], "pid": pid, "opened": target_path, "verified": verified,
                "window": window.public() if window else None,
                "note": None if verified else f"no matching window appeared within {self.launch_wait_s:.0f} s "
                        "(application failure or slow start)"}

    def open_path(self, ctx: Any, target_path: str) -> dict[str, Any]:
        resolved = self.hub.guard.resolve(target_path)
        if resolved.path.is_file() and resolved.path.suffix.lower() not in SAFE_OPEN_EXTS:
            raise ToolError("file_type_not_openable")  # never "open" executables, scripts or shortcuts
        self._check(ctx, "open", f"open:{target_path}", consequential=True)
        before = {w.handle for w in self._call(self.backend.list_windows)}
        self._act("open", resolved.virtual, self.backend.open_path, str(resolved.path))
        name = resolved.path.stem.lower() if resolved.path.is_file() else resolved.path.name.lower()
        window = self._wait(ctx, lambda ws: next((w for w in ws if w.handle not in before and name in w.title.lower()),
                                                 None), min(15.0, self.launch_wait_s))
        self._log(ctx, "open", resolved.virtual, "ok" if window else "unverified", window is not None)
        return {"opened": resolved.virtual, "verified": window is not None,
                "window": window.public() if window else None}

    def _controllable(self, win: WindowInfo) -> None:
        if win.process.lower() in PROTECTED_PROCESSES:
            raise ToolError("protected_window")
        allowed = {a["process"].lower() for a in self.apps() if a["enabled"] and a["process"]}
        if win.process.lower() not in allowed:
            raise ToolError("window_app_not_allowlisted")
        if win.responding is False:
            raise ToolError("application_not_responding")

    def focus(self, ctx: Any, target: str | int) -> dict[str, Any]:
        win = self.find_window(target)
        if win.process.lower() in PROTECTED_PROCESSES:
            raise ToolError("protected_window")
        self._check(ctx, "focus", f"focus:{win.handle}", consequential=True)
        self._act("focus", win.title, self.backend.focus, win.handle)
        now = self._call(self.backend.foreground)
        verified = now is not None and now.handle == win.handle
        self._log(ctx, "focus", win.title, "ok" if verified else "unverified", verified)
        return {"window": win.title, "verified": verified}

    def close(self, ctx: Any, target: str | int) -> dict[str, Any]:
        """0.7.0: close a window of an allowlisted application politely (like clicking X). Never force-kills: if
        the application asks to save, the dialog is reported and left to the owner."""
        win = self.find_window(target)
        self._controllable(win)
        self._check(ctx, "close", f"close:{win.handle}", consequential=True)
        dialogs_before = len(self._call(self.backend.dialogs))
        self._act("close", win.title, self.backend.close_window, win.handle)
        gone = self._wait(ctx, lambda ws: True if all(w.handle != win.handle for w in ws) else None,
                          min(10.0, self.launch_wait_s))
        dialogs = self._call(self.backend.dialogs)
        asked = len(dialogs) > dialogs_before
        self._log(ctx, "close", win.title, "ok" if gone else ("asked" if asked else "unverified"), bool(gone))
        return {"window": win.title, "closed": bool(gone),
                "dialog": dialogs[-1] if asked else None,
                "note": None if gone else ("the application asks a question (e.g. save changes?) - "
                                           "answer it yourself or tell me which button" if asked else
                                           "the window is still open")}

    def discover_apps(self, *, env: dict[str, str] | None = None, winreg: Any = None,
                      run_powershell: Any = None) -> list[dict[str, Any]]:
        """0.7.0: suggestions from the Start Menu, App Paths and Store apps (owner adds them; agents cannot)."""
        from . import discovery

        if winreg is None and sys.platform == "win32":  # pragma: no cover - Windows
            import winreg as _winreg

            winreg = _winreg
        if run_powershell is None and sys.platform == "win32":  # pragma: no cover - Windows
            run_powershell = _powershell_json
        if env is None and sys.platform != "win32" and winreg is None and run_powershell is None:
            return []
        known = {a["id"] for a in self.apps()}
        known_paths = {str(p).lower() for a in self.apps() for p in [a.get("path")] if p}
        found = discovery.discover(env=env, winreg=winreg, run_powershell=run_powershell)
        for app in found:
            app["already_added"] = app["suggested_id"] in known or (app.get("path") or "").lower() in known_paths
        return found

    def set_state(self, ctx: Any, target: str | int, state: str) -> dict[str, Any]:
        win = self.find_window(target)
        self._check(ctx, "window_state", f"state:{win.handle}:{state}", consequential=True)
        self._act("window_state", win.title, self.backend.set_state, win.handle, state)
        after = self.find_window(win.handle)
        verified = {"minimize": after.minimized, "maximize": after.maximized,
                    "restore": not after.minimized and not after.maximized}[state]
        self._log(ctx, state, win.title, "ok" if verified else "unverified", verified)
        return {"window": win.title, "state": state, "verified": verified}

    def invoke(self, ctx: Any, target: str | int, name: str, control_type: str | None) -> dict[str, Any]:
        win = self.find_window(target)
        self._controllable(win)
        self._check(ctx, "invoke", f"invoke:{win.handle}:{name}", consequential=True)
        self._act("invoke", f"{win.title} > {name}", self.backend.invoke_element, win.handle, name, control_type)
        self._log(ctx, "invoke", f"{win.title} › {name}", "ok", None)
        return {"window": win.title, "element": name, "verified": None,
                "note": "the control was invoked through UI Automation; check its effect with a fresh observation"}

    # ------------------------------------------------------------------ 0.4: menus, dialogs, Explorer
    def menu(self, ctx: Any, target: str | int, path: list[str]) -> dict[str, Any]:
        """Menu bar (path []: read-only) or the items under a menu path (opens menus: needs approval)."""
        if self.backend is None:
            raise ToolError("desktop_unavailable")
        win = self.find_window(target)
        if path:
            self._controllable(win)
            self._check(ctx, "menu", f"menu:{win.handle}:{'/'.join(path)}", consequential=True)
        try:
            items = (self._act("menu", f"{win.title} > {'/'.join(path)}", self.backend.menu_items, win.handle, list(path))
                     if path else self._call(self.backend.menu_items, win.handle, list(path)))
        except BackendError as exc:
            raise ToolError(exc.code) from None
        if path:
            self._log(ctx, "menu", f"{win.title} › {' › '.join(path)}", "ok", True)
        return {"window": win.title, "path": list(path), "items": [e.name for e in items],
                "enabled": [e.name for e in items if e.enabled], "verified": True,
                "method": "UI Automation menu tree"}

    def dialogs(self) -> dict[str, Any]:
        if self.backend is None:
            raise ToolError("desktop_unavailable")
        try:
            found = self._call(self.backend.dialogs)
        except BackendError as exc:
            raise ToolError(exc.code) from None
        for dialog in found:
            dialog["protected"] = str(dialog.get("process", "")).lower() in PROTECTED_PROCESSES
        return {"dialogs": found, "count": len(found)}

    def reveal(self, ctx: Any, target_path: str) -> dict[str, Any]:
        """Open File Explorer at an authorized file (selected) or folder."""
        resolved = self.hub.guard.resolve(target_path)
        app, exe = self._app("explorer")
        argv = [exe, str(resolved.path)] if resolved.path.is_dir() else [exe, f"/select,{resolved.path}"]
        self._check(ctx, "reveal", f"reveal:{target_path}", consequential=True)
        before = {w.handle for w in self._call(self.backend.list_windows)}
        self._act("reveal", resolved.virtual, self.backend.launch, argv, None)
        name = (resolved.path if resolved.path.is_dir() else resolved.path.parent).name.lower()

        def appeared(windows: list[WindowInfo]) -> WindowInfo | None:
            for w in windows:
                if w.handle not in before and w.process.lower() == app["process"].lower():
                    return w
            return next((w for w in windows if w.process.lower() == app["process"].lower()
                         and name and name in w.title.lower()), None)

        win = self._wait(ctx, appeared, self.launch_wait_s)
        verified = win is not None
        self._log(ctx, "reveal", resolved.virtual, "ok" if verified else "unverified", verified)
        return {"path": resolved.virtual, "window": win.title if win else None, "verified": verified}

    def set_text(self, ctx: Any, target: str | int, name: str, control_type: str | None, text: str) -> dict[str, Any]:
        win = self.find_window(target)
        self._controllable(win)
        self._check(ctx, "set_text", f"set_text:{win.handle}:{name}:{hash(text)}", consequential=True)
        self._act("set_text", f"{win.title} > {name}", self.backend.set_element_text, win.handle, name, control_type, text)
        items = self._call(self.backend.ui_elements, win.handle)
        current = next((e for e in items if e.name == name), None)
        verified = current is not None and (current.value or "") == text
        self._log(ctx, "set_text", f"{win.title} › {name}", "ok" if verified else "unverified", verified)
        return {"window": win.title, "element": name, "verified": verified}

    def type_text(self, ctx: Any, text: str) -> dict[str, Any]:
        win = self._call(self.backend.foreground)
        if win is None:
            raise ToolError("no_foreground_window")
        self._controllable(win)
        self._check(ctx, "type", f"type:{hash(text)}", consequential=True)
        self._act("type", win.title, self.backend.type_text, text,
                  timeout=max(self.settings.desktop_action_timeout_s, len(text) / 20))
        self._log(ctx, "type", win.title, "ok", None, f"{len(text)} chars")
        return {"window": win.title, "characters": len(text), "verified": None,
                "note": "keystrokes were sent; the target application decides what they do"}

    def press_keys(self, ctx: Any, keys: list[str]) -> dict[str, Any]:
        normalized = {k.lower() for k in keys}
        if any(combo <= normalized for combo in BLOCKED_COMBOS) or normalized & {"win", "lwin", "rwin"}:
            raise ToolError("key_combination_blocked")
        win = self._call(self.backend.foreground)
        if win is None:
            raise ToolError("no_foreground_window")
        self._controllable(win)
        self._check(ctx, "keys", f"keys:{'+'.join(keys)}", consequential=True)
        self._act("keys", win.title, self.backend.press_keys, keys)
        self._log(ctx, "keys", win.title, "ok", None, "+".join(keys))
        return {"window": win.title, "keys": keys, "verified": None}

    def click(self, ctx: Any, x: int, y: int, button: str) -> dict[str, Any]:
        width, height = self._call(self.backend.screen_size)
        if not (0 <= x < width and 0 <= y < height):
            raise ToolError("coordinates_off_screen")
        windows = self._call(self.backend.list_windows)
        under = next((w for w in windows if not w.minimized and w.rect[0] <= x < w.rect[0] + w.rect[2]
                      and w.rect[1] <= y < w.rect[1] + w.rect[3] and w.foreground), None)
        if under is None:
            raise ToolError("click_target_not_foreground_window")
        self._controllable(under)
        self._check(ctx, "click", f"click:{x}:{y}", consequential=True)
        self._act("click", f"{under.title} @{x},{y}", self.backend.click, x, y, button)
        self._log(ctx, "click", f"{under.title} @{x},{y}", "ok", None)
        return {"window": under.title, "x": x, "y": y, "verified": None,
                "note": "coordinate click (UI Automation is preferred where available)"}

    def volume(self, ctx: Any, action: str, level: int | None) -> dict[str, Any]:
        self._check(ctx, "volume", f"volume:{action}:{level}", consequential=False)
        result = self._act("volume", action, self.backend.volume, action, level, timeout=15.0)
        verified = result.get("exact", False) and (action != "set" or result.get("level") == level)
        self._log(ctx, "volume", action, "ok", verified)
        return {**result, "action": action, "verified": verified}

    def clipboard_get(self, ctx: Any) -> str:
        self._check(ctx, "clipboard_read", "clipboard_read", consequential=False)
        return str(self._call(self.backend.clipboard_get))

    def clipboard_set(self, ctx: Any, text: str) -> dict[str, Any]:
        self._check(ctx, "clipboard_write", f"clip:{hash(text)}", consequential=False)
        self._act("clipboard_write", f"{len(text)} chars", self.backend.clipboard_set, text)
        verified = self._call(self.backend.clipboard_get) == text
        self._log(ctx, "clipboard_write", f"{len(text)} chars", "ok" if verified else "unverified", verified)
        return {"characters": len(text), "verified": verified}


def _powershell_json(command: str) -> Any:  # pragma: no cover - Windows
    import json as _json

    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                          capture_output=True, text=True, timeout=30, check=False,
                          creationflags=0x08000000)
    return _json.loads(done.stdout or "null")
