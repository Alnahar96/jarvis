"""Local authentication, Host/Origin/CSRF checks, loopback-only access and safe errors."""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.security import COOKIE_NAME

from .conftest import BASE_URL, LOOPBACK_CLIENT, ORIGIN, Browser


def anonymous(app: FastAPI, **kwargs) -> TestClient:
    return TestClient(app, base_url=BASE_URL, client=LOOPBACK_CLIENT, **kwargs)


def test_index_sets_strict_httponly_cookie_and_hides_session_token(app: FastAPI) -> None:
    response = anonymous(app).get("/")
    cookie = response.headers["set-cookie"].lower()
    assert f"{COOKIE_NAME}=" in cookie and "httponly" in cookie and "samesite=strict" in cookie
    token = app.state.services.auth.session_token
    assert token not in response.text  # token is only in the cookie, never in HTML or URLs
    assert response.headers["cache-control"] == "no-store"


def test_security_headers(app: FastAPI) -> None:
    response = anonymous(app).get("/")
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "access-control-allow-origin" not in response.headers  # no CORS at all


@pytest.mark.parametrize("path", ["/api/tasks", "/api/notes", "/api/audit"])
def test_api_requires_session_cookie(app: FastAPI, path: str) -> None:
    response = anonymous(app).get(path)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


def test_wrong_cookie_rejected(app: FastAPI) -> None:
    client = anonymous(app)
    client.cookies.set(COOKIE_NAME, "guess")
    assert client.get("/api/tasks").status_code == 401


def test_health_is_public_but_minimal(app: FastAPI) -> None:
    body = anonymous(app).get("/health").json()
    assert body["status"] == "ok" and body["mode"] == "fake"
    assert set(body) == {"status", "version", "mode", "provider", "timezone", "schema_version"}


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1:9999", "192.168.0.5:8000", "localhost"])
def test_unknown_host_header_rejected(app: FastAPI, host: str) -> None:
    response = anonymous(app).get("/health", headers={"Host": host})
    assert response.status_code == 400 and response.json()["error"]["code"] == "invalid_host"


def test_localhost_host_is_accepted(app: FastAPI) -> None:
    assert anonymous(app).get("/health", headers={"Host": "localhost:8000"}).status_code == 200


def test_non_loopback_client_rejected(app: FastAPI) -> None:
    remote = TestClient(app, base_url=BASE_URL, client=("192.168.1.50", 4444))
    response = remote.get("/")
    assert response.status_code == 403 and response.json()["error"]["code"] == "non_loopback_client"


def test_post_without_csrf_rejected(browser: Browser) -> None:
    response = browser.client.post("/api/chat", json={"message": "help"}, headers={"Origin": ORIGIN})
    assert response.status_code == 403 and response.json()["error"]["code"] == "csrf_failed"


def test_post_with_wrong_csrf_rejected(browser: Browser) -> None:
    response = browser.client.post(
        "/api/chat", json={"message": "help"}, headers={"Origin": ORIGIN, "X-CSRF-Token": "nope"}
    )
    assert response.status_code == 403


def test_post_without_origin_rejected(browser: Browser) -> None:
    response = browser.client.post("/api/chat", json={"message": "help"}, headers={"X-CSRF-Token": browser.csrf})
    assert response.status_code == 403 and response.json()["error"]["code"] == "origin_required"


@pytest.mark.parametrize("origin", ["http://evil.example", "null", "http://127.0.0.1:9999", "https://127.0.0.1:8000"])
def test_foreign_origin_rejected(browser: Browser, origin: str) -> None:
    response = browser.client.post("/api/chat", json={"message": "help"},
                                   headers={"Origin": origin, "X-CSRF-Token": browser.csrf})
    assert response.status_code == 403 and response.json()["error"]["code"] == "invalid_origin"


def test_cross_site_fetch_metadata_rejected(browser: Browser) -> None:
    response = browser.client.get("/api/tasks", headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403


def test_delete_requires_csrf(browser: Browser) -> None:
    browser.ok("help")
    response = browser.client.delete(f"/api/sessions/{browser.session_id}", headers={"Origin": ORIGIN})
    assert response.status_code == 403


def test_oversized_body_rejected(browser: Browser) -> None:
    response = browser.client.post("/api/chat", content=b"{" + b" " * 70_000 + b"}",
                                   headers={**browser.headers(), "Content-Type": "application/json"})
    assert response.status_code == 413


def test_unknown_route_has_safe_json_error(browser: Browser) -> None:
    response = browser.get("/api/does-not-exist")
    assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"


def test_internal_errors_never_leak_stack_traces(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    async def explode(**kwargs):
        raise RuntimeError("very secret internal detail")

    monkeypatch.setattr(app.state.services.orchestrator, "run_turn", explode)
    b = Browser(app, raise_server_exceptions=False)
    response = b.chat("help")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "secret internal detail" not in response.text and "Traceback" not in response.text


def test_validation_errors_do_not_echo_input(browser: Browser) -> None:
    secret = "sk-should-not-be-echoed-123456"
    response = browser.client.post("/api/chat", json={"message": "x", "unexpected": secret}, headers=browser.headers())
    assert response.status_code == 422
    assert secret not in response.text


def test_session_and_csrf_tokens_never_logged(app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    b = Browser(app)
    b.ok("add task: logging check")
    b.get("/api/audit")
    logging.getLogger("jarvis").info("diagnostic with token %s", app.state.services.auth.session_token)
    auth = app.state.services.auth
    assert auth.session_token not in caplog.text
    assert auth.csrf_token not in caplog.text
    assert "[REDACTED]" in caplog.text
