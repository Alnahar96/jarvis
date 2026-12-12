"""0.7.0 integration layer: HTTP client, OAuth, credentials, manager, inbound webhooks.

All external services are local imitations (tests/fake_services.py). Nothing here proves that a real service
accepts these requests; that needs live verification with the owner's accounts (see docs/INTEGRATIONS.md).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

import pytest

from app.db import Database
from app.integrations.credentials import CredentialStore, MemoryBackend, choose_backend, known_secrets
from app.integrations.errors import IntegrationError
from app.integrations.http import HttpClient, RateLimiter, Response
from app.integrations.manager import IntegrationManager, Slots
from app.integrations.services import builtin_connectors
from app.privacy import PRIVATE, EgressGuard, PrivacyPolicy
from tests.fake_services import FakeServices, TokenServer, reply, unreachable


class DictStore:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return json.loads(json.dumps(self.data.get(key, default)))

    def set(self, key: str, value: Any) -> None:
        self.data[key] = json.loads(json.dumps(value))


class Audit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def record(self, **kw: Any) -> None:
        self.events.append(kw)


class Env:
    def __init__(self, tmp_path: Path, fake: FakeServices | None = None) -> None:
        self.fake = fake or FakeServices()
        self.guard = EgressGuard()
        self.audit = Audit()
        self.store = DictStore()
        self.creds = CredentialStore(MemoryBackend())
        self.sleeps: list[float] = []
        self.now = [1_800_000_000.0]
        db = Database(tmp_path / "j.db")
        db.migrate()
        self.db = db
        self.m = IntegrationManager(None, self.store, self.creds, guard=self.guard, audit=self.audit, db=db,
                                    transport=self.fake, clock=lambda: self.now[0], sleep=self.sleeps.append)
        for connector in builtin_connectors():
            self.m.register(connector)

    def connect_google(self, cid: str = "gmail") -> None:
        TokenServer(self.fake, "oauth2.googleapis.com", "/token")
        self.m.configure(cid, enabled=True, config={"client_id": "cid-123.apps.googleusercontent.com"})
        self.m.set_secret(cid, "client_secret", "GOCSPX-client-secret-value")
        url = self.m.oauth_start(cid, "http://127.0.0.1:8000/oauth/callback")
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]
        assert self.m.oauth_complete(state, "auth-code-1", None) == cid


def client(fake: FakeServices, hosts: tuple[str, ...] = ("api.example.com",), **kw: Any) -> HttpClient:
    sleeps: list[float] = kw.pop("sleeps", [])
    return HttpClient("test", allowed_hosts=hosts, transport=fake, sleep=sleeps.append, **kw)


# ---------------------------------------------------------------------------------------------- HTTP client
def test_client_only_reaches_allowlisted_hosts_and_never_puts_credentials_in_urls() -> None:
    fake = FakeServices().on("GET", "api.example.com", "/ok", {"ok": True})
    c = client(fake)
    assert c.json("GET", "https://api.example.com/ok") == {"ok": True}
    for url in ("https://evil.example.org/ok", "https://api.example.com.evil.org/ok", "ftp://api.example.com/x",
                "https://user:pw@api.example.com/ok", "file:///etc/passwd"):
        with pytest.raises(IntegrationError) as err:
            c.request("GET", url)
        assert err.value.code == "host_not_allowed", url
    assert len(fake.seen) == 1  # refused requests never reached the transport


def test_plain_http_only_for_this_computer() -> None:
    fake = FakeServices().on("GET", "127.0.0.1", "/x", {"a": 1})
    assert client(fake, ("127.0.0.1", "api.example.com")).json("GET", "http://127.0.0.1:5678/x") == {"a": 1}
    with pytest.raises(IntegrationError) as err:
        client(fake).request("GET", "http://api.example.com/x")
    assert err.value.code == "host_not_allowed"


def test_redirects_are_checked_and_credentials_are_not_handed_to_another_host() -> None:
    fake = FakeServices()
    fake.on("GET", "api.example.com", "/to-evil", reply(302, headers={"location": "https://evil.org/steal"}))
    fake.on("GET", "api.example.com", "/to-cdn", reply(302, headers={"location": "https://files.cdn.example.net/f"}))
    fake.on("GET", "files.cdn.example.net", "/f", reply(200, raw=b"file body", headers={"content-type": "text/plain"}))
    c = client(fake, redirect_hosts=("*.cdn.example.net",))
    with pytest.raises(IntegrationError) as err:
        c.request("GET", "https://api.example.com/to-evil", headers={"Authorization": "Bearer t0ken-secret-1"})
    assert err.value.code == "host_not_allowed" and not fake.to("evil.org")
    resp = c.request("GET", "https://api.example.com/to-cdn", headers={"Authorization": "Bearer t0ken-secret-1"})
    assert resp.text() == "file body"
    assert fake.last("files.cdn.example.net").header("authorization") is None


def test_retries_only_safe_requests_and_honours_retry_after() -> None:
    fake = FakeServices().on("GET", "api.example.com", "/r", {"ok": 1}).on("POST", "api.example.com", "/p", {"ok": 2})
    sleeps: list[float] = []
    c = client(fake, sleeps=sleeps)
    fake.fail_next = [reply(503, {"error": "busy"}, {"retry-after": "2"}), unreachable()]
    assert c.json("GET", "https://api.example.com/r") == {"ok": 1}
    assert sleeps[0] == 2.0 and len(fake.seen) == 3
    fake.fail_next = [reply(503, {"error": "busy"})]
    with pytest.raises(IntegrationError) as err:
        c.request("POST", "https://api.example.com/p")  # not idempotent: never repeated automatically
    assert err.value.code == "service_error" and len(fake.seen) == 4
    # an Idempotency-Key alone is not enough: most services ignore it, a retry could send twice
    fake.fail_next = [reply(503, {"error": "busy"})]
    with pytest.raises(IntegrationError):
        c.request("POST", "https://api.example.com/p", idempotency_key="k1")
    assert fake.last(method="POST").header("Idempotency-Key") == "k1" and len(fake.seen) == 5
    c.idempotency_honoured = True  # only for services documented to deduplicate by that key
    fake.fail_next = [reply(503, {"error": "busy"})]
    assert c.json("POST", "https://api.example.com/p", idempotency_key="k2") == {"ok": 2}


def test_long_retry_after_is_reported_not_slept() -> None:
    fake = FakeServices()
    fake.fail_next = [reply(429, {"error": "slow down"}, {"retry-after": "120"})]
    with pytest.raises(IntegrationError) as err:
        client(fake).request("GET", "https://api.example.com/x")
    assert err.value.code == "rate_limited" and err.value.retry_after == 120


def test_timeouts_and_size_limit_are_structured_errors() -> None:
    fake = FakeServices()
    fake.fail_next = [IntegrationError("timeout")] * 3
    with pytest.raises(IntegrationError) as err:
        client(fake, max_retries=2).request("GET", "https://api.example.com/slow")
    assert err.value.code == "timeout" and len(fake.seen) == 3
    big = FakeServices().on("GET", "api.example.com", "/big", reply(200, raw=b"x" * 2048))
    with pytest.raises(IntegrationError) as err:
        client(big, max_bytes=1024).request("GET", "https://api.example.com/big")
    assert err.value.code == "too_large"


def test_error_details_never_contain_secrets() -> None:
    fake = FakeServices().on("GET", "api.example.com", "/e", reply(401, {"error": {
        "message": "token abcd-SECRET-TOKEN-1234 is invalid"}}))
    with pytest.raises(IntegrationError) as err:
        client(fake).request("GET", "https://api.example.com/e", secrets=["abcd-SECRET-TOKEN-1234"])
    assert err.value.code == "auth_expired" and "SECRET" not in err.value.detail
    assert "SECRET" not in json.dumps(err.value.public())


def test_private_mode_blocks_every_remote_service_but_not_this_computer() -> None:
    fake = FakeServices().on("GET", "127.0.0.1", "/local", {"ok": True})
    guard = EgressGuard()
    guard.set_policy(PRIVATE)
    c = client(fake, ("api.example.com", "127.0.0.1"), guard=guard)
    with pytest.raises(IntegrationError) as err:
        c.request("GET", "https://api.example.com/x")
    assert err.value.code == "blocked_by_private_mode" and not fake.seen
    assert c.json("GET", "http://127.0.0.1:5678/local") == {"ok": True}
    # the switch can also be turned off on its own outside Private mode
    guard.set_policy(PrivacyPolicy(integrations=False))
    assert not guard.private
    with pytest.raises(IntegrationError):
        c.request("GET", "https://api.example.com/x")


def test_stop_cancels_before_the_request() -> None:
    fake = FakeServices()

    def stopped() -> None:
        raise RuntimeError("cancelled")

    with pytest.raises(IntegrationError) as err:
        client(fake, cancel_check=stopped).request("GET", "https://api.example.com/x")
    assert err.value.code == "cancelled" and not fake.seen


def test_rate_limiter_spaces_requests() -> None:
    now = [0.0]
    sleeps: list[float] = []

    def sleep(s: float) -> None:
        sleeps.append(s)
        now[0] += s

    limiter = RateLimiter(clock=lambda: now[0], sleep=sleep)
    for _ in range(6):
        limiter.acquire("k", 6)  # burst allowance: 6 per minute
    assert sleeps == []
    limiter.acquire("k", 6, max_wait_s=30)  # the 7th waits for a token (10 s at 6/min)
    assert 9.0 <= sum(sleeps) <= 11.0
    slow = RateLimiter(clock=lambda: 0.0, sleep=lambda s: None)
    slow.acquire("x", 0.01)
    with pytest.raises(IntegrationError) as err:
        slow.acquire("x", 0.01, max_wait_s=1)  # would wait far longer than allowed: refused, not hung
    assert err.value.code == "rate_limited_local"


# ---------------------------------------------------------------------------------------------- credentials
def test_credentials_live_outside_the_database_and_are_registered_for_redaction(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.m.set_secret("github", "token", "github_pat_11ABCDEFG0123456789_secretpart")
    assert env.creds.get("github", "token") == "github_pat_11ABCDEFG0123456789_secretpart"
    assert "github_pat_11ABCDEFG0123456789_secretpart" in known_secrets()
    assert "secretpart" not in json.dumps(env.store.data)
    assert "secretpart" not in json.dumps(env.m.status("github"))
    assert env.m.status("github")["secrets_saved"] == ["token"]
    db_bytes = b"".join(p.read_bytes() for p in tmp_path.glob("j.db*"))
    assert b"secretpart" not in db_bytes
    with pytest.raises(IntegrationError):
        env.m.set_secret("github", "password", "x" * 10)  # GitHub has no such secret
    env.m.clear_secrets("github")
    assert env.creds.get("github", "token") is None


def test_credential_backend_choice_has_no_plain_file_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    assert type(choose_backend("memory")).__name__ == "MemoryBackend"
    backend = choose_backend("auto")  # Linux test machine without keyring: memory only, never a file
    assert type(backend).__name__ in ("MemoryBackend", "KeyringBackend")
    assert not any("File" in type(b).__name__ for b in (backend,))


# ---------------------------------------------------------------------------------------------- OAuth
def test_oauth_uses_pkce_single_use_state_and_the_provider_sign_in(tmp_path: Path) -> None:
    env = Env(tmp_path)
    tokens = TokenServer(env.fake, "oauth2.googleapis.com", "/token")
    env.m.configure("gmail", enabled=True, config={"client_id": "cid.apps.googleusercontent.com"})
    env.m.set_secret("gmail", "client_secret", "GOCSPX-abcdefgh")
    assert env.m.status("gmail")["status"] == "needs_setup" and env.m.status("gmail")["todo"] == "connect the account"
    url = env.m.oauth_start("gmail", "http://127.0.0.1:8000/oauth/callback")
    parts = urllib.parse.urlsplit(url)
    q = urllib.parse.parse_qs(parts.query)
    assert parts.hostname == "accounts.google.com" and q["code_challenge_method"] == ["S256"]
    assert "gmail.send" in q["scope"][0] and q["access_type"] == ["offline"]
    env.m.oauth_complete(q["state"][0], "auth-code-1", None)
    token_req = env.fake.last("oauth2.googleapis.com").form()
    verifier = token_req["code_verifier"]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == q["code_challenge"][0] and token_req["client_secret"] == "GOCSPX-abcdefgh"
    assert env.m.status("gmail")["status"] == "ready" and tokens.issued == 1
    with pytest.raises(IntegrationError) as err:  # replay of the same state
        env.m.oauth_complete(q["state"][0], "auth-code-1", None)
    assert err.value.code == "auth_required"
    url2 = env.m.oauth_start("gmail", "http://127.0.0.1:8000/oauth/callback")
    state2 = urllib.parse.parse_qs(urllib.parse.urlsplit(url2).query)["state"][0]
    env.now[0] += 11 * 60  # flows expire after 10 minutes
    with pytest.raises(IntegrationError):
        env.m.oauth_complete(state2, "auth-code-1", None)
    url3 = env.m.oauth_start("gmail", "http://127.0.0.1:8000/oauth/callback")
    state3 = urllib.parse.parse_qs(urllib.parse.urlsplit(url3).query)["state"][0]
    with pytest.raises(IntegrationError) as err:
        env.m.oauth_complete(state3, None, "access_denied")
    assert err.value.code == "forbidden"


def test_oauth_refreshes_before_expiry_and_keeps_the_refresh_token(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.connect_google()
    env.fake.on("GET", "gmail.googleapis.com", "/gmail/v1/users/me/profile", {"emailAddress": "me@example.com"})
    assert env.m.health("gmail")["account"] == "me@example.com"
    assert env.fake.last("gmail.googleapis.com").header("Authorization") == "Bearer access-1-xyzxyzxyz"
    env.now[0] += 3600 - 60  # within the refresh margin
    env.m.health("gmail")
    assert env.fake.last("oauth2.googleapis.com").form()["grant_type"] == "refresh_token"
    assert env.fake.last("gmail.googleapis.com").header("Authorization") == "Bearer access-2-xyzxyzxyz"
    assert env.creds.get("gmail", "oauth")["refresh_token"] == "refresh-original-abcdefgh"


def test_refused_refresh_asks_the_owner_to_connect_again(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.connect_google()
    env.fake.routes.clear()
    TokenServer(env.fake, "oauth2.googleapis.com", "/token", refresh_ok=False)
    env.now[0] += 7200
    result = env.m.health("gmail")
    assert result["ok"] is False and result["code"] == "auth_expired"
    status = env.m.status("gmail")
    assert status["connected"] is False and status["status"] == "needs_setup"


# ---------------------------------------------------------------------------------------------- manager
def test_configuration_is_validated_and_states_are_honest(tmp_path: Path) -> None:
    env = Env(tmp_path)
    assert {s["status"] for s in env.m.statuses()} == {"disabled"}
    assert all(s["verification"].startswith("mocked") for s in env.m.statuses())
    with pytest.raises(IntegrationError) as err:
        env.m.configure("rest", config={"apis": [{"name": "x", "base_url": "https://u:p@h.example/"}]})
    assert err.value.code == "invalid_params" and "u:p" not in err.value.detail
    with pytest.raises(IntegrationError):
        env.m.configure("gmail", config={"client_id": "x", "unexpected": 1})
    env.m.configure("n8n", enabled=True, config={"base_url": "http://127.0.0.1:5678"})
    env.m.configure("github", enabled=True)
    assert env.m.status("n8n")["status"] == "ready" and env.m.status("github")["status"] == "ready"
    env.guard.set_policy(PRIVATE)
    assert env.m.status("github")["status"] == "blocked_private"
    assert env.m.status("n8n")["status"] == "ready"  # a local n8n keeps working in Private mode
    with pytest.raises(IntegrationError) as err:
        env.m.oauth_start("gmail", "http://127.0.0.1:8000/oauth/callback")
    assert err.value.code in ("not_configured", "blocked_by_private_mode")


def test_disabled_or_unready_services_refuse_calls(tmp_path: Path) -> None:
    env = Env(tmp_path)
    with pytest.raises(IntegrationError) as err:
        env.m.call("github", "repo_info", {"repo": "octo/hello"})
    assert err.value.code == "disabled"
    env.m.configure("gmail", enabled=True)
    with pytest.raises(IntegrationError) as err:
        env.m.call("gmail", "search", {})
    assert err.value.code == "auth_required"
    with pytest.raises(IntegrationError) as err:
        env.m.call("github", "nope", {})
    assert err.value.code == "unknown_action"
    env.m.configure("github", enabled=True)
    with pytest.raises(IntegrationError) as err:
        env.m.call("github", "repo_info", {"repo": "../../etc"})
    assert err.value.code == "invalid_params"


def test_calls_are_audited_without_parameters_or_results(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.m.configure("github", enabled=True)
    env.fake.on("GET", "api.github.com", "/repos/octo/hello", {"full_name": "octo/hello", "private": False})
    out = env.m.call("github", "repo_info", {"repo": "octo/hello"})
    assert out["result"]["full_name"] == "octo/hello" and out["kind"] == "read"
    calls = [e for e in env.audit.events if e["event_type"] == "integration_call"]
    assert calls[-1]["tool"] == "github.repo_info" and calls[-1]["status"] == "ok"
    assert "octo" not in json.dumps(calls)


def test_parallel_calls_are_bounded_by_slots() -> None:
    slots = Slots(capacity=1, wait_s=0.2)
    with slots:
        failed: list[str] = []

        def other() -> None:
            try:
                with slots:
                    pass
            except IntegrationError as exc:
                failed.append(exc.code)

        t = threading.Thread(target=other)
        t.start()
        t.join()
    assert failed == ["rate_limited_local"]
    slots.set_capacity(2)
    with slots, slots:
        assert slots.active == 2


def test_resource_pressure_reduces_parallel_external_calls(tmp_path: Path) -> None:
    from tests.conftest import make_settings

    from app.hub import build_hub
    from app.util import utc_now

    settings = make_settings(tmp_path)
    db = Database(settings.resolved_db_path)
    db.migrate()
    hub = build_hub(settings, db, utc_now)
    from app.modes import ResourcePolicy

    hub.resources.configure(ResourcePolicy(max_concurrent_runs=3))
    assert hub.integrations.slots.capacity == 6
    hub.resources._transition("elevated", ["RAM 90% in use"])
    assert hub.integrations.slots.capacity == 1
    hub.resources._transition("normal", [])
    assert hub.integrations.slots.capacity == 6


# ---------------------------------------------------------------------------------------------- inbound webhooks
def test_inbound_webhooks_verify_token_signature_size_and_rate(tmp_path: Path) -> None:
    env = Env(tmp_path)
    hook = env.m.create_hook("n8n finished")
    assert hook["path"] == f"/hooks/{hook['id']}/{hook['token']}"
    assert hook["token"] not in json.dumps(env.store.data)  # only its hash is stored
    heard: list[tuple[str, int]] = []
    env.m.hook_listeners.append(lambda hid, name, eid: heard.append((name, eid)))
    eid = env.m.receive(hook["id"], hook["token"], {"content-type": "application/json"}, b'{"done": true}')
    assert heard == [("n8n finished", eid)] and env.m.event(eid)["body"] == '{"done": true}'
    with pytest.raises(IntegrationError) as err:
        env.m.receive(hook["id"], "wrong-token", {}, b"{}")
    assert err.value.code == "forbidden"
    body = b'{"a": 1}'
    good = "sha256=" + hmac.new(hook["token"].encode(), body, hashlib.sha256).hexdigest()
    env.m.receive(hook["id"], hook["token"], {"x-hub-signature-256": good}, body)
    with pytest.raises(IntegrationError):
        env.m.receive(hook["id"], hook["token"], {"x-hub-signature-256": "sha256=00"}, body)
    with pytest.raises(IntegrationError) as err:
        env.m.receive(hook["id"], hook["token"], {}, b"x" * (256 * 1024 + 1))
    assert err.value.code == "too_large"
    env.m._hook_hits[hook["id"]] = [time.monotonic()] * 120
    with pytest.raises(IntegrationError) as err:
        env.m.receive(hook["id"], hook["token"], {}, b"{}")
    assert err.value.code == "rate_limited"
    assert env.m.delete_hook(hook["id"]) and not env.m.list_hooks()
    with pytest.raises(IntegrationError):
        env.m.receive(hook["id"], hook["token"], {}, b"{}")


def test_a_broken_listener_never_breaks_reception(tmp_path: Path) -> None:
    env = Env(tmp_path)
    hook = env.m.create_hook("x")

    def boom(*a: Any) -> None:
        raise RuntimeError("listener bug")

    env.m.hook_listeners.append(boom)
    assert env.m.receive(hook["id"], hook["token"], {}, b"plain text body") > 0


def test_response_object_errors_are_structured() -> None:
    with pytest.raises(IntegrationError) as err:
        Response(200, {}, b"<html>").json()
    assert err.value.code == "invalid_response"
