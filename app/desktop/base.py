"""Platform-independent desktop automation interface."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Protocol


@dataclass
class WindowInfo:
    handle: int
    title: str
    process: str
    pid: int
    rect: tuple[int, int, int, int]  # x, y, width, height
    visible: bool = True
    minimized: bool = False
    maximized: bool = False
    foreground: bool = False
    responding: bool | None = None

    def public(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class UiElement:
    name: str
    control_type: str
    automation_id: str = ""
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    enabled: bool = True
    value: str | None = None
    depth: int = 0

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        if self.value is not None:
            data["value"] = self.value[:200]
        return data


class BackendError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class DesktopBackend(Protocol):
    name: str

    def list_windows(self) -> list[WindowInfo]: ...
    def foreground(self) -> WindowInfo | None: ...
    def focus(self, handle: int) -> None: ...
    def set_state(self, handle: int, state: str) -> None: ...  # minimize | maximize | restore
    def launch(self, argv: list[str], cwd: str | None = None) -> int: ...
    def open_path(self, path: str) -> None: ...
    def ui_elements(self, handle: int, *, max_depth: int = 6, limit: int = 200) -> list[UiElement]: ...
    def invoke_element(self, handle: int, name: str, control_type: str | None) -> None: ...
    def set_element_text(self, handle: int, name: str, control_type: str | None, text: str) -> None: ...
    def type_text(self, text: str) -> None: ...
    def press_keys(self, keys: list[str]) -> None: ...
    def click(self, x: int, y: int, button: str = "left") -> None: ...
    def mouse_position(self) -> tuple[int, int]: ...
    def screen_size(self) -> tuple[int, int]: ...
    def release_all(self) -> None: ...
    def volume(self, action: str, level: int | None = None) -> dict[str, Any]: ...
    def clipboard_get(self) -> str: ...
    def clipboard_set(self, text: str) -> None: ...
    # 0.4
    def menu_items(self, handle: int, path: list[str]) -> list[UiElement]: ...  # path [] = menu bar (read-only)
    def dialogs(self) -> list[dict[str, Any]]: ...  # open message boxes / modal dialogs (read-only)
    # 0.7.0: polite close (the application may ask to save; JARVIS never force-kills a window)
    def close_window(self, handle: int) -> None: ...
