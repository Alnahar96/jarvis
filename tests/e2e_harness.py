"""Real-process end-to-end harness (0.5).

- `JarvisProcess` starts JARVIS exactly as a user does (`python -m app`), as a separate OS process with its own
  database, and talks to it over HTTP with the same cookie/CSRF/Origin rules as the browser UI. It can be stopped,
  killed hard (SIGKILL / TerminateProcess - no cleanup, like a crash or power loss) and restarted on the same data.
- `FakeOllama` is a local HTTP server that implements the documented Ollama chat API (POST /api/chat,
  GET /api/tags). JARVIS uses its real Ollama adapter against it, so the HTTP client, the response parsing, the
  orchestrator, approvals, persistence and restarts are all the production code paths. Only the model's
  *decisions* are scripted - this proves the plumbing, not the quality of any AI model.
"""

from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import urllib.error
import urllib.request
from http.cookiejar import CookieJar

ROOT = Path(__file__).resolve().parent.parent


class Response:
    def __init__(self, status: int, body: bytes, headers: dict[str, str]) -> None:
        self.status_code = status
        self.content = body
        self.headers = headers

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace")

    def json(self) -> Any:
        return json.loads(self.content)


class Client:
    """Minimal HTTP client (standard library): cookies, JSON bodies, no proxies (talks to 127.0.0.1 only)."""

    def __init__(self, base_url: str, timeout: float = 60.0) -> None:
        self.base = base_url
        self.timeout = timeout
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                  urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, method: str, path: str, *, json_body: Any = None, headers: dict[str, str] | None = None) -> Response:
        data = None
        hdrs = dict(headers or {})
        if json_body is not None:
            data = json.dumps(json_body).encode()
            hdrs["Content-Type"] = "application/json"
        elif method in ("POST", "PATCH", "PUT"):
            data = b""
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=hdrs)
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                return Response(resp.status, resp.read(), dict(resp.headers))
        except urllib.error.HTTPError as err:
            return Response(err.code, err.read() or b"", dict(err.headers or {}))

    def get(self, path: str) -> Response:
        return self.request("GET", path)

    def post(self, path: str, json: Any = None, headers: dict[str, str] | None = None) -> Response:  # noqa: A002
        return self.request("POST", path, json_body=json, headers=headers)

    def patch(self, path: str, json: Any = None, headers: dict[str, str] | None = None) -> Response:  # noqa: A002
        return self.request("PATCH", path, json_body=json, headers=headers)

    def close(self) -> None:
        return None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# ---------------------------------------------------------------------- scripted model over HTTP
def tool(name: str, **arguments: Any) -> dict[str, Any]:
    return {"calls": [(name, arguments)]}


def tools(*pairs: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return {"calls": list(pairs)}


def say(text: str) -> dict[str, Any]:
    return {"text": text}


def raw(body: bytes, status: int = 200, content_type: str = "application/json") -> dict[str, Any]:
    """Send exactly these bytes (malformed JSON, wrong shapes, ...)."""
    return {"raw": body, "status": status, "content_type": content_type}


def message(obj: Any) -> dict[str, Any]:
    """A well-formed HTTP response whose JSON body is `obj` (possibly with a wrong structure)."""
    return {"raw": json.dumps(obj).encode(), "status": 200, "content_type": "application/json"}


def truncated(text: str = '{"model": "fake", "message": {"role": "assistant", "content": "Hel') -> dict[str, Any]:
    """Announce a longer body than is sent, then close the connection (cut-off response)."""
    return {"truncated": text.encode()}


def hang(seconds: float) -> dict[str, Any]:
    return {"hang": seconds}


def drop() -> dict[str, Any]:
    """Close the connection without any response."""
    return {"drop": True}


class FakeOllama:
    def __init__(self) -> None:
        self.steps: deque[Any] = deque()
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_: Any) -> None:  # quiet
                return

            def _send(self, status: int, body: bytes, ctype: str = "application/json") -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/api/tags":
                    self._send(200, json.dumps({"models": [{"name": "fake-model:latest"}]}).encode())
                else:
                    self._send(404, b"{}")

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                with outer.lock:
                    outer.requests.append(body)
                    step = outer.steps.popleft() if outer.steps else say("(script exhausted)")
                if callable(step):
                    step = step(body)
                if "hang" in step:
                    time.sleep(step["hang"])
                    step = say("late answer")
                if step.get("drop"):
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return
                if "truncated" in step:
                    data = step["truncated"]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data) + 500))
                    self.end_headers()
                    self.wfile.write(data)
                    self.wfile.flush()
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return
                if "raw" in step:
                    self._send(step["status"], step["raw"], step["content_type"])
                    return
                msg: dict[str, Any] = {"role": "assistant", "content": step.get("text") or ""}
                if step.get("calls"):
                    msg["tool_calls"] = [{"function": {"name": n, "arguments": a}} for n, a in step["calls"]]
                self._send(200, json.dumps({"model": "fake-model", "message": msg, "done": True,
                                            "prompt_eval_count": 40, "eval_count": 12}).encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def push(self, *steps: Any) -> None:
        with self.lock:
            self.steps.extend(steps)

    def tool_messages(self, index: int = -1) -> list[dict[str, Any]]:
        """The tool results JARVIS sent to the model in request #index (parsed)."""
        out = []
        for m in self.requests[index].get("messages", []):
            if m.get("role") == "tool":
                try:
                    out.append(json.loads(m["content"]))
                except (TypeError, ValueError):
                    out.append({"raw": m.get("content")})
        return out

    def system(self, index: int = -1) -> str:
        return next((m["content"] for m in self.requests[index].get("messages", []) if m.get("role") == "system"), "")

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# ---------------------------------------------------------------------- JARVIS as a real process
class JarvisProcess:
    def __init__(self, home: Path, model: FakeOllama | None, **env: str) -> None:
        self.home = home
        self.home.mkdir(parents=True, exist_ok=True)
        self.model = model
        self.port = free_port()
        self.extra = dict(env)
        self.proc: subprocess.Popen[bytes] | None = None
        self.client: Client | None = None
        self.csrf = ""
        self.log_path = home / "server.log"
        self.session_id: str | None = None

    def environment(self, overrides: dict[str, str] | None = None) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("JARVIS_") and k.upper() not in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")}
        env.update({
            "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost", "PYTHONUNBUFFERED": "1",
            "JARVIS_DB_PATH": str(self.home / "data" / "jarvis.db"), "JARVIS_PORT": str(self.port),
            "JARVIS_DESKTOP_BACKEND": "mock", "JARVIS_DESKTOP_OVERLAY": "false", "JARVIS_SEARCH_PROVIDER": "none",
            "JARVIS_WATCH_INTERVAL_S": "0", "JARVIS_TIMEZONE": "Europe/Berlin", "JARVIS_PROVIDER_MAX_RETRIES": "0",
        })
        if self.model is not None:
            env.update({"JARVIS_PROVIDER": "ollama", "JARVIS_OLLAMA_URL": self.model.url,
                        "JARVIS_OLLAMA_MODEL": "fake-model", "JARVIS_OLLAMA_TIMEOUT_S": "20"})
        env.update(self.extra)
        env.update(overrides or {})
        return env

    def start(self, **overrides: str) -> JarvisProcess:
        log = open(self.log_path, "ab")  # noqa: SIM115 - kept open for the child's lifetime
        log.write(f"\n=== start {time.strftime('%H:%M:%S')} ===\n".encode())
        log.flush()
        self.proc = subprocess.Popen([sys.executable, "-m", "app"], cwd=str(ROOT), env=self.environment(overrides),
                                     stdout=log, stderr=subprocess.STDOUT)
        self.client = Client(f"http://127.0.0.1:{self.port}")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"JARVIS exited early ({self.proc.returncode}):\n{self.log()[-3000:]}")
            try:
                if self.client.get("/health").status_code == 200:
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("JARVIS did not start:\n" + self.log()[-3000:])
        page = self.client.get("/")
        match = re.search(r'name="csrf-token" content="([^"]+)"', page.text)
        assert match, "no CSRF token in the UI page"
        self.csrf = match.group(1)
        return self

    def log(self) -> str:
        try:
            return self.log_path.read_text("utf-8", "replace")
        except OSError:
            return ""

    def headers(self) -> dict[str, str]:
        return {"Origin": f"http://127.0.0.1:{self.port}", "X-CSRF-Token": self.csrf}

    def post(self, path: str, body: Any = None) -> Response:
        assert self.client is not None
        return self.client.post(path, json=body, headers=self.headers())

    def patch(self, path: str, body: Any) -> Response:
        assert self.client is not None
        return self.client.patch(path, json=body, headers=self.headers())

    def get(self, path: str) -> Response:
        assert self.client is not None
        return self.client.get(path)

    def chat(self, text: str, *, new: bool = False) -> dict[str, Any]:
        body: dict[str, Any] = {"message": text}
        if self.session_id and not new:
            body["session_id"] = self.session_id
        response = self.post("/api/chat", body)
        assert response.status_code == 200, response.text
        data = response.json()
        self.session_id = data["session_id"]
        return data

    def folder(self, name: str, access: str = "readwrite") -> Path:
        path = self.home / "files" / name
        path.mkdir(parents=True, exist_ok=True)
        response = self.post("/api/folders", {"path": str(path), "label": name, "access": access,
                                              "external_ai": False})
        assert response.status_code == 200, response.text
        return path

    def scope(self, scope: str, mode: str) -> None:
        response = self.patch("/api/permissions", {"scope": scope, "mode": mode})
        assert response.status_code == 200, response.text

    def run(self, run_id: str) -> dict[str, Any]:
        response = self.get(f"/api/runs/{run_id}")
        assert response.status_code == 200, response.text
        return response.json()

    def approve(self, approval_id: str, decision: str = "approve") -> dict[str, Any]:
        response = self.post(f"/api/approvals/{approval_id}", {"session_id": self.session_id, "decision": decision})
        assert response.status_code == 200, response.text
        return response.json()

    def kill(self) -> None:
        """Hard kill: no shutdown handlers, no flushing - what a crash or power loss looks like to the app."""
        if self.proc is not None and self.proc.poll() is None:
            if os.name == "posix":
                os.kill(self.proc.pid, signal.SIGKILL)
            else:  # the venv launcher runs the real interpreter as its child: kill the whole tree
                subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True, check=False)
            self.proc.wait(10)
        self._close_client()

    def wait_exit(self, timeout: float = 30) -> int:
        """For fault-injection runs: the process exits by itself at the injected point."""
        assert self.proc is not None
        return self.proc.wait(timeout)

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        self._close_client()

    def _close_client(self) -> None:
        if self.client is not None:
            self.client.close()
            self.client = None

    def db(self) -> Any:
        import sqlite3

        conn = sqlite3.connect(self.home / "data" / "jarvis.db", timeout=10)
        conn.row_factory = sqlite3.Row
        return conn


def wait_until(predicate: Callable[[], Any], timeout: float = 20.0, interval: float = 0.05) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition not reached in time")
