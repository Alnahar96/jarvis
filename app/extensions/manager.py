"""MCP servers and plugins (0.7.0): configuration, review, processes, Private mode, plugin lifecycle.

Trust model (honest version):
- An MCP server or plugin is third-party code. JARVIS starts it as a separate process with the user's normal
  Windows/Linux rights. A Python-level restriction is not an OS security boundary, so JARVIS does NOT claim that
  a malicious plugin cannot read your files. What JARVIS controls:
    * nothing runs unless the owner added/installed it and switched it on (untrusted code is off by default);
    * the process gets a minimal environment: no JARVIS settings, no API keys, no session, only the secrets the
      owner assigned to that server; its working folder is an empty folder under data/external/;
    * every tool must be reviewed and approved by the owner; a tool whose name, description or schema changes
      later is blocked until approved again (no silent permission growth);
    * every call goes through the central permission system (scope EXTERNAL_TOOLS, confirmation with the exact
      arguments by default) and results are untrusted data;
    * Private mode: servers that could use the network are not started and running ones are stopped. A local
      server can run in Private mode only inside a network sandbox (Linux: user+network namespace via
      `unshare`). Windows has no such sandbox without administrator rights, so there, MCP servers and plugins
      do not run in Private mode at all;
    * STOP kills all server processes (and their children).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .mcp_client import HttpTransport, McpError, McpSession, StdioTransport

log = logging.getLogger("jarvis.extensions")

STORE_KEY = "external_tools"
SLUG = r"^[a-z][a-z0-9-]{1,39}$"
ENV_NAME = r"^[A-Z][A-Z0-9_]{1,63}$"
SHELLS = {"cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe", "bash", "sh", "zsh", "dash",
          "fish", "wscript", "wscript.exe", "cscript", "cscript.exe", "mshta", "mshta.exe"}
BATCH_META = re.compile(r'[&|<>^%"\r\n]')
BASE_ENV = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA",
            "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "LANG", "LC_ALL", "TZ")
PROXY_ENV = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
PLUGIN_MANIFEST = "jarvis-plugin.json"
PLUGIN_MAX_FILES = 2000
PLUGIN_MAX_BYTES = 100 * 1024 * 1024
MAX_ARGS_BYTES = 64 * 1024


class ExternalError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail[:500]


# ---------------------------------------------------------------------------------------------- configuration
class ServerSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=SLUG)
    name: str = Field(min_length=1, max_length=80)
    transport: Literal["stdio", "http"] = "stdio"
    command: str = Field(default="", max_length=400)
    args: list[str] = Field(default_factory=list, max_length=40)
    url: str = Field(default="", max_length=400)
    env_secrets: list[str] = Field(default_factory=list, max_length=10)
    network: Literal["allowed", "none"] = "allowed"
    timeout_s: float = Field(default=60, ge=5, le=600)

    @field_validator("args")
    @classmethod
    def _args(cls, values: list[str]) -> list[str]:
        for value in values:
            if len(value) > 400 or "\x00" in value:
                raise ValueError("argument too long or invalid")
        return values

    @field_validator("env_secrets")
    @classmethod
    def _env(cls, values: list[str]) -> list[str]:
        for value in values:
            if not re.fullmatch(ENV_NAME, value) or value.startswith("JARVIS_"):
                raise ValueError("environment variable names in capitals; JARVIS_* is reserved")
        return values

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        if not value:
            return value
        parts = urllib.parse.urlsplit(value)
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.password:
            raise ValueError("http(s)://host/path without credentials")
        return value


class PluginManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    schema_version: Literal[1] = Field(alias="schema")
    id: str = Field(pattern=SLUG)
    name: str = Field(min_length=1, max_length=80)
    version: str = Field(pattern=r"^\d+\.\d+\.\d+([.-][A-Za-z0-9.]+)?$")
    description: str = Field(default="", max_length=500)
    runtime: Literal["python", "node", "executable"]
    entry: str = Field(min_length=1, max_length=200)
    args: list[str] = Field(default_factory=list, max_length=20)
    network: Literal["none", "required"] = "none"
    env_secrets: list[str] = Field(default_factory=list, max_length=10)
    homepage: str | None = Field(default=None, max_length=300)

    @field_validator("entry")
    @classmethod
    def _entry(cls, value: str) -> str:
        p = Path(value)
        if p.is_absolute() or ".." in p.parts or value.startswith(("/", "\\")) or ":" in value:
            raise ValueError("entry must be a relative path inside the plugin")
        return value

    @field_validator("env_secrets")
    @classmethod
    def _env(cls, values: list[str]) -> list[str]:
        return ServerSpec._env(values)  # type: ignore[call-arg]


def tool_hash(tool: dict[str, Any]) -> str:
    material = {"name": tool.get("name"), "description": tool.get("description"),
                "inputSchema": tool.get("inputSchema")}
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


# ---------------------------------------------------------------------------------------------- argument check
def check_arguments(schema: Any, value: Any, path: str = "arguments") -> None:
    """A small JSON Schema subset (type, properties, required, additionalProperties, enum, lengths, items).
    The server validates again; this only stops obviously malformed calls before they leave JARVIS."""
    if not isinstance(schema, dict):
        return
    kind = schema.get("type")
    kinds = kind if isinstance(kind, list) else [kind] if kind else []
    checks = {"object": lambda v: isinstance(v, dict), "array": lambda v: isinstance(v, list),
              "string": lambda v: isinstance(v, str), "boolean": lambda v: isinstance(v, bool),
              "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
              "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
              "null": lambda v: v is None}
    if kinds and not any(checks.get(k, lambda v: True)(value) for k in kinds):
        raise ExternalError("invalid_arguments", f"{path}: expected {'/'.join(map(str, kinds))}")
    if "enum" in schema and isinstance(schema["enum"], list) and value not in schema["enum"]:
        raise ExternalError("invalid_arguments", f"{path}: not one of the allowed values")
    if isinstance(value, str) and isinstance(schema.get("maxLength"), int) and len(value) > schema["maxLength"]:
        raise ExternalError("invalid_arguments", f"{path}: too long")
    if isinstance(value, dict):
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        for name in schema.get("required") or []:
            if name not in value:
                raise ExternalError("invalid_arguments", f"{path}.{name}: missing")
        if schema.get("additionalProperties") is False:
            extra = set(value) - set(props)
            if extra:
                raise ExternalError("invalid_arguments", f"{path}: unexpected {sorted(extra)[0]}")
        for name, sub in props.items():
            if name in value:
                check_arguments(sub, value[name], f"{path}.{name}")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value[:1000]):
            check_arguments(schema["items"], item, f"{path}[{i}]")


# ---------------------------------------------------------------------------------------------- sandbox
_SANDBOX: dict[str, Any] = {}


def network_sandbox() -> list[str] | None:
    """Command prefix that runs a program without network access, or None when this system has none."""
    if "prefix" in _SANDBOX:
        return _SANDBOX["prefix"]
    prefix = None
    if sys.platform.startswith("linux"):
        unshare = shutil.which("unshare")
        if unshare:
            try:
                ok = subprocess.run([unshare, "--user", "--map-root-user", "--net", "--", "true"],  # noqa: S603
                                    capture_output=True, timeout=10, check=False).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                ok = False
            if ok:
                prefix = [unshare, "--user", "--map-root-user", "--net", "--"]
    _SANDBOX["prefix"] = prefix
    return prefix


# ---------------------------------------------------------------------------------------------- manager
class ExternalTools:
    def __init__(self, store: Any, credentials: Any, *, guard: Any, data_dir: Path, audit: Any = None,
                 http_client_factory: Callable[[str, str], Any] | None = None,
                 capacity: Callable[[], int] | None = None, sandbox: Callable[[], list[str] | None] = network_sandbox,
                 clock: Callable[[], float] = time.time) -> None:
        self.store = store
        self.credentials = credentials
        self.guard = guard
        self.data_dir = Path(data_dir)
        self.audit = audit
        self.http_client_factory = http_client_factory
        self.capacity = capacity or (lambda: 4)
        self.sandbox = sandbox
        self.clock = clock
        self.sessions: dict[str, McpSession] = {}
        self.sandboxed: dict[str, bool] = {}
        self.last_error: dict[str, str] = {}
        self._lock = threading.RLock()
        self._busy: dict[str, int] = {}

    # ------------------------------------------------------------------ persistence
    def _cfg(self) -> dict[str, Any]:
        cfg = self.store.get(STORE_KEY, None) or {}
        cfg.setdefault("servers", {})
        cfg.setdefault("plugins", {})
        return cfg

    def _save(self, cfg: dict[str, Any]) -> None:
        self.store.set(STORE_KEY, cfg)

    def _server(self, sid: str) -> dict[str, Any]:
        server = self._cfg()["servers"].get(sid)
        if server is None:
            raise ExternalError("not_found", f"no MCP server {sid!r}")
        return server

    def _update(self, sid: str, fn: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        with self._lock:
            cfg = self._cfg()
            server = cfg["servers"].get(sid)
            if server is None:
                raise ExternalError("not_found", f"no MCP server {sid!r}")
            fn(server)
            self._save(cfg)
            return server

    def _audit(self, event: str, status: str, sid: str, **kw: Any) -> None:
        if self.audit is not None:
            try:
                self.audit.record(event_type=event, status=status, provider=f"mcp:{sid}", external=True, **kw)
            except Exception:  # noqa: BLE001
                log.debug("audit failed", exc_info=True)

    # ------------------------------------------------------------------ status
    def runnable(self, server: dict[str, Any]) -> tuple[bool, str | None]:
        if server.get("transport") == "http":
            host = urllib.parse.urlsplit(server.get("url", "")).hostname or ""
            if self.guard is not None and not self.guard.allows("external_processes"):
                from ..privacy import is_local_host

                if not is_local_host(host):
                    return False, "blocked_by_private_mode"
            return True, None
        if self.guard is None or self.guard.allows("external_processes"):
            return True, None
        if server.get("network") == "none" and self.sandbox() is not None:
            return True, None  # Private mode, but inside a network sandbox
        return False, "blocked_by_private_mode"

    def status(self, sid: str) -> dict[str, Any]:
        server = self._server(sid)
        ok, why = self.runnable(server)
        session = self.sessions.get(sid)
        tools = []
        for name, found in sorted((server.get("discovered") or {}).items()):
            review = (server.get("tools") or {}).get(name) or {}
            state = "approved" if review.get("approved") and review.get("hash") == found["hash"] else (
                "changed" if review.get("approved") else "pending_review")
            tools.append({"name": name, "title": found.get("title"), "description": found.get("description", ""),
                          "input_schema": found.get("schema"), "state": state,
                          "confirm_each_call": review.get("confirm", True),
                          "server_says_read_only": bool(found.get("read_only_hint"))})
        sandbox = self.sandbox() is not None
        if server.get("transport") == "http":
            isolation = "remote server: it receives the arguments of each call"
        elif server.get("network") == "none":
            isolation = "no network (sandbox)" if sandbox else \
                "network NOT blocked: no sandbox on this system (does not run in Private mode)"
        else:
            isolation = "may use the network (does not run in Private mode)"
        return {
            "id": sid, "name": server["name"], "transport": server.get("transport", "stdio"),
            "plugin": server.get("plugin"), "enabled": bool(server.get("enabled")),
            "running": bool(session is not None and session.alive()),
            "state": ("disabled" if not server.get("enabled") else "blocked_private" if not ok else
                      "running" if session is not None and session.alive() else "stopped"),
            "blocked_reason": why, "network": server.get("network", "allowed"), "isolation": isolation,
            "command": server.get("command") if server.get("transport") == "stdio" else None,
            "args": server.get("args") if server.get("transport") == "stdio" else None,
            "url": server.get("url") if server.get("transport") == "http" else None,
            "env_secrets": [{"name": n, "saved": self._has_env(sid, n)} for n in server.get("env_secrets") or []],
            "tools": tools, "last_error": self.last_error.get(sid), "server_info": server.get("server_info"),
        }

    def statuses(self) -> list[dict[str, Any]]:
        return [self.status(sid) for sid in sorted(self._cfg()["servers"])]

    def approved_tools(self) -> list[dict[str, Any]]:
        """Tools the agents may see: server switched on, tool approved and unchanged."""
        out = []
        for status in self.statuses():
            if not status["enabled"]:
                continue
            for tool in status["tools"]:
                if tool["state"] == "approved":
                    out.append({"server": status["id"], "server_name": status["name"], **tool,
                                "available": status["state"] != "blocked_private"})
        return out

    # ------------------------------------------------------------------ owner actions (API only, never agents)
    def add_server(self, spec: dict[str, Any], *, plugin: str | None = None) -> dict[str, Any]:
        try:
            parsed = ServerSpec.model_validate(spec)
        except ValidationError as exc:
            raise ExternalError("invalid_config", "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())[:400]) from None
        if parsed.transport == "stdio":
            if not plugin:
                self._resolve_command(parsed.command, parsed.args)
        elif not parsed.url:
            raise ExternalError("invalid_config", "url required for http")
        with self._lock:
            cfg = self._cfg()
            if parsed.id in cfg["servers"]:
                raise ExternalError("conflict", f"{parsed.id} exists")
            cfg["servers"][parsed.id] = {**parsed.model_dump(), "enabled": False, "plugin": plugin, "tools": {},
                                         "discovered": {}, "added_at": self.clock()}
            self._save(cfg)
        self._audit("external_server_added", "ok", parsed.id)
        return self.status(parsed.id)

    def update_server(self, sid: str, *, enabled: bool | None = None, network: str | None = None,
                      timeout_s: float | None = None) -> dict[str, Any]:
        server = self._server(sid)
        if enabled and server.get("plugin"):
            self._verify_plugin(server["plugin"])

        def change(s: dict[str, Any]) -> None:
            if enabled is not None:
                s["enabled"] = bool(enabled)
            if network in ("allowed", "none"):
                s["network"] = network
            if timeout_s is not None:
                s["timeout_s"] = float(min(600, max(5, timeout_s)))

        self._update(sid, change)
        if enabled is False or network is not None:
            self.stop(sid)
        self._audit("external_server_changed", "ok", sid)
        return self.status(sid)

    def remove_server(self, sid: str) -> None:
        server = self._server(sid)
        if server.get("plugin"):
            raise ExternalError("conflict", "remove the plugin instead")
        self.stop(sid)
        with self._lock:
            cfg = self._cfg()
            cfg["servers"].pop(sid, None)
            self._save(cfg)
        for name in server.get("env_secrets") or []:
            self.credentials.delete(f"mcp-{sid}", f"env:{name}")
        self._audit("external_server_removed", "ok", sid)

    def set_env_secret(self, sid: str, name: str, value: str) -> dict[str, Any]:
        server = self._server(sid)
        if name not in (server.get("env_secrets") or []):
            raise ExternalError("invalid_config", f"{name} is not declared for this server")
        from ..integrations.credentials import remember_secret

        remember_secret(value)
        self.credentials.set(f"mcp-{sid}", f"env:{name}", value)
        self.stop(sid)  # picked up at the next start
        return self.status(sid)

    def _has_env(self, sid: str, name: str) -> bool:
        try:
            return self.credentials.has(f"mcp-{sid}", f"env:{name}")
        except Exception:  # noqa: BLE001
            return False

    def approve_tool(self, sid: str, tool: str, *, confirm: bool = True) -> dict[str, Any]:
        server = self._server(sid)
        found = (server.get("discovered") or {}).get(tool)
        if found is None:
            raise ExternalError("not_found", "list the server's tools first")

        def change(s: dict[str, Any]) -> None:
            s.setdefault("tools", {})[tool] = {"hash": found["hash"], "approved": True, "confirm": bool(confirm),
                                               "approved_at": self.clock()}

        self._update(sid, change)
        self._audit("external_tool_approved", "ok", sid, tool=tool[:60])
        return self.status(sid)

    def revoke_tool(self, sid: str, tool: str) -> dict[str, Any]:
        self._update(sid, lambda s: (s.setdefault("tools", {}).pop(tool, None), None))
        self._audit("external_tool_revoked", "ok", sid, tool=tool[:60])
        return self.status(sid)

    def discover(self, sid: str) -> dict[str, Any]:
        """Start the server (the owner asked for it) and record its tools; new or changed tools need review."""
        server = self._server(sid)
        if not server.get("enabled"):
            raise ExternalError("disabled", "switch the server on first")
        session = self._session(sid)
        try:
            tools = session.list_tools()
        except McpError as exc:
            self._drop(sid, f"{exc.code}: {exc.detail}")
            raise ExternalError(exc.code, exc.detail) from None
        self._record_tools(sid, tools, session)
        return self.status(sid)

    def _record_tools(self, sid: str, tools: list[dict[str, Any]], session: McpSession) -> None:
        discovered = {}
        for tool in tools:
            name = str(tool["name"])[:64]
            if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", name):
                continue  # names JARVIS cannot show unambiguously are ignored
            annotations = tool.get("annotations") if isinstance(tool.get("annotations"), dict) else {}
            discovered[name] = {"hash": tool_hash(tool), "title": str(tool.get("title") or "")[:100] or None,
                                "description": str(tool.get("description") or "")[:1000],
                                "schema": tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict)
                                else {"type": "object"},
                                "read_only_hint": bool(annotations.get("readOnlyHint"))}

        def change(s: dict[str, Any]) -> None:
            s["discovered"] = discovered
            s["server_info"] = {k: str(v)[:100] for k, v in session.server_info.items()
                                if k in ("name", "title", "version")}

        self._update(sid, change)

    # ------------------------------------------------------------------ processes
    def _resolve_command(self, command: str, args: list[str]) -> str:
        if not command:
            raise ExternalError("invalid_config", "command required")
        name = Path(command).name.lower()
        if name in SHELLS:
            raise ExternalError("invalid_config", "point to the server program itself, not a shell")
        path = Path(command)
        resolved = str(path) if path.is_absolute() and path.is_file() else shutil.which(command)
        if not resolved:
            raise ExternalError("invalid_config", f"program not found: {command}")
        if resolved.lower().endswith((".bat", ".cmd")) and any(BATCH_META.search(a) for a in args):
            # Windows runs batch files through cmd.exe, which would interpret these characters
            raise ExternalError("invalid_config", "arguments of a .cmd/.bat program must not contain & | < > ^ % \"")
        return resolved

    def _env(self, sid: str, server: dict[str, Any], sandboxed: bool) -> dict[str, str]:
        env = {k: os.environ[k] for k in BASE_ENV if k in os.environ}
        if server.get("network") != "none" and not sandboxed:
            env.update({k: os.environ[k] for k in PROXY_ENV if k in os.environ and "@" not in os.environ[k]})
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        for name in server.get("env_secrets") or []:
            value = self.credentials.get(f"mcp-{sid}", f"env:{name}")
            if value:
                env[name] = str(value)
        return env

    def _argv(self, sid: str, server: dict[str, Any]) -> list[str]:
        if server.get("plugin"):
            plugin = self._cfg()["plugins"].get(server["plugin"])
            if plugin is None:
                raise ExternalError("not_found", "plugin missing")
            root = self.plugins_dir / server["plugin"]
            entry = (root / plugin["entry"]).resolve()
            if not entry.is_file() or root.resolve() not in entry.parents:
                raise ExternalError("plugin_modified", "entry point missing")
            if plugin["runtime"] == "python":
                return [sys.executable, "-I", "-B", str(entry), *plugin.get("args", [])]
            if plugin["runtime"] == "node":
                node = shutil.which("node")
                if not node:
                    raise ExternalError("invalid_config", "Node.js is not installed")
                return [node, str(entry), *plugin.get("args", [])]
            return [str(entry), *plugin.get("args", [])]
        return [self._resolve_command(server["command"], server.get("args") or []), *(server.get("args") or [])]

    def _session(self, sid: str) -> McpSession:
        with self._lock:
            session = self.sessions.get(sid)
            if session is not None and session.alive():
                return session
            server = self._server(sid)
            if not server.get("enabled"):
                raise ExternalError("disabled", "the owner has not switched this server on")
            ok, why = self.runnable(server)
            if not ok:
                raise ExternalError(why or "blocked", "Private mode: MCP servers and plugins with network "
                                                      "access do not run")
            if server.get("plugin"):
                self._verify_plugin(server["plugin"])
            self._make_room()
            if server.get("transport") == "http":
                if self.http_client_factory is None:
                    raise ExternalError("unavailable", "no HTTP client")
                client = self.http_client_factory(sid, server["url"])
                headers = {}
                token = self.credentials.get(f"mcp-{sid}", "env:AUTHORIZATION") if "AUTHORIZATION" in (
                    server.get("env_secrets") or []) else None
                if token:
                    headers["Authorization"] = f"Bearer {token}"
                transport: Any = HttpTransport(server["url"], client, headers)
                sandboxed = False
            else:
                work = self.data_dir / "external" / sid / "work"
                work.mkdir(parents=True, exist_ok=True)  # effect-ok: JARVIS data folder (server work dir)
                prefix = self.sandbox() if server.get("network") == "none" else None
                sandboxed = prefix is not None
                argv = self._argv(sid, server)
                log_path = self.data_dir / "external" / sid / "stderr.log"
                if log_path.exists() and log_path.stat().st_size > 1_000_000:
                    log_path.unlink()  # effect-ok: JARVIS's own server log, rotated
                transport = StdioTransport([*(prefix or []), *argv], cwd=work, env=self._env(sid, server, sandboxed),
                                           stderr_path=log_path)
            session = McpSession(transport, timeout_s=float(server.get("timeout_s") or 60))
            try:
                session.initialize()
            except McpError as exc:
                session.transport.kill()
                self.last_error[sid] = f"{exc.code}: {exc.detail}"
                self._audit("external_server_start", "error", sid, error_code=exc.code)
                raise ExternalError(exc.code, exc.detail) from None
            self.sessions[sid] = session
            self.sandboxed[sid] = sandboxed
            self.last_error.pop(sid, None)
            self._audit("external_server_start", "ok", sid)
            return session

    def _make_room(self) -> None:
        running = [(s.last_used, sid) for sid, s in self.sessions.items() if s.alive()]
        limit = max(1, int(self.capacity()))
        for _, sid in sorted(running)[: max(0, len(running) - limit + 1)]:
            if not self._busy.get(sid):
                self.stop(sid)

    def _drop(self, sid: str, error: str | None = None) -> None:
        session = self.sessions.pop(sid, None)
        if session is not None:
            session.transport.kill()
        if error:
            self.last_error[sid] = error

    def stop(self, sid: str) -> bool:
        with self._lock:
            session = self.sessions.pop(sid, None)
        if session is None:
            return False
        session.close()
        return True

    def stop_all(self, reason: str = "stopped") -> int:
        stopped = 0
        for sid in list(self.sessions):
            stopped += self.stop(sid)
        if stopped:
            log.info("stopped %d MCP server(s): %s", stopped, reason)
        return stopped

    def emergency_stop(self) -> None:
        """STOP: kill every server process immediately (they start again on the next approved call)."""
        for sid in list(self.sessions):
            session = self.sessions.pop(sid, None)
            if session is not None:
                session.transport.kill()

    def on_mode(self, _mode: str) -> None:
        """Entering Private mode stops every server that may not run there."""
        for sid in list(self.sessions):
            try:
                server = self._server(sid)
            except ExternalError:
                self._drop(sid)
                continue
            ok, _ = self.runnable(server)
            if not ok or (server.get("transport") == "stdio" and not self.sandboxed.get(sid)
                          and self.guard is not None and not self.guard.allows("external_processes")):
                self._drop(sid, "stopped: Private mode")

    def stop_idle(self, idle_s: float) -> bool:
        stopped = False
        now = time.monotonic()
        for sid, session in list(self.sessions.items()):
            if not self._busy.get(sid) and now - session.last_used > idle_s:
                stopped |= self.stop(sid)
        return stopped

    # ------------------------------------------------------------------ calls (from the external_tool tool)
    def tool_info(self, sid: str, tool: str) -> dict[str, Any]:
        server = self._server(sid)
        found = (server.get("discovered") or {}).get(tool)
        review = (server.get("tools") or {}).get(tool) or {}
        if found is None:
            raise ExternalError("unknown_tool", f"{sid} has no tool {tool!r}")
        if not review.get("approved"):
            raise ExternalError("not_approved", "the owner has not approved this tool")
        if review.get("hash") != found["hash"]:
            raise ExternalError("changed_since_approval", "the tool changed after approval; review it again")
        return {"server": server, "tool": found, "review": review}

    def call(self, sid: str, tool: str, arguments: dict[str, Any], *,
             cancel_check: Callable[[], bool] | None = None) -> dict[str, Any]:
        info = self.tool_info(sid, tool)
        if not info["server"].get("enabled"):
            raise ExternalError("disabled", "the owner has not switched this server on")
        if len(json.dumps(arguments, default=str)) > MAX_ARGS_BYTES:
            raise ExternalError("invalid_arguments", "arguments above 64 KB")
        check_arguments(info["tool"]["schema"], arguments)
        session = self._session(sid)
        try:
            session.drain()
        except McpError as exc:
            self._drop(sid, f"{exc.code}: {exc.detail}")
            session = self._session(sid)
        if session.tools_changed:  # the server announced new/changed tools: re-check before calling
            try:
                self._record_tools(sid, session.list_tools(), session)
            except McpError as exc:
                self._drop(sid, f"{exc.code}: {exc.detail}")
                raise ExternalError(exc.code, exc.detail) from None
            info = self.tool_info(sid, tool)
        self._busy[sid] = self._busy.get(sid, 0) + 1
        try:
            result = session.call_tool(tool, arguments, timeout_s=float(info["server"].get("timeout_s") or 60),
                                       cancel_check=cancel_check)
        except McpError as exc:
            if exc.code in ("timeout", "cancelled", "server_exited", "protocol_error", "too_large"):
                self._drop(sid, f"{exc.code}: {exc.detail}")
            self._audit("external_tool_call", "error", sid, tool=tool[:60], error_code=exc.code)
            raise ExternalError("tool_failed" if exc.code == "rpc_error" else exc.code, exc.detail) from None
        finally:
            self._busy[sid] -= 1
        self._audit("external_tool_call", "ok", sid, tool=tool[:60])
        return normalize_result(result)

    # ------------------------------------------------------------------ plugins
    @property
    def plugins_dir(self) -> Path:
        return self.data_dir / "plugins"

    def plugins(self) -> list[dict[str, Any]]:
        cfg = self._cfg()
        out = []
        for pid, plugin in sorted(cfg["plugins"].items()):
            server = cfg["servers"].get(f"plugin-{pid}", {})
            out.append({"id": pid, "name": plugin["name"], "version": plugin["version"],
                        "description": plugin.get("description", ""), "runtime": plugin["runtime"],
                        "network": plugin.get("network"), "active": bool(server.get("enabled")),
                        "server": f"plugin-{pid}", "installed_at": plugin.get("installed_at"),
                        "intact": self._intact(pid)})
        return out

    def candidates(self, folder: Path) -> list[dict[str, Any]]:
        """Plugins found in a folder (sub-folders with jarvis-plugin.json, or .zip files). Nothing is run."""
        folder = Path(folder)
        if not folder.is_dir():
            raise ExternalError("not_found", "folder not found")
        found = []
        for entry in sorted(folder.iterdir())[:200]:
            if entry.is_dir() and (entry / PLUGIN_MANIFEST).is_file():
                raw = _read_manifest_text((entry / PLUGIN_MANIFEST).read_bytes())
            elif entry.suffix.lower() == ".zip" and entry.is_file():
                try:
                    with zipfile.ZipFile(entry) as zf:
                        names = [n for n in zf.namelist() if n.rstrip("/").endswith(PLUGIN_MANIFEST)
                                 and n.count("/") <= 1]
                        raw = _read_manifest_text(zf.read(names[0])) if names else {"error": "no manifest"}
                except (zipfile.BadZipFile, OSError, KeyError):
                    raw = {"error": "not a readable zip"}
            else:
                continue
            item: dict[str, Any] = {"source": str(entry)}
            if "error" in raw:
                item.update(valid=False, problem=raw["error"])
            else:
                try:
                    manifest = PluginManifest.model_validate(raw)
                    item.update(valid=True, id=manifest.id, name=manifest.name, version=manifest.version,
                                description=manifest.description, network=manifest.network,
                                installed=manifest.id in self._cfg()["plugins"])
                except ValidationError as exc:
                    item.update(valid=False, problem=str(exc.errors()[0]["msg"])[:200])
            found.append(item)
        return found

    def install_plugin(self, source: Path, *, upgrade: bool = False) -> dict[str, Any]:
        """Copy a plugin into data/plugins/<id> (nothing is started). The owner then activates it and reviews its
        tools. Refuses symlinks, absolute or '..' paths, oversized archives."""
        source = Path(source)
        self.plugins_dir.mkdir(parents=True, exist_ok=True)  # effect-ok: JARVIS data folder
        staging = self.plugins_dir / f".staging-{uuid.uuid4().hex[:8]}"
        try:
            if source.is_dir():
                _copy_tree_safely(source, staging)
            elif source.is_file() and source.suffix.lower() == ".zip":
                _extract_zip_safely(source, staging)
            else:
                raise ExternalError("invalid_plugin", "choose a plugin folder or .zip file")
            root = _plugin_root(staging)
            raw = _read_manifest_text((root / PLUGIN_MANIFEST).read_bytes())
            if "error" in raw:
                raise ExternalError("invalid_plugin", raw["error"])
            try:
                manifest = PluginManifest.model_validate(raw)
            except ValidationError as exc:
                raise ExternalError("invalid_plugin", str(exc.errors()[0]["msg"])[:200]) from None
            entry = (root / manifest.entry).resolve()
            if not entry.is_file() or root.resolve() not in entry.parents:
                raise ExternalError("invalid_plugin", "entry point not found inside the plugin")
            cfg = self._cfg()
            target = self.plugins_dir / manifest.id
            if manifest.id in cfg["plugins"]:
                if not upgrade:
                    raise ExternalError("conflict", f"{manifest.id} is already installed")
                self.stop(f"plugin-{manifest.id}")
                shutil.rmtree(target, ignore_errors=True)  # effect-ok: JARVIS's own plugin folder
            elif target.exists():
                shutil.rmtree(target, ignore_errors=True)  # effect-ok: leftover in JARVIS's own plugin folder
            root.rename(target)
            hashes = _hash_tree(target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)  # effect-ok: JARVIS's own staging folder
        with self._lock:
            cfg = self._cfg()
            cfg["plugins"][manifest.id] = {**manifest.model_dump(by_alias=False), "hashes": hashes,
                                           "installed_at": self.clock()}
            sid = f"plugin-{manifest.id}"
            previous = cfg["servers"].get(sid) or {}
            cfg["servers"][sid] = {
                "id": sid, "name": manifest.name, "transport": "stdio", "command": "", "args": [], "url": "",
                "env_secrets": manifest.env_secrets, "network": "none" if manifest.network == "none" else "allowed",
                "timeout_s": previous.get("timeout_s", 60), "enabled": False, "plugin": manifest.id,
                # an upgrade keeps earlier approvals only for tools whose description/schema did not change
                "tools": previous.get("tools", {}), "discovered": {}, "added_at": self.clock()}
            self._save(cfg)
        self._audit("plugin_installed", "ok", manifest.id)
        return next(p for p in self.plugins() if p["id"] == manifest.id)

    def activate_plugin(self, pid: str) -> dict[str, Any]:
        self._plugin(pid)
        self.update_server(f"plugin-{pid}", enabled=True)
        return next(p for p in self.plugins() if p["id"] == pid)

    def deactivate_plugin(self, pid: str) -> dict[str, Any]:
        self._plugin(pid)
        self.update_server(f"plugin-{pid}", enabled=False)
        return next(p for p in self.plugins() if p["id"] == pid)

    def remove_plugin(self, pid: str) -> None:
        plugin = self._plugin(pid)
        sid = f"plugin-{pid}"
        self.stop(sid)
        with self._lock:
            cfg = self._cfg()
            cfg["plugins"].pop(pid, None)
            cfg["servers"].pop(sid, None)
            self._save(cfg)
        for name in plugin.get("env_secrets") or []:
            self.credentials.delete(f"mcp-{sid}", f"env:{name}")
        target = (self.plugins_dir / pid).resolve()
        if self.plugins_dir.resolve() in target.parents:
            shutil.rmtree(target, ignore_errors=True)  # effect-ok: JARVIS's own plugin folder
        shutil.rmtree(self.data_dir / "external" / sid, ignore_errors=True)  # effect-ok: its JARVIS work folder
        self._audit("plugin_removed", "ok", pid)

    def _plugin(self, pid: str) -> dict[str, Any]:
        plugin = self._cfg()["plugins"].get(pid)
        if plugin is None:
            raise ExternalError("not_found", f"no plugin {pid!r}")
        return plugin

    def _intact(self, pid: str) -> bool:
        plugin = self._cfg()["plugins"].get(pid)
        root = self.plugins_dir / pid
        return plugin is not None and root.is_dir() and _hash_tree(root) == plugin.get("hashes")

    def _verify_plugin(self, pid: str) -> None:
        if not self._intact(pid):
            self._update(f"plugin-{pid}", lambda s: s.update(enabled=False))
            self._audit("plugin_modified", "blocked", pid)
            raise ExternalError("plugin_modified", "the plugin's files changed after installation; it was "
                                                   "switched off - reinstall it")


# ---------------------------------------------------------------------------------------------- helpers
def normalize_result(result: dict[str, Any]) -> dict[str, Any]:
    parts = []
    for item in result.get("content") or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text":
            parts.append(str(item.get("text", "")))
        elif kind in ("image", "audio"):
            size = len(str(item.get("data", ""))) * 3 // 4
            parts.append(f"[{item.get('mimeType', kind)} content, about {size} bytes, not shown]")
        elif kind == "resource":
            res = item.get("resource") or {}
            parts.append(str(res.get("text")) if res.get("text") else f"[resource {str(res.get('uri', ''))[:200]}]")
        elif kind == "resource_link":
            parts.append(f"[link {str(item.get('name', ''))[:100]}: {str(item.get('uri', ''))[:300]}]")
    text = "\n".join(parts)
    if result.get("isError"):
        raise ExternalError("tool_failed", text[:500] or "the tool reported an error")
    out: dict[str, Any] = {"text": text[:60000], "truncated": len(text) > 60000}
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        blob = json.dumps(structured, ensure_ascii=False, default=str)
        out["structured"] = structured if len(blob) <= 30000 else {"note": "structured result above 30 KB omitted"}
    return out


def _read_manifest_text(data: bytes) -> dict[str, Any]:
    if len(data) > 64 * 1024:
        return {"error": "manifest too large"}
    try:
        raw = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {"error": "manifest is not valid JSON"}
    return raw if isinstance(raw, dict) else {"error": "manifest must be an object"}


def _copy_tree_safely(source: Path, target: Path) -> None:
    count, total = 0, 0
    for path in source.rglob("*"):
        if path.is_symlink():
            raise ExternalError("invalid_plugin", "plugins must not contain links")
        if path.is_file():
            count += 1
            total += path.stat().st_size
        if count > PLUGIN_MAX_FILES or total > PLUGIN_MAX_BYTES:
            raise ExternalError("invalid_plugin", "plugin too large")
    shutil.copytree(source, target, symlinks=True,  # effect-ok: into JARVIS plugin staging
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))


def _extract_zip_safely(source: Path, target: Path) -> None:
    target.mkdir(parents=True)  # effect-ok: JARVIS plugin staging folder
    base = target.resolve()
    with zipfile.ZipFile(source) as zf:
        infos = zf.infolist()
        if len(infos) > PLUGIN_MAX_FILES or sum(i.file_size for i in infos) > PLUGIN_MAX_BYTES:
            raise ExternalError("invalid_plugin", "plugin too large")
        for info in infos:
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/") or re.match(r"^[A-Za-z]:", name):
                raise ExternalError("invalid_plugin", "archive paths must stay inside the plugin")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ExternalError("invalid_plugin", "plugins must not contain links")
            dest = (base / name).resolve()
            if base not in dest.parents and dest != base:
                raise ExternalError("invalid_plugin", "archive paths must stay inside the plugin")
            if name.endswith("/"):
                dest.mkdir(parents=True, exist_ok=True)  # effect-ok: JARVIS plugin staging folder
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)  # effect-ok: JARVIS plugin staging folder
            with zf.open(info) as src, open(dest, "wb") as out:  # effect-ok: JARVIS's own plugin staging folder
                shutil.copyfileobj(src, out, 1024 * 1024)


def _plugin_root(staging: Path) -> Path:
    if (staging / PLUGIN_MANIFEST).is_file():
        return staging
    subdirs = [p for p in staging.iterdir() if p.is_dir()]
    if len(subdirs) == 1 and (subdirs[0] / PLUGIN_MANIFEST).is_file():
        return subdirs[0]
    raise ExternalError("invalid_plugin", f"{PLUGIN_MANIFEST} not found")


def _hash_tree(root: Path) -> dict[str, str]:
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            out[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out
