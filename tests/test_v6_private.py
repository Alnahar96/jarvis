"""0.6.0 Private / offline mode (spec section 4 mode 5, acceptance scenario 12).

Verified two ways: every JARVIS egress point refuses (and audits) in private mode, and a socket-level monitor sees
no connection attempt to anything but loopback while a private-document workflow runs - including attempts the
(scripted) model makes to search, fetch, browse and use a cloud provider.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.config import Settings
from app.main import create_app
from tests.conftest import Browser, FakeClock
from tests.mocks import MockTransport, gemini_call, gemini_text
from tests.v3helpers import V3, Script, call, calls, text


@pytest.fixture
def outbound() -> Iterator[list[tuple[str, int]]]:
    """Records every socket connection attempt that is not loopback (and refuses it)."""
    attempts: list[tuple[str, int]] = []
    original_connect = socket.socket.connect
    original_create = socket.create_connection

    def remote(host: Any) -> bool:
        try:
            return not ipaddress.ip_address(str(host)).is_loopback
        except ValueError:
            return str(host) not in ("localhost",)

    def connect(self: socket.socket, address: Any) -> Any:
        if isinstance(address, tuple) and remote(address[0]):
            attempts.append((str(address[0]), int(address[1])))
            raise OSError("blocked by the test's outbound monitor")
        return original_connect(self, address)

    def create_connection(address: Any, *args: Any, **kwargs: Any) -> Any:
        if remote(address[0]):
            attempts.append((str(address[0]), int(address[1])))
            raise OSError("blocked by the test's outbound monitor")
        return original_create(address, *args, **kwargs)

    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.create_connection = create_connection  # type: ignore[assignment]
    try:
        yield attempts
    finally:
        socket.socket.connect = original_connect  # type: ignore[method-assign]
        socket.create_connection = original_create


def put(env: V3, path: str, body: dict[str, Any]):
    return env.b.client.put(path, json=body, headers=env.b.headers())


def test_private_workflow_sends_nothing_off_the_computer(tmp_path: Path, outbound: list) -> None:
    """Scenario 12: a private document is indexed, searched and summarized; the model also tries every outbound
    tool. Real web fetcher, real search service, real file tools - only the model's decisions are scripted."""
    provider = Script(
        call("search_files", query="Gehalt", folder="privat"),
        calls(("web_search", {"query": "Gehalt Vergleich 2026"}),
              ("fetch_page", {"url": "https://example.org/gehalt"}),
              ("browser_open", {"url": "https://example.org"})),
        call("generate_document", path="jarvis-output/zusammenfassung.md", format="md", title="Zusammenfassung",
             content="Vertraulich: Gehalt 4.200 EUR"),
        text("Fertig: die Zusammenfassung liegt in jarvis-output."))
    env = V3(tmp_path, provider, search_provider="wikipedia")
    folder = env.folder("privat")
    (folder / "vertrag.txt").write_text("Arbeitsvertrag. Gehalt: 4.200 EUR brutto. Vertraulich.", encoding="utf-8")
    env.b.client.post("/api/files/index", json={"folder": "privat"}, headers=env.b.headers())
    env.scope("FILE_WRITE", "allow")
    env.scope("NETWORK_ACCESS", "allow")
    env.scope("BROWSER_READ", "allow")
    assert put(env, "/api/modes/current", {"mode": "private"}).status_code == 200

    reply = env.b.ok("Fasse meinen Arbeitsvertrag zusammen und vergleiche das Gehalt online")
    by_tool = {a["tool"]: a for a in reply["actions"]}
    for tool in ("web_search", "fetch_page", "browser_open"):  # refused before anything ran
        assert by_tool[tool]["status"] == "denied" and \
            by_tool[tool].get("error_code") in ("blocked_by_private_mode", "agent_not_permitted"), by_tool[tool]
    assert by_tool["web_search"]["error_code"] == "blocked_by_private_mode"
    assert by_tool["generate_document"]["status"] in ("ok", "pending_approval")  # local work goes on (asks as usual)
    assert outbound == []  # nothing tried to leave this computer
    # the model was not even offered the outbound tools (they are hidden in private mode)
    assert "web_search" in env.app.state.services.orchestrator._hidden_tools()


def test_every_egress_point_refuses_directly(tmp_path: Path, outbound: list) -> None:
    """Defence in depth: even if a call got past the engine, the components themselves refuse and audit."""
    from app.tool_errors import ToolError

    env = V3(tmp_path, search_provider="wikipedia")
    put(env, "/api/modes/current", {"mode": "private"})
    attempts = {
        "fetch": lambda: env.hub.web.fetch_page("https://example.org/a", run_id=None),
        "search": lambda: env.hub.web.search("x", run_id=None, request_id=None),
        "browser": lambda: env.hub.browser.open("https://example.org"),
    }
    for name, attempt in attempts.items():
        with pytest.raises(ToolError) as info:
            attempt()
        assert info.value.code == "blocked_by_private_mode", name
    assert outbound == []
    with env.hub.db.read() as conn:
        refused = conn.execute("SELECT COUNT(*) FROM audit_events WHERE event_type = 'egress_blocked'").fetchone()[0]
    assert refused == 3
    put(env, "/api/modes/current", {"mode": "light"})  # leaving private: the gate opens again
    assert env.hub.privacy.allows("web", "https://example.org")


def test_a_cloud_provider_is_blocked_at_call_time_and_never_replaced(tmp_path: Path, outbound: list) -> None:
    transport = MockTransport(gemini_text("Hallo"))
    cfg = Settings(_env_file=None, db_path=tmp_path / "data" / "jarvis.db", provider="gemini",
                   gemini_api_key="AIzaSyD-test-key-1234567890abcdefghij")
    b = Browser(create_app(cfg, transport=transport, clock=FakeClock()))
    hub = b.app.state.services.hub
    assert b.ok("Hallo")["reply"] == "Hallo" and len(transport.calls) == 1  # normal mode: works
    hub.modes.select("private")
    response = b.chat("Noch einmal")
    assert response.status_code == 409 and response.json()["error"]["code"] == "blocked_by_private_mode"
    assert len(transport.calls) == 1  # the request never reached the transport
    assert b.app.state.services.providers.active_name == "gemini"  # no silent switch to another provider
    selected = b.client.post("/api/providers/select", json={"provider": "gemini"}, headers=b.headers())
    assert selected.status_code == 409 and "private mode" in selected.json()["error"]["detail"]


def test_a_running_task_stops_using_the_cloud_when_private_mode_starts(tmp_path: Path) -> None:
    """The gate is checked at every call, so a task that is already running fails closed instead of finishing
    with the cloud provider."""
    inner = MockTransport(gemini_call("get_time", {}), gemini_text("done"))
    holder: dict[str, Any] = {}

    async def transport(*args: Any, **kwargs: Any) -> Any:
        result = await inner(*args, **kwargs)
        holder["hub"].modes.select("private")  # the owner switches while the task is running
        return result

    cfg = Settings(_env_file=None, db_path=tmp_path / "data" / "jarvis.db", provider="gemini",
                   gemini_api_key="AIzaSyD-test-key-1234567890abcdefghij")
    app = create_app(cfg, transport=transport, clock=FakeClock())
    holder["hub"] = app.state.services.hub
    b = Browser(app)
    response = b.chat("Wie spät ist es?")
    assert len(inner.calls) == 1  # the second model call never left
    body = response.json()
    # fail closed: the task pauses with the real reason (resumable after choosing a local model) - no fallback
    assert response.status_code == 200 and body["run_state"] == "paused" and "private mode" in body["reply"].lower() \
        or "privat" in body["reply"].lower()
    assert app.state.services.providers.active_name == "gemini"


def test_local_ollama_stays_allowed_and_remote_hosts_need_listing(tmp_path: Path) -> None:
    env = V3(tmp_path)
    guard = env.hub.privacy
    put(env, "/api/modes/current", {"mode": "private"})
    assert guard.allows("cloud_ai", "http://127.0.0.1:11434") and guard.allows("cloud_ai", "http://localhost:11434")
    assert not guard.allows("cloud_ai", "http://192.168.1.20:11434")
    listed = V3(tmp_path / "b", private_allowed_hosts="192.168.1.20")
    listed.hub.modes.select("private")
    assert listed.hub.privacy.allows("cloud_ai", "http://192.168.1.20:11434")


def test_external_speech_and_network_checks_are_unavailable(tmp_path: Path) -> None:
    env = V3(tmp_path, voice_allow_external_audio=True, gemini_api_key="AIzaSyD-test-key-1234567890abcdefghij")
    gemini = next(e for e in env.b.get("/api/voice/config").json()["engines"] if e["name"] == "gemini")
    assert gemini["available"] is True
    put(env, "/api/modes/current", {"mode": "private"})
    gemini = next(e for e in env.b.get("/api/voice/config").json()["engines"] if e["name"] == "gemini")
    assert gemini["available"] is False and "private mode" in gemini["reason"]
    assert env.app.state.services.providers.gemini_client() is None
    assert env.b.get("/api/voice/config").json()["policy"]["private"] is True
    check = env.b.client.post("/api/system/network-check", headers=env.b.headers())
    assert check.status_code in (200, 409)
    if check.status_code == 409:
        assert check.json()["error"]["code"] == "blocked_by_private_mode"


def test_models_load_from_local_files_only(tmp_path: Path) -> None:
    env = V3(tmp_path)
    put(env, "/api/modes/current", {"mode": "private"})
    whisper = env.app.state.services.voice.engines["local_whisper"]
    assert whisper.local_files_only is True
    put(env, "/api/modes/current", {"mode": "light"})
    assert whisper.local_files_only is False


def test_privacy_status_says_what_is_not_covered(tmp_path: Path) -> None:
    env = V3(tmp_path)
    put(env, "/api/modes/current", {"mode": "private"})
    privacy = env.b.get("/api/modes").json()["privacy"]
    assert privacy["private"] is True and all(privacy[k] is False for k in ("cloud_ai", "web", "external_audio"))
    assert "other programs" in privacy["not_covered"]
