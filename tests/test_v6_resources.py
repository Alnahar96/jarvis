"""0.6.0 resource manager (spec sections 50/52, acceptance scenario 15: simulated low RAM, high CPU, low battery).

Readings are injected (the build machine cannot be put under real memory pressure safely); the reactions are real:
the watcher really pauses, the slot limit really changes, models really unload, a local Ollama really gets the
unload request.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from app.resources import Busy, RunSlots, ollama_unloader
from app.voice.stt import LocalWhisperSTT
from tests.v3helpers import V3, Script, call, text

NORMAL = {"available": True, "cpu_percent": 12.0, "ram_used_percent": 55.0, "ram_available_mb": 7000,
          "battery_percent": 80, "charging": True}


def reading(**changes: Any) -> dict[str, Any]:
    return {**NORMAL, "at": time.time(), **changes}


def test_pressure_pauses_background_work_and_limits_new_tasks_then_recovers(tmp_path: Path) -> None:
    env = V3(tmp_path)
    env.hub.modes.select("hybrid")  # 2 parallel tasks, background indexing paused under pressure
    resources, watcher = env.hub.resources, env.hub.extras["watcher"]
    assert resources.slots.capacity == 2 and watcher.paused_reason is None
    unloaded: list[str] = []
    resources.unloaders = {"test model": lambda: unloaded.append("x") or True}

    resources.tick(reading(ram_used_percent=88.0))  # above Hybrid's 85 %
    assert resources.level == "elevated" and watcher.paused_reason and resources.slots.capacity == 1
    assert unloaded == []  # elevated: nothing unloaded yet
    resources.tick(reading(ram_used_percent=96.0))
    assert resources.level == "critical" and unloaded == ["x"]
    resources.tick(reading())
    assert resources.level == "normal" and watcher.paused_reason is None and resources.slots.capacity == 2
    kinds = [n["kind"] for n in resources.status()["notices"]]
    assert kinds == ["resource_pressure", "resource_pressure", "pressure_cleared"]
    with env.hub.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM audit_events WHERE event_type = 'resource_pressure'"
                            ).fetchone()[0] == 3


@pytest.mark.parametrize("sample,reason", [
    (reading(cpu_percent=97.0), "CPU"),
    (reading(battery_percent=15, charging=False), "battery"),
])
def test_cpu_and_battery_pressure(tmp_path: Path, sample: dict, reason: str) -> None:
    env = V3(tmp_path)
    level = env.hub.resources.tick(sample)
    assert level["level"] in ("elevated", "critical") and reason in " ".join(level["reasons"])


def test_low_battery_while_charging_is_no_pressure(tmp_path: Path) -> None:
    env = V3(tmp_path)
    assert env.hub.resources.tick(reading(battery_percent=10, charging=True))["level"] == "normal"


def test_power_mode_keeps_background_work_running_under_pressure(tmp_path: Path) -> None:
    env = V3(tmp_path)
    env.hub.modes.select("power")  # background_indexing "on"
    env.hub.resources.tick(reading(ram_used_percent=93.0))
    assert env.hub.extras["watcher"].paused_reason is None
    assert env.hub.resources.slots.capacity == 1  # new tasks are still limited


def test_a_running_task_is_never_interrupted_by_pressure(tmp_path: Path) -> None:
    """Critical pressure arrives between the task's model calls (mid-task): the task finishes normally."""
    provider = Script(call("get_time"), text("Es ist spät."))
    env = V3(tmp_path, provider)
    inner = provider.complete
    pressure: list[str] = []

    async def complete(request: Any) -> Any:
        if pressure == []:
            pressure.append("first call")
        else:  # second model call: the tool already ran - now the machine is under critical pressure
            env.hub.resources.tick(reading(ram_used_percent=99.0, cpu_percent=99.0))
            pressure.append(env.hub.resources.level)
        return await inner(request)

    provider.complete = complete  # type: ignore[method-assign]
    reply = env.b.ok("Wie spät ist es?")
    assert pressure == ["first call", "critical"]
    assert reply["run_state"] == "completed" and [a["status"] for a in reply["actions"]] == ["ok"]


def test_run_slots_queue_and_refuse_when_full() -> None:
    async def scenario() -> list[str]:
        slots = RunSlots(1)
        events: list[str] = []

        async def task(name: str, hold: float, wait: float) -> None:
            try:
                async with slots.slot(wait):
                    events.append(f"start {name}")
                    await asyncio.sleep(hold)
                    events.append(f"end {name}")
            except Busy:
                events.append(f"busy {name}")

        await asyncio.gather(task("a", 0.2, 1.0), task("b", 0.0, 1.0), task("c", 0.0, 0.05))
        return events

    events = asyncio.run(scenario())
    assert events.index("start a") < events.index("end a") < events.index("start b")  # b waited for a
    assert "busy c" in events  # c waited longer than allowed: refused, not piled up


def test_a_busy_task_is_refused_and_marked_failed_without_running(tmp_path: Path) -> None:
    env = V3(tmp_path, queue_wait_s=1.0)
    slots = env.hub.resources.slots
    slots.in_use = slots.capacity  # every slot taken (as by long-running tasks)
    response = env.b.chat("Hallo")
    assert response.status_code == 503 and response.json()["error"]["code"] == "busy"
    runs = env.b.get("/api/runs?limit=1").json()
    latest = (runs.get("runs") or runs.get("items") or [None])[0]
    if latest is not None:
        assert latest["state"] == "failed" and latest.get("error_code") == "busy"
    slots.in_use = 0
    assert env.b.chat("Hallo").status_code == 200


def test_idle_speech_model_is_unloaded_and_reloads_on_demand(tmp_path: Path) -> None:
    loads: list[str] = []

    class Model:
        def __init__(self, *a: Any, **k: Any) -> None:
            loads.append("load")

        def transcribe(self, *a: Any, **k: Any) -> tuple[list, Any]:
            return [], type("Info", (), {"language": "de", "language_probability": 0.9})()

    stt = LocalWhisperSTT("small", model_factory=Model)
    stt._transcribe_blocking(b"RIFF", "de")
    assert stt.loaded and not stt.unload_if_idle(60)  # just used
    stt.last_used -= 120
    assert stt.unload_if_idle(60) and not stt.loaded
    stt._transcribe_blocking(b"RIFF", "de")
    assert loads == ["load", "load"]


def test_resource_tick_unloads_idle_models_per_mode(tmp_path: Path) -> None:
    env = V3(tmp_path)
    env.hub.modes.select("eco")  # unload after 30 s idle
    calls: list[float] = []
    env.hub.resources.idle_checks = {"probe": lambda idle: calls.append(idle) or True}
    env.hub.resources.tick(reading())
    assert calls == [30.0] and any(n["kind"] == "model_unloaded" for n in env.hub.resources.status()["notices"])


class _FakeOllama(BaseHTTPRequestHandler):
    unloaded: list[dict[str, Any]] = []

    def log_message(self, *a: Any) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802
        body = json.dumps({"models": [{"name": "qwen2.5:3b", "size": 2 * 2**30, "size_vram": 0}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        _FakeOllama.unloaded.append(json.loads(self.rfile.read(length)))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")


def test_ollama_unload_request_goes_only_to_a_local_server() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOllama)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        import types

        unload = ollama_unloader(types.SimpleNamespace(ollama_url=f"http://127.0.0.1:{server.server_port}"))
        assert unload() is True
        assert _FakeOllama.unloaded == [{"model": "qwen2.5:3b", "keep_alive": 0}]
        remote = ollama_unloader(types.SimpleNamespace(ollama_url="http://192.168.1.20:11434"))
        assert remote() is False
    finally:
        server.shutdown()


def test_sampler_thread_follows_the_mode_interval(tmp_path: Path) -> None:
    env = V3(tmp_path)
    resources = env.hub.resources
    env.hub.modes.select("eco")
    assert resources.status()["sampling_interval_s"] == 60
    resources.start()
    try:
        assert resources.status()["sampler_running"]
    finally:
        resources.stop()
    assert not resources.status()["sampler_running"]
