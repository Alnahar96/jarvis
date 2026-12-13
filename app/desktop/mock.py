"""Simulated desktop for automated tests and demos (JARVIS_DESKTOP_BACKEND=mock).

It behaves like a small Windows session: launching an allowlisted executable creates a window after a short
delay, windows can be focused/minimized/maximized, UI elements can be invoked, the clipboard and volume keep
state. Every call is recorded so tests can prove exactly which actions ran. Faults can be injected
(hanging calls, apps that never show a window, unresponsive windows).
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

from .base import BackendError, UiElement, WindowInfo


class MockDesktop:
    name = "mock"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.windows: list[WindowInfo] = [
            WindowInfo(100, "Inbox - Mail", "olk.exe", 4100, (0, 0, 1200, 800)),
            WindowInfo(101, "main.py - demo - Visual Studio Code", "Code.exe", 4200, (100, 50, 1400, 900),
                       foreground=True),
        ]
        self.elements: dict[int, list[UiElement]] = {
            101: [UiElement("File", "MenuItem", "file", (110, 60, 40, 20)),
                  UiElement("Run Python File", "Button", "run", (1300, 60, 30, 30)),
                  UiElement("Terminal", "Pane", "terminal", (110, 700, 1380, 240),
                            value="Traceback (most recent call last):\n  File \"main.py\", line 3, in <module>\n"
                                  "    print(1/0)\nZeroDivisionError: division by zero")],
        }
        self.menus: dict[int, dict[str, Any]] = {
            101: {"File": {"New File": {}, "Open Folder...": {}, "Save": {}, "Exit": {}},
                  "Edit": {"Undo": {}, "Find": {}}, "Terminal": {"New Terminal": {}, "Run Task...": {}}},
        }
        self.dialog_list: list[dict[str, Any]] = []
        self.calls: list[tuple[str, Any]] = []
        self.clipboard = ""
        self.level = 40
        self.muted = False
        self.mouse = (500, 500)
        self.pressed: set[str] = set()
        self.next_handle = 200
        self.launch_delay_s = 0.05
        self.hang: set[str] = set()  # method names that block (timeout tests)
        self.no_window_for: set[str] = set()  # executables that start but never show a window
        self.launched: list[list[str]] = []

    def _record(self, name: str, payload: Any = None) -> None:
        with self._lock:
            self.calls.append((name, payload))
        if name in self.hang:
            time.sleep(60)

    def list_windows(self) -> list[WindowInfo]:
        self._record("list_windows")
        with self._lock:
            return [WindowInfo(**w.__dict__) for w in self.windows]

    def foreground(self) -> WindowInfo | None:
        self._record("foreground")
        return next((w for w in self.windows if w.foreground), None)

    def _get(self, handle: int) -> WindowInfo:
        win = next((w for w in self.windows if w.handle == handle), None)
        if win is None:
            raise BackendError("window_not_found")
        return win

    def focus(self, handle: int) -> None:
        self._record("focus", handle)
        win = self._get(handle)
        for w in self.windows:
            w.foreground = False
        win.foreground, win.minimized = True, False

    def close_window(self, handle: int) -> None:
        self._record("close_window", handle)
        win = self._get(handle)
        if "unsaved" in win.title.lower() or win.title.startswith("*"):
            # like a real editor: a "save changes?" dialog appears instead of closing
            self.dialog_list.append({"title": win.process, "text": "Do you want to save changes?",
                                     "buttons": ["Save", "Don't Save", "Cancel"], "owner": handle})
            return
        with self._lock:
            self.windows = [w for w in self.windows if w.handle != handle]
            if self.windows and not any(w.foreground for w in self.windows):
                self.windows[-1].foreground = True

    def set_state(self, handle: int, state: str) -> None:
        self._record("set_state", (handle, state))
        win = self._get(handle)
        win.minimized = state == "minimize"
        win.maximized = state == "maximize"
        if state == "minimize":
            win.foreground = False

    def launch(self, argv: list[str], cwd: str | None = None) -> int:
        self._record("launch", argv)
        self.launched.append(list(argv))
        exe = os.path.basename(argv[0])
        pid = 5000 + len(self.launched)
        if exe in self.no_window_for:
            return pid

        def appear() -> None:
            time.sleep(self.launch_delay_s)
            title = {"Code.exe": "Visual Studio Code", "notepad.exe": "Untitled - Notepad",
                     "explorer.exe": "File Explorer"}.get(exe, exe)
            if len(argv) > 1:
                folder = os.path.basename(argv[1].rstrip("/").rstrip(os.sep))
                title = f"{folder} - {title}"
            with self._lock:
                for w in self.windows:
                    w.foreground = False
                self.windows.append(WindowInfo(self.next_handle, title, exe, pid, (50, 50, 1300, 850), foreground=True))
                self.menus[self.next_handle] = {"File": {"New": {}, "Open...": {}, "Save": {}}, "Edit": {"Undo": {}}}
                self.elements[self.next_handle] = [UiElement("Text editor", "Document", "editor", (60, 90, 1200, 700),
                                                             value="")]
                self.next_handle += 1

        threading.Thread(target=appear, daemon=True).start()
        return pid

    def open_path(self, path: str) -> None:
        self._record("open_path", path)
        with self._lock:
            self.windows.append(WindowInfo(self.next_handle, os.path.basename(path), "explorer.exe", 6000,
                                           (10, 10, 900, 700), foreground=True))
            self.next_handle += 1

    def ui_elements(self, handle: int, *, max_depth: int = 6, limit: int = 200) -> list[UiElement]:
        self._record("ui_elements", handle)
        self._get(handle)
        return list(self.elements.get(handle, []))[:limit]

    def invoke_element(self, handle: int, name: str, control_type: str | None) -> None:
        self._record("invoke_element", (handle, name, control_type))
        if not any(e.name == name and (control_type is None or e.control_type == control_type)
                   for e in self.elements.get(handle, [])):
            raise BackendError("element_not_found")

    def set_element_text(self, handle: int, name: str, control_type: str | None, text: str) -> None:
        self._record("set_element_text", (handle, name, text))
        for element in self.elements.get(handle, []):
            if element.name == name:
                element.value = text
                return
        raise BackendError("element_not_found")

    def type_text(self, text: str) -> None:
        self._record("type_text", text)
        with self._lock:
            fg = next((w for w in self.windows if w.foreground), None)
            for element in self.elements.get(fg.handle, []) if fg else []:
                if element.control_type == "Document":
                    element.value = (element.value or "") + text

    def press_keys(self, keys: list[str]) -> None:
        self._record("press_keys", keys)

    def click(self, x: int, y: int, button: str = "left") -> None:
        self._record("click", (x, y, button))
        self.mouse = (x, y)

    def mouse_position(self) -> tuple[int, int]:
        return self.mouse

    def screen_size(self) -> tuple[int, int]:
        return (1920, 1080)

    def release_all(self) -> None:
        self._record("release_all")
        self.pressed.clear()

    def volume(self, action: str, level: int | None = None) -> dict[str, Any]:
        self._record("volume", (action, level))
        if action == "up":
            self.level = min(100, self.level + 10)
        elif action == "down":
            self.level = max(0, self.level - 10)
        elif action == "mute":
            self.muted = not self.muted
        elif action == "set" and level is not None:
            self.level = level
        return {"level": self.level, "muted": self.muted, "exact": True}

    def clipboard_get(self) -> str:
        self._record("clipboard_get")
        return self.clipboard

    def clipboard_set(self, text: str) -> None:
        self._record("clipboard_set", text)
        self.clipboard = text

    # ------------------------------------------------------------------ 0.4: menus and dialogs
    def menu_items(self, handle: int, path: list[str]) -> list[UiElement]:
        self._record("menu_items", (handle, list(path)))
        self._get(handle)
        level: Any = self.menus.get(handle, {})
        for name in path:
            if not isinstance(level, dict) or name not in level:
                raise BackendError("menu_item_not_found")
            level = level[name]
        return [UiElement(name, "MenuItem", depth=len(path)) for name in (level or {})]

    def dialogs(self) -> list[dict[str, Any]]:
        self._record("dialogs")
        return [dict(d) for d in self.dialog_list]
