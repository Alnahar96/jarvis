"""A small Model Context Protocol client (0.7.0): stdio and Streamable HTTP transports, tools only.

Why not the official `mcp` SDK at runtime: it brings an async stack and ~20 packages (pywin32, OpenTelemetry,
JWT/crypto, SSE servers) for the three calls JARVIS needs (initialize, tools/list, tools/call). This client is
stdlib-only and synchronous, which keeps Light mode small and makes killing a server on STOP straightforward.
Interoperability is tested against a server built with the official SDK (tests/test_v7_mcp.py, needs
JARVIS_TEST_MCP_PYTHON) and against a protocol stub that always runs.

The server is untrusted: its tool names, descriptions, schemas and results are data. JARVIS declares no client
capabilities, so server requests for sampling, roots or elicitation are refused.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE = 4 * 1024 * 1024
CLIENT_INFO = {"name": "JARVIS", "version": "0.7.0"}


class McpError(Exception):
    """code: timeout | cancelled | server_exited | protocol_error | rpc_error | too_large | start_failed"""

    def __init__(self, code: str, detail: str = "", rpc_code: int | None = None) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail[:500]
        self.rpc_code = rpc_code


class StdioTransport:
    """Runs the server as a child process; newline-delimited JSON-RPC on stdin/stdout; stderr to a log file."""

    def __init__(self, argv: list[str], *, cwd: Path, env: dict[str, str], stderr_path: Path | None = None) -> None:
        self.argv = argv
        self.cwd = cwd
        self.env = env
        self.stderr_path = stderr_path
        self.proc: subprocess.Popen[bytes] | None = None
        self.inbox: queue.Queue[Any] = queue.Queue()
        self._stderr: Any = None

    def start(self) -> None:
        kwargs: dict[str, Any] = {}
        if os.name == "posix":
            # No PR_SET_PDEATHSIG here: Linux sends it when the creating THREAD ends, and request threads come and
            # go. If JARVIS dies, the server's stdin closes, and MCP servers exit on end of input (as the spec says).
            kwargs["start_new_session"] = True
        else:  # pragma: no cover - Windows
            kwargs["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        if self.stderr_path is not None:
            self.stderr_path.parent.mkdir(parents=True, exist_ok=True)  # effect-ok: JARVIS log folder
            self._stderr = open(self.stderr_path, "ab")  # noqa: SIM115 # effect-ok: JARVIS's own server log
        try:
            self.proc = subprocess.Popen(  # noqa: S603 - argument list, no shell
                self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=self._stderr if self._stderr is not None else subprocess.DEVNULL,
                cwd=str(self.cwd), env=self.env, **kwargs)
        except OSError as exc:
            self._close_stderr()
            raise McpError("start_failed", type(exc).__name__ + (f" ({exc.errno})" if exc.errno else "")) from None
        proc, inbox = self.proc, self.inbox

        def read() -> None:
            assert proc.stdout is not None
            try:
                while True:
                    line = proc.stdout.readline(MAX_LINE + 1)
                    if not line:
                        break
                    if len(line) > MAX_LINE:
                        inbox.put(McpError("too_large", "message above 4 MB"))
                        break
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        inbox.put(json.loads(line))
                    except ValueError:
                        inbox.put(McpError("protocol_error", "server wrote something that is not JSON to stdout"))
                        break
            except (OSError, ValueError):
                pass
            inbox.put(None)  # end of stream

        threading.Thread(target=read, daemon=True, name="jarvis-mcp-reader").start()

    @property
    def pid(self) -> int | None:
        return self.proc.pid if self.proc is not None else None

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def send(self, message: dict[str, Any]) -> None:
        if not self.alive():
            raise McpError("server_exited", self._exit_note())
        assert self.proc is not None and self.proc.stdin is not None
        try:
            self.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise McpError("server_exited", self._exit_note()) from None

    def receive(self, timeout: float) -> Any:
        """Next message, None at end of stream; raises queue.Empty on timeout."""
        item = self.inbox.get(timeout=timeout)
        if isinstance(item, McpError):
            self.kill()
            raise item
        return item

    def _exit_note(self) -> str:
        code = self.proc.poll() if self.proc is not None else None
        return f"exit code {code}" if code is not None else ""

    def kill(self) -> bool:
        """Kill the server and everything it started; True when the process is verified gone."""
        from ..execution import kill_process_tree

        proc = self.proc
        if proc is None:
            return True
        if proc.poll() is None:
            if os.name == "posix":
                try:
                    os.killpg(proc.pid, 9)  # its own session: also children it started (e.g. npx -> node)
                except (OSError, ProcessLookupError):
                    proc.kill()
            else:  # pragma: no cover - Windows: taskkill /T
                kill_process_tree(proc)
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            pass
        for stream in (proc.stdin, proc.stdout):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
        self._close_stderr()
        return proc.poll() is not None

    def close(self) -> None:
        """Polite shutdown (close stdin, as the MCP spec describes), then kill."""
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
                proc.wait(2)
            except (OSError, subprocess.TimeoutExpired, ValueError):
                pass
        self.kill()

    def _close_stderr(self) -> None:
        if self._stderr is not None:
            try:
                self._stderr.close()
            except OSError:
                pass
            self._stderr = None


class HttpTransport:
    """Streamable HTTP (MCP 2025-03-26+): each message is a POST; the answer is JSON or an SSE stream."""

    def __init__(self, url: str, client: Any, headers: dict[str, str] | None = None) -> None:
        self.url = url
        self.client = client  # integrations.http.HttpClient (host allowlist, egress gate, size cap)
        self.headers = dict(headers or {})
        self.session_id: str | None = None
        self.protocol: str | None = None
        self.inbox: queue.Queue[Any] = queue.Queue()
        self.pid = None

    def start(self) -> None:
        return None

    def alive(self) -> bool:
        return True

    def send(self, message: dict[str, Any]) -> None:
        from ..integrations.errors import IntegrationError

        headers = {"Accept": "application/json, text/event-stream", **self.headers}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.protocol:
            headers["MCP-Protocol-Version"] = self.protocol
        try:
            resp = self.client.request("POST", self.url, json_body=message, headers=headers)
        except IntegrationError as exc:
            if exc.code == "blocked_by_private_mode":
                raise McpError("blocked_by_private_mode", "Private mode: no remote MCP servers") from None
            raise McpError("server_exited" if exc.code in ("unreachable", "timeout") else "rpc_error",
                           f"{exc.code} {exc.detail}".strip()) from None
        sid = resp.headers.get("mcp-session-id")
        if sid:
            self.session_id = sid[:200]
        if resp.status == 202 or not resp.body:
            return
        ctype = resp.headers.get("content-type", "")
        if "text/event-stream" in ctype:
            for message_text in _sse_messages(resp.text()):
                try:
                    self.inbox.put(json.loads(message_text))
                except ValueError:
                    self.inbox.put(McpError("protocol_error", "invalid SSE data"))
        else:
            try:
                data = json.loads(resp.text())
            except ValueError:
                self.inbox.put(McpError("protocol_error", "answer is not JSON"))
                return
            for item in data if isinstance(data, list) else [data]:
                self.inbox.put(item)

    def receive(self, timeout: float) -> Any:
        item = self.inbox.get(timeout=timeout)
        if isinstance(item, McpError):
            raise item
        return item

    def kill(self) -> bool:
        return True

    def close(self) -> None:
        if self.session_id:
            try:
                self.client.request("DELETE", self.url, headers={"Mcp-Session-Id": self.session_id})
            except Exception:  # noqa: BLE001 - best effort
                pass


def _sse_messages(text: str) -> list[str]:
    out, data = [], []
    for line in text.splitlines():
        if not line:
            if data:
                out.append("\n".join(data))
                data = []
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        out.append("\n".join(data))
    return out


class McpSession:
    """One initialized connection. One request at a time (a lock); servers are cheap to start per JARVIS process."""

    def __init__(self, transport: Any, *, timeout_s: float = 30.0) -> None:
        self.transport = transport
        self.timeout_s = timeout_s
        self.server_info: dict[str, Any] = {}
        self.capabilities: dict[str, Any] = {}
        self.protocol = PROTOCOL_VERSION
        self.tools_changed = False
        self.last_used = time.monotonic()
        self._next_id = 0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ lifecycle
    def initialize(self) -> dict[str, Any]:
        self.transport.start()
        result = self.request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                             "clientInfo": CLIENT_INFO})
        version = str(result.get("protocolVersion") or "")
        if version not in SUPPORTED_VERSIONS:
            self.close()
            raise McpError("protocol_error", f"unsupported protocol version {version[:40]!r}")
        self.protocol = version
        if isinstance(self.transport, HttpTransport):
            self.transport.protocol = version
        self.server_info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
        self.capabilities = result.get("capabilities") if isinstance(result.get("capabilities"), dict) else {}
        if "tools" not in self.capabilities:
            self.close()
            raise McpError("protocol_error", "the server offers no tools")
        self.notify("notifications/initialized")
        return {"protocol": version, "server": {k: str(v)[:100] for k, v in self.server_info.items()
                                                 if k in ("name", "title", "version")}}

    def close(self) -> None:
        try:
            self.transport.close()
        except Exception:  # noqa: BLE001
            self.transport.kill()

    def alive(self) -> bool:
        return self.transport.alive()

    # ------------------------------------------------------------------ calls
    def list_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor = None
        for _ in range(20):  # bounded pagination
            result = self.request("tools/list", {"cursor": cursor} if cursor else {})
            page = result.get("tools")
            if not isinstance(page, list):
                raise McpError("protocol_error", "tools/list without a tool list")
            tools.extend(t for t in page if isinstance(t, dict) and isinstance(t.get("name"), str))
            cursor = result.get("nextCursor")
            if not cursor or len(tools) >= 500:
                break
        self.tools_changed = False
        return tools[:500]

    def call_tool(self, name: str, arguments: dict[str, Any], *, timeout_s: float | None = None,
                  cancel_check: Callable[[], bool] | None = None) -> dict[str, Any]:
        result = self.request("tools/call", {"name": name, "arguments": arguments}, timeout_s=timeout_s,
                              cancel_check=cancel_check)
        if not isinstance(result.get("content", []), list):
            raise McpError("protocol_error", "tool result without content list")
        return result

    def drain(self) -> None:
        """Handle messages the server sent between requests (e.g. notifications/tools/list_changed)."""
        with self._lock:
            for _ in range(100):
                try:
                    message = self.transport.receive(0)
                except queue.Empty:
                    return
                if message is None:
                    self.transport.kill()
                    return
                if isinstance(message, dict) and "method" in message:
                    self._handle_server_message(message)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.transport.send(message)

    def request(self, method: str, params: dict[str, Any], *, timeout_s: float | None = None,
                cancel_check: Callable[[], bool] | None = None) -> dict[str, Any]:
        with self._lock:
            self._next_id += 1
            rid = self._next_id
            self.transport.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            deadline = time.monotonic() + (timeout_s or self.timeout_s)
            while True:
                if cancel_check is not None and cancel_check():
                    self._abandon(rid, "cancelled by the owner")
                    raise McpError("cancelled", "stopped")
                if time.monotonic() >= deadline:
                    self._abandon(rid, "timeout")
                    raise McpError("timeout", f"{method} took longer than {int(timeout_s or self.timeout_s)} s")
                try:
                    message = self.transport.receive(0.05)
                except queue.Empty:
                    continue
                if message is None:
                    self.transport.kill()
                    raise McpError("server_exited", "the server ended the connection")
                if not isinstance(message, dict):
                    continue
                if "method" in message:  # a server request or notification
                    self._handle_server_message(message)
                    continue
                if message.get("id") != rid:
                    continue  # stale answer to an abandoned request
                self.last_used = time.monotonic()
                if "error" in message:
                    err = message.get("error") or {}
                    raise McpError("rpc_error", str(err.get("message", ""))[:300],
                                   rpc_code=err.get("code") if isinstance(err.get("code"), int) else None)
                result = message.get("result")
                if not isinstance(result, dict):
                    raise McpError("protocol_error", "answer without result object")
                return result

    def _abandon(self, rid: int, reason: str) -> None:
        """Tell the server, then end it: STOP and timeouts must not depend on the server cooperating."""
        try:
            self.notify("notifications/cancelled", {"requestId": rid, "reason": reason})
        except McpError:
            pass
        self.transport.kill()

    def _handle_server_message(self, message: dict[str, Any]) -> None:
        method = str(message.get("method"))
        if "id" in message:  # request from the server: JARVIS offers no client capabilities
            if method == "ping":
                self.transport.send({"jsonrpc": "2.0", "id": message["id"], "result": {}})
            else:
                self.transport.send({"jsonrpc": "2.0", "id": message["id"],
                                     "error": {"code": -32601, "message": "not supported by JARVIS"}})
            return
        if method == "notifications/tools/list_changed":
            self.tools_changed = True


def python_for_plugins() -> str:
    return sys.executable
