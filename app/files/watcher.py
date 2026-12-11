"""Background folder watching (0.4).

Folders the owner marked "watch" are re-indexed incrementally every `JARVIS_WATCH_INTERVAL_S` seconds (default
300; 0 = off): new and changed files are extracted again, deleted files leave the index, and - if multilingual
embeddings are enabled - missing vectors are computed. Each pass has a time budget
(`JARVIS_WATCH_PASS_BUDGET_S`) so a low-end laptop stays responsive.

Polling (os.scandir + size/mtime) instead of OS change notifications: it works the same on Windows, Linux and
network drives, needs no extra dependency, and the incremental check of unchanged files is cheap. Nothing leaves
the machine; indexing is local. The watcher only reads authorized folders through the same path guard.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

log = logging.getLogger("jarvis.watcher")


class FolderWatcher:
    def __init__(self, hub: Any, *, interval_s: float, pass_budget_s: float) -> None:
        self.hub = hub
        self.interval_s = interval_s
        self.pass_budget_s = pass_budget_s
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_pass: dict[str, Any] | None = None
        self.passes = 0
        self.enabled = False          # 0.6: started by the app (lifespan); the mode may switch the thread off/on
        self.paused_reason: str | None = None  # 0.6: paused by the resource manager or the mode

    def start(self) -> bool:
        self.enabled = True
        if self.interval_s <= 0 or (self._thread is not None and self._thread.is_alive()):
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="jarvis-folder-watcher", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    # ------------------------------------------------------------------ 0.6: mode and resource control
    def reconfigure(self, interval_s: float, pass_budget_s: float) -> None:
        """Apply a new interval at once (the sleeping loop wakes up); 0 switches the thread off."""
        self.interval_s, self.pass_budget_s = float(interval_s), float(pass_budget_s)
        if self.interval_s <= 0:
            if self.running():
                self.stop()
            return
        if self.enabled and not self.running():
            self.start()
        self._wake.set()

    def pause(self, reason: str) -> None:
        """Skip background passes (a pass in progress finishes its current folder budget; nothing is cut off)."""
        self.paused_reason = reason or "paused"

    def resume(self) -> None:
        self.paused_reason = None

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _sleep(self, seconds: float) -> bool:
        """Sleep until the interval passes, the interval changes, or stop. True = stop requested."""
        self._wake.clear()
        self._wake.wait(seconds)
        return self._stop.is_set()

    def _run(self) -> None:
        # first pass shortly after start, then every interval
        if self._sleep(min(15.0, self.interval_s)):
            return
        while not self._stop.is_set():
            if self.paused_reason is None:
                try:
                    self.scan_once()
                except Exception:  # noqa: BLE001 - a failing pass must not kill the watcher
                    log.exception("folder watcher pass failed")
            if self._sleep(self.interval_s):
                return

    def scan_once(self) -> dict[str, Any]:
        """One pass over all watched folders within the time budget. Also usable on demand (and in tests)."""
        started = time.monotonic()
        folders = [f for f in self.hub.folders.list() if f.watch and f.index_enabled]
        results = []
        for folder in folders:
            remaining = self.pass_budget_s - (time.monotonic() - started)
            if remaining <= 0 or self._stop.is_set():
                break
            report = self.hub.index.refresh_folder(folder, time_budget_s=remaining)
            self.hub.folders.mark_scanned(folder.id)
            changed = report.added + report.updated + report.removed
            results.append({"folder": folder.label, "added": report.added, "updated": report.updated,
                            "removed": report.removed, "errors": report.errors, "embedded": report.embedded,
                            "truncated": report.truncated})
            if changed and self.hub.audit is not None:
                self.hub.audit.record(event_type="folder_watch", status="ok", tool=folder.label, item_count=changed)
        self.passes += 1
        self.last_pass = {"folders": results, "seconds": round(time.monotonic() - started, 2)}
        return self.last_pass

    def status(self) -> dict[str, Any]:
        return {"interval_s": self.interval_s, "running": self.running(), "passes": self.passes,
                "last_pass": self.last_pass, "paused": self.paused_reason}
