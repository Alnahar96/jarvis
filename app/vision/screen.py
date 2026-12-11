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
        self.cleanup()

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
                "continuous_capture": False}

    # ------------------------------------------------------------------ capture
    def capture(self, ctx: Any, target: str, region: tuple[int, int, int, int] | None = None) -> dict[str, Any]:
        if self.hub.stop.latched:
            raise ToolError("emergency_stop_active")
        window = None
        bbox = None
        if target == "active_window":
            if not self.hub.desktop.available:
                raise ToolError("active_window_needs_desktop_backend")
            window = self.hub.desktop.active_window()
            if window is None:
                raise ToolError("no_foreground_window")
            if window["process"].lower() in ("keepass.exe", "1password.exe", "bitwarden.exe", "consent.exe",
                                             "credentialuibroker.exe", "logonui.exe"):
                raise ToolError("protected_window")
            bbox = tuple(window["rect"])  # type: ignore[assignment]
        elif target == "region":
            if region is None:
                raise ToolError("region_required")
            bbox = region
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
                                "offset": (bbox[0], bbox[1]) if bbox else (0, 0)}
        return {"shot_id": shot_id, "target": target, "width": image.width, "height": image.height,
                "window": {"title": window["title"], "app": window["process"]} if window else None,
                "ocr_available": ocr is not None, "text": safe_text, "redactions": boxes,
                "elements": elements[:80], "stored": keep,
                "expires_at": iso(expires) if keep else None,
                "injection_warning": bool(injection_signals(text))}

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

    def delete(self, shot_id: str) -> bool:
        with self.hub.db.transaction() as conn:
            row = conn.execute("SELECT file_name FROM screenshots WHERE id = ?", (shot_id,)).fetchone()
            conn.execute("DELETE FROM screenshots WHERE id = ?", (shot_id,))
        if row and row["file_name"]:
            (self.dir / row["file_name"]).unlink(missing_ok=True)
        self._words.pop(shot_id, None)
        return row is not None

    def cleanup(self) -> int:
        now = iso(self.hub.clock())
        with self.hub.db.transaction() as conn:
            rows = conn.execute("SELECT id, file_name FROM screenshots WHERE expires_at <= ?", (now,)).fetchall()
            conn.execute("DELETE FROM screenshots WHERE expires_at <= ?", (now,))
        for row in rows:
            if row["file_name"]:
                (self.dir / row["file_name"]).unlink(missing_ok=True)
            self._words.pop(row["id"], None)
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
