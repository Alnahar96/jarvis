"""0.5 AUDIT-002: cancellation that is *confirmed*, not just a status change.

- Non-cooperative tools (they ignore the cancel token) that try a file change after their timeout: the change is
  refused by the effect gate, the stop is confirmed only once the thread has really ended.
- A worker that outlives the grace period is reported as still running; the run stays 'stopping' until it ends.
- Work in the isolated child process is killed for real; the process is gone and its delayed write never happens.
- A source scan proves that JARVIS code changes user files only through the effect gate.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from app.execution import ProcessRunner
from app.permissions.cancel import CancelToken
from app.tool_errors import ToolError
from tests.v3helpers import V3, Script, call, text

ROOT = Path(__file__).resolve().parent.parent


def slow_writer(env: V3, *, sleep_s: float, timeout_s: float, grace_s: float, target: str) -> None:
    """Replace write_text_file by a NON-cooperative handler: it sleeps (ignoring cancellation), then writes."""
    env.settings.cancel_grace_s = grace_s
    registry = env.app.state.services.registry
    spec = registry.get("write_text_file")

    def handler(ctx, args):  # type: ignore[no-untyped-def]
        time.sleep(sleep_s)  # does not look at ctx.cancel - like a blocked library call
        hub = ctx.services
        return hub.files.execute([hub.files.plan_write(target, "late content", overwrite=False)], run_id=ctx.run_id)

    registry._tools["write_text_file"] = replace(spec, handler=handler, timeout_s=timeout_s)


def effects(env: V3, status: str) -> int:
    with env.hub.db.read() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM effect_log WHERE status = ?", (status,)).fetchone()[0])


def test_timeout_then_delayed_write_is_refused_and_the_stop_is_confirmed(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="jarvis-output/late.txt", content="x"), text("It timed out."))
    env = V3(tmp_path, provider)
    env.scope("FILE_WRITE", "allow")
    slow_writer(env, sleep_s=0.8, timeout_s=0.2, grace_s=3.0, target="jarvis-output/late.txt")
    started = time.monotonic()
    reply = env.b.ok("write x to jarvis-output/late.txt")
    action = reply["actions"][0]
    assert action["status"] == "error" and action["error_code"] == "tool_timeout"
    assert action["result"] is None  # nothing happened, and the stop was confirmed within the grace period
    assert time.monotonic() - started < 3.0
    time.sleep(1.0)
    assert not (env.settings.data_path("output") / "late.txt").exists()  # the delayed write never happened
    assert effects(env, "blocked") == 1 and effects(env, "done") == 0
    assert env.hub.workers.alive() == []  # the thread has really ended
    with env.hub.db.read() as conn:
        op = conn.execute("SELECT status, error_code FROM operations").fetchone()
    assert (op["status"], op["error_code"]) == ("cancelled", "tool_timeout")


def test_unconfirmed_stop_is_reported_as_still_running_and_marked_uncertain(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="jarvis-output/late.txt", content="x"), text("Stopped."))
    env = V3(tmp_path, provider)
    env.scope("FILE_WRITE", "allow")
    slow_writer(env, sleep_s=1.5, timeout_s=0.2, grace_s=0.2, target="jarvis-output/late.txt")
    reply = env.b.ok("write x to jarvis-output/late.txt")
    action = reply["actions"][0]
    assert action["error_code"] == "tool_timeout"
    assert action["result"]["stop_confirmed"] is False and action["result"]["outcome"] == "unknown"
    alive = env.b.get("/api/workers").json()["workers"]
    assert alive and alive[0]["tool"] == "write_text_file" and alive[0]["cancel_requested"] is True
    time.sleep(1.8)
    assert env.b.get("/api/workers").json()["workers"] == []
    assert not (env.settings.data_path("output") / "late.txt").exists()
    assert effects(env, "blocked") == 1
    assert env.run(reply["run_id"])["outcome"] == "UNKNOWN_OUTCOME"


def test_cancel_endpoint_distinguishes_requested_from_confirmed(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="jarvis-output/late.txt", content="x"), text("never"))
    env = V3(tmp_path, provider)
    env.scope("FILE_WRITE", "allow")
    slow_writer(env, sleep_s=1.5, timeout_s=30, grace_s=0.3, target="jarvis-output/late.txt")
    result: dict = {}
    chat = threading.Thread(target=lambda: result.update(reply=env.b.ok("write x to jarvis-output/late.txt")))
    chat.start()
    deadline = time.monotonic() + 10
    while not env.hub.workers.alive() and time.monotonic() < deadline:
        time.sleep(0.02)
    run_id = env.hub.runs.recent(None, 1)[0]["id"]
    cancelled = env.post(f"/api/runs/{run_id}/cancel").json()
    assert cancelled["cancel_requested"] is True and cancelled["cancel_confirmed"] is False
    assert cancelled["state"] == "stopping" and cancelled["still_running"][0]["tool"] == "write_text_file"
    chat.join(10)
    deadline = time.monotonic() + 5
    while env.hub.runs.state(run_id) != "cancelled" and time.monotonic() < deadline:
        time.sleep(0.05)
    run = env.run(run_id)
    assert run["state"] == "cancelled" and run["cancel_confirmed_at"] and run["outcome"] == "CANCELLED"
    assert [e["kind"] for e in run["events"] if e["kind"].startswith("cancel_")] == ["cancel_requested",
                                                                                     "cancel_confirmed"]
    assert not (env.settings.data_path("output") / "late.txt").exists()
    assert effects(env, "blocked") == 1


def test_emergency_stop_reports_confirmation(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="jarvis-output/late.txt", content="x"), text("never"))
    env = V3(tmp_path, provider)
    env.scope("FILE_WRITE", "allow")
    slow_writer(env, sleep_s=0.6, timeout_s=30, grace_s=3.0, target="jarvis-output/late.txt")
    chat = threading.Thread(target=lambda: env.b.ok("write x to jarvis-output/late.txt"))
    chat.start()
    while not env.hub.workers.alive():
        time.sleep(0.02)
    stopped = env.post("/api/stop").json()
    chat.join(10)
    assert stopped["confirmed"] is True and stopped["still_running"] == []
    assert list(stopped["runs"].values()) == ["cancelled"]
    assert not (env.settings.data_path("output") / "late.txt").exists()


# ---------------------------------------------------------------------- hard cancellation in a child process
def _alive(pid: int) -> bool:
    if os.name == "posix":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        try:  # a zombie still answers kill(0); check its state
            with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
                return fh.read().split()[2] != "Z"
        except OSError:
            return False
    import ctypes

    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # pragma: no cover - Windows
    if not handle:
        return False
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(handle)
    return code.value == 259  # STILL_ACTIVE


def test_isolated_work_is_killed_on_timeout_and_its_delayed_write_never_happens(tmp_path: Path) -> None:
    runner = ProcessRunner()
    assert runner.call("tests.v5_isolated:echo", {"ok": 1}, timeout_s=60) == {"ok": 1}
    pid = runner.pid
    target = tmp_path / "late.txt"
    with pytest.raises(ToolError) as info:
        runner.call("tests.v5_isolated:sleep_then_write", str(target), 1.0, timeout_s=0.3)
    assert info.value.code == "tool_timeout" and info.value.detail == {"confirmed": True, "hard_kill": True}
    assert pid is not None and not _alive(pid)  # verified: the process is gone
    time.sleep(1.3)
    assert not target.exists()
    assert runner.call("tests.v5_isolated:echo", 5, timeout_s=60) == 5 and runner.pid != pid  # fresh worker
    runner.close()


def test_isolated_work_is_killed_when_the_operation_is_cancelled(tmp_path: Path) -> None:
    runner = ProcessRunner()
    token = CancelToken("run_x")
    target = tmp_path / "late.txt"
    threading.Timer(0.4, token.cancel).start()
    with pytest.raises(ToolError) as info:
        runner.call("tests.v5_isolated:sleep_then_write", str(target), 1.0, timeout_s=60, token=token)
    assert info.value.code == "cancelled" and info.value.detail["confirmed"] is True
    time.sleep(1.0)
    assert not target.exists()
    runner.close()


@pytest.mark.skipif(os.name != "posix", reason="RLIMIT_AS memory cap is POSIX; Windows uses no cap here")
def test_isolated_worker_memory_cap(tmp_path: Path) -> None:
    runner = ProcessRunner(memory_mb=256)
    with pytest.raises(ToolError) as info:
        runner.call("tests.v5_isolated:hog", 2048, timeout_s=60)
    # unchanged expectation; the message now shows what the worker really reported (0.5.0 discarded it)
    assert info.value.code in ("worker_memory_limit", "worker_crashed"), (info.value.code, info.value.detail)
    runner.close()


# 0.5.1 finding: an independent Linux run got worker_error here. Reproduced below: under RLIMIT_AS, running out of
# address space while a C extension is imported raises ImportError("... failed to map segment from shared
# object") - not MemoryError - and 0.5.0 reported that as a generic worker_error (9 of 9 runs on 0.5.0).
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux RLIMIT_AS + dlopen behaviour")
@pytest.mark.parametrize("module", ["_sqlite3", "_lzma"])
def test_memory_exhaustion_while_a_library_loads_is_a_memory_limit(module: str) -> None:
    runner = ProcessRunner(memory_mb=64)
    with pytest.raises(ToolError) as info:
        runner.call("tests.v5_isolated:exhaust_then_import", module, timeout_s=60)
    assert info.value.code == "worker_memory_limit", (info.value.code, info.value.detail)
    assert "MemoryError" in info.value.detail["cause"] or "failed to map segment" in info.value.detail["cause"]
    runner.close()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux RLIMIT_AS")
def test_memory_budget_does_not_depend_on_what_the_interpreter_maps_at_startup(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulates a machine whose interpreter starts with a large mapping (Fedora/RHEL map a 220+ MB locale archive
    for LANG=en_US.UTF-8). 0.5.0 capped the TOTAL address space, so such a machine had almost no budget left and
    failures surfaced at import time; 0.5.1 gives the work the same budget on top of whatever is mapped."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(
        "import mmap\n_RESERVED = mmap.mmap(-1, 240 * 1024 * 1024)  # untouched, but counted by RLIMIT_AS\n",
        encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(site))
    runner = ProcessRunner(memory_mb=128)
    assert runner.call("tests.v5_isolated:hog", 64, timeout_s=60) == 64 * 1024 * 1024  # within the budget
    with pytest.raises(ToolError) as info:
        runner.call("tests.v5_isolated:hog", 512, timeout_s=60)  # beyond it
    assert info.value.code == "worker_memory_limit", (info.value.code, info.value.detail)
    runner.close()


def test_document_parsing_runs_in_the_isolated_process(tmp_path: Path) -> None:
    from app.files.extract import extract, extract_guarded
    from tests.docfixtures import make_pdf

    pdf = tmp_path / "a.pdf"
    make_pdf(pdf, ["Seite eins: Datenbanken", "Seite zwei: Statistik"])
    env = V3(tmp_path / "env")
    isolated = extract_guarded(pdf, settings=env.settings, ocr=None)
    local = extract(pdf, ocr=None)
    assert [p.text for p in isolated.pages] == [p.text for p in local.pages]
    token = CancelToken("r")
    token.cancel()
    with pytest.raises(ToolError) as info:
        extract_guarded(pdf, settings=env.settings, ocr=None, token=token)
    assert info.value.code == "cancelled" and info.value.detail["confirmed"] is True


# ---------------------------------------------------------------------- static guarantee
ALLOWED = {
    # JARVIS's own data/config, never the owner's folders
    "app/config.py", "app/db.py", "app/setup.py", "app/diagnose.py", "app/vision/screen.py", "app/dev/sandbox.py",
    "app/files/ocr.py", "app/execution.py",
}
DIRECT = re.compile(r"write_bytes\(|write_text\(|open\([^)]*['\"][wxa]b?['\"]|shutil\.(copy|copy2|copyfile|move|"
                    r"rmtree|copytree)\(|os\.(replace|rename|remove|unlink|rmdir)\(|\.unlink\(|send2trash\(|\.rmdir\(|"
                    r"\.mkdir\(")


def test_user_files_are_changed_only_through_the_effect_gate() -> None:
    offenders = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in ALLOWED:
            continue
        lines = path.read_text("utf-8").splitlines()
        for number, line in enumerate(lines, 1):
            if not DIRECT.search(line) or "effect-ok" in line or line.strip().startswith("#"):
                continue
            # allowed: the call is the argument of perform(...) / a lambda passed to it (same or previous lines)
            window = "\n".join(lines[max(0, number - 4):number])
            if "perform(" in window or "lambda: os.replace" in line:
                continue
            offenders.append(f"{rel}:{number}: {line.strip()}")
    assert offenders == [], "direct file changes outside the effect gate:\n" + "\n".join(offenders)
