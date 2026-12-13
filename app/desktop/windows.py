"""Windows desktop backend: user32/kernel32 via ctypes, psutil, optional pywinauto (UI Automation).

Structured UI Automation (pywinauto "uia" backend: InvokePattern / ValuePattern) is preferred over
coordinate clicks. Nothing here elevates privileges, touches the secure desktop (UAC prompts, lock screen)
or injects into other processes; Windows' UIPI simply blocks input into elevated windows, and we report that.

STATUS: implemented for Windows 10/11 but NOT executed in the Linux build workspace - see docs/WINDOWS_SETUP.md for
the local verification steps.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes
from typing import Any

from .base import BackendError, UiElement, WindowInfo

if sys.platform != "win32":  # pragma: no cover - imported only on Windows
    raise ImportError("windows backend requires Windows")

import psutil  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE = 6, 3, 9
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004
MOUSEEVENTF = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
VK = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 0x0D, "return": 0x0D,
    "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "home": 0x24,
    "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}
VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF
MODIFIERS = (0x10, 0x11, 0x12, 0x5B, 0x5C)


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _send(inputs: list[INPUT]) -> None:
    array = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise BackendError("input_blocked")  # e.g. UIPI: target window runs elevated


def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    return INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))


class WindowsDesktop:
    name = "windows"

    def __init__(self) -> None:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor DPI aware: real pixel coordinates
        except Exception:  # noqa: BLE001
            pass
        try:
            import pywinauto  # noqa: F401

            self.uia = True
        except ImportError:
            self.uia = False

    # ------------------------------------------------------------------ windows
    def list_windows(self) -> list[WindowInfo]:
        result: list[WindowInfo] = []
        fg = user32.GetForegroundWindow()
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd: int, _: int) -> bool:
            if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):  # GW_OWNER: skip owned popups
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            try:
                proc = psutil.Process(pid.value).name()
            except (psutil.Error, OSError):
                proc = "?"
            placement = user32.IsZoomed(hwnd)
            result.append(WindowInfo(
                handle=int(hwnd), title=buf.value, process=proc, pid=int(pid.value),
                rect=(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top),
                visible=True, minimized=bool(user32.IsIconic(hwnd)), maximized=bool(placement),
                foreground=int(hwnd) == int(fg or 0), responding=not bool(user32.IsHungAppWindow(hwnd)),
            ))
            return True

        user32.EnumWindows(enum_proc(callback), 0)
        return result

    def foreground(self) -> WindowInfo | None:
        hwnd = user32.GetForegroundWindow()
        return next((w for w in self.list_windows() if w.handle == int(hwnd or 0)), None)

    def focus(self, handle: int) -> None:
        if not user32.IsWindow(handle):
            raise BackendError("window_not_found")
        if user32.IsIconic(handle):
            user32.ShowWindow(handle, SW_RESTORE)
        # Windows only lets the foreground process change focus; a harmless ALT tap satisfies that rule.
        _send([_key(VK["alt"]), _key(VK["alt"], flags=KEYEVENTF_KEYUP)])
        if not user32.SetForegroundWindow(handle):
            raise BackendError("focus_refused")

    def close_window(self, handle: int) -> None:  # 0.7.0 - untested on real Windows so far
        """WM_CLOSE: the same as clicking X. The application may show a 'save changes?' dialog."""
        if not user32.IsWindow(handle):
            raise BackendError("window_gone")
        if not user32.PostMessageW(handle, 0x0010, 0, 0):  # WM_CLOSE
            raise BackendError("close_failed")

    def set_state(self, handle: int, state: str) -> None:
        if not user32.IsWindow(handle):
            raise BackendError("window_not_found")
        user32.ShowWindow(handle, {"minimize": SW_MINIMIZE, "maximize": SW_MAXIMIZE, "restore": SW_RESTORE}[state])

    # ------------------------------------------------------------------ processes
    def launch(self, argv: list[str], cwd: str | None = None) -> int:
        import subprocess

        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        proc = subprocess.Popen(argv, cwd=cwd, close_fds=True, creationflags=flags,  # noqa: S603 - no shell
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return proc.pid

    def open_path(self, path: str) -> None:
        os.startfile(path)  # type: ignore[attr-defined]  # only called for checked document types / folders

    # ------------------------------------------------------------------ UI Automation
    def _uia_window(self, handle: int) -> Any:
        if not self.uia:
            raise BackendError("ui_automation_unavailable")
        from pywinauto import Desktop

        return Desktop(backend="uia").window(handle=handle)

    def ui_elements(self, handle: int, *, max_depth: int = 6, limit: int = 200) -> list[UiElement]:
        window = self._uia_window(handle)
        elements: list[UiElement] = []
        for element in window.descendants()[: limit * 3]:
            info = element.element_info
            if not info.name and info.control_type not in ("Edit", "Document"):
                continue
            rect = info.rectangle
            value = None
            if info.control_type in ("Edit", "Document"):
                try:
                    value = element.get_value() if hasattr(element, "get_value") else element.window_text()
                except Exception:  # noqa: BLE001
                    value = None
            elements.append(UiElement(name=info.name or "", control_type=info.control_type or "",
                                      automation_id=info.automation_id or "",
                                      rect=(rect.left, rect.top, rect.width(), rect.height()),
                                      enabled=bool(info.enabled), value=value))
            if len(elements) >= limit:
                break
        return elements

    def _find(self, handle: int, name: str, control_type: str | None) -> Any:
        window = self._uia_window(handle)
        criteria = {"title": name}
        if control_type:
            criteria["control_type"] = control_type
        try:
            return window.child_window(**criteria).wrapper_object()
        except Exception:  # noqa: BLE001 - pywinauto raises ElementNotFoundError/ElementAmbiguousError
            raise BackendError("element_not_found") from None

    def invoke_element(self, handle: int, name: str, control_type: str | None) -> None:
        element = self._find(handle, name, control_type)
        try:
            element.invoke()
        except Exception:  # noqa: BLE001 - no InvokePattern: fall back to a real click at its centre
            element.click_input()

    def set_element_text(self, handle: int, name: str, control_type: str | None, text: str) -> None:
        element = self._find(handle, name, control_type or "Edit")
        try:
            element.set_edit_text(text)
        except Exception:  # noqa: BLE001
            raise BackendError("element_not_editable") from None

    # ------------------------------------------------------------------ input
    def type_text(self, text: str) -> None:
        inputs: list[INPUT] = []
        for char in text:
            code = ord(char)
            if code > 0xFFFF:  # surrogate pairs
                high, low = 0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)
                units = [high, low]
            else:
                units = [code]
            for unit in units:
                inputs += [_key(0, unit, KEYEVENTF_UNICODE), _key(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
        for start in range(0, len(inputs), 64):
            _send(inputs[start:start + 64])
            time.sleep(0.01)

    def press_keys(self, keys: list[str]) -> None:
        codes = []
        for key in keys:
            key = key.lower()
            if key in VK:
                codes.append(VK[key])
            elif len(key) == 1 and key.isalnum():
                codes.append(ord(key.upper()))
            else:
                raise BackendError("unknown_key")
        _send([_key(c) for c in codes] + [_key(c, flags=KEYEVENTF_KEYUP) for c in reversed(codes)])

    def click(self, x: int, y: int, button: str = "left") -> None:
        down, up = MOUSEEVENTF[button]
        if not user32.SetCursorPos(int(x), int(y)):
            raise BackendError("cursor_move_failed")
        _send([INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, down, 0, 0))),
               INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, up, 0, 0)))])

    def mouse_position(self) -> tuple[int, int]:
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    def screen_size(self) -> tuple[int, int]:
        return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)

    def release_all(self) -> None:
        """Emergency stop: release every modifier and mouse button that might be held down."""
        inputs = [_key(vk, flags=KEYEVENTF_KEYUP) for vk in MODIFIERS]
        for down, up in MOUSEEVENTF.values():
            inputs.append(INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, up, 0, 0))))
        try:
            _send(inputs)
        except BackendError:
            pass

    # ------------------------------------------------------------------ volume and clipboard
    def volume(self, action: str, level: int | None = None) -> dict[str, Any]:
        try:  # exact level with pycaw (optional)
            from ctypes import POINTER, cast

            from comtypes import CLSCTX_ALL  # type: ignore[import-not-found]
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume  # type: ignore[import-not-found]

            device = AudioUtilities.GetSpeakers()
            endpoint = cast(device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
            current = round(endpoint.GetMasterVolumeLevelScalar() * 100)
            if action == "up":
                endpoint.SetMasterVolumeLevelScalar(min(1.0, (current + 10) / 100), None)
            elif action == "down":
                endpoint.SetMasterVolumeLevelScalar(max(0.0, (current - 10) / 100), None)
            elif action == "mute":
                endpoint.SetMute(not endpoint.GetMute(), None)
            elif action == "set" and level is not None:
                endpoint.SetMasterVolumeLevelScalar(level / 100, None)
            return {"level": round(endpoint.GetMasterVolumeLevelScalar() * 100), "muted": bool(endpoint.GetMute()),
                    "exact": True}
        except ImportError:
            pass
        # Without pycaw: media keys (each step is 2 % on standard Windows mixers).
        def tap(vk: int, times: int = 1) -> None:
            for _ in range(times):
                _send([_key(vk), _key(vk, flags=KEYEVENTF_KEYUP)])

        if action == "up":
            tap(VK_VOLUME_UP, 5)
        elif action == "down":
            tap(VK_VOLUME_DOWN, 5)
        elif action == "mute":
            tap(VK_VOLUME_MUTE)
        elif action == "set" and level is not None:
            tap(VK_VOLUME_DOWN, 50)
            tap(VK_VOLUME_UP, round(level / 2))
        return {"level": level if action == "set" else None, "muted": None, "exact": False}

    def clipboard_get(self) -> str:
        CF_UNICODETEXT = 13
        if not user32.OpenClipboard(None):
            raise BackendError("clipboard_busy")
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            kernel32.GlobalLock.restype = ctypes.c_void_p
            pointer = kernel32.GlobalLock(handle)
            try:
                return ctypes.wstring_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()

    def clipboard_set(self, text: str) -> None:
        CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
        data = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(data)
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.restype = ctypes.c_void_p
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, size)
        kernel32.GlobalUnlock(handle)
        if not user32.OpenClipboard(None):
            raise BackendError("clipboard_busy")
        try:
            user32.EmptyClipboard()
            if not user32.SetClipboardData(CF_UNICODETEXT, ctypes.c_void_p(handle)):
                raise BackendError("clipboard_write_failed")
        finally:
            user32.CloseClipboard()

    # ------------------------------------------------------------------ 0.4: menus and dialogs (UNTESTED on Windows)
    def menu_items(self, handle: int, path: list[str]) -> list[UiElement]:
        """Menu bar items (path []) or the children of a menu path. Expanding uses UIA ExpandCollapse/Invoke on the
        menu items (never coordinates); the menu is closed again with Escape afterwards."""
        window = self._uia_window(handle)
        try:
            bars = [d for d in window.descendants(control_type="MenuBar")]
        except Exception:  # noqa: BLE001
            bars = []
        if not bars:
            raise BackendError("no_menu_bar")
        items = [c for c in bars[-1].children() if c.element_info.control_type == "MenuItem"]
        opened = 0
        try:
            for name in path:
                match = next((c for c in items if (c.element_info.name or "").replace("&", "") == name), None)
                if match is None:
                    raise BackendError("menu_item_not_found")
                try:
                    match.expand()
                except Exception:  # noqa: BLE001 - classic Win32 menus: invoke opens the submenu
                    match.invoke()
                opened += 1
                time.sleep(0.15)
                from pywinauto import Desktop

                menus = Desktop(backend="uia").windows(control_type="Menu", top_level_only=False)
                children = []
                for menu in menus:
                    children = [c for c in menu.descendants(control_type="MenuItem")]
                    if children:
                        break
                items = children
            return [UiElement(name=(c.element_info.name or "").replace("&", ""), control_type="MenuItem",
                              enabled=bool(c.element_info.enabled), depth=len(path)) for c in items][:80]
        finally:
            if opened:
                self.press_keys(["esc"] * opened)

    def dialogs(self) -> list[dict[str, Any]]:
        """Visible message boxes and modal dialogs (window class #32770 or owned top-level popups)."""
        found: list[dict[str, Any]] = []
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd: int, _: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            owner = user32.GetWindow(hwnd, 4)
            if cls.value != "#32770" and not owner:
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            try:
                proc = psutil.Process(pid.value).name()
            except (psutil.Error, OSError):
                proc = "?"
            found.append({"handle": int(hwnd), "title": buf.value, "process": proc, "class": cls.value,
                          "owner": int(owner) if owner else None})
            return True

        user32.EnumWindows(enum_proc(callback), 0)
        for dialog in found[:10]:
            try:
                elements = self.ui_elements(dialog["handle"], limit=40)
            except BackendError:
                elements = []
            dialog["text"] = [e.name for e in elements if e.control_type in ("Text", "Static") and e.name][:20]
            dialog["buttons"] = [e.name for e in elements if e.control_type == "Button" and e.name][:10]
        return found[:10]
