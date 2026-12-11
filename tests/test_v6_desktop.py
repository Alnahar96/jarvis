"""0.6.0 desktop experience (spec Phase K): tray menu, global hotkeys, quick window.

The Windows tray and RegisterHotKey cannot run on the Linux build machine: the menu model, the actions (same code
paths as the dashboard), hotkey parsing and conflict reporting are tested with fakes, and the real pystray menu
conversion is exercised with pystray's own dummy backend when pystray is installed. Real tray/hotkey behaviour on
Windows is a manual test (docs/ACCEPTANCE.md).
"""

from __future__ import annotations

import importlib
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.desktop import shell as shell_mod
from app.desktop.shell import (MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, Item, ShellActions, build_menu, parse_hotkey,
                               parse_hotkeys, tray_title)
from app.main import create_app
from tests.conftest import BASE_URL, LOOPBACK_CLIENT, FakeClock


class FakeIcon:
    instances: list[FakeIcon] = []

    def __init__(self, title: str, image: Any, items: list[Item], on_click: Any) -> None:
        self.title, self.icon, self.items, self.on_click = title, image, items, on_click
        self.running = False
        FakeIcon.instances.append(self)

    def run_detached(self) -> None:
        self.running = True

    def stop(self) -> None:
        self.running = False

    def update_menu(self, items: list[Item]) -> None:
        self.items = items

    def find(self, action: str, arg: str | None = None) -> Item:
        for item in self.items:
            for candidate in [item, *item.children]:
                if candidate.action == action and (arg is None or candidate.arg == arg):
                    return candidate
        raise KeyError(action)


class FakeHotkeyBackend:
    def __init__(self, taken: set[str] = frozenset()) -> None:
        self.taken = taken
        self.fire: Any = None
        self.stopped = False

    def run(self, bindings: list[dict[str, Any]], fire: Any, ready: Any) -> None:
        for b in bindings:
            if b["status"] == "pending":
                b["status"] = "taken" if b["combo"] in self.taken else "registered"
        self.fire = fire
        ready.set()

    def stop(self) -> None:
        self.stopped = True


def make_app(tmp_path: Path, **kw: Any) -> Any:
    FakeIcon.instances.clear()
    settings = Settings(_env_file=None, db_path=tmp_path / "data" / "jarvis.db", desktop_backend="mock",
                        desktop_overlay=False, search_provider="none", watch_interval_s=0,
                        **{k: v for k, v in kw.items() if k in ("tray", "hotkeys")})
    return create_app(settings, clock=FakeClock(), tray_factory=kw.get("tray_factory"),
                      hotkey_backend=kw.get("hotkey_backend"))


class Session:
    """TestClient that runs the app lifespan (so the desktop shell starts) with a logged-in browser session."""

    def __init__(self, app: Any) -> None:
        self.client = TestClient(app, base_url=BASE_URL, client=LOOPBACK_CLIENT)

    def __enter__(self) -> Any:
        self.client.__enter__()
        page = self.client.get("/")
        self.client.headers.update({"Origin": BASE_URL, "X-CSRF-Token":
                                    page.text.split('name="csrf-token" content="')[1].split('"')[0]})
        return self.client

    def __exit__(self, *exc: Any) -> None:
        self.client.__exit__(*exc)


def wait_until(predicate: Any, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


# ------------------------------------------------------------------ hotkey parsing
def test_hotkey_parsing_and_validation() -> None:
    assert parse_hotkey("Ctrl+Alt+J") == (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("J"))
    assert parse_hotkey("ctrl+alt+end")[1] == 0x23 and parse_hotkey("win+f9")[1] == 0x78
    for bad in ("j", "shift+a", "ctrl+alt+", "hyper+j", "ctrl+alt+ü"):
        with pytest.raises(ValueError):
            parse_hotkey(bad)
    bindings = parse_hotkeys("ctrl+alt+j=quick, shift+x=stop, ctrl+alt+k=format_disk, ,")
    assert [b["status"] for b in bindings] == ["pending", "invalid", "invalid"]
    assert "Shift alone" in bindings[1]["reason"] and "unknown action" in bindings[2]["reason"]
    assert parse_hotkeys("") == []


# ------------------------------------------------------------------ tray menu and actions (same paths as the dashboard)
def test_tray_menu_switches_mode_mutes_and_reflects_state(tmp_path: Path) -> None:
    app = make_app(tmp_path, tray="on", tray_factory=FakeIcon, hotkeys="")
    with Session(app) as client:
        hub = app.state.services.hub
        shell = hub.extras["shell"]
        icon = FakeIcon.instances[0]
        assert shell.status()["tray"]["running"] is True and icon.running
        current = hub.modes.state()["current"]
        assert icon.find("set_mode", current).checked is True
        assert icon.find("stop_watch").enabled is False  # nothing to stop
        icon.on_click(icon.find("set_mode", "hybrid"))
        assert hub.modes.state()["current"] == "hybrid" and "Hybrid" in icon.title
        assert icon.find("set_mode", "hybrid").checked is True
        icon.on_click(icon.find("mute"))
        assert app.state.services.voice.muted is True
        assert "microphone muted" in icon.title and icon.find("mute").checked is True
        events = [(e["event_type"], e["status"]) for e in client.get("/api/audit").json()["events"]]
        assert ("voice_mute", "on") in events  # audited like the dashboard's mute
        assert client.get("/api/desktop").json()["tray"]["running"] is True
    assert icon.running is False  # stopped with the server


def test_tray_action_errors_are_reported_not_raised_and_the_owner_may_choose_private(tmp_path: Path) -> None:
    app = make_app(tmp_path, tray="on", tray_factory=FakeIcon, hotkeys="")
    with Session(app):
        shell = app.state.services.hub.extras["shell"]
        assert shell.actions.run("set_mode", "no_such_mode") is None
        assert shell.actions.last["ok"] is False
        icon = FakeIcon.instances[0]
        icon.on_click(icon.find("set_mode", "private"))  # the owner clicked it: allowed, and visible in the title
        assert app.state.services.hub.privacy.status()["private"] is True


def test_emergency_stop_from_the_tray_uses_the_shared_stop_and_ends_a_screen_watch(tmp_path: Path) -> None:
    app = make_app(tmp_path, tray="on", tray_factory=FakeIcon, hotkeys="")
    with Session(app) as client:
        hub = app.state.services.hub
        hub.vision.capture_fn = lambda _bbox: __import__("PIL.Image", fromlist=["Image"]).new("RGB", (64, 48))
        hub.vision.watch._sleep = lambda _s: time.sleep(0.02)
        hub.vision.watch.start(until="change", duration_s=600)
        icon = FakeIcon.instances[0]
        shell = hub.extras["shell"]
        shell.tray.refresh()
        assert icon.find("stop_watch").enabled is True  # the running watch is offered for stopping
        icon.on_click(icon.find("stop"))
        assert hub.stop.latched is True
        assert hub.vision.watch.state["watching"] is False
        assert hub.vision.watch.state["result"]["reason"] == "emergency_stop"
        stops = [e for e in client.get("/api/audit").json()["events"] if e["event_type"] == "emergency_stop"]
        assert stops and stops[0]["tool"] == "desktop_shell"
        assert icon.find("stop").enabled is False and "STOPPED" in icon.title


def test_quick_window_opens_as_app_window_or_browser_tab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    launched: list[list[str]] = []
    settings = Settings(_env_file=None, db_path=tmp_path / "data" / "jarvis.db", port=8123)
    actions = ShellActions(settings, hub=None, voice=None, browser_open=opened.append,
                           popen=lambda argv, **_: launched.append(argv))
    monkeypatch.setattr(shell_mod, "app_browser", lambda: "/usr/bin/msedge")
    actions.quick()
    assert launched == [["/usr/bin/msedge", "--app=http://127.0.0.1:8123/quick", "--window-size=400,640"]]
    monkeypatch.setattr(shell_mod, "app_browser", lambda: None)
    actions.quick()
    actions.dashboard()
    assert opened == ["http://127.0.0.1:8123/quick", "http://127.0.0.1:8123/"]


def test_tray_auto_is_windows_only_and_off_means_off(tmp_path: Path) -> None:
    app = make_app(tmp_path, tray="off", hotkeys="")
    with Session(app) as client:
        status = client.get("/api/desktop").json()
        assert status["tray"] == {"running": False, "reason": "switched off (JARVIS_TRAY=off)"}
        assert status["hotkeys"]["reason"].startswith("switched off")
    if sys.platform != "win32":
        app = make_app(tmp_path / "b", tray="auto")
        with Session(app) as client:
            status = client.get("/api/desktop").json()
            assert status["tray"]["running"] is False and "Windows only" in status["tray"]["reason"]
            assert {b["status"] for b in status["hotkeys"]["bindings"]} == {"unsupported"}


def test_tray_menu_labels_follow_the_interface_language() -> None:
    state = {"mode": "light", "modes": [("light", "Light")], "muted": True, "stopped": False, "watching": False}
    labels = [i.label for i in build_menu(state, "de")]
    assert "NOTSTOPP" in labels and "Schnellfenster" in labels
    assert "Mikrofon stumm" in tray_title(state, "de")
    assert [i.label for i in build_menu(state, "ar")][0] == "فتح JARVIS"


# ------------------------------------------------------------------ hotkeys
def test_hotkeys_register_report_conflicts_and_fire_the_same_actions(tmp_path: Path) -> None:
    backend = FakeHotkeyBackend(taken={"ctrl+alt+m"})
    app = make_app(tmp_path, tray="off", hotkey_backend=backend)
    with Session(app) as client:
        status = client.get("/api/desktop").json()["hotkeys"]["bindings"]
        assert [(b["combo"], b["status"]) for b in status] == [
            ("ctrl+alt+j", "registered"), ("ctrl+alt+m", "taken"), ("ctrl+alt+end", "registered")]
        assert "another program" in status[1]["reason"]  # reported, not stolen
        hub = app.state.services.hub
        backend.fire(2)  # Ctrl+Alt+End
        assert wait_until(lambda: hub.stop.latched)
    assert backend.stopped


# ------------------------------------------------------------------ quick window page
def test_quick_page_has_session_csrf_and_the_safety_controls(tmp_path: Path) -> None:
    app = make_app(tmp_path, tray="off", hotkeys="")
    with Session(app) as client:
        page = client.get("/quick")
        assert page.status_code == 200 and "jarvis_session" in page.headers.get("set-cookie", "")
        assert "{{CSRF_TOKEN}}" not in page.text and 'name="csrf-token"' in page.text
        for element in ('id="q-stop"', 'id="q-mute"', 'id="mode-select"', 'id="q-watch-stop"', 'src="/static/quick.js"'):
            assert element in page.text
        assert "<script>" not in page.text and "style=" not in page.text  # strict CSP: no inline code


# ------------------------------------------------------------------ the real pystray menu conversion (dummy backend)
def test_real_pystray_menu_conversion_with_the_dummy_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYSTRAY_BACKEND", "dummy")
    try:
        import pystray  # noqa: F401
    except Exception:  # noqa: BLE001
        pytest.skip("pystray not installed")
    pystray = importlib.reload(importlib.import_module("pystray"))
    monkeypatch.setattr(pystray.Icon, "_update_menu", lambda self: None, raising=False)  # dummy backend lacks it
    clicked: list[str] = []
    state = {"mode": "light", "modes": [("light", "Light"), ("hybrid", "Hybrid")], "muted": False,
             "stopped": False, "watching": False}
    make = shell_mod.pystray_factory()
    assert not isinstance(make, str)
    icon = make("JARVIS - Light", shell_mod.tray_image(state), build_menu(state),
                lambda item: clicked.append(f"{item.action}:{item.arg}"))
    menu = icon.raw.menu
    labels = [item.text for item in menu.items]
    assert labels[0] == "Open JARVIS" and "EMERGENCY STOP" in labels
    modes = menu.items[2].submenu.items
    assert [m.checked for m in modes] == [True, False] and modes[0].radio
    modes[1](icon.raw)  # pystray calls the action with (icon, item)
    menu.items[5](icon.raw)
    assert clicked == ["set_mode:hybrid", "stop:None"]
    icon.update_menu(build_menu({**state, "watching": True}))
    assert icon.raw.menu.items[4].enabled is True
    icon.title = "JARVIS - Hybrid"
    assert icon.raw.title == "JARVIS - Hybrid"
    assert os.environ.get("PYSTRAY_BACKEND") == "dummy"
