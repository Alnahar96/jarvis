"""0.6: owner-started screen watch - "tell me when this changes / when an error appears / when 'Done' shows".

- Started only by the owner (dashboard or API with CSRF), never by the model; one watch at a time.
- Time-limited (at most 30 minutes) and visible: the dashboard shows a watching indicator while it runs.
- Frames stay in memory (only the previous small grayscale copy is kept); nothing is written to disk.
- The same privacy masks as a screenshot apply (excluded apps, sensitive regions) before any text is read.
- Allowed only when the operating mode permits on-demand screen monitoring (Eco and custom modes can turn it
  off); stops on mode change to "off", emergency stop, or when the watch ends.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

from ..tool_errors import ToolError
from .screen import compare_frames

UNTIL = ("change", "error", "text")
MAX_DURATION_S = 1800


class ScreenWatch:
    def __init__(self, vision: Any, hub: Any, *, sleep: Any = None, clock: Any = time.monotonic) -> None:
        self.vision = vision
        self.hub = hub
        self._sleep = sleep
        self._clock = clock
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.state: dict[str, Any] = {"watching": False}
        self.events: deque[dict[str, Any]] = deque(maxlen=20)
        self.allowed = lambda: True  # set by the mode manager (screen_monitoring != "off")

    def start(self, *, target: str = "screen", monitor: int | None = None, window: str | None = None,
              until: str = "change", text: str | None = None, interval_s: float = 3.0,
              duration_s: float = 300.0, min_change_percent: float = 1.0) -> dict[str, Any]:
        if not self.allowed():
            raise ToolError("screen_monitoring_off")
        if self.hub.stop.latched:
            raise ToolError("emergency_stop_active")
        if until not in UNTIL:
            raise ToolError("invalid_input")
        if until == "text" and not (text or "").strip():
            raise ToolError("text_required")
        if until in ("error", "text") and self.hub.ocr is None:
            raise ToolError("ocr_unavailable")
        if self.state.get("watching"):
            raise ToolError("watch_already_running")
        interval_s = min(60.0, max(1.0, float(interval_s)))
        duration_s = min(float(MAX_DURATION_S), max(5.0, float(duration_s)))
        # first frame now: fails early (no display, protected window) instead of in the background
        first = self._frame(target, monitor, window, until)
        self._stop.clear()
        self.state = {"watching": True, "target": target, "monitor": monitor, "window": window, "until": until,
                      "text": (text or "").strip()[:200], "interval_s": interval_s, "frames": 1,
                      "started": time.time(), "ends_at": time.time() + duration_s, "result": None}
        self._audit("started")
        self._thread = threading.Thread(target=self._run, args=(first, duration_s, min_change_percent),
                                        name="jarvis-screen-watch", daemon=True)
        self._thread.start()
        return self.status()

    def stop(self, reason: str = "stopped_by_owner") -> dict[str, Any]:
        if self.state.get("watching"):
            self._finish(reason, None)
        self._stop.set()
        return self.status()

    def status(self) -> dict[str, Any]:
        state = dict(self.state)
        state["events"] = list(self.events)[-5:]
        state["stored_frames"] = 0
        return state

    # ------------------------------------------------------------------ internals
    def _frame(self, target: str, monitor: int | None, window: str | None, until: str) -> dict[str, Any]:
        image, meta = self.vision.grab(target, monitor=monitor, window_ref=window)
        text = ""
        if until in ("error", "text") and self.hub.ocr is not None:
            try:
                text = self.vision.redact_text(self.hub.ocr.recognize(image, self.vision.settings.ocr_languages).text
                                               or "")
            except Exception:  # noqa: BLE001 - OCR failure: compare pixels only
                text = ""
        small = image.convert("L")
        small.thumbnail((320, 320))
        return {"image": small, "size": image.size, "origin": meta["origin"], "text": text}

    def _wait(self, seconds: float) -> bool:
        if self._sleep is not None:
            self._sleep(seconds)
            return self._stop.is_set()
        return self._stop.wait(seconds)

    def _run(self, previous: dict[str, Any], duration_s: float, min_change_percent: float) -> None:
        started = self._clock()
        st = self.state
        try:
            while not self._wait(st["interval_s"]):
                if self._clock() - started >= duration_s:
                    self._finish("time_limit", None)
                    return
                if self.hub.stop.latched:
                    self._finish("emergency_stop", None)
                    return
                if not self.allowed():
                    self._finish("mode_disallows", None)
                    return
                current = self._frame(st["target"], st["monitor"], st["window"], st["until"])
                st["frames"] += 1
                diff = compare_frames(previous, current)
                hit = None
                if st["until"] == "change" and diff["changed_percent"] >= min_change_percent:
                    hit = {"changed_percent": diff["changed_percent"], "regions": diff["regions"][:3]}
                elif st["until"] == "error" and diff["new_errors"]:
                    hit = {"errors": diff["new_errors"]}
                elif st["until"] == "text" and st["text"].casefold() in current["text"].casefold():
                    hit = {"text": st["text"]}
                if hit is not None:
                    self._finish("triggered", hit)
                    return
                previous = current
        except ToolError as exc:
            self._finish(f"error:{exc}", None)
        except Exception as exc:  # noqa: BLE001 - never kill the server thread silently
            self._finish(f"error:{type(exc).__name__}", None)

    def _finish(self, reason: str, hit: dict[str, Any] | None) -> None:
        if not self.state.get("watching"):
            return
        self.state["watching"] = False
        self.state["result"] = {"reason": reason, **(hit or {})}
        self.events.append({"at": time.time(), "reason": reason, "until": self.state.get("until"),
                            "detail": hit})
        self._audit("triggered" if reason == "triggered" else "stopped", reason)

    def _audit(self, status: str, reason: str | None = None) -> None:
        if self.hub.audit is not None:
            self.hub.audit.record(event_type="screen_watch", status=status, tool=self.state.get("until"),
                                  error_code=reason if reason and reason != "triggered" else None)
