"""Resource manager (0.6.0, spec sections 50 and 52 - foundation).

- Samples the machine at the mode's interval (a few psutil calls; no thread at all when the interval is 0).
- Classifies pressure: normal / elevated / critical (RAM in use, CPU load, battery low while unplugged).
- Adapts without ever stopping important work: pauses low-priority background indexing, lowers the number of tasks
  allowed to start at the same time, unloads idle local models; resumes when the pressure is gone. A task that is
  already running is never interrupted for performance reasons.
- Run slots: at most `max_concurrent_runs` tasks run at once; further tasks wait (bounded) and are then refused with
  "busy" instead of piling up (backpressure).
- Keeps a short in-memory history and notices for the dashboard.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from typing import Any

log = logging.getLogger("jarvis.resources")

LEVELS = ("normal", "elevated", "critical")


class Busy(Exception):
    def __init__(self, running: int, capacity: int) -> None:
        super().__init__("busy")
        self.running = running
        self.capacity = capacity


class RunSlots:
    def __init__(self, capacity: int) -> None:
        self.capacity = max(1, capacity)
        self.in_use = 0
        self.waiting = 0
        self._cond: asyncio.Condition | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _condition(self) -> asyncio.Condition:
        loop = asyncio.get_running_loop()
        if self._cond is None or self._loop is not loop:
            self._cond, self._loop = asyncio.Condition(), loop
        return self._cond

    def set_capacity(self, capacity: int) -> None:
        self.capacity = max(1, int(capacity))
        loop, cond = self._loop, self._cond
        if loop is not None and cond is not None and loop.is_running():
            async def wake() -> None:
                async with cond:
                    cond.notify_all()

            with contextlib.suppress(RuntimeError):
                asyncio.run_coroutine_threadsafe(wake(), loop)

    @contextlib.asynccontextmanager
    async def slot(self, timeout_s: float) -> AsyncIterator[None]:
        cond = self._condition()
        async with cond:
            self.waiting += 1
            try:
                await asyncio.wait_for(cond.wait_for(lambda: self.in_use < self.capacity), timeout_s)
            except asyncio.TimeoutError:
                raise Busy(self.in_use, self.capacity) from None
            finally:
                self.waiting -= 1
            self.in_use += 1
        try:
            yield
        finally:
            async with cond:
                self.in_use -= 1
                cond.notify_all()


class ResourceManager:
    def __init__(self, hub: Any, hardware: Any, *, clock: Callable[[], float] = time.time,
                 queue_wait_s: float = 30.0) -> None:
        self.hub = hub
        self.hardware = hardware
        self._clock = clock
        self.queue_wait_s = queue_wait_s
        self.policy: Any = None
        self.slots = RunSlots(1)
        self.level = "normal"
        self.reasons: list[str] = []
        self.paused_background = False
        self.history: deque[dict[str, Any]] = deque(maxlen=120)
        self.notices: deque[dict[str, Any]] = deque(maxlen=50)
        self.unloaded: list[str] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._interval = 0.0
        self._last: dict[str, Any] | None = None
        self.unloaders: dict[str, Callable[[], bool]] = {}   # name -> unload idle model now (True = unloaded)
        self.idle_checks: dict[str, Callable[[float], bool]] = {}  # name -> unload if idle longer than n seconds
        # 0.7.0: components with their own concurrency (integration calls, workflow tasks) follow mode + pressure
        self.listeners: list[Callable[[], None]] = []

    # ------------------------------------------------------------------ configuration (from the mode manager)
    def configure(self, policy: Any) -> None:
        self.policy = policy
        self._interval = float(policy.sampling_interval_s)
        if self.level == "normal":
            self.slots.set_capacity(policy.max_concurrent_runs)
        else:
            self.slots.set_capacity(1)
        if policy.background_indexing == "off":
            self._pause_background("the operating mode switches background indexing off")
        elif self.level == "normal" or policy.background_indexing == "on":
            self._resume_background()
        self._wake.set()
        self._notify()

    def parallel_capacity(self) -> int:
        """0.7.0: how many external calls / workflow tasks may run at once: twice the mode's task limit (they mostly
        wait on the network), one under resource pressure."""
        if self.level != "normal":
            return 1
        return max(1, int(getattr(self.policy, "max_concurrent_runs", 1) or 1) * 2)

    def _notify(self) -> None:
        for listener in list(self.listeners):
            try:
                listener()
            except Exception:  # noqa: BLE001 - a listener never breaks the resource manager
                log.debug("resource listener failed", exc_info=True)

    # ------------------------------------------------------------------ sampling loop
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="jarvis-resources", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(5)

    def _run(self) -> None:
        while not self._stop.is_set():
            interval = self._interval
            if interval > 0:
                try:
                    self.tick()
                except Exception:  # noqa: BLE001 - monitoring must never take JARVIS down
                    log.exception("resource sampling failed")
            self._wake.wait(interval if interval > 0 else 3600)
            self._wake.clear()

    def tick(self, sample: dict[str, Any] | None = None) -> dict[str, Any]:
        """One sampling step: measure, classify, adapt, let Auto mode re-evaluate, unload idle models."""
        sample = sample or self.hardware.sample()
        self._last = sample
        self.history.append({k: sample.get(k) for k in ("at", "cpu_percent", "ram_used_percent",
                                                        "ram_available_mb", "jarvis_rss_mb", "battery_percent")})
        level, reasons = self.classify(sample)
        if level != self.level:
            self._transition(level, reasons)
        self.reasons = reasons
        modes = getattr(self.hub, "modes", None)
        if modes is not None:
            modes.evaluate_auto(sample=sample)
        idle_after = getattr(self.policy, "model_idle_unload_s", 0) or 0
        if idle_after > 0:
            for name, check in list(self.idle_checks.items()):
                try:
                    if check(idle_after):
                        self._note("info", "model_unloaded", f"{name} unloaded after {int(idle_after)} s idle")
                except Exception:  # noqa: BLE001
                    log.debug("idle check %s failed", name)
        return {"level": level, "reasons": reasons}

    def classify(self, sample: dict[str, Any]) -> tuple[str, list[str]]:
        p = self.policy
        if p is None or not sample.get("available", True):
            return "normal", []
        reasons: list[str] = []
        critical = False
        ram = sample.get("ram_used_percent")
        if ram is not None and ram >= p.ram_pressure_percent:
            reasons.append(f"RAM {ram:.0f}% in use (limit {p.ram_pressure_percent:.0f}%)")
            critical = critical or ram >= min(99.0, p.ram_pressure_percent + 7)
        cpu = sample.get("cpu_percent")
        if cpu is not None and cpu >= p.cpu_pressure_percent:
            reasons.append(f"CPU {cpu:.0f}% busy (limit {p.cpu_pressure_percent:.0f}%)")
        battery = sample.get("battery_percent")
        if battery is not None and sample.get("charging") is False and battery <= p.battery_low_percent:
            reasons.append(f"battery {battery}% and not charging")
            critical = critical or battery <= max(5.0, p.battery_low_percent / 2)
        if not reasons:
            return "normal", []
        return ("critical" if critical else "elevated"), reasons

    def _transition(self, level: str, reasons: list[str]) -> None:
        previous, self.level = self.level, level
        p = self.policy
        if level == "normal":
            self.slots.set_capacity(p.max_concurrent_runs if p else 1)
            if p is None or p.background_indexing != "off":
                self._resume_background()
            self._note("info", "pressure_cleared", "Resources are back to normal; background work resumes.")
        else:
            self.slots.set_capacity(1)  # new tasks one at a time; running tasks are never interrupted
            if p is not None and p.background_indexing == "pause_on_pressure":
                self._pause_background("; ".join(reasons))
            if level == "critical":
                for name, unload in list(self.unloaders.items()):
                    try:
                        if unload():
                            self.unloaded.append(name)
                    except Exception:  # noqa: BLE001
                        log.debug("unloading %s failed", name)
            self._note("warning" if level == "elevated" else "critical", "resource_pressure",
                       "High resource use: " + "; ".join(reasons) + ". Background work is paused, new tasks run "
                       "one at a time" + (", idle models are unloaded." if level == "critical" else "."))
        audit = getattr(self.hub, "audit", None)
        if audit is not None:
            audit.record(event_type="resource_pressure", status=level, tool=f"{previous}->{level}")
        self._notify()

    def _pause_background(self, why: str) -> None:
        watcher = (getattr(self.hub, "extras", {}) or {}).get("watcher")
        if watcher is not None and hasattr(watcher, "pause"):
            watcher.pause(why)
        self.paused_background = True

    def _resume_background(self) -> None:
        watcher = (getattr(self.hub, "extras", {}) or {}).get("watcher")
        if watcher is not None and hasattr(watcher, "resume"):
            watcher.resume()
        self.paused_background = False

    def _note(self, level: str, kind: str, text: str) -> None:
        self.notices.append({"at": self._clock(), "level": level, "kind": kind, "text": text})

    # ------------------------------------------------------------------ run slots
    def slot(self) -> Any:
        return self.slots.slot(self.queue_wait_s)

    # ------------------------------------------------------------------ reporting
    def status(self) -> dict[str, Any]:
        sample = self._last or self.hardware.sample()
        return {"level": self.level, "reasons": self.reasons, "sample": sample,
                "tasks": {"running": self.slots.in_use, "waiting": self.slots.waiting,
                          "limit": self.slots.capacity, "mode_limit": getattr(self.policy, "max_concurrent_runs", 1)},
                "background_paused": self.paused_background, "sampling_interval_s": self._interval,
                "sampler_running": bool(self._thread and self._thread.is_alive()),
                "history": list(self.history)[-60:], "notices": list(self.notices)[-10:],
                "unloaded_models": self.unloaded[-10:]}


def ollama_unloader(settings: Any) -> Callable[[], bool]:
    """Ask a LOCAL Ollama to unload every loaded model now (keep_alive 0). Never contacts a remote host."""
    def unload() -> bool:
        import json
        import urllib.parse
        import urllib.request

        url = str(getattr(settings, "ollama_url", "") or "").rstrip("/")
        if (urllib.parse.urlsplit(url).hostname or "") not in ("127.0.0.1", "localhost", "::1"):
            return False
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url + "/api/ps", timeout=1.5) as resp:  # noqa: S310 - loopback only
                loaded = [m.get("name") for m in json.loads(resp.read().decode("utf-8")).get("models", [])]
            for name in loaded:
                body = json.dumps({"model": name, "keep_alive": 0}).encode()
                req = urllib.request.Request(url + "/api/generate", data=body, method="POST",
                                             headers={"Content-Type": "application/json"})
                with opener.open(req, timeout=5) as resp:  # noqa: S310 - loopback only
                    resp.read()
        except (OSError, ValueError):
            return False
        return bool(loaded)

    return unload
