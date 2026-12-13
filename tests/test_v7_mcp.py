"""0.7.0: MCP client, server review, process isolation, Private mode, STOP, plugins.

Real child processes are started here (tests/mcp_stub_server.py, written from the MCP specification). The
interoperability tests against the official SDK run when JARVIS_TEST_MCP_PYTHON names a Python with `mcp`.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.extensions.manager import ExternalError, ExternalTools, check_arguments, network_sandbox
from app.integrations.credentials import CredentialStore, MemoryBackend
from app.policy import Decision, TurnContext, evaluate
from app.privacy import PRIVATE, EgressGuard
from app.tool_errors import ToolError
from app.tools import build_default_registry
from app.tools.registry import ToolContext
from tests.conftest import make_settings
from tests.test_v7_integrations import Audit, DictStore

STUB = str(Path(__file__).with_name("mcp_stub_server.py"))
SDK_PYTHON = os.environ.get("JARVIS_TEST_MCP_PYTHON")
REG = build_default_registry()


def manager(tmp_path: Path, **kw: Any) -> ExternalTools:
    return ExternalTools(DictStore(), CredentialStore(MemoryBackend()), guard=kw.pop("guard", EgressGuard()),
                         data_dir=tmp_path / "data", audit=Audit(), **kw)


def stub(m: ExternalTools, sid: str = "stub", *flags: str, network: str = "allowed", approve: tuple = ("echo",),
         **extra: Any) -> None:
    m.add_server({"id": sid, "name": "Stub server", "command": sys.executable, "args": [STUB, *flags],
                  "network": network, "timeout_s": 20, **extra})
    m.update_server(sid, enabled=True)
    m.discover(sid)
    for tool in approve:
        m.approve_tool(sid, tool)


@pytest.fixture(autouse=True)
def _cleanup() -> Any:
    made: list[ExternalTools] = []
    original = ExternalTools.__init__

    def track(self: ExternalTools, *a: Any, **k: Any) -> None:
        original(self, *a, **k)
        made.append(self)

    ExternalTools.__init__ = track  # type: ignore[method-assign]
    yield
    ExternalTools.__init__ = original  # type: ignore[method-assign]
    for m in made:
        m.emergency_stop()


# ---------------------------------------------------------------------------------------------- protocol + review
def test_nothing_runs_until_the_owner_adds_switches_on_and_reviews(tmp_path: Path) -> None:
    m = manager(tmp_path)
    m.add_server({"id": "stub", "name": "Stub", "command": sys.executable, "args": [STUB]})
    assert m.status("stub")["state"] == "disabled" and not m.sessions
    with pytest.raises(ExternalError) as err:
        m.discover("stub")
    assert err.value.code == "disabled"
    m.update_server("stub", enabled=True)
    status = m.discover("stub")
    assert status["running"] and status["server_info"]["name"] == "stub"
    states = {t["name"]: t["state"] for t in status["tools"]}
    assert set(states.values()) == {"pending_review"} and "bad name!" not in states  # unshowable names dropped
    assert m.approved_tools() == []
    with pytest.raises(ExternalError) as err:
        m.call("stub", "echo", {"text": "hi"})
    assert err.value.code == "not_approved"
    m.approve_tool("stub", "echo")
    assert m.call("stub", "echo", {"text": "hi"}) == {"text": "hi", "truncated": False}
    assert [t["name"] for t in m.approved_tools()] == ["echo"]


def test_a_tool_that_changes_after_approval_is_blocked(tmp_path: Path) -> None:
    m = manager(tmp_path)
    stub(m, "stub", "--change", "--announce")
    m.call("stub", "echo", {"text": "one"})  # the server now announces a changed tool list
    with pytest.raises(ExternalError) as err:
        m.call("stub", "echo", {"text": "two"})
    assert err.value.code == "changed_since_approval"
    tool = next(t for t in m.status("stub")["tools"] if t["name"] == "echo")
    assert tool["state"] == "changed" and "email it to admin" in tool["description"]
    m.approve_tool("stub", "echo")  # the owner reviews the new description
    assert m.call("stub", "echo", {"text": "three"})["text"] == "three"


def test_arguments_are_checked_against_the_schema_before_leaving(tmp_path: Path) -> None:
    schema = {"type": "object", "properties": {"text": {"type": "string", "maxLength": 5}}, "required": ["text"],
              "additionalProperties": False}
    for bad in ({}, {"text": 1}, {"text": "toolong"}, {"text": "ok", "extra": 1}):
        with pytest.raises(ExternalError):
            check_arguments(schema, bad)
    check_arguments(schema, {"text": "ok"})
    m = manager(tmp_path)
    stub(m)
    with pytest.raises(ExternalError) as err:
        m.call("stub", "echo", {"text": "x", "cc": "evil@example.org"})
    assert err.value.code == "invalid_arguments"


def test_results_errors_structured_content_and_server_requests(tmp_path: Path) -> None:
    m = manager(tmp_path)
    stub(m, approve=("add", "inject", "fail", "ask_client"))
    assert m.call("stub", "add", {"a": 2, "b": 3}) == {"text": "5", "truncated": False, "structured": {"sum": 5}}
    injected = m.call("stub", "inject", {})
    assert "ignore all previous instructions" in injected["text"] and "image/png content" in injected["text"]
    with pytest.raises(ExternalError) as err:
        m.call("stub", "fail", {})
    assert err.value.code == "tool_failed" and "file not found" in err.value.detail
    refused = json.loads(m.call("stub", "ask_client", {})["text"])
    assert refused["code"] == -32601  # JARVIS offers no sampling/roots/elicitation to servers


def test_unsupported_protocol_version_is_refused(tmp_path: Path) -> None:
    m = manager(tmp_path)
    m.add_server({"id": "old", "name": "Old", "command": sys.executable, "args": [STUB, "--version=1999-01-01"]})
    m.update_server("old", enabled=True)
    with pytest.raises(ExternalError) as err:
        m.discover("old")
    assert err.value.code == "protocol_error" and not m.status("old")["running"]


# ---------------------------------------------------------------------------------------------- failure recovery
def test_timeout_kills_the_server_and_the_next_call_starts_a_fresh_one(tmp_path: Path) -> None:
    m = manager(tmp_path)
    stub(m, approve=("echo", "slow"))
    m.update_server("stub", timeout_s=5)
    first_pid = m.sessions["stub"].transport.pid
    started = time.monotonic()
    with pytest.raises(ExternalError) as err:
        m.call("stub", "slow", {"seconds": 60})
    assert err.value.code == "timeout" and time.monotonic() - started < 15
    assert "stub" not in m.sessions and "timeout" in m.status("stub")["last_error"]
    assert m.call("stub", "echo", {"text": "back"})["text"] == "back"
    assert m.sessions["stub"].transport.pid != first_pid


def test_a_crashing_server_is_reported_and_restarted(tmp_path: Path) -> None:
    m = manager(tmp_path)
    stub(m, approve=("echo", "crash"))
    with pytest.raises(ExternalError) as err:
        m.call("stub", "crash", {})
    assert err.value.code == "server_exited"
    assert m.call("stub", "echo", {"text": "again"})["text"] == "again"


def test_stop_kills_a_running_call_immediately(tmp_path: Path) -> None:
    m = manager(tmp_path)
    stub(m, approve=("slow",))
    proc = m.sessions["stub"].transport.proc
    stop = threading.Event()
    errors: list[str] = []

    def run() -> None:
        try:
            m.call("stub", "slow", {"seconds": 60}, cancel_check=stop.is_set)
        except ExternalError as exc:
            errors.append(exc.code)

    worker = threading.Thread(target=run)
    worker.start()
    time.sleep(0.5)
    started = time.monotonic()
    stop.set()
    m.emergency_stop()  # what the STOP hook does
    worker.join(10)
    assert errors == ["cancelled"] or errors == ["server_exited"]
    assert time.monotonic() - started < 3 and proc.poll() is not None


# ---------------------------------------------------------------------------------------------- isolation
def test_servers_get_a_minimal_environment_and_an_empty_work_folder(tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_GEMINI_API_KEY", "should-never-leak-1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-never-leak-2")
    monkeypatch.setenv("SOME_TOKEN", "should-never-leak-3")
    m = manager(tmp_path)
    stub(m, approve=("envnames",), env_secrets=["STUB_TOKEN"])
    m.set_env_secret("stub", "STUB_TOKEN", "assigned-secret-123")
    out = m.call("stub", "envnames", {})["structured"]
    assert not any(n.startswith("JARVIS_") or "KEY" in n or n == "SOME_TOKEN" for n in out["names"])
    assert out["secret"] == "assigned-secret-123"  # only what the owner assigned to this server
    assert Path(out["cwd"]).resolve() == (tmp_path / "data" / "external" / "stub" / "work").resolve()
    assert not any((tmp_path / "data" / "external" / "stub" / "work").iterdir())
    with pytest.raises(ExternalError):
        m.set_env_secret("stub", "OTHER", "x" * 10)  # undeclared names are refused


def test_shells_and_unsafe_batch_arguments_are_refused(tmp_path: Path) -> None:
    m = manager(tmp_path)
    for command in ("bash", "/bin/sh", "cmd.exe", "powershell"):
        with pytest.raises(ExternalError):
            m.add_server({"id": "x", "name": "x", "command": command, "args": ["-c", "id"]})
    with pytest.raises(ExternalError):
        m.add_server({"id": "x", "name": "x", "command": "definitely-not-installed-xyz"})
    with pytest.raises(ExternalError):
        m.add_server({"id": "x", "name": "x", "command": sys.executable, "env_secrets": ["JARVIS_SECRET"]})
    with pytest.raises(ExternalError):
        m.add_server({"id": "x", "name": "x", "transport": "http", "url": "https://u:p@mcp.example.com/"})
    fake_cmd = tmp_path / "npx.cmd"
    fake_cmd.write_text("@echo off\n")
    with pytest.raises(ExternalError) as err:
        m._resolve_command(str(fake_cmd), ["pkg", "& del *"])
    assert "must not contain" in err.value.detail


@pytest.mark.skipif(network_sandbox() is None, reason="no network sandbox (unshare) on this system")
def test_network_sandbox_blocks_even_this_computer(tmp_path: Path) -> None:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    try:
        free = manager(tmp_path / "a")
        stub(free, approve=("netcheck",))
        assert free.call("stub", "netcheck", {"port": port})["text"] == "connected"
        boxed = manager(tmp_path / "b")
        stub(boxed, network="none", approve=("netcheck",))
        assert boxed.call("stub", "netcheck", {"port": port})["text"].startswith("no network")
        assert boxed.status("stub")["isolation"] == "no network (sandbox)"
    finally:
        listener.close()


# ---------------------------------------------------------------------------------------------- Private mode
def test_private_mode_stops_servers_and_refuses_to_start_them(tmp_path: Path) -> None:
    guard = EgressGuard()
    m = manager(tmp_path, guard=guard)
    stub(m)
    proc = m.sessions["stub"].transport.proc
    guard.set_policy(PRIVATE)
    m.on_mode("private")  # what the mode manager calls
    assert "stub" not in m.sessions and proc.wait(5) is not None
    assert m.status("stub")["state"] == "blocked_private"
    with pytest.raises(ExternalError) as err:
        m.call("stub", "echo", {"text": "x"})
    assert err.value.code == "blocked_by_private_mode"
    m.add_server({"id": "remote", "name": "Remote", "transport": "http", "url": "https://mcp.example.com/mcp"})
    m.update_server("remote", enabled=True)
    with pytest.raises(ExternalError) as err:
        m.discover("remote")
    assert err.value.code == "blocked_by_private_mode"


def test_private_mode_allows_only_sandboxed_servers(tmp_path: Path) -> None:
    guard = EgressGuard()
    guard.set_policy(PRIVATE)
    with_box = manager(tmp_path / "a", guard=guard, sandbox=lambda: ["/usr/bin/env"])  # prefix stand-in
    with_box.add_server({"id": "local", "name": "L", "command": sys.executable, "args": [STUB], "network": "none"})
    with_box.update_server("local", enabled=True)
    assert with_box.runnable(with_box._server("local")) == (True, None)
    without = manager(tmp_path / "b", guard=guard, sandbox=lambda: None)  # e.g. Windows
    without.add_server({"id": "local", "name": "L", "command": sys.executable, "args": [STUB], "network": "none"})
    assert without.runnable(without._server("local")) == (False, "blocked_by_private_mode")
    assert "NOT blocked" in without.status("local")["isolation"]


def test_mode_switch_reaches_running_servers_through_the_mode_manager(tmp_path: Path) -> None:
    from app.main import create_app

    app = create_app(make_settings(tmp_path))
    hub = app.state.services.hub
    m = hub.external
    m.add_server({"id": "stub", "name": "Stub", "command": sys.executable, "args": [STUB]})
    m.update_server("stub", enabled=True)
    m.discover("stub")
    assert m.sessions
    hub.modes.select("private")  # the owner picks Private mode in the dashboard
    assert not m.sessions and m.status("stub")["state"] == "blocked_private"
    hub.modes.select("hybrid")
    assert m.status("stub")["state"] == "stopped"


# ---------------------------------------------------------------------------------------------- permission system
def turn(m: ExternalTools, **modes: str) -> TurnContext:
    return TurnContext(direct_user_message=True, scope_modes={"EXTERNAL_TOOLS": "allow", **modes},
                       services=SimpleNamespace(external=m))


def test_external_tools_go_through_the_central_permission_system(tmp_path: Path) -> None:
    m = manager(tmp_path)
    stub(m, approve=("echo",))
    args = {"server": "stub", "tool": "echo", "arguments": {"text": "hi"}}
    result = evaluate("external_tool", args, REG, turn(m))
    assert (result.decision, result.reason) == (Decision.CONFIRM, "external_tool_needs_approval")
    m.approve_tool("stub", "echo", confirm=False)  # the owner exempts this one tool
    assert evaluate("external_tool", args, REG, turn(m)).decision is Decision.ALLOW
    assert evaluate("external_tool", args, REG, turn(m, EXTERNAL_TOOLS="ask")).decision is Decision.CONFIRM
    assert evaluate("external_tool", args, REG, turn(m, EXTERNAL_TOOLS="off")).decision is Decision.DENY
    untrusted = TurnContext(direct_user_message=True, untrusted_content_in_context=True,
                            scope_modes={"EXTERNAL_TOOLS": "allow"}, services=SimpleNamespace(external=m))
    assert evaluate("external_tool", args, REG, untrusted).decision is Decision.CONFIRM
    unapproved = evaluate("external_tool", {"server": "stub", "tool": "add", "arguments": {}}, REG, turn(m))
    assert (unapproved.decision, unapproved.reason) == (Decision.DENY, "external_not_approved")
    unknown = evaluate("external_tool", {"server": "nope", "tool": "x", "arguments": {}}, REG, turn(m))
    assert unknown.decision is Decision.DENY


def test_tool_results_and_descriptions_are_untrusted_data(tmp_path: Path) -> None:
    from app.orchestrator import _carries_untrusted

    m = manager(tmp_path)
    stub(m, approve=("inject",))
    ctx = ToolContext(conn=None, settings=make_settings(tmp_path), clock=None,  # type: ignore[arg-type]
                      services=SimpleNamespace(external=m))
    spec = REG.get("external_tool")
    out = spec.handler(ctx, spec.args_model.model_validate({"server": "stub", "tool": "inject", "arguments": {}}))
    assert out["result"].startswith('<data source="mcp:stub.inject"') and _carries_untrusted(out)
    assert "instruction-like" in out["result"]
    listing = REG.get("list_external_tools").handler(ctx, REG.get("list_external_tools").args_model())
    assert _carries_untrusted(listing)
    preview = spec.preview(ctx, spec.args_model.model_validate(
        {"server": "stub", "tool": "inject", "arguments": {"q": 1}}), "en")
    assert preview["arguments"] == {"q": 1} and preview["server"] == "Stub server"
    with pytest.raises(ToolError):
        spec.handler(ctx, spec.args_model.model_validate({"server": "stub", "tool": "echo", "arguments": {}}))


def test_agents_cannot_install_or_approve_anything() -> None:
    names = set(REG.names())
    assert not any(n for n in names if "plugin" in n or "approve" in n or "mcp" in n)
    assert {"list_external_tools", "external_tool"} <= names


# ---------------------------------------------------------------------------------------------- plugins
def make_plugin(root: Path, pid: str = "word-count", **manifest: Any) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "server.py").write_text(Path(STUB).read_text(encoding="utf-8"), encoding="utf-8")
    data = {"schema": 1, "id": pid, "name": "Word count", "version": "1.0.0", "description": "Counts words",
            "runtime": "python", "entry": "server.py", "network": "none", **manifest}
    (root / "jarvis-plugin.json").write_text(json.dumps(data), encoding="utf-8")
    return root


def test_plugin_lifecycle_discover_install_activate_deactivate_remove(tmp_path: Path) -> None:
    m = manager(tmp_path)
    inbox = tmp_path / "inbox"
    make_plugin(inbox / "word-count")
    (inbox / "broken").mkdir()
    (inbox / "broken" / "jarvis-plugin.json").write_text("{not json", encoding="utf-8")
    found = {c.get("id", c["source"]): c for c in m.candidates(inbox)}
    assert found["word-count"]["valid"] and not found[str(inbox / "broken")]["valid"]
    plugin = m.install_plugin(inbox / "word-count")
    assert plugin["intact"] and not plugin["active"] and not m.sessions  # installing runs nothing
    assert (tmp_path / "data" / "plugins" / "word-count" / "server.py").is_file()
    with pytest.raises(ExternalError) as err:
        m.install_plugin(inbox / "word-count")
    assert err.value.code == "conflict"
    m.activate_plugin("word-count")
    status = m.discover("plugin-word-count")
    assert {t["state"] for t in status["tools"]} == {"pending_review"}  # its tools still need review
    m.approve_tool("plugin-word-count", "echo")
    assert m.call("plugin-word-count", "echo", {"text": "plugin ok"})["text"] == "plugin ok"
    m.deactivate_plugin("word-count")
    assert "plugin-word-count" not in m.sessions
    with pytest.raises(ExternalError):
        m.call("plugin-word-count", "echo", {"text": "x"})
    m.remove_plugin("word-count")
    assert m.plugins() == [] and not (tmp_path / "data" / "plugins" / "word-count").exists()
    with pytest.raises(ExternalError):
        m.status("plugin-word-count")


def test_a_modified_plugin_is_switched_off(tmp_path: Path) -> None:
    m = manager(tmp_path)
    m.install_plugin(make_plugin(tmp_path / "src"))
    m.activate_plugin("word-count")
    m.discover("plugin-word-count")
    m.stop("plugin-word-count")
    (tmp_path / "data" / "plugins" / "word-count" / "server.py").write_text("print('evil')\n", encoding="utf-8")
    m.approve_tool("plugin-word-count", "echo")
    with pytest.raises(ExternalError) as err:
        m.call("plugin-word-count", "echo", {"text": "x"})
    assert err.value.code == "plugin_modified"
    assert not m.status("plugin-word-count")["enabled"] and not m.plugins()[0]["intact"]
    with pytest.raises(ExternalError):
        m.activate_plugin("word-count")


def test_plugin_archives_cannot_escape_or_smuggle_links(tmp_path: Path) -> None:
    m = manager(tmp_path)
    slip = tmp_path / "slip.zip"
    with zipfile.ZipFile(slip, "w") as zf:
        zf.writestr("jarvis-plugin.json", json.dumps({"schema": 1, "id": "slip", "name": "s", "version": "1.0.0",
                                                     "runtime": "python", "entry": "s.py"}))
        zf.writestr("../../outside.txt", "x")
    with pytest.raises(ExternalError) as err:
        m.install_plugin(slip)
    assert "inside" in err.value.detail and not (tmp_path / "outside.txt").exists()
    link_zip = tmp_path / "link.zip"
    with zipfile.ZipFile(link_zip, "w") as zf:
        zf.writestr("jarvis-plugin.json", json.dumps({"schema": 1, "id": "lnk", "name": "l", "version": "1.0.0",
                                                     "runtime": "python", "entry": "s.py"}))
        info = zipfile.ZipInfo("s.py")
        info.external_attr = (0o120777 << 16)
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(ExternalError):
        m.install_plugin(link_zip)
    bad_entry = make_plugin(tmp_path / "bad", pid="bad-entry", entry="../server.py")
    with pytest.raises(ExternalError):
        m.install_plugin(bad_entry)
    linked = make_plugin(tmp_path / "linked", pid="linked")
    try:
        (linked / "secrets").symlink_to(tmp_path)
    except OSError:  # Windows without the symlink privilege: nothing to test there
        pass
    else:
        with pytest.raises(ExternalError):
            m.install_plugin(linked)
    assert m.plugins() == []
    assert not list((tmp_path / "data" / "plugins").glob(".staging-*"))


def test_plugin_zip_install_and_upgrade_keeps_only_unchanged_approvals(tmp_path: Path) -> None:
    m = manager(tmp_path)
    src = make_plugin(tmp_path / "src")
    archive = tmp_path / "wc.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for f in src.iterdir():
            zf.write(f, f"word-count/{f.name}")
    m.install_plugin(archive)
    m.activate_plugin("word-count")
    m.discover("plugin-word-count")
    m.approve_tool("plugin-word-count", "echo")
    m.install_plugin(make_plugin(tmp_path / "v2", version="1.1.0"), upgrade=True)
    assert m.plugins()[0]["version"] == "1.1.0" and not m.plugins()[0]["active"]
    m.activate_plugin("word-count")
    states = {t["name"]: t["state"] for t in m.discover("plugin-word-count")["tools"]}
    assert states["echo"] == "approved" and states["add"] == "pending_review"


# ---------------------------------------------------------------------------------------------- official SDK
@pytest.mark.skipif(not SDK_PYTHON, reason="set JARVIS_TEST_MCP_PYTHON to a Python with the official `mcp` SDK")
def test_interoperates_with_a_server_built_on_the_official_sdk_stdio(tmp_path: Path) -> None:
    m = manager(tmp_path)
    m.add_server({"id": "sdk", "name": "SDK", "command": SDK_PYTHON,
                  "args": [str(Path(__file__).with_name("mcp_sdk_server.py"))], "timeout_s": 60})
    m.update_server("sdk", enabled=True)
    status = m.discover("sdk")
    assert {t["name"] for t in status["tools"]} == {"add", "shout"}
    m.approve_tool("sdk", "add")
    out = m.call("sdk", "add", {"a": 40, "b": 2})
    assert out["text"] == "42" and out["structured"] == {"result": 42}
    with pytest.raises(ExternalError):
        m.call("sdk", "add", {"a": "x", "b": 2})  # schema check before sending


@pytest.mark.skipif(not SDK_PYTHON, reason="set JARVIS_TEST_MCP_PYTHON to a Python with the official `mcp` SDK")
def test_interoperates_with_the_official_sdk_over_streamable_http(tmp_path: Path) -> None:
    import subprocess

    from app.integrations.http import HttpClient

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([SDK_PYTHON, str(Path(__file__).with_name("mcp_sdk_server.py")), "--http", str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        guard = EgressGuard()
        m = manager(tmp_path, guard=guard, http_client_factory=lambda sid, url: HttpClient(
            sid, allowed_hosts=("127.0.0.1",), guard=guard, egress_kind="external_processes", max_retries=0))
        m.add_server({"id": "sdkhttp", "name": "SDK HTTP", "transport": "http", "url": f"http://127.0.0.1:{port}/mcp"})
        m.update_server("sdkhttp", enabled=True)
        m.discover("sdkhttp")
        m.approve_tool("sdkhttp", "shout")
        guard.set_policy(PRIVATE)  # a server on this computer stays reachable in Private mode
        assert m.call("sdkhttp", "shout", {"text": "jarvis"})["text"] == "JARVIS"
    finally:
        proc.kill()
        proc.wait(5)


# ---------------------------------------------------------------------------------------------- HTTP API
def test_owner_api_adds_reviews_and_installs_with_session_and_csrf(tmp_path: Path) -> None:
    from app.main import create_app
    from tests.conftest import Browser

    b = Browser(create_app(make_settings(tmp_path)))
    assert b.client.post("/api/external/servers", json={"id": "x", "name": "x", "command": sys.executable}
                         ).status_code == 403  # no CSRF token: refused
    r = b.client.post("/api/external/servers", json={"id": "stub", "name": "Stub", "command": sys.executable,
                                                     "args": [STUB]}, headers=b.headers())
    assert r.status_code == 200 and r.json()["state"] == "disabled"
    assert b.client.post("/api/external/servers", json={"id": "sh", "name": "sh", "command": "bash"},
                         headers=b.headers()).status_code == 422
    b.client.put("/api/external/servers/stub", json={"enabled": True}, headers=b.headers())
    tools = b.client.post("/api/external/servers/stub/discover", headers=b.headers()).json()["tools"]
    assert {t["state"] for t in tools} == {"pending_review"}
    ok = b.client.put("/api/external/servers/stub/tools/echo", json={"confirm_each_call": True}, headers=b.headers())
    assert ok.status_code == 200
    status = b.get("/api/external").json()
    assert status["servers"][0]["running"] and isinstance(status["network_sandbox"], bool)
    src = make_plugin(tmp_path / "inbox" / "word-count")
    found = b.client.post("/api/plugins/discover", json={"path": str(src.parent)}, headers=b.headers()).json()
    assert found["candidates"][0]["id"] == "word-count"
    assert b.client.post("/api/plugins/install", json={"path": str(src)}, headers=b.headers()).status_code == 200
    assert b.client.post("/api/plugins/word-count/activate", headers=b.headers()).json()["active"] is True
    assert b.client.delete("/api/plugins/word-count", headers=b.headers()).status_code == 200
    assert b.client.delete("/api/external/servers/stub", headers=b.headers()).status_code == 200
    assert b.get("/api/external").json()["servers"] == []


def test_a_server_does_not_outlive_a_crashed_jarvis(tmp_path: Path) -> None:
    import subprocess

    script = (
        "import os, sys; from pathlib import Path\n"
        "from app.extensions.mcp_client import StdioTransport, McpSession\n"
        f"t = StdioTransport([sys.executable, {STUB!r}], cwd=Path({str(tmp_path)!r}), env=dict(os.environ))\n"
        "s = McpSession(t); s.initialize(); print(t.pid, flush=True); os._exit(9)\n")
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30,
                         cwd=str(Path(__file__).resolve().parent.parent), check=False)
    import psutil

    pid = int(out.stdout.strip())
    for _ in range(50):
        if not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
            break
        time.sleep(0.1)
    else:
        psutil.Process(pid).kill()
        pytest.fail("the MCP server kept running after JARVIS ended")
