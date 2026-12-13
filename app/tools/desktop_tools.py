"""Computer control, system monitoring and screen vision tools (0.3)."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..dev.logs import parse_errors
from ..policy import Permission
from ..tool_errors import ToolError
from ..untrusted import wrap
from .common import VirtualPath, hub, make
from .registry import ToolArgs, ToolContext, ToolSpec

AL, DC, SC, EX = "APP_LAUNCH", "DESKTOP_CONTROL", "SCREEN_CAPTURE", "EXTERNAL_DATA_TRANSFER"


def _sum(text: dict[str, str], *fields: str) -> Any:
    def summarize(ctx: ToolContext, args: Any, lang: str) -> str:
        values = {f: str(getattr(args, f, "") if getattr(args, f, None) is not None else "") for f in fields}
        if "text" in values:
            values["text"] = values["text"][:120] + ("…" if len(values["text"]) > 120 else "")
        if "keys" in values:
            values["keys"] = "+".join(getattr(args, "keys", []))
        return text.get(lang, text["en"]).format(**values)
    return summarize


def _external(args: Any, turn: Any) -> set[str]:
    return {EX} if getattr(turn, "external_provider", False) else set()


# ------------------------------------------------------------------ system / observation
class NoArgs(ToolArgs):
    pass


def system_status(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    return hub(ctx).extras["system"].snapshot()


def running_apps(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    h = hub(ctx)
    result: dict[str, Any] = {"processes": h.extras["system"].running_apps()}
    if h.desktop.available:
        windows = h.desktop.windows()
        result["windows"] = [{"title": w["title"], "app": w["process"], "foreground": w["foreground"],
                              "minimized": w["minimized"], "responding": w["responding"]} for w in windows]
        result["not_responding"] = [w["title"] for w in windows if w["responding"] is False]
    else:
        result["windows"] = None
        result["note"] = h.desktop.status()["reason"]
    return result


def list_windows(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    h = hub(ctx)
    return {"windows": h.desktop.windows(), "active": h.desktop.active_window()}


def list_apps(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    return {"apps": [a for a in hub(ctx).desktop.apps() if a["enabled"]],
            "note": "Only these allowlisted applications can be started; the owner edits the list in the dashboard."}


class ElementsArgs(ToolArgs):
    window: str = Field(min_length=1, max_length=200, description="window title fragment, process name or handle")


def window_elements(ctx: ToolContext, args: ElementsArgs) -> dict[str, Any]:
    result = hub(ctx).desktop.elements(args.window)
    for element in result["elements"]:
        if element.get("value"):
            element["value"] = wrap("screen", element["value"], ref="ui element")
    return result


# ------------------------------------------------------------------ actions
class LaunchArgs(ToolArgs):
    app: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_\-]+$")
    path: str | None = Field(default=None, max_length=1024, description="authorized folder/file to open with it")


def launch_app(ctx: ToolContext, args: LaunchArgs) -> dict[str, Any]:
    return hub(ctx).desktop.launch(ctx, args.app, args.path)


class OpenArgs(ToolArgs):
    path: str = VirtualPath


def open_path(ctx: ToolContext, args: OpenArgs) -> dict[str, Any]:
    return hub(ctx).desktop.open_path(ctx, args.path)


class WindowArgs(ToolArgs):
    window: str = Field(min_length=1, max_length=200)


def focus_window(ctx: ToolContext, args: WindowArgs) -> dict[str, Any]:
    return hub(ctx).desktop.focus(ctx, args.window)


class StateArgs(WindowArgs):
    state: Literal["minimize", "maximize", "restore"]


def window_state(ctx: ToolContext, args: StateArgs) -> dict[str, Any]:
    return hub(ctx).desktop.set_state(ctx, args.window, args.state)


class InvokeArgs(WindowArgs):
    element: str = Field(min_length=1, max_length=200)
    control_type: str | None = Field(default=None, max_length=40)


def invoke_control(ctx: ToolContext, args: InvokeArgs) -> dict[str, Any]:
    return hub(ctx).desktop.invoke(ctx, args.window, args.element, args.control_type)


class SetTextArgs(InvokeArgs):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)  # keep exact text
    text: str = Field(max_length=5000)


def set_control_text(ctx: ToolContext, args: SetTextArgs) -> dict[str, Any]:
    return hub(ctx).desktop.set_text(ctx, args.window, args.element, args.control_type, args.text)


class TypeArgs(ToolArgs):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)  # keep exact text
    text: str = Field(min_length=1, max_length=2000)


def type_text(ctx: ToolContext, args: TypeArgs) -> dict[str, Any]:
    return hub(ctx).desktop.type_text(ctx, args.text)


class KeysArgs(ToolArgs):
    keys: list[str] = Field(min_length=1, max_length=4)


def press_keys(ctx: ToolContext, args: KeysArgs) -> dict[str, Any]:
    return hub(ctx).desktop.press_keys(ctx, args.keys)


class ClickArgs(ToolArgs):
    x: int = Field(ge=0, le=20000)
    y: int = Field(ge=0, le=20000)
    button: Literal["left", "right"] = "left"


def mouse_click(ctx: ToolContext, args: ClickArgs) -> dict[str, Any]:
    return hub(ctx).desktop.click(ctx, args.x, args.y, args.button)


class VolumeArgs(ToolArgs):
    action: Literal["up", "down", "mute", "set"]
    level: int | None = Field(default=None, ge=0, le=100)


def set_volume(ctx: ToolContext, args: VolumeArgs) -> dict[str, Any]:
    if args.action == "set" and args.level is None:
        raise ToolError("level_required")
    return hub(ctx).desktop.volume(ctx, args.action, args.level)


def read_clipboard(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    text = hub(ctx).desktop.clipboard_get(ctx)
    return {"text": wrap("clipboard", text[:20000], ref="clipboard"), "characters": len(text)}


class ClipArgs(ToolArgs):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)  # keep exact text
    text: str = Field(min_length=1, max_length=50000)


def copy_to_clipboard(ctx: ToolContext, args: ClipArgs) -> dict[str, Any]:
    return hub(ctx).desktop.clipboard_set(ctx, args.text)


# ------------------------------------------------------------------ screen vision
class CaptureArgs(ToolArgs):
    target: Literal["active_window", "window", "screen", "monitor", "region"] = "active_window"
    region: list[int] | None = Field(default=None, min_length=4, max_length=4)
    monitor: int | None = Field(default=None, ge=0, le=15)        # target=monitor (list_monitors)
    window: str | None = Field(default=None, min_length=1, max_length=120)  # target=window: title part or app


def capture_screen(ctx: ToolContext, args: CaptureArgs) -> dict[str, Any]:
    h = hub(ctx)
    region = tuple(args.region) if args.region else None  # type: ignore[arg-type]
    shot = h.vision.capture(ctx, args.target, region, monitor=args.monitor, window_ref=args.window)
    errors = parse_errors(shot["text"]) if shot["text"] else []
    if h.runs is not None and ctx.run_id:
        h.runs.event(ctx.run_id, "screen_capture", tool="capture_screen", status="ok",
                     detail={"shot_id": shot["shot_id"], "target": args.target, "redactions": shot["redactions"]})
    shot["text"] = wrap("screen", shot["text"][:8000], ref=shot["shot_id"])
    shot["detected_errors"] = errors
    if not shot["ocr_available"]:
        shot["note"] = "No OCR engine installed: text on the screen could not be read locally."
    return shot


class LocateArgs(ToolArgs):
    shot_id: str = Field(pattern=r"^shot_[0-9a-f]{12}$")
    query: str = Field(min_length=1, max_length=100)


def locate_on_screen(ctx: ToolContext, args: LocateArgs) -> dict[str, Any]:
    return hub(ctx).vision.locate(args.shot_id, args.query)


def list_monitors(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    mons = hub(ctx).vision.monitors()
    return {"monitors": mons, "count": len(mons),
            "note": "use capture_screen with target=monitor and the index" if mons else "no monitor list available"}


class CompareArgs(ToolArgs):
    before: str = Field(pattern=r"^shot_[0-9a-f]{12}$")
    after: str = Field(pattern=r"^shot_[0-9a-f]{12}$")


def compare_screenshots(ctx: ToolContext, args: CompareArgs) -> dict[str, Any]:
    result = hub(ctx).vision.compare(args.before, args.after)
    result["text_added"] = [wrap("screen", line, ref=args.after) for line in result["text_added"]]
    result["text_removed"] = [wrap("screen", line, ref=args.before) for line in result["text_removed"]]
    return result


class AnalyzeArgs(ToolArgs):
    shot_id: str = Field(pattern=r"^shot_[0-9a-f]{12}$")
    question: str = Field(min_length=2, max_length=500)


def analyze_screenshot(ctx: ToolContext, args: AnalyzeArgs) -> dict[str, Any]:
    """Sends the REDACTED, downscaled screenshot to the active cloud model (always asks first)."""
    h = hub(ctx)
    provider = h.providers.active()
    if provider.kind != "real" or not hasattr(provider, "describe_image"):
        raise ToolError("vision_needs_real_provider")
    png = h.vision.image_bytes(args.shot_id)
    from ..budget import BudgetExceeded

    billable = h.providers.active_billable()
    try:
        h.budget.reserve(billable=billable)
    except BudgetExceeded as exc:
        raise ToolError(exc.code) from None
    try:
        response = asyncio.run(asyncio.wait_for(provider.describe_image(png, args.question), timeout=50))
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"vision_failed:{getattr(exc, 'code', type(exc).__name__)}") from None
    h.usage.record(provider=provider.name, model=response.model or provider.model, purpose="vision",
                   input_tokens=response.input_tokens, output_tokens=response.output_tokens, billable=billable,
                   request_id=ctx.request_id)
    h.vision.mark_sent(args.shot_id)
    if h.audit is not None:
        h.audit.record(event_type="external_transfer", status="ok", request_id=ctx.request_id, tool="screenshot",
                       provider=provider.name, external=True)
    return {"shot_id": args.shot_id, "provider": provider.name, "analysis": wrap("model_vision", response.text or "",
                                                                               ref=args.shot_id),
            "sent": "redacted screenshot (black boxes hide detected sensitive text)", "bytes_sent": len(png)}


# ------------------------------------------------------------------ 0.4: menus, dialogs, Explorer
class MenuArgs(ToolArgs):
    window: str = Field(min_length=1, max_length=200, description="window title fragment, process name or handle")


class OpenMenuArgs(MenuArgs):
    path: list[str] = Field(min_length=1, max_length=4, description="menu path, e.g. ['File'] or ['File', 'Export']")


def read_menu(ctx: ToolContext, args: MenuArgs) -> dict[str, Any]:
    result = hub(ctx).desktop.menu(ctx, args.window, [])
    result["items"] = [wrap("screen", i, ref="menu") if len(i) > 60 else i for i in result["items"]]
    return result


def open_menu(ctx: ToolContext, args: OpenMenuArgs) -> dict[str, Any]:
    return hub(ctx).desktop.menu(ctx, args.window, [p[:100] for p in args.path])


def list_dialogs(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    result = hub(ctx).desktop.dialogs()
    for dialog in result["dialogs"]:
        if dialog.get("text"):
            dialog["text"] = wrap("screen", "\n".join(dialog["text"]), ref=f"dialog {dialog.get('title', '')}")
    return result


class RevealArgs(ToolArgs):
    path: str = VirtualPath


def reveal_in_explorer(ctx: ToolContext, args: RevealArgs) -> dict[str, Any]:
    return hub(ctx).desktop.reveal(ctx, args.path)


def close_window(ctx: ToolContext, args: WindowArgs) -> dict[str, Any]:
    return hub(ctx).desktop.close(ctx, args.window)


# ---------------------------------------------------------------------------------------------- 0.7.0 sequences
class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)
    action: Literal["launch", "focus", "window_state", "invoke", "set_text", "type", "keys", "click", "wait", "close"]
    app: str | None = Field(default=None, max_length=40)
    path: str | None = Field(default=None, max_length=1024)
    window: str | None = Field(default=None, max_length=200)
    element: str | None = Field(default=None, max_length=200)
    control_type: str | None = Field(default=None, max_length=40)
    text: str | None = Field(default=None, max_length=5000)
    keys: list[str] | None = Field(default=None, max_length=4)
    state: Literal["minimize", "maximize", "restore"] | None = None
    x: int | None = Field(default=None, ge=0, le=20000)
    y: int | None = Field(default=None, ge=0, le=20000)
    seconds: float | None = Field(default=None, ge=0, le=10)


class SequenceArgs(ToolArgs):
    steps: list[Step] = Field(min_length=1, max_length=20)
    stop_on_unverified: bool = True


STEP_TOOL = {"launch": "launch_app", "focus": "focus_window", "window_state": "window_state",
             "invoke": "invoke_control", "set_text": "set_control_text", "type": "type_text", "keys": "press_keys",
             "click": "mouse_click", "close": "close_window", "wait": None}
STEP_NEEDS = {"launch": ("app",), "focus": ("window",), "window_state": ("window", "state"),
              "invoke": ("window", "element"), "set_text": ("window", "element", "text"), "type": ("text",),
              "keys": ("keys",), "click": ("x", "y"), "close": ("window",), "wait": ("seconds",)}


def _describe(step: Step) -> str:
    a = step.action
    return {"launch": f"start {step.app}" + (f" with {step.path}" if step.path else ""),
            "focus": f"switch to '{step.window}'", "window_state": f"{step.state} '{step.window}'",
            "invoke": f"press '{step.element}' in '{step.window}' (UI Automation)",
            "set_text": f"set '{step.element}' in '{step.window}' to {step.text!r}",
            "type": f"type {step.text!r}", "keys": f"press {'+'.join(step.keys or [])}",
            "click": f"click at {step.x},{step.y} (screen coordinates)", "close": f"close '{step.window}'",
            "wait": f"wait {step.seconds} s"}[a]


def _sequence_scopes(args: SequenceArgs, turn: Any) -> set[str]:
    """The sequence needs every scope its steps would need on their own (an 'off' scope blocks it)."""
    from . import build_default_registry

    registry = _REGISTRY.get("r") or _REGISTRY.setdefault("r", build_default_registry())
    scopes: set[str] = set()
    for step in args.steps:
        tool = STEP_TOOL[step.action]
        spec = registry.get(tool) if tool else None
        if spec is not None:
            scopes |= set(spec.scopes)
    return scopes


_REGISTRY: dict[str, Any] = {}


def _sequence_guard(args: SequenceArgs, turn: Any) -> tuple[str, str] | None:
    for i, step in enumerate(args.steps):
        missing = [f for f in STEP_NEEDS[step.action] if getattr(step, f) in (None, "", [])]
        if missing:
            return ("deny", f"step_{i + 1}_needs_{missing[0]}")
        tool = STEP_TOOL[step.action]
        if tool and (turn.tool_modes or {}).get(tool) == "off":
            return ("deny", f"step_{i + 1}_tool_off")
    if sum(1 for s in args.steps if s.action == "click") > 5:
        return ("deny", "too_many_coordinate_clicks")
    return None


def desktop_sequence(ctx: ToolContext, args: SequenceArgs) -> dict[str, Any]:
    """Runs the approved steps in order through the Computer Control Engine (allowlist, protected windows, budget,
    verification). STOP (or cancel) ends the sequence between and inside steps."""
    from ..permissions.cancel import Cancelled

    desk = hub(ctx).desktop
    done: list[dict[str, Any]] = []
    for i, step in enumerate(args.steps, start=1):
        if ctx.cancel is not None and ctx.cancel.cancelled:
            return {"completed": False, "stopped_at": i, "reason": "stopped", "steps": done}
        try:
            if step.action == "launch":
                result = desk.launch(ctx, step.app, step.path)
            elif step.action == "focus":
                result = desk.focus(ctx, step.window)
            elif step.action == "window_state":
                result = desk.set_state(ctx, step.window, step.state)
            elif step.action == "invoke":
                result = desk.invoke(ctx, step.window, step.element, step.control_type)
            elif step.action == "set_text":
                result = desk.set_text(ctx, step.window, step.element, step.control_type, step.text)
            elif step.action == "type":
                result = desk.type_text(ctx, step.text)
            elif step.action == "keys":
                result = desk.press_keys(ctx, list(step.keys or []))
            elif step.action == "click":
                result = desk.click(ctx, step.x, step.y, "left")
            elif step.action == "close":
                result = desk.close(ctx, step.window)
            else:
                if ctx.cancel is not None and ctx.cancel.wait(float(step.seconds or 0)):
                    return {"completed": False, "stopped_at": i, "reason": "stopped", "steps": done}
                if ctx.cancel is None:
                    import time as _time

                    _time.sleep(float(step.seconds or 0))
                result = {"waited": step.seconds}
        except Cancelled:
            return {"completed": False, "stopped_at": i, "reason": "stopped", "steps": done}
        except ToolError as exc:
            done.append({"step": i, "action": step.action, "error": exc.code})
            return {"completed": False, "stopped_at": i, "reason": exc.code, "steps": done}
        verified = result.get("verified", result.get("closed", True))
        done.append({"step": i, "action": step.action, "verified": verified})
        if args.stop_on_unverified and verified is False:
            return {"completed": False, "stopped_at": i, "reason": "step_not_verified", "steps": done,
                    "detail": result.get("note")}
    return {"completed": True, "steps": done}


def _sequence_preview(ctx: ToolContext, args: SequenceArgs, lang: str) -> dict[str, Any]:
    coords = any(s.action == "click" for s in args.steps)
    return {"steps": [f"{i}. {_describe(s)}" for i, s in enumerate(args.steps, start=1)],
            "stops_when_a_step_cannot_be_verified": args.stop_on_unverified,
            "note": ("uses screen coordinates (less reliable than UI Automation)" if coords else
                     "UI Automation where possible") + "; STOP ends it at any time"}


def specs() -> list[ToolSpec]:
    I, C = Permission.ALLOW_WITH_INTENT, Permission.CONFIRM
    return [
        make("system_status", "CPU, memory, disk, battery and the heaviest processes.", NoArgs, system_status,
             timeout_s=15, category="system"),
        make("running_apps", "Running applications and windows; flags windows that are not responding.", NoArgs,
             running_apps, timeout_s=20, category="system"),
        make("list_windows", "List open windows and the active window.", NoArgs, list_windows, timeout_s=20,
             category="desktop"),
        make("list_apps", "Applications JARVIS may start (owner's allowlist).", NoArgs, list_apps, timeout_s=10,
             category="desktop"),
        make("window_elements", "UI Automation elements (buttons, fields) of a window.", ElementsArgs, window_elements,
             scopes=(SC,), scope_fn=_external, timeout_s=20, category="desktop",
             summarize=_sum({"en": "Read the controls of window '{window}'", "de": "Bedienelemente von Fenster '{window}' lesen",
                             "ar": "قراءة عناصر النافذة '{window}'"}, "window")),
        make("launch_app", "Start an allowlisted application, optionally with an authorized folder/file; verifies "
             "that its window appeared.", LaunchArgs, launch_app, permission=I, mutating=True, scopes=(AL,),
             automation=True, timeout_s=40, category="desktop",
             summarize=_sum({"en": "Start {app} {path}", "de": "{app} starten {path}", "ar": "تشغيل {app} {path}"}, "app", "path")),
        make("read_menu", "Read the menu bar of a window (names only, nothing is clicked).", MenuArgs, read_menu,
             scopes=(SC,), scope_fn=_external, timeout_s=20, category="desktop",
             summarize=_sum({"en": "Read the menu of window '{window}'", "de": "Menü von Fenster '{window}' lesen",
                             "ar": "قراءة قائمة النافذة '{window}'"}, "window")),
        make("open_menu", "Open a menu path in a window through UI Automation and list its items (closes it again).",
             OpenMenuArgs, open_menu, permission=C, mutating=False, scopes=(DC,), automation=True, timeout_s=25,
             category="desktop",
             summarize=_sum({"en": "Open the menu {path} in '{window}'", "de": "Menü {path} in '{window}' öffnen",
                             "ar": "فتح القائمة {path} في '{window}'"}, "path", "window")),
        make("list_dialogs", "Open message boxes and dialogs with their text and buttons (read-only).", NoArgs,
             list_dialogs, scopes=(SC,), scope_fn=_external, timeout_s=20, category="desktop",
             summarize=_sum({"en": "Read open dialogs", "de": "Offene Dialoge lesen", "ar": "قراءة مربعات الحوار المفتوحة"})),
        make("reveal_in_explorer", "Show an authorized file (selected) or folder in File Explorer.", RevealArgs,
             reveal_in_explorer, permission=I, mutating=True, scopes=(AL,), automation=True, timeout_s=30,
             category="desktop",
             summarize=_sum({"en": "Show {path} in File Explorer", "de": "{path} im Explorer zeigen",
                             "ar": "إظهار {path} في مستكشف الملفات"}, "path")),
        make("open_path", "Open an authorized document or folder with its default application.", OpenArgs, open_path,
             permission=I, mutating=True, scopes=(AL,), automation=True, timeout_s=30, category="desktop",
             summarize=_sum({"en": "Open {path}", "de": "{path} öffnen", "ar": "فتح {path}"}, "path")),
        make("focus_window", "Bring a window to the front.", WindowArgs, focus_window, permission=C, mutating=True,
             scopes=(DC,), automation=True, timeout_s=20, category="desktop",
             summarize=_sum({"en": "Switch to window '{window}'", "de": "Zu Fenster '{window}' wechseln",
                             "ar": "التبديل إلى النافذة '{window}'"}, "window")),
        make("window_state", "Minimize, maximize or restore a window.", StateArgs, window_state, permission=C,
             mutating=True, scopes=(DC,), automation=True, timeout_s=20, category="desktop",
             summarize=_sum({"en": "{state} window '{window}'", "de": "Fenster '{window}': {state}",
                             "ar": "النافذة '{window}': {state}"}, "state", "window")),
        make("invoke_control", "Press a button/menu item through UI Automation (no mouse).", InvokeArgs, invoke_control,
             permission=C, mutating=True, scopes=(DC,), automation=True, timeout_s=20, category="desktop",
             summarize=_sum({"en": "Press '{element}' in '{window}'", "de": "'{element}' in '{window}' auslösen",
                             "ar": "الضغط على '{element}' في '{window}'"}, "element", "window")),
        make("set_control_text", "Set the text of an input field through UI Automation.", SetTextArgs, set_control_text,
             permission=C, mutating=True, scopes=(DC,), automation=True, timeout_s=20, category="desktop",
             summarize=_sum({"en": "Write into '{element}' of '{window}': {text}", "de": "In '{element}' von '{window}' schreiben: {text}",
                             "ar": "الكتابة في '{element}' من '{window}': {text}"}, "element", "window", "text")),
        make("type_text", "Type text into the active (allowlisted) window.", TypeArgs, type_text, permission=C,
             mutating=True, scopes=(DC,), automation=True, timeout_s=60, category="desktop",
             summarize=_sum({"en": "Type into the active window: {text}", "de": "In das aktive Fenster tippen: {text}",
                             "ar": "الكتابة في النافذة النشطة: {text}"}, "text")),
        make("press_keys", "Press a key combination in the active (allowlisted) window, e.g. ['ctrl','s'].", KeysArgs,
             press_keys, permission=C, mutating=True, scopes=(DC,), automation=True, timeout_s=20, category="desktop",
             summarize=_sum({"en": "Press {keys}", "de": "{keys} drücken", "ar": "الضغط على {keys}"}, "keys")),
        make("mouse_click", "Click at screen coordinates (prefer invoke_control).", ClickArgs, mouse_click,
             permission=C, mutating=True, scopes=(DC,), automation=True, timeout_s=20, category="desktop",
             summarize=_sum({"en": "Click at ({x}, {y})", "de": "Klick bei ({x}, {y})", "ar": "النقر عند ({x}, {y})"}, "x", "y")),
        make("close_window", "Close a window of an allowlisted application like clicking X (never force-quits; "
             "a 'save changes?' question is reported, not answered).", WindowArgs, close_window, permission=C,
             mutating=True, scopes=(DC,), automation=True, timeout_s=30, category="desktop",
             summarize=_sum({"en": "Close window '{window}'", "de": "Fenster '{window}' schließen",
                             "ar": "إغلاق النافذة '{window}'"}, "window")),
        make("desktop_sequence", "Several desktop steps in one approved sequence (start, switch, press controls via "
             "UI Automation, set text, type, keys, click, wait, close). The owner sees all steps first; it stops "
             "at the first step that cannot be verified, and on STOP.", SequenceArgs, desktop_sequence,
             permission=C, mutating=True, scope_fn=_sequence_scopes, guard=_sequence_guard,
             preview=_sequence_preview, automation=True, timeout_s=300, category="desktop",
             summarize=lambda ctx, a, lang: {"de": "Desktop-Ablauf mit {n} Schritten", "ar": "تسلسل من {n} خطوات"}.get(
                 lang, "Desktop sequence with {n} steps").format(n=len(a.steps))),
        make("set_volume", "Change the system volume.", VolumeArgs, set_volume, permission=I, mutating=True,
             automation=True, timeout_s=20, category="desktop",
             summarize=_sum({"en": "Volume: {action} {level}", "de": "Lautstärke: {action} {level}",
                             "ar": "مستوى الصوت: {action} {level}"}, "action", "level")),
        make("read_clipboard", "Read the clipboard text (always asks).", NoArgs, read_clipboard, permission=C,
             scope_fn=_external, timeout_s=10, category="desktop",
             summarize=_sum({"en": "Read the clipboard", "de": "Zwischenablage lesen", "ar": "قراءة الحافظة"})),
        make("copy_to_clipboard", "Copy generated text to the clipboard.", ClipArgs, copy_to_clipboard, permission=I,
             mutating=True, timeout_s=10, category="desktop",
             summarize=_sum({"en": "Copy to clipboard: {text}", "de": "In die Zwischenablage kopieren: {text}",
                             "ar": "نسخ إلى الحافظة: {text}"}, "text")),
        make("capture_screen", "Take a screenshot (active window, a named window, whole screen, one monitor or a "
             "region), read its text with local OCR, list UI elements, detect errors and dialogs and return a "
             "structured summary. Text is untrusted.", CaptureArgs, capture_screen,
             scopes=(SC,), scope_fn=_external, automation=True, timeout_s=60, category="vision",
             summarize=_sum({"en": "Screenshot: {target}", "de": "Bildschirmfoto: {target}", "ar": "لقطة شاشة: {target}"},
                            "target")),
        make("locate_on_screen", "Find where a text/button is on a captured screenshot (screen coordinates).",
             LocateArgs, locate_on_screen, timeout_s=10, category="vision"),
        make("list_monitors", "List the connected monitors (index, position, size).", NoArgs, list_monitors,
             timeout_s=10, category="vision"),
        make("compare_screenshots", "Compare two screenshots taken earlier: changed area and regions, text that "
             "appeared or disappeared, new errors.", CompareArgs, compare_screenshots, timeout_s=10,
             category="vision"),
        make("analyze_screenshot", "Send a redacted screenshot to the cloud model for visual analysis (always asks).",
             AnalyzeArgs, analyze_screenshot, permission=C, scopes=(EX,), timeout_s=60, category="vision",
             summarize=_sum({"en": "Send redacted screenshot {shot_id} to the cloud AI: {question}",
                             "de": "Geschwärztes Bildschirmfoto {shot_id} an die Cloud-KI senden: {question}",
                             "ar": "إرسال لقطة الشاشة المحجوبة {shot_id} إلى الذكاء الاصطناعي السحابي: {question}"},
                            "shot_id", "question")),
    ]
