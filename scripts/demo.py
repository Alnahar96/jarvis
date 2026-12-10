"""Live demo of the blueprint section 03 scenario against a real server process, including a restart.

Starts `python -m app` (fake provider) on a free port with a TEMPORARY database, drives it over HTTP
like the browser does (cookie + CSRF + Origin), restarts it, verifies persistence, and checks the
audit log for external provider calls. Standard library only. Exit code 0 = all checks passed.

    .venv\\Scripts\\python scripts\\demo.py            # temporary DB, port 8765
    .venv\\Scripts\\python scripts\\demo.py --keep      # keep the temp DB for inspection
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CHECKS: list[tuple[bool, str]] = []
LATENCIES_MS: list[float] = []


def check(ok: bool, label: str) -> None:
    CHECKS.append((ok, label))
    print(f"   [{'PASS' if ok else 'FAIL'}] {label}")


class Client:
    def __init__(self, port: int) -> None:
        self.base = f"http://127.0.0.1:{port}"
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            urllib.request.ProxyHandler({}),  # never route loopback traffic through a proxy
        )
        page = self.opener.open(self.base + "/", timeout=10).read().decode("utf-8")
        self.csrf = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)  # type: ignore[union-attr]
        self.session_id: str | None = None

    def request(self, method: str, path: str, body: Any = None) -> tuple[int, dict[str, Any]]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        if method != "GET":
            req.add_header("Origin", self.base)
            req.add_header("X-CSRF-Token", self.csrf)
        try:
            with self.opener.open(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8") or "{}")

    def chat(self, message: str) -> dict[str, Any]:
        body: dict[str, Any] = {"message": message}
        if self.session_id:
            body["session_id"] = self.session_id
        start = time.perf_counter()
        status, data = self.request("POST", "/api/chat", body)
        LATENCIES_MS.append((time.perf_counter() - start) * 1000)
        print(f"\n > {message}")
        if status != 200:
            print(f"   HTTP {status}: {data}")
            check(False, f"chat '{message}' returned HTTP {status}")
            return {"actions": [], "reply": ""}
        self.session_id = data["session_id"]
        tag = "fake provider" if data["provider"]["kind"] == "fake" else data["provider"]["name"]
        for line in data["reply"].splitlines():
            print(f"   {line}")
        actions = ", ".join(f"{a['tool']}={a['status']}" for a in data["actions"]) or "none"
        print(f"   [{tag} | request {data['request_id']} | actions: {actions}]")
        return data


def free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return sock.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free port")


def start_server(env: dict[str, str], port: int, log_path: Path) -> subprocess.Popen[bytes]:
    log = open(log_path, "ab")  # noqa: SIM115 - closed when the process ends
    proc = subprocess.Popen([sys.executable, "-m", "app"], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    deadline = time.time() + 20
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"server exited early; see {log_path}")
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:{port}/health", timeout=1) as resp:
                if resp.status == 200:
                    return proc
        except OSError:
            time.sleep(0.2)
    proc.kill()
    raise RuntimeError("server did not become healthy within 20 s")


def stop_server(proc: subprocess.Popen[bytes]) -> None:
    proc.terminate()  # on Windows this is a hard kill: also proves committed data survives
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--keep", action="store_true", help="keep the temporary database directory")
    args = parser.parse_args()

    workdir = Path(tempfile.mkdtemp(prefix="jarvis-demo-"))
    port = free_port(args.port)
    env = {**os.environ, "JARVIS_PROVIDER": "fake", "JARVIS_PORT": str(port),
           "JARVIS_DB_PATH": str(workdir / "demo.db"), "JARVIS_HOST": "127.0.0.1",
           "NO_PROXY": "127.0.0.1,localhost", "PYTHONUTF8": "1"}
    log_path = workdir / "server.log"
    print(f"JARVIS live demo - temporary DB in {workdir}, port {port}")

    proc = start_server(env, port, log_path)
    try:
        print("\n== Run 1 ==")
        c = Client(port)
        r = c.chat("What time is it?")
        check(r["actions"][:1] and r["actions"][0]["status"] == "ok", "time answered via get_time")
        r = c.chat("Add a task: Study integration")
        task_id = r["actions"][0]["result"]["task_id"] if r["actions"] else None
        check(task_id is not None, "task created")
        r = c.chat("List tasks")
        check("Study integration" in r["reply"], "task listed")
        r = c.chat("Save an explicit note: Prefer Arabic")
        note_id = r["actions"][0]["result"]["note_id"] if r["actions"] else None
        check(note_id is not None, "note saved")
        check(bool(r.get("agents")) and r["agents"][0]["agent"] == "memory", "routed to the Memory agent")
        r = c.chat("search memory: arabic")
        check("Prefer Arabic" in r["reply"], "memory search finds the note (FTS5 + local embeddings)")
        session_id = c.session_id

        print("\n== Restarting the server process ==")
        stop_server(proc)
        proc = start_server(env, port, log_path)

        print("\n== Run 2 (after restart) ==")
        c = Client(port)
        c.session_id = session_id
        r = c.chat("List tasks and notes")
        check("Study integration" in r["reply"] and "Prefer Arabic" in r["reply"], "task and note survived restart")
        _, hist = c.request("GET", f"/api/sessions/{session_id}/messages")
        check(len(hist.get("messages", [])) == 12, f"conversation history survived restart ({len(hist.get('messages', []))} messages)")
        r = c.chat(f"complete task {task_id}")
        check(bool(r["actions"]) and r["actions"][0]["result"]["status"] == "done", "task marked complete")
        r = c.chat(f"delete note {note_id}")
        pending = [a for a in r["actions"] if a["status"] == "pending_approval"]
        check(len(pending) == 1, "note deletion requires confirmation")
        if pending:
            status, res = c.request("POST", f"/api/approvals/{pending[0]['approval']['id']}",
                                    {"session_id": c.session_id, "decision": "approve"})
            print(f"\n > [Confirm button] -> {res.get('reply')}")
            check(status == 200 and res["action"]["status"] == "ok", "confirmed deletion executed")
            status, res = c.request("POST", f"/api/approvals/{pending[0]['approval']['id']}",
                                    {"session_id": c.session_id, "decision": "approve"})
            check(status == 409, "replayed confirmation rejected (HTTP 409)")
        _, notes = c.request("GET", "/api/notes")
        check(notes.get("count") == 0, "note deleted")

        print("\n== Multilingual check ==")
        r = c.chat("كم الساعة؟")
        check(r["reply"].startswith("الساعة الآن"), "Arabic reply")
        r = c.chat("Wie spät ist es?")
        check(r["reply"].startswith("Es ist"), "German reply")
        r = c.chat("Explain integration by parts for my exam")
        check(r["agents"][0]["agent"] == "study" and r["agents"][0]["status"] == "limited",
              "Study agent honestly reports that it needs a real provider")

        print("\n== 0.3: files, runs, STOP ==")
        home = Path(tempfile.mkdtemp(prefix="jarvis-demo-home-"))
        try:
            notes = home / "notes"
            notes.mkdir()
            lecture = "# Datenbanken\n\nNormalisierung reduziert Redundanz in relationalen Tabellen.\n\nAbgabe: 15.01.2027.\n"
            (notes / "lecture.md").write_text(lecture, encoding="utf-8")
            (notes / "lecture copy.md").write_text(lecture, encoding="utf-8")
            (notes / "todo.txt").write_text("Read chapter 2", encoding="utf-8")
            status, folder = c.request("POST", "/api/folders", {"path": str(notes), "label": "notes", "access": "readwrite"})
            check(status == 200, "folder authorized through the API")
            r = c.chat("find files: Normalisierung")
            check(bool(r["actions"]) and r["actions"][0]["status"] == "ok" and r.get("run_state") == "completed",
                  "content search found the lecture (run completed)")
            r = c.chat("summarize: notes/lecture.md")
            check(bool(r["actions"]) and r["actions"][0]["status"] == "ok", "local summary with page references")
            r = c.chat("duplicates: notes")
            check(bool(r["actions"]) and r["actions"][0]["result"]["duplicate_groups"] == 1, "duplicate detected")
            r = c.chat("organize: notes")
            check(bool(r["actions"]) and r["actions"][0]["result"]["changed_anything"] is False
                  and sorted(p.name for p in notes.iterdir()) == ["lecture copy.md", "lecture.md", "todo.txt"],
                  "organization proposed without changing any file")
            _, run = c.request("GET", f"/api/runs/{r['run_id']}")
            check(run.get("state") == "completed" and any(e["kind"] == "plan" for e in run.get("events", [])),
                  "run timeline recorded with plan")
            status, res = c.request("POST", "/api/stop")
            check(status == 200 and res["status"]["latched"] is True, "emergency STOP latched")
            status, res = c.request("POST", "/api/stop/rearm")
            check(status == 200 and res["latched"] is False, "automation re-armed")
            _, system = c.request("GET", "/api/system")
            check(0 <= system.get("cpu_percent", -1) <= 100, "system monitor returns real CPU/RAM values")
        finally:
            shutil.rmtree(home, ignore_errors=True)

        print("\n== Audit ==")
        _, audit = c.request("GET", "/api/audit?limit=500")
        summary = audit["summary"]
        print(f"   {summary}")
        for e in reversed(audit["events"][:12]):
            print(f"   {e['timestamp']} {e['event_type']:<17} {str(e['tool'] or e['provider']):<14} "
                  f"{e['status']}{' (' + e['error_code'] + ')' if e['error_code'] else ''}")
        providers = {e["provider"] for e in audit["events"] if e["event_type"] == "provider_call"}
        check(summary["external_provider_calls"] == 0 and providers == {"fake"},
              "no external provider contacted (all provider calls: fake)")

        print("\n== Measured latency (this machine, fake mode, includes HTTP) ==")
        lat = sorted(LATENCIES_MS)
        p95 = lat[max(0, round(0.95 * len(lat)) - 1)]
        print(f"   requests={len(lat)} median={statistics.median(lat):.1f} ms p95={p95:.1f} ms max={lat[-1]:.1f} ms")
    finally:
        stop_server(proc)
        if args.keep:
            print(f"\nKept: {workdir}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)

    failed = [label for ok, label in CHECKS if not ok]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
