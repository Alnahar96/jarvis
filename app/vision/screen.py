"""Screen vision: user-authorized screenshots, local OCR, UI-element lookup, redaction and optional cloud
analysis.

- Never continuous: a capture happens only when a tool call (approved per the SCREEN_CAPTURE scope) asks.
- While capturing, status() reports capturing=true so the dashboard shows an indicator; every capture is
  audited and appears in the run timeline.
- Screenshots are stored under data/screens and deleted after the retention period
  (JARVIS_SCREENSHOT_RETENTION_HOURS, default 24; 0 = delete right after analysis).
- Before anything leaves the machine, sensitive text found by OCR (credentials, card numbers, IBANs, e-mail
  addresses, password fields) is blacked out, and the owner must approve the transfer (EXTERNAL_DATA_TRANSFER).
- On-screen text is untrusted data.
- 0.6: capture a monitor or a named window; apps on the exclusion list (password managers, sign-in prompts and
  any the owner adds) are never captured and are blacked out of screen/monitor/region captures; owner-defined
  sensitive regions are always blacked out. Masking happens BEFORE OCR, so their text is never read. A local,
  structured description (window, UI elements, text, errors, dialogs) and screenshot comparison work without any
  cloud service.
"""

from __future__ import annotations

import base64
import io
import os
import re
import secrets
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # Pillow is imported only when a screenshot is really taken (0.5)
    from PIL import Image

from ..memory.sensitivity import classify
from ..tool_errors import ToolError
from ..untrusted import injection_signals, wrap
from ..util import iso, parse_iso

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b")
_DIGITS = re.compile(r"\d[\d -]{11,}\d")
_PASSWORD_LABEL = re.compile(r"(password|passwort|kennwort|pin|كلمة المرور|secret|token|api.?key)", re.IGNORECASE)


def default_capture(bbox: tuple[int, int, int, int] | None) -> Image.Image:
    from PIL import ImageGrab

    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["all_screens"] = True
    elif not os.environ.get("DISPLAY") and sys.platform.startswith("linux"):
        raise ToolError("no_display")
    if bbox is not None:
        x, y, w, h = bbox
        kwargs["bbox"] = (x, y, x + w, y + h)
    return ImageGrab.grab(**kwargs)


# 0.6: never captured as a window, blacked out of larger captures (owner can add more, not remove these)
PROTECTED_APPS = ("keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe", "dashlane.exe",
                  "lastpass.exe", "consent.exe", "credentialuibroker.exe", "logonui.exe", "lockapp.exe")
MAX_REGIONS = 20
MAX_EXCLUDED = 50


_EXC_LINE = re.compile(r"\b([A-Z][A-Za-z]*(?:Error|Exception|Fault))\b\s*[:(]")
_ERROR_WORDS = re.compile(
    r"(\berror\b|\bfailed\b|\bfailure\b|could not|cannot be|unable to|access (is )?denied|not responding|"
    r"\bfehler\b|fehlgeschlagen|konnte nicht|zugriff verweigert|keine rückmeldung|reagiert nicht|"
    r"خطأ|فشل|تعذر|لا يستجيب|تم رفض الوصول)", re.IGNORECASE)


def screen_errors(text: str, limit: int = 8) -> list[dict[str, Any]]:
    """Errors visible on screen: developer tracebacks (dev.logs) plus error messages and dialogs in EN/DE/AR."""
    from ..dev.logs import parse_errors

    found: list[dict[str, Any]] = []
    for e in parse_errors(text or "", limit=limit):
        found.append({"type": e.get("type"), "text": (e.get("message") or "")[:200], "kind": "traceback"})
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or len(found) >= limit:
            continue
        exc = _EXC_LINE.search(line)
        if exc:
            item = {"type": exc.group(1), "text": line[:200], "kind": "exception"}
        elif _ERROR_WORDS.search(line):
            item = {"type": "message", "text": line[:200], "kind": "message"}
        else:
            continue
        if not any(f["type"] == item["type"] and (f["text"] in line or line in f["text"]) for f in found):
            found.append(item)
    return found[:limit]


def sensitive_text(text: str) -> bool:
    if classify(text).level in ("secret", "sensitive"):
        return True
    return bool(_EMAIL.search(text) or _IBAN.search(text.replace(" ", "")) or _DIGITS.search(text))


class ScreenVision:
    def __init__(self, settings: Any, hub: Any, capture_backend: Any = None) -> None:
        self.settings = settings
        self.hub = hub
        self.capture_fn = capture_backend or default_capture
        self.dir = settings.data_path("screens")
        self.capturing = False
        self.last_capture: float | None = None
        self._lock = threading.Lock()
        self._words: dict[str, dict[str, Any]] = {}
        self._thumbs: dict[str, dict[str, Any]] = {}  # small grayscale copies in memory, for comparison
        self.store: Any = None  # settings store, attached by create_app (in-memory until then)
        self._mem_store: dict[str, Any] = {}
        self.cleanup()

    # ------------------------------------------------------------------ 0.6: privacy configuration
    def privacy_config(self) -> dict[str, Any]:
        stored = (self.store.get("screen.privacy", {}) if self.store is not None
                  else self._mem_store.get("screen.privacy", {}))
        return {"protected_apps": list(PROTECTED_APPS), "excluded_apps": list(stored.get("excluded_apps", [])),
                "sensitive_regions": list(stored.get("sensitive_regions", [])),
                "retention_hours": self.settings.screenshot_retention_hours}

    def set_privacy(self, *, excluded_apps: list[str] | None = None,
                    sensitive_regions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        current = self.privacy_config()
        apps = current["excluded_apps"] if excluded_apps is None else excluded_apps
        regions = current["sensitive_regions"] if sensitive_regions is None else sensitive_regions
        clean_apps = []
        for app in apps[:MAX_EXCLUDED]:
            name = str(app).strip().lower()
            if not re.fullmatch(r"[\w .()-]{1,80}", name):
                raise ToolError("invalid_app_name")
            if name not in clean_apps and name not in PROTECTED_APPS:
                clean_apps.append(name)
        clean_regions = []
        for region in regions[:MAX_REGIONS]:
            try:
                x, y, w, h = (int(region[k]) for k in ("x", "y", "w", "h"))
            except (KeyError, TypeError, ValueError):
                raise ToolError("invalid_region") from None
            if w <= 0 or h <= 0 or w > 20000 or h > 20000 or abs(x) > 20000 or abs(y) > 20000:
                raise ToolError("invalid_region")
            clean_regions.append({"x": x, "y": y, "w": w, "h": h, "label": str(region.get("label", ""))[:60]})
        value = {"excluded_apps": clean_apps, "sensitive_regions": clean_regions}
        if self.store is not None:
            self.store.set("screen.privacy", value)
        else:
            self._mem_store["screen.privacy"] = value
        if self.hub.audit is not None:
            self.hub.audit.record(event_type="screen_privacy_changed", status="ok", item_count=len(clean_regions))
        return self.privacy_config()

    def is_excluded(self, process: str) -> bool:
        name = (process or "").lower()
        return name in PROTECTED_APPS or name in self.privacy_config()["excluded_apps"]

    # ------------------------------------------------------------------ 0.6: monitors
    def monitors(self) -> list[dict[str, Any]]:
        """Connected monitors in virtual-screen coordinates (index 0 = primary when known)."""
        if hasattr(self.capture_fn, "monitors"):
            raw = list(self.capture_fn.monitors())
        else:
            hardware = getattr(self.hub, "hardware", None)
            displays = hardware.profile()["displays"] if hardware is not None else {"items": []}
            raw = [d for d in displays.get("items", []) if isinstance(d, dict) and d.get("width")]
        out = []
        for d in raw:
            out.append({"name": str(d.get("name") or f"Display {len(out) + 1}"), "primary": bool(d.get("primary")),
                        "left": int(d.get("left", 0) or 0), "top": int(d.get("top", 0) or 0),
                        "width": int(d["width"]), "height": int(d["height"]), "dpi": d.get("dpi")})
        out.sort(key=lambda m: (not m["primary"], m["left"], m["top"]))
        for i, m in enumerate(out):
            m["index"] = i
        return out

    def _origin(self) -> tuple[int, int]:
        """Top-left of a whole-screen capture: the virtual screen spans all monitors (may be negative)."""
        mons = self.monitors() if sys.platform == "win32" or hasattr(self.capture_fn, "monitors") else []
        if not mons:
            return (0, 0)
        return (min(m["left"] for m in mons), min(m["top"] for m in mons))

    def _mask(self, image: Image.Image, origin: tuple[int, int], target_window: dict[str, Any] | None
              ) -> tuple[Image.Image, dict[str, Any]]:
        """Black out sensitive regions and excluded windows BEFORE any OCR or storage."""
        from PIL import ImageDraw

        out = image.convert("RGB").copy()
        draw = ImageDraw.Draw(out)
        ox, oy = origin
        info: dict[str, Any] = {"regions": 0, "excluded_windows": 0, "exclusion_check": "done"}

        def black(x: int, y: int, w: int, h: int) -> bool:
            box = [x - ox, y - oy, x - ox + w, y - oy + h]
            if box[2] <= 0 or box[3] <= 0 or box[0] >= out.width or box[1] >= out.height:
                return False
            draw.rectangle(box, fill="black")
            return True

        for r in self.privacy_config()["sensitive_regions"]:
            info["regions"] += black(r["x"], r["y"], r["w"], r["h"])
        if target_window is None:  # screen / monitor / region: hide excluded windows that are visible
            try:
                windows = self.hub.desktop.windows() if self.hub.desktop is not None and self.hub.desktop.available \
                    else None
            except ToolError:
                windows = None
            if windows is None:
                info["exclusion_check"] = "unavailable"  # honest: without window list we cannot find them
            else:
                for w in windows:
                    if w.get("visible", True) and not w.get("minimized") and self.is_excluded(w.get("process", "")):
                        info["excluded_windows"] += black(*w["rect"])
        return out, info

    def status(self) -> dict[str, Any]:
        provider = self.hub.providers.active() if self.hub.providers is not None else None
        with self.hub.db.read() as conn:
            stored = conn.execute("SELECT COUNT(*) FROM screenshots WHERE file_name IS NOT NULL").fetchone()[0]
        available = self.capture_fn is not default_capture or sys.platform in ("win32", "darwin") or \
            bool(os.environ.get("DISPLAY"))
        return {"available": available, "capturing": self.capturing, "last_capture": self.last_capture,
                "ocr": self.hub.ocr is not None, "retention_hours": self.settings.screenshot_retention_hours,
                "stored": stored, "external_vision": bool(provider and provider.kind == "real"
                                                           and hasattr(provider, "describe_image")),
                "continuous_capture": False, **self._watch_status()}

    def _watch_status(self) -> dict[str, Any]:
        watch = getattr(self, "watch", None)
        state = watch.state if watch is not None else {}
        return {"watching": bool(state.get("watching")),
                "watch": {k: state.get(k) for k in ("until", "text", "ends_at", "frames", "target")}
                if state.get("watching") else None}

    # ------------------------------------------------------------------ capture
    def _resolve(self, target: str, region: tuple[int, int, int, int] | None, monitor: int | None,
                 window_ref: str | int | None) -> tuple[dict[str, Any] | None, tuple[int, int, int, int] | None,
                                                         dict[str, Any] | None]:
        window = None
        bbox = None
        mon = None
        if target in ("active_window", "window"):
            if self.hub.desktop is None or not self.hub.desktop.available:
                raise ToolError("active_window_needs_desktop_backend")
            if target == "active_window":
                window = self.hub.desktop.active_window()
                if window is None:
                    raise ToolError("no_foreground_window")
            else:
                if window_ref is None or window_ref == "":
                    raise ToolError("window_required")
                window = self.hub.desktop.find_window(window_ref).public()
                if window.get("minimized"):
                    raise ToolError("window_minimized")
            if self.is_excluded(window["process"]):
                raise ToolError("protected_window")
            bbox = tuple(window["rect"])  # type: ignore[assignment]
        elif target == "monitor":
            mons = self.monitors()
            index = 0 if monitor is None else monitor
            if not 0 <= index < len(mons):
                raise ToolError("monitor_not_found")
            mon = mons[index]
            bbox = (mon["left"], mon["top"], mon["width"], mon["height"])
        elif target == "region":
            if region is None:
                raise ToolError("region_required")
            bbox = region
        elif target != "screen":
            raise ToolError("invalid_target")
        return window, bbox, mon

    def grab(self, target: str, region: tuple[int, int, int, int] | None = None, *, monitor: int | None = None,
             window_ref: str | int | None = None) -> tuple[Image.Image, dict[str, Any]]:
        """Capture + mask, nothing stored (used by capture() and by the screen watch)."""
        if self.hub.stop.latched:
            raise ToolError("emergency_stop_active")
        window, bbox, mon = self._resolve(target, region, monitor, window_ref)
        with self._lock:
            self.capturing = True
            try:
                image = self.capture_fn(bbox)
            except ToolError:
                raise
            except Exception as exc:  # noqa: BLE001 - no display, permission denied, ...
                raise ToolError(f"capture_failed:{type(exc).__name__}") from None
            finally:
                self.capturing = False
                self.last_capture = time.time()
        origin = (bbox[0], bbox[1]) if bbox else self._origin()
        masked, mask_info = self._mask(image, origin, window)
        return masked, {"window": window, "bbox": bbox, "monitor": mon, "origin": origin, "mask": mask_info}

    def capture(self, ctx: Any, target: str, region: tuple[int, int, int, int] | None = None, *,
                monitor: int | None = None, window_ref: str | int | None = None) -> dict[str, Any]:
        image, meta = self.grab(target, region, monitor=monitor, window_ref=window_ref)
        window = meta["window"]
        shot_id = "shot_" + secrets.token_hex(6)
        ocr = None
        if self.hub.ocr is not None:
            try:
                ocr = self.hub.ocr.recognize(image, self.settings.ocr_languages)
            except Exception:  # noqa: BLE001
                ocr = None
        elements: list[dict[str, Any]] = []
        if window is not None:
            try:
                elements = self.hub.desktop.elements(window["handle"], limit=150)["elements"]
            except ToolError:
                elements = []
        redacted, boxes = self.redact(image, ocr, elements, window)
        boxes += meta["mask"]["regions"] + meta["mask"]["excluded_windows"]
        keep = self.settings.screenshot_retention_hours > 0
        file_name = f"{shot_id}.png" if keep else None
        if keep:
            redacted.save(self.dir / file_name, format="PNG")  # only the redacted image is ever stored
        now = self.hub.clock()
        expires = now + timedelta(hours=max(self.settings.screenshot_retention_hours, 0))
        text = (ocr.text if ocr else "") or ""
        safe_text = self.redact_text(text)
        with self.hub.db.transaction() as conn:
            conn.execute("INSERT INTO screenshots (id, created_at, expires_at, target, width, height, window_title, app,"
                         " file_name, ocr_text, redactions, run_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (shot_id, iso(now), iso(expires), target, image.width, image.height,
                          window["title"] if window else None, window["process"] if window else None, file_name,
                          safe_text[:50_000], boxes, getattr(ctx, "run_id", None)))
        if self.hub.audit is not None:
            self.hub.audit.record(event_type="screen_capture", status="ok", request_id=getattr(ctx, "request_id", None),
                                  tool=target, item_count=boxes)
        self._words[shot_id] = {"words": [(w.text, w.box) for w in (ocr.words if ocr else [])], "elements": elements,
                                "offset": meta["origin"]}
        self._remember(shot_id, redacted, meta["origin"], safe_text, target)
        result = {"shot_id": shot_id, "target": target, "width": image.width, "height": image.height,
                  "window": {"title": window["title"], "app": window["process"]} if window else None,
                  "monitor": meta["monitor"], "ocr_available": ocr is not None, "text": safe_text,
                  "redactions": boxes, "elements": elements[:80], "stored": keep,
                  "expires_at": iso(expires) if keep else None,
                  "excluded_apps_hidden": meta["mask"]["excluded_windows"],
                  "exclusion_check": meta["mask"]["exclusion_check"],
                  "injection_warning": bool(injection_signals(text))}
        result["summary"] = self.describe_result(result, elements)
        return result

    # ------------------------------------------------------------------ 0.6: description and comparison
    def describe_result(self, shot: dict[str, Any], elements: list[dict[str, Any]]) -> dict[str, Any]:
        """A structured, local description of what is on screen (no model, no network)."""
        groups: dict[str, list[str]] = {}
        for e in elements:
            kind = {"Button": "buttons", "Edit": "text_fields", "MenuItem": "menu", "TabItem": "tabs",
                    "ListItem": "list_items", "CheckBox": "checkboxes", "Hyperlink": "links",
                    "ComboBox": "dropdowns"}.get(e.get("control_type", ""))
            name = (e.get("name") or "").strip()
            if kind and name and name not in groups.setdefault(kind, []) and len(groups[kind]) < 15:
                groups[kind].append(name[:60])
        lines = [ln.strip() for ln in (shot.get("text") or "").splitlines() if ln.strip()]
        dialogs: list[dict[str, Any]] = []
        if self.hub.desktop is not None and self.hub.desktop.available:
            try:
                dialogs = self.hub.desktop.dialogs().get("dialogs", [])[:5]
            except ToolError:
                dialogs = []
        errors = screen_errors(shot.get("text") or "")
        return {"window": shot.get("window"), "monitor": (shot.get("monitor") or {}).get("name"),
                "size": [shot["width"], shot["height"]], "ui": groups,
                "text_lines": len(lines), "text_preview": lines[:12],
                "errors": errors[:5],
                "dialogs": [{"title": d.get("title"), "app": d.get("process") or d.get("app"),
                             "text": (d.get("text") or "")[:200]} for d in dialogs],
                "attention": bool(errors or dialogs), "untrusted": True,
                "source": "local: UI Automation + OCR (no cloud)"}

    def _remember(self, shot_id: str, image: Image.Image, origin: tuple[int, int], text: str, target: str) -> None:
        small = image.convert("L")
        small.thumbnail((320, 320))
        self._thumbs[shot_id] = {"image": small, "size": image.size, "origin": origin, "text": text, "target": target}
        while len(self._thumbs) > 30:
            self._thumbs.pop(next(iter(self._thumbs)))

    def compare(self, a: str, b: str) -> dict[str, Any]:
        """What changed between two screenshots: changed area, changed regions (screen coordinates),
        text lines that appeared/disappeared and newly detected errors."""
        first, second = self._thumbs.get(a), self._thumbs.get(b)
        if first is None or second is None:
            raise ToolError("screenshot_not_found")
        return compare_frames(first, second)

    def redact_text(self, text: str) -> str:
        lines = []
        for line in text.splitlines():
            if sensitive_text(line) or _PASSWORD_LABEL.search(line) and re.search(r"[:=]\s*\S{4,}", line):
                lines.append("[redacted]")
            else:
                lines.append(line)
        return "\n".join(lines)

    def redact(self, image: Image.Image, ocr: Any, elements: list[dict[str, Any]], window: dict[str, Any] | None
               ) -> tuple[Image.Image, int]:
        out = image.convert("RGB").copy()
        from PIL import ImageDraw

        draw = ImageDraw.Draw(out)
        count = 0
        if ocr is not None:
            line: list[Any] = []
            words = list(ocr.words) + [None]
            for word in words:  # group words into visual lines (same top within a few px)
                if word is not None and (not line or abs(word.box[1] - line[-1].box[1]) < max(6, word.box[3] // 2)):
                    line.append(word)
                    continue
                text = " ".join(w.text for w in line)
                if line and (sensitive_text(text) or (_PASSWORD_LABEL.search(text) and len(line) > 1)):
                    for w in line:
                        x, y, w_, h = w.box
                        draw.rectangle([x - 2, y - 2, x + w_ + 2, y + h + 2], fill="black")
                    count += 1
                line = [word] if word is not None else []
        offset = (window["rect"][0], window["rect"][1]) if window else (0, 0)
        for element in elements:
            if element.get("control_type") == "Edit" and _PASSWORD_LABEL.search(element.get("name", "")):
                x, y, w, h = element["rect"]
                draw.rectangle([x - offset[0], y - offset[1], x - offset[0] + w, y - offset[1] + h], fill="black")
                count += 1
        return out, count

    # ------------------------------------------------------------------ lookup and analysis
    def locate(self, shot_id: str, query: str) -> dict[str, Any]:
        data = self._words.get(shot_id)
        if data is None:
            raise ToolError("screenshot_not_found")
        needle = query.lower().strip()
        ox, oy = data["offset"]
        matches = []
        for element in data["elements"]:
            if needle in (element.get("name") or "").lower():
                x, y, w, h = element["rect"]
                matches.append({"source": "ui_automation", "name": element["name"], "type": element["control_type"],
                                "center": [x + w // 2, y + h // 2], "rect": [x, y, w, h]})
        words = data["words"]
        tokens = needle.split()
        for i in range(len(words)):
            window_words = words[i:i + len(tokens)]
            if [w[0].lower().strip(".,:;") for w in window_words] == tokens:
                x0 = min(w[1][0] for w in window_words)
                y0 = min(w[1][1] for w in window_words)
                x1 = max(w[1][0] + w[1][2] for w in window_words)
                y1 = max(w[1][1] + w[1][3] for w in window_words)
                matches.append({"source": "ocr", "text": " ".join(w[0] for w in window_words),
                                "center": [ox + (x0 + x1) // 2, oy + (y0 + y1) // 2], "rect": [ox + x0, oy + y0, x1 - x0, y1 - y0]})
        return {"shot_id": shot_id, "query": query, "matches": matches[:10],
                "note": "screen coordinates; UI Automation matches are more reliable than OCR matches"}

    def image_bytes(self, shot_id: str, *, max_px: int | None = None) -> bytes:
        with self.hub.db.read() as conn:
            row = conn.execute("SELECT file_name, expires_at FROM screenshots WHERE id = ?", (shot_id,)).fetchone()
        if row is None or not row["file_name"]:
            raise ToolError("screenshot_not_found")
        if parse_iso(row["expires_at"]) <= self.hub.clock():
            raise ToolError("screenshot_expired")
        path = self.dir / row["file_name"]
        if not path.is_file():
            raise ToolError("screenshot_not_found")
        from PIL import Image

        image = Image.open(path)
        limit = max_px or self.settings.screenshot_max_px
        if max(image.size) > limit:
            image.thumbnail((limit, limit))
        buf = io.BytesIO()
        image.save(buf, format="PNG", optimize=True)
        return buf.getvalue()

    def mark_sent(self, shot_id: str) -> None:
        with self.hub.db.transaction() as conn:
            conn.execute("UPDATE screenshots SET sent_external = 1 WHERE id = ?", (shot_id,))

    def recent(self, limit: int = 12) -> list[dict[str, Any]]:
        self.cleanup()
        with self.hub.db.read() as conn:
            rows = conn.execute("SELECT id, created_at, expires_at, target, width, height, window_title, app, redactions,"
                                " sent_external, file_name FROM screenshots ORDER BY created_at DESC LIMIT ?",
                                (limit,)).fetchall()
        return [{**dict(r), "has_image": bool(r["file_name"])} for r in rows]

    def forget(self, shot_id: str) -> None:
        self._words.pop(shot_id, None)
        self._thumbs.pop(shot_id, None)

    def delete(self, shot_id: str) -> bool:
        with self.hub.db.transaction() as conn:
            row = conn.execute("SELECT file_name FROM screenshots WHERE id = ?", (shot_id,)).fetchone()
            conn.execute("DELETE FROM screenshots WHERE id = ?", (shot_id,))
        if row and row["file_name"]:
            (self.dir / row["file_name"]).unlink(missing_ok=True)
        self.forget(shot_id)
        return row is not None

    def cleanup(self) -> int:
        now = iso(self.hub.clock())
        with self.hub.db.transaction() as conn:
            rows = conn.execute("SELECT id, file_name FROM screenshots WHERE expires_at <= ?", (now,)).fetchall()
            conn.execute("DELETE FROM screenshots WHERE expires_at <= ?", (now,))
        for row in rows:
            if row["file_name"]:
                (self.dir / row["file_name"]).unlink(missing_ok=True)
            self.forget(row["id"])
        known = set()
        with self.hub.db.read() as conn:
            known = {r["file_name"] for r in conn.execute("SELECT file_name FROM screenshots WHERE file_name IS NOT NULL")}
        for path in Path(self.dir).glob("shot_*.png"):  # orphans from crashes
            if path.name not in known:
                path.unlink(missing_ok=True)
        return len(rows)

    @staticmethod
    def data_url(png: bytes) -> str:
        return "data:image/png;base64," + base64.b64encode(png).decode()


def wrap_screen_text(text: str, ref: str) -> str:
    return wrap("screen", text, ref=ref)


def compare_frames(first: dict[str, Any], second: dict[str, Any], *, cell: int = 16,
                   threshold: int = 12) -> dict[str, Any]:
    """Grid difference of two grayscale thumbnails (Pillow only). Changed cells are merged into regions."""
    from PIL import Image, ImageChops

    a, b = first["image"], second["image"]
    if b.size != a.size:
        b = b.resize(a.size)
    diff = ImageChops.difference(a, b)
    gw, gh = max(1, a.width // cell), max(1, a.height // cell)
    grid = diff.resize((gw, gh), Image.Resampling.BOX)  # mean difference per cell
    values = grid.convert("L").tobytes()
    changed = {(i % gw, i // gw) for i, v in enumerate(values) if v > threshold}
    regions = []
    seen: set[tuple[int, int]] = set()
    sx, sy = first["size"][0] / gw, first["size"][1] / gh
    ox, oy = first["origin"]
    for start in sorted(changed):
        if start in seen:
            continue
        stack, cells = [start], []
        seen.add(start)
        while stack:
            x, y = stack.pop()
            cells.append((x, y))
            for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if n in changed and n not in seen:
                    seen.add(n)
                    stack.append(n)
        x0, y0 = min(c[0] for c in cells), min(c[1] for c in cells)
        x1, y1 = max(c[0] for c in cells) + 1, max(c[1] for c in cells) + 1
        regions.append({"rect": [ox + int(x0 * sx), oy + int(y0 * sy), int((x1 - x0) * sx), int((y1 - y0) * sy)],
                        "cells": len(cells)})
    regions.sort(key=lambda r: -r["cells"])
    before = [ln.strip() for ln in first["text"].splitlines() if ln.strip()]
    after = [ln.strip() for ln in second["text"].splitlines() if ln.strip()]
    errors_before = {(e["type"], e["text"]) for e in screen_errors(first["text"])}
    new_errors = [e for e in screen_errors(second["text"]) if (e["type"], e["text"]) not in errors_before]
    return {"changed_percent": round(100 * len(changed) / (gw * gh), 1), "changed": bool(changed),
            "regions": [r["rect"] for r in regions[:10]],
            "same_area": first["origin"] == second["origin"] and first["size"] == second["size"],
            "text_added": [ln for ln in after if ln not in before][:20],
            "text_removed": [ln for ln in before if ln not in after][:20],
            "new_errors": new_errors[:5]}
