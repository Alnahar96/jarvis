"""Shared fixtures. Every test runs offline: an autouse guard fails any non-loopback socket connect."""

from __future__ import annotations

import re
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

BASE_URL = "http://127.0.0.1:8000"
ORIGIN = "http://127.0.0.1:8000"
LOOPBACK_CLIENT = ("127.0.0.1", 50000)
_CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')


@pytest.fixture(autouse=True)
def hermetic_env(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """Tests never use the developer's real keys or JARVIS_* settings (except opt-in live tests)."""
    import os

    if request.node.get_closest_marker("live"):
        return

    for name in list(os.environ):
        if name.startswith("JARVIS_") or name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY"):
            monkeypatch.delenv(name, raising=False)
    # 0.7.0: connector secrets never touch the developer's real credential store during tests
    monkeypatch.setenv("JARVIS_CREDENTIAL_STORE", "memory")


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """NFR-02: default tests must not reach the internet (opt-in live tests are marked `live`)."""
    if request.node.get_closest_marker("live"):
        return
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _check(address: Any) -> None:
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"network access attempted during tests: {address!r}")

    def guarded_connect(self: socket.socket, address: Any) -> None:
        _check(address)
        return real_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        _check(address)
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)


class FakeClock:
    """Controllable UTC clock for expiry and timezone tests."""

    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime(2026, 12, 10, 3, 25, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    return Settings(_env_file=None, db_path=tmp_path / "jarvis.db", **overrides)


class Browser:
    """A logged-in, same-origin browser session against the app (cookie + CSRF + Origin)."""

    def __init__(self, app: FastAPI, *, raise_server_exceptions: bool = True) -> None:
        self.app = app
        self.client = TestClient(
            app, base_url=BASE_URL, client=LOOPBACK_CLIENT, raise_server_exceptions=raise_server_exceptions
        )
        page = self.client.get("/")
        assert page.status_code == 200
        self.csrf = _CSRF_RE.search(page.text).group(1)  # type: ignore[union-attr]
        self.session_id: str | None = None

    def headers(self, **extra: str) -> dict[str, str]:
        return {"Origin": ORIGIN, "X-CSRF-Token": self.csrf, **extra}

    def chat(self, message: str, *, key: str | None = None, session_id: str | None = None, new: bool = False):
        body: dict[str, Any] = {"message": message}
        sid = session_id or (None if new else self.session_id)
        if sid:
            body["session_id"] = sid
        headers = self.headers(**({"Idempotency-Key": key} if key else {}))
        response = self.client.post("/api/chat", json=body, headers=headers)
        if response.status_code == 200:
            self.session_id = response.json()["session_id"]
        return response

    def ok(self, message: str, **kwargs: Any) -> dict[str, Any]:
        response = self.chat(message, **kwargs)
        assert response.status_code == 200, response.text
        return response.json()

    def decide(self, approval_id: str, decision: str = "approve", session_id: str | None = None):
        return self.client.post(
            f"/api/approvals/{approval_id}",
            json={"session_id": session_id or self.session_id, "decision": decision},
            headers=self.headers(),
        )

    def get(self, path: str):
        return self.client.get(path)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def app(settings: Settings, clock: FakeClock) -> FastAPI:
    return create_app(settings, clock=clock)


@pytest.fixture
def browser(app: FastAPI) -> Browser:
    return Browser(app)


def pending_approval(reply: dict[str, Any]) -> dict[str, Any]:
    pending = [a for a in reply["actions"] if a["status"] == "pending_approval"]
    assert len(pending) == 1, reply
    return pending[0]["approval"]
