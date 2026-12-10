"""Cancellation and the global emergency stop.

- Every run gets a CancelToken; tools check it between steps and inside loops.
- STOP (UI button, overlay window, API) latches the emergency stop: all running tokens are cancelled,
  registered hooks release held keys/mouse buttons, close automation pages and kill sandboxed processes,
  and every automation tool refuses to start until the owner re-arms automation explicitly.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

log = logging.getLogger("jarvis.stop")


class Cancelled(Exception):
    def __init__(self, reason: str = "cancelled") -> None:
        super().__init__(reason)
        self.reason = reason


class CancelToken:
    def __init__(self, run_id: str | None = None, parent: CancelToken | None = None) -> None:
        self.run_id = run_id
        self.parent = parent
        self._event = threading.Event()
        self.reason: str | None = None

    def child(self) -> CancelToken:
        """A token cancelled together with this one, but which can also be cancelled on its own (timeouts)."""
        return CancelToken(self.run_id, parent=self)

    def cancel(self, reason: str = "cancelled") -> None:
        if not self._event.is_set():
            self.reason = reason
            self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set() or (self.parent is not None and self.parent.cancelled)

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise Cancelled(self.reason or "cancelled")
        if self.parent is not None:
            self.parent.raise_if_cancelled()

    def wait(self, seconds: float) -> bool:
        """Sleep that wakes up on cancellation. Returns True if cancelled."""
        return self._event.wait(max(0.0, seconds))


class StopController:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: dict[str, CancelToken] = {}
        self._hooks: list[tuple[str, Callable[[], None]]] = []
        self._latched = False
        self.latched_at: float | None = None
        self.reason: str | None = None

    # ------------------------------------------------------------------ tokens
    def token(self, run_id: str) -> CancelToken:
        token = CancelToken(run_id)
        with self._lock:
            self._tokens[run_id] = token
        return token

    def release(self, run_id: str) -> None:
        with self._lock:
            self._tokens.pop(run_id, None)

    def cancel_run(self, run_id: str, reason: str = "cancelled_by_user") -> bool:
        with self._lock:
            token = self._tokens.get(run_id)
        if token is None:
            return False
        token.cancel(reason)
        return True

    def active_runs(self) -> list[str]:
        with self._lock:
            return list(self._tokens)

    # ------------------------------------------------------------------ emergency stop
    def add_hook(self, name: str, hook: Callable[[], None]) -> None:
        with self._lock:
            self._hooks.append((name, hook))

    @property
    def latched(self) -> bool:
        return self._latched

    def stop(self, reason: str = "emergency_stop") -> dict[str, object]:
        with self._lock:
            self._latched = True
            self.latched_at = time.time()
            self.reason = reason
            tokens = list(self._tokens.values())
            hooks = list(self._hooks)
        for token in tokens:
            token.cancel(reason)
        failed: list[str] = []
        for name, hook in hooks:
            try:
                hook()
            except Exception:  # a failing hook must not prevent the others from running
                log.exception("stop hook %s failed", name)
                failed.append(name)
        return {"stopped": True, "cancelled_runs": len(tokens), "hooks": [n for n, _ in hooks],
                "failed_hooks": failed}

    def rearm(self) -> None:
        with self._lock:
            self._latched = False
            self.reason = None
            self.latched_at = None

    def status(self) -> dict[str, object]:
        return {"latched": self._latched, "reason": self.reason, "active_runs": len(self._tokens)}
