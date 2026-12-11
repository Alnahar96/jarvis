"""0.6: desktop experience - optional tray icon, global hotkeys and the compact quick window.

Runs inside the server process and calls the same code paths as the dashboard (mode manager, microphone mute,
the shared emergency stop), so every action is audited the same way and nothing gains extra permissions.

- Tray (optional, `pip install -e ".[desktop]"`, JARVIS_TRAY=auto|on|off): open the dashboard or the quick window,
  switch operating mode, mute the microphone, stop a screen watch, emergency STOP, quit. The icon is crossed out
  while the microphone is muted and its ring turns red after an emergency stop; the tooltip says the same in
  words (colour alone is not accessible). On Windows "auto" starts it when pystray is installed.
- Global hotkeys (Windows only, RegisterHotKey from user32 via ctypes, no extra package): defaults
  Ctrl+Alt+J quick window, Ctrl+Alt+M microphone mute, Ctrl+Alt+End emergency STOP. A combination another program
  already owns is reported as "taken" - never stolen. JARVIS_HOTKEYS="" switches them off.
- Quick window: /quick, opened as a small app window (Edge or Chrome --app) or a normal browser tab.

Nothing here can be tested on the Linux build machine against a real Windows shell: the menu model, actions,
hotkey parsing and conflict handling are tested with fakes; the Windows tray/hotkey behaviour is a manual test.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("jarvis.shell")

HOTKEY_DEFAULT = "ctrl+alt+j=quick, ctrl+alt+m=mute, ctrl+alt+end=stop"
HOTKEY_ACTIONS = ("quick", "dashboard", "mute", "stop", "stop_watch")

TEXT = {
    "en": {"open": "Open JARVIS", "quick": "Quick window", "mode": "Operating mode", "mute": "Mute microphone",
           "watch": "Stop screen watch", "stop": "EMERGENCY STOP", "quit": "Quit JARVIS", "muted": "microphone muted",
           "stopped": "STOPPED", "watching": "watching the screen", "private": "private"},
    "de": {"open": "JARVIS öffnen", "quick": "Schnellfenster", "mode": "Betriebsmodus", "mute": "Mikrofon stumm",
           "watch": "Bildschirmbeobachtung beenden", "stop": "NOTSTOPP", "quit": "JARVIS beenden",
           "muted": "Mikrofon stumm", "stopped": "GESTOPPT", "watching": "beobachtet den Bildschirm",
           "private": "privat"},
    "ar": {"open": "فتح JARVIS", "quick": "النافذة السريعة", "mode": "وضع التشغيل", "mute": "كتم الميكروفون",
           "watch": "إيقاف مراقبة الشاشة", "stop": "إيقاف طارئ", "quit": "إنهاء JARVIS", "muted": "الميكروفون مكتوم",
           "stopped": "متوقف", "watching": "يراقب الشاشة", "private": "خاص"},
}


# ---------------------------------------------------------------------- actions (shared by tray, hotkeys)
class ShellActions:
    def __init__(self, settings: Any, hub: Any, voice: Any, store: Any = None, *,
                 browser_open: Callable[[str], Any] = webbrowser.open, popen: Callable[..., Any] = subprocess.Popen,
                 quit_fn: Callable[[], None] | None = None) -> None:
        self.settings, self.hub, self.voice, self.store = settings, hub, voice, store
        self._open, self._popen = browser_open, popen
        self._quit = quit_fn or (lambda: signal.raise_signal(signal.SIGINT))  # uvicorn shuts down gracefully
        self.loop: asyncio.AbstractEventLoop | None = None
        self.last: dict[str, Any] = {}

    @property
    def base_url(self) -> str:
        return f"http://{self.settings.host}:{self.settings.port}"

    def language(self) -> str:
        lang = self.store.get("ui_language", "en") if self.store is not None else "en"
        return lang if lang in TEXT else "en"

    def state(self) -> dict[str, Any]:
        modes = self.hub.modes
        current = modes.state()
        privacy = self.hub.privacy.status() if getattr(self.hub, "privacy", None) is not None else {}
        resources = getattr(self.hub, "resources", None)
        return {"mode": current.get("current"),
                "modes": [(m["name"], m.get("label") or m["name"]) for m in current.get("modes", [])],
                "muted": bool(self.voice.muted), "stopped": bool(self.hub.stop.latched),
                "watching": bool(self.hub.vision.watch.state.get("watching")) if self.hub.vision else False,
                "private": bool(privacy.get("private")),
                "level": getattr(resources, "level", "normal") if resources is not None else "normal"}

    def run(self, name: str, *args: Any) -> Any:
        """Entry point for the tray and hotkeys: never raises into the UI thread; the outcome is remembered."""
        try:
            result = getattr(self, name)(*args)
            self.last = {"action": name, "ok": True}
            return result
        except Exception as exc:  # noqa: BLE001
            self.last = {"action": name, "ok": False, "error": str(exc) or type(exc).__name__}
            log.warning("desktop shell action %s failed: %s", name, exc)
            return None

    def dashboard(self) -> None:
        self._open(self.base_url + "/")

    def quick(self) -> None:
        url = self.base_url + "/quick"
        browser = app_browser()
        if browser is not None:  # small app window without tabs or address bar
            self._popen([browser, f"--app={url}", "--window-size=400,640"], stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        else:
            self._open(url)

    def mute(self) -> dict[str, Any]:
        return self.voice.set_muted(not self.voice.muted)

    def set_mode(self, name: str) -> dict[str, Any]:
        return self.hub.modes.select(name, by="owner")

    def stop_watch(self) -> dict[str, Any]:
        return self.hub.vision.watch.stop()

    def stop(self) -> dict[str, Any]:
        from ..api_v3 import emergency_stop_all

        coro = emergency_stop_all(self.hub, "desktop_shell")
        if self.loop is not None and self.loop.is_running():
            return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=60)
        return asyncio.run(coro)

    def quit(self) -> None:
        self._quit()


def app_browser() -> str | None:
    """Edge or Chrome for an --app window (Windows paths first), else None."""
    candidates: list[str] = []
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                     os.environ.get("LOCALAPPDATA")):
            if base:
                candidates += [str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                               str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")]
    for path in candidates:
        if Path(path).is_file():
            return path
    for name in ("msedge", "google-chrome", "chromium", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


# ---------------------------------------------------------------------- tray menu (pure model)
@dataclass
class Item:
    label: str
    action: str | None = None        # ShellActions method name
    arg: str | None = None
    checked: bool | None = None      # None = not a check item
    radio: bool = False
    enabled: bool = True
    default: bool = False
    children: list[Item] = field(default_factory=list)


def build_menu(state: dict[str, Any], lang: str = "en") -> list[Item]:
    tx = TEXT.get(lang, TEXT["en"])
    modes = [Item(label, "set_mode", name, checked=state["mode"] == name, radio=True)
             for name, label in state["modes"]]
    return [
        Item(tx["open"], "dashboard", default=True),
        Item(tx["quick"], "quick"),
        Item(tx["mode"], children=modes),
        Item(tx["mute"], "mute", checked=state["muted"]),
        Item(tx["watch"], "stop_watch", enabled=state["watching"]),
        Item(tx["stop"], "stop", enabled=not state["stopped"]),
        Item(tx["quit"], "quit"),
    ]


def tray_title(state: dict[str, Any], lang: str = "en") -> str:
    tx = TEXT.get(lang, TEXT["en"])
    label = dict(state["modes"]).get(state["mode"], state["mode"])
    parts = [f"JARVIS - {label}"]
    if state["stopped"]:
        parts.append(tx["stopped"])
    if state["muted"]:
        parts.append(tx["muted"])
    if state["watching"]:
        parts.append(tx["watching"])
    return " · ".join(parts)[:120]  # Windows tooltips are limited to 127 characters


def tray_image(state: dict[str, Any]) -> Any:
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    ring = (239, 68, 68) if state["stopped"] else (34, 211, 238)
    draw.ellipse([4, 4, 60, 60], fill=(11, 25, 44), outline=ring, width=6)
    draw.rectangle([28, 16, 36, 40], fill=ring)          # a simple "J"
    draw.arc([16, 30, 36, 50], 0, 180, fill=ring, width=8)
    if state["muted"]:
        draw.line([10, 54, 54, 10], fill=(239, 68, 68), width=6)
    return img


class Tray:
    """pystray icon (separate thread). `factory(title, image, menu_items, on_click)` builds an icon-like object
    with run_detached()/stop()/update_menu(); tests pass a fake."""

    def __init__(self, actions: ShellActions, *, factory: Any = None, interval_s: float = 2.0) -> None:
        self.actions = actions
        self.factory = factory
        self.interval_s = interval_s
        self.icon: Any = None
        self.status: dict[str, Any] = {"running": False, "reason": None}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._shown: tuple[Any, ...] | None = None

    def start(self) -> dict[str, Any]:
        factory = self.factory or pystray_factory()
        if isinstance(factory, str):
            self.status = {"running": False, "reason": factory}
            return self.status
        state = self.actions.state()
        lang = self.actions.language()
        try:
            self.icon = factory(tray_title(state, lang), tray_image(state), build_menu(state, lang), self.click)
            self.icon.run_detached()
        except Exception as exc:  # noqa: BLE001 - no notification area, no display, ...
            self.status = {"running": False, "reason": f"could not create the tray icon: {type(exc).__name__}"}
            return self.status
        self._shown = self._key(state, lang)
        self.status = {"running": True, "reason": None}
        self._thread = threading.Thread(target=self._refresh_loop, name="jarvis-tray", daemon=True)
        self._thread.start()
        return self.status

    def click(self, item: Item) -> None:
        if item.action:
            self.actions.run(item.action, *([item.arg] if item.arg else []))
        self.refresh()

    @staticmethod
    def _key(state: dict[str, Any], lang: str) -> tuple[Any, ...]:
        return (state["mode"], state["muted"], state["stopped"], state["watching"], lang)

    def refresh(self) -> bool:
        if self.icon is None:
            return False
        state = self.actions.state()
        lang = self.actions.language()
        key = self._key(state, lang)
        if key == self._shown:
            return False
        self._shown = key
        self.icon.title = tray_title(state, lang)
        self.icon.icon = tray_image(state)
        self.icon.update_menu(build_menu(state, lang))
        return True

    def _refresh_loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            try:
                self.refresh()
            except Exception:  # noqa: BLE001
                log.debug("tray refresh failed", exc_info=True)

    def stop(self) -> None:
        self._stop.set()
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:  # noqa: BLE001
                pass
            self.icon = None
        self.status = {"running": False, "reason": "stopped"}


def pystray_factory() -> Any:
    """Real tray via pystray; returns a reason string when it cannot be used."""
    try:
        import pystray  # type: ignore[import-not-found]
    except ImportError:
        return 'pystray is not installed (pip install -e ".[desktop]")'
    except Exception as exc:  # noqa: BLE001 - e.g. no X display on Linux
        return f"no tray available here ({type(exc).__name__})"

    def convert(entries: list[Item], on_click: Callable[[Item], None]) -> list[Any]:
        def action(entry: Item) -> Callable[[Any, Any], None]:
            def run(_icon: Any, _item: Any) -> None:  # exactly two parameters (pystray counts them)
                on_click(entry)
            return run

        def constant(value: bool) -> Callable[[Any], bool]:
            def get(_item: Any) -> bool:
                return value
            return get

        out = []
        for entry in entries:
            if entry.children:
                out.append(pystray.MenuItem(entry.label, pystray.Menu(*convert(entry.children, on_click))))
                continue
            kwargs: dict[str, Any] = {"enabled": entry.enabled, "default": entry.default}
            if entry.checked is not None:
                kwargs["checked"] = constant(entry.checked)
                kwargs["radio"] = entry.radio
            out.append(pystray.MenuItem(entry.label, action(entry), **kwargs))
        return out

    class Adapter:
        """Our Tray talks to this; it maps title/icon/menu updates onto the pystray icon."""

        def __init__(self, title: str, image: Any, items: list[Item], on_click: Callable[[Item], None]) -> None:
            self._on_click = on_click
            self.raw = pystray.Icon("jarvis", image, title, pystray.Menu(*convert(items, on_click)))

        def run_detached(self) -> None:
            self.raw.run_detached()

        def stop(self) -> None:
            self.raw.stop()

        @property
        def title(self) -> str:
            return self.raw.title

        @title.setter
        def title(self, value: str) -> None:
            self.raw.title = value

        @property
        def icon(self) -> Any:
            return self.raw.icon

        @icon.setter
        def icon(self, value: Any) -> None:
            self.raw.icon = value

        def update_menu(self, items: list[Item]) -> None:
            self.raw.menu = pystray.Menu(*convert(items, self._on_click))  # the setter refreshes the menu

    return Adapter


# ---------------------------------------------------------------------- global hotkeys
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
NAMED_KEYS = {"end": 0x23, "home": 0x24, "pause": 0x13, "space": 0x20, "insert": 0x2D, "delete": 0x2E,
              "pageup": 0x21, "pagedown": 0x22, "escape": 0x1B, **{f"f{i}": 0x6F + i for i in range(1, 13)}}
MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "win": MOD_WIN}


def parse_hotkey(combo: str) -> tuple[int, int]:
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError("a hotkey needs at least one modifier and one key")
    mods = 0
    for part in parts[:-1]:
        if part not in MODS:
            raise ValueError(f"unknown modifier: {part}")
        mods |= MODS[part]
    if not mods & (MOD_CONTROL | MOD_ALT | MOD_WIN):
        raise ValueError("use Ctrl, Alt or Win (Shift alone would steal normal typing)")
    key = parts[-1]
    if key in NAMED_KEYS:
        vk = NAMED_KEYS[key]
    elif len(key) == 1 and key.isascii() and key.isalnum():  # VK codes exist for A-Z and 0-9 only
        vk = ord(key.upper())
    else:
        raise ValueError(f"unknown key: {key}")
    return mods | MOD_NOREPEAT, vk


def parse_hotkeys(text: str) -> list[dict[str, Any]]:
    bindings = []
    for entry in (text or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        combo, _, action = entry.partition("=")
        binding: dict[str, Any] = {"combo": combo.strip().lower(), "action": action.strip().lower()}
        try:
            if binding["action"] not in HOTKEY_ACTIONS:
                raise ValueError(f"unknown action: {binding['action']}")
            binding["mods"], binding["vk"] = parse_hotkey(binding["combo"])
            binding["status"] = "pending"
        except ValueError as exc:
            binding["status"] = "invalid"
            binding["reason"] = str(exc)
        bindings.append(binding)
    return bindings


class WindowsHotkeyBackend:
    """RegisterHotKey on a dedicated thread with its own message loop (hotkeys belong to the registering thread)."""

    WM_HOTKEY, WM_QUIT = 0x0312, 0x0012

    def __init__(self) -> None:
        self.thread_id: int | None = None

    def run(self, bindings: list[dict[str, Any]], fire: Callable[[int], None], ready: threading.Event) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        self.thread_id = kernel32.GetCurrentThreadId()
        for i, b in enumerate(bindings):
            if b["status"] != "pending":
                continue
            b["status"] = "registered" if user32.RegisterHotKey(None, i + 1, b["mods"], b["vk"]) else "taken"
        ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY:
                    fire(int(msg.wParam) - 1)
        finally:
            for i, b in enumerate(bindings):
                if b["status"] == "registered":
                    user32.UnregisterHotKey(None, i + 1)

    def stop(self) -> None:
        if self.thread_id is not None:
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(self.thread_id, self.WM_QUIT, 0, 0)  # type: ignore[attr-defined]


class Hotkeys:
    def __init__(self, actions: ShellActions, spec: str, *, backend: Any = None) -> None:
        self.actions = actions
        self.bindings = parse_hotkeys(spec)
        self.backend = backend
        self.reason: str | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> dict[str, Any]:
        if not self.bindings:
            self.reason = "switched off (JARVIS_HOTKEYS is empty)"
            return self.status()
        backend = self.backend
        if backend is None:
            if sys.platform != "win32":
                self.reason = "global hotkeys are implemented for Windows only"
                for b in self.bindings:
                    if b["status"] == "pending":
                        b["status"] = "unsupported"
                return self.status()
            backend = self.backend = WindowsHotkeyBackend()
        ready = threading.Event()
        self._thread = threading.Thread(target=backend.run, args=(self.bindings, self.fire, ready),
                                        name="jarvis-hotkeys", daemon=True)
        self._thread.start()
        ready.wait(5)
        for b in self.bindings:
            if b["status"] == "taken" and not b.get("reason"):
                b["reason"] = "another program already uses this combination"
        return self.status()

    def fire(self, index: int) -> None:
        if 0 <= index < len(self.bindings):
            action = self.bindings[index]["action"]
            # run outside the message thread: a STOP may wait for workers
            threading.Thread(target=self.actions.run, args=(action,), daemon=True).start()

    def stop(self) -> None:
        if self.backend is not None and hasattr(self.backend, "stop"):
            self.backend.stop()

    def status(self) -> dict[str, Any]:
        return {"reason": self.reason,
                "bindings": [{k: b.get(k) for k in ("combo", "action", "status", "reason")} for b in self.bindings]}


# ---------------------------------------------------------------------- composite
class DesktopShell:
    def __init__(self, settings: Any, hub: Any, voice: Any, store: Any = None, *, tray_factory: Any = None,
                 hotkey_backend: Any = None, actions: ShellActions | None = None) -> None:
        self.settings = settings
        self.actions = actions or ShellActions(settings, hub, voice, store)
        self.tray = Tray(self.actions, factory=tray_factory)
        self.hotkeys = Hotkeys(self.actions, settings.hotkeys, backend=hotkey_backend)
        self.started = False

    def tray_wanted(self) -> tuple[bool, str | None]:
        mode = self.settings.tray
        if mode == "off":
            return False, "switched off (JARVIS_TRAY=off)"
        if mode == "auto" and sys.platform != "win32" and self.tray.factory is None:
            return False, "auto: the tray starts on Windows only (JARVIS_TRAY=on to try elsewhere)"
        return True, None

    def start(self, loop: asyncio.AbstractEventLoop | None = None) -> dict[str, Any]:
        self.actions.loop = loop
        wanted, reason = self.tray_wanted()
        if wanted:
            self.tray.start()
        else:
            self.tray.status = {"running": False, "reason": reason}
        self.hotkeys.start()
        self.started = True
        return self.status()

    def stop(self) -> None:
        self.tray.stop()
        self.hotkeys.stop()

    def status(self) -> dict[str, Any]:
        return {"tray": self.tray.status, "hotkeys": self.hotkeys.status(), "platform": sys.platform,
                "quick_window": "/quick", "app_window_browser": bool(app_browser()), "last_action": self.actions.last}
