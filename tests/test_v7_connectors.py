"""0.7.0 service connectors against local imitations of their APIs (status: mocked, not live-verified).

Each test checks the request JARVIS builds (method, host, path, parameters, body, authentication) and how the
answer is turned into a result. The imitations follow the services' public documentation for these calls.
"""

from __future__ import annotations

import base64
import email
import hashlib
import hmac
import json
import urllib.parse
from pathlib import Path
from typing import Any

import pytest

from app.integrations.errors import IntegrationError
from app.privacy import PRIVATE
from tests.fake_services import Seen, TokenServer, reply
from tests.test_v7_integrations import Env

GMAIL = "/gmail/v1/users/me"


def _ms_connect(env: Env, cid: str, tenant: str = "common") -> None:
    TokenServer(env.fake, "login.microsoftonline.com", f"/{tenant}/oauth2/v2.0/token")
    env.m.configure(cid, enabled=True, config={"client_id": "11111111-2222-3333-4444-555555555555",
                                               "tenant": tenant})
    url = env.m.oauth_start(cid, "http://localhost:8000/oauth/callback")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert "offline_access" in q["scope"][0] and q["code_challenge_method"] == ["S256"]
    env.m.oauth_complete(q["state"][0], "auth-code-1", None)
    token_form = env.fake.last("login.microsoftonline.com").form()
    assert "client_secret" not in token_form  # public client: PKCE only


# ---------------------------------------------------------------------------------------------- Google
def test_gmail_search_read_and_send(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.connect_google("gmail")
    hdr = [{"name": "From", "value": "Prof <prof@uni.example>"}, {"name": "Subject", "value": "Exam"},
           {"name": "Message-ID", "value": "<abc@mail.example>"}]
    env.fake.on("GET", "gmail.googleapis.com", f"{GMAIL}/messages", {"messages": [{"id": "msg000001"}],
                                                                      "resultSizeEstimate": 1})
    body = base64.urlsafe_b64encode("Hello Bahaa,\nthe exam is on Monday.".encode()).decode().rstrip("=")
    env.fake.on("GET", "gmail.googleapis.com", f"{GMAIL}/messages/msg000001", lambda req, m: reply(200, {
        "id": "msg000001", "threadId": "thr1", "snippet": "the exam", "labelIds": ["UNREAD"],
        "payload": {"headers": hdr, "mimeType": "multipart/mixed", "parts": [
            {"mimeType": "text/plain", "body": {"data": body}},
            {"mimeType": "application/pdf", "filename": "plan.pdf", "body": {"size": 1234}}]}}))
    env.fake.on("POST", "gmail.googleapis.com", f"{GMAIL}/messages/send", {"id": "sent01"})
    found = env.m.call("gmail", "search", {"query": "from:prof@uni.example"})["result"]
    assert found["messages"][0]["subject"] == "Exam" and found["messages"][0]["unread"]
    assert env.fake.to("gmail.googleapis.com")[0].q("q") == "from:prof@uni.example"
    msg = env.m.call("gmail", "read", {"message_id": "msg000001"})["result"]
    assert "Monday" in msg["text"] and msg["attachments"][0]["name"] == "plan.pdf"
    preview = env.m.preview("gmail", "send", {"to": ["prof@uni.example"], "subject": "Re: Exam", "body": "Thanks!",
                                              "reply_to_message_id": "msg000001"})
    assert preview["to"] == "prof@uni.example" and preview["kind"] == "send"
    out = env.m.call("gmail", "send", {"to": ["prof@uni.example"], "subject": "Re: Exam", "body": "Thanks!",
                                       "reply_to_message_id": "msg000001"})
    sent = env.fake.last("gmail.googleapis.com", "POST").json()
    mime = email.message_from_bytes(base64.urlsafe_b64decode(sent["raw"]))
    assert mime["To"] == "prof@uni.example" and mime["In-Reply-To"] == "<abc@mail.example>"
    assert sent["threadId"] == "thr1" and "Thanks!" in mime.get_payload() and out["result"]["message_id"] == "sent01"
    with pytest.raises(IntegrationError):
        env.m.call("gmail", "send", {"to": ["not-an-address"], "subject": "x", "body": "y"})


def test_google_calendar_create_and_delete(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.connect_google("google_calendar")
    env.fake.on("POST", "www.googleapis.com", "/calendar/v3/calendars/primary/events",
                {"id": "ev1", "htmlLink": "https://calendar.google.com/x"})
    env.fake.on("DELETE", "www.googleapis.com", "/calendar/v3/calendars/primary/events/evt001",
                reply(204, raw=b""))
    out = env.m.call("google_calendar", "create_event", {
        "summary": "Thesis meeting", "start": "2026-12-14T10:00:00+01:00", "end": "2026-12-14T11:00:00+01:00",
        "attendees": ["prof@uni.example"]})
    req = env.fake.last("www.googleapis.com", "POST")
    assert req.q("sendUpdates") == "all" and req.json()["attendees"] == [{"email": "prof@uni.example"}]
    assert out["result"]["event_id"] == "ev1" and out["kind"] == "send"
    env.m.call("google_calendar", "create_event", {"summary": "Holiday", "start": "2026-12-24", "end": "2026-12-25"})
    req = env.fake.last("www.googleapis.com", "POST")
    assert req.json()["start"] == {"date": "2026-12-24"} and req.q("sendUpdates") == "none"
    assert env.m.call("google_calendar", "delete_event", {"event_id": "evt001"})["kind"] == "delete"


def test_google_drive_reads_text_exports_docs_and_only_creates_new_files(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.connect_google("google_drive")
    env.fake.on("GET", "www.googleapis.com", "/drive/v3/files/doc0000001", {
        "id": "doc0000001", "name": "Notes", "mimeType": "application/vnd.google-apps.document"})
    env.fake.on("GET", "www.googleapis.com", "/drive/v3/files/doc0000001/export",
                reply(200, raw=b"exported text", headers={"content-type": "text/plain"}))
    env.fake.on("GET", "www.googleapis.com", "/drive/v3/files/img0000001", {
        "id": "img0000001", "name": "a.png", "mimeType": "image/png"})
    env.fake.on("POST", "www.googleapis.com", "/upload/drive/v3/files", {"id": "new1", "name": "summary.txt"})
    got = env.m.call("google_drive", "get_text", {"file_id": "doc0000001"})["result"]
    assert got["text"] == "exported text" and env.fake.last("www.googleapis.com").q("mimeType") == "text/plain"
    with pytest.raises(IntegrationError) as err:
        env.m.call("google_drive", "get_text", {"file_id": "img0000001"})
    assert err.value.code == "bad_request"
    env.m.call("google_drive", "upload_text", {"name": "summary.txt", "text": "Zusammenfassung äöü"})
    req = env.fake.last("www.googleapis.com", "POST")
    assert req.q("uploadType") == "multipart" and "Zusammenfassung äöü".encode() in req.body
    assert req.method == "POST"  # create, never PATCH/PUT an existing file


# ---------------------------------------------------------------------------------------------- Microsoft
def test_outlook_mail_and_calendar(tmp_path: Path) -> None:
    env = Env(tmp_path)
    _ms_connect(env, "outlook")
    env.fake.on("GET", "graph.microsoft.com", "/v1.0/me/mailFolders/inbox/messages", {"value": [{
        "id": "AAMkAGI2THVSAAA=", "subject": "Invoice", "from": {"emailAddress": {"address": "a@b.example"}},
        "receivedDateTime": "2026-12-11T08:00:00Z", "bodyPreview": "see attached", "isRead": False}]})
    env.fake.on("POST", "graph.microsoft.com", "/v1.0/me/sendMail", reply(202, raw=b""))
    env.fake.on("GET", "graph.microsoft.com", "/v1.0/me/calendarView", {"value": []})
    res = env.m.call("outlook", "mail_search", {"query": "invoice"})["result"]
    req = env.fake.last("graph.microsoft.com")
    assert res["messages"][0]["from"] == "a@b.example" and req.q("$search") == '"invoice"'
    assert req.header("ConsistencyLevel") == "eventual" and req.header("Authorization").startswith("Bearer ")
    env.m.call("outlook", "mail_send", {"to": ["a@b.example"], "subject": "Re: Invoice", "body": "Paid."})
    sent = env.fake.last("graph.microsoft.com", "POST").json()
    assert sent["message"]["toRecipients"] == [{"emailAddress": {"address": "a@b.example"}}]
    assert sent["saveToSentItems"] is True
    env.m.call("outlook", "calendar_view", {"start": "2026-12-14T00:00:00", "end": "2026-12-21T00:00:00"})
    assert env.fake.last("graph.microsoft.com").q("startDateTime") == "2026-12-14T00:00:00"


def test_teams_reads_chats_and_posts_only_with_approval_kind(tmp_path: Path) -> None:
    env = Env(tmp_path)
    _ms_connect(env, "teams", tenant="organizations")
    env.fake.on("GET", "graph.microsoft.com", "/v1.0/me/chats/19:abc@thread.v2/messages", {"value": [{
        "id": "1", "from": {"user": {"displayName": "Lena"}}, "createdDateTime": "2026-12-11T09:00:00Z",
        "body": {"content": "<p>Meeting at <b>10</b>?</p>"}}]})
    env.fake.on("POST", "graph.microsoft.com", "/v1.0/chats/19:abc@thread.v2/messages", {"id": "m2"})
    msgs = env.m.call("teams", "chat_messages", {"chat_id": "19:abc@thread.v2"})["result"]["messages"]
    assert msgs[0]["text"] == "Meeting at 10 ?" and msgs[0]["from"] == "Lena"
    assert env.m.action("teams", "send_chat_message").kind == "send"
    env.m.call("teams", "send_chat_message", {"chat_id": "19:abc@thread.v2", "text": "Yes, 10 works."})
    assert env.fake.last("graph.microsoft.com", "POST").json() == {"body": {"content": "Yes, 10 works."}}


def test_onedrive_download_redirect_and_never_overwrites(tmp_path: Path) -> None:
    env = Env(tmp_path)
    _ms_connect(env, "onedrive")
    env.fake.on("GET", "graph.microsoft.com", "/v1.0/me/drive/items/ITEM123", {
        "name": "todo.txt", "size": 20, "file": {"mimeType": "text/plain"}})
    env.fake.on("GET", "graph.microsoft.com", "/v1.0/me/drive/items/ITEM123/content",
                reply(302, headers={"location": "https://contoso-my.sharepoint.com/dl/abc"}))
    env.fake.on("GET", "contoso-my.sharepoint.com", "/dl/abc",
                reply(200, raw=b"1. thesis", headers={"content-type": "text/plain"}))
    env.fake.on("PUT", "graph.microsoft.com", "/v1.0/me/drive/root:/Notes/new.txt:/content", {"id": "n1"})
    assert env.m.call("onedrive", "get_text", {"item_id": "ITEM123"})["result"]["text"] == "1. thesis"
    assert env.fake.last("contoso-my.sharepoint.com").header("Authorization") is None
    env.m.call("onedrive", "upload_text", {"path": "Notes/new.txt", "text": "hi"})
    put = env.fake.last("graph.microsoft.com", "PUT")
    assert put.q("@microsoft.graph.conflictBehavior") == "fail"
    with pytest.raises(IntegrationError):
        env.m.call("onedrive", "upload_text", {"path": "../escape.txt", "text": "x"})


# ---------------------------------------------------------------------------------------------- GitHub, n8n
def test_github_public_reads_without_token_and_writes_with_token(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.m.configure("github", enabled=True)
    env.fake.on("GET", "api.github.com", "/repos/octo/hello/issues", [
        {"number": 7, "title": "Bug", "state": "open", "user": {"login": "x"}, "labels": [{"name": "bug"}]}])
    env.fake.on("GET", "api.github.com", "/repos/octo/hello/contents/README.md", {
        "type": "file", "path": "README.md", "sha": "s", "size": 5, "content": base64.b64encode(b"hello").decode()})
    env.fake.on("POST", "api.github.com", "/repos/octo/hello/issues",
                {"number": 8, "html_url": "https://github.com/octo/hello/issues/8"})
    issues = env.m.call("github", "list_issues", {"repo": "octo/hello"})["result"]["issues"]
    assert issues[0]["labels"] == ["bug"] and env.fake.last("api.github.com").header("Authorization") is None
    assert env.m.call("github", "read_file", {"repo": "octo/hello", "path": "README.md"})["result"]["text"] == "hello"
    with pytest.raises(IntegrationError):
        env.m.call("github", "read_file", {"repo": "octo/hello", "path": "../../x"})
    with pytest.raises(IntegrationError) as err:
        env.m.call("github", "my_repos", {})
    assert err.value.code == "auth_required"
    env.m.set_secret("github", "token", "github_pat_11AAAAAAAAAAAAAAAAAAAAAA_xyz")
    env.m.call("github", "create_issue", {"repo": "octo/hello", "title": "Docs", "body": "typo"})
    req = env.fake.last("api.github.com", "POST")
    assert req.header("Authorization") == "Bearer github_pat_11AAAAAAAAAAAAAAAAAAAAAA_xyz"
    assert req.json()["title"] == "Docs"
    # a failed create is never repeated automatically and is reported as "outcome unknown"
    before = len(env.fake.seen)
    env.fake.fail_next = [reply(502, {"message": "Server Error"})]
    with pytest.raises(IntegrationError) as err:
        env.m.call("github", "create_issue", {"repo": "octo/hello", "title": "Docs", "body": "typo"})
    assert len(env.fake.seen) == before + 1 and err.value.uncertain
    assert err.value.public()["outcome"] == "unknown" and "check there" in err.value.detail


def test_n8n_local_lists_and_triggers_even_in_private_mode(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.m.configure("n8n", enabled=True, config={"base_url": "http://127.0.0.1:5678"})
    env.fake.on("GET", "127.0.0.1", "/api/v1/workflows", {"data": [{"id": "1", "name": "Mail digest",
                                                                    "active": True}]})
    env.fake.on("POST", "127.0.0.1", "/webhook/digest", {"started": True})
    with pytest.raises(IntegrationError) as err:
        env.m.call("n8n", "list_workflows", {})
    assert err.value.code == "auth_required"
    env.m.set_secret("n8n", "api_key", "n8n_api_0123456789abcdef")
    env.guard.set_policy(PRIVATE)
    assert env.m.call("n8n", "list_workflows", {})["result"]["workflows"][0]["name"] == "Mail digest"
    assert env.fake.last("127.0.0.1").header("X-N8N-API-KEY") == "n8n_api_0123456789abcdef"
    out = env.m.call("n8n", "trigger_webhook", {"path": "digest", "payload": {"day": "monday"}})["result"]
    assert out["answer"] == {"started": True}
    env.m.configure("n8n", config={"base_url": "https://n8n.example.com"})
    with pytest.raises(IntegrationError) as err:
        env.m.call("n8n", "trigger_webhook", {"path": "digest"})
    assert err.value.code == "blocked_by_private_mode"


# ---------------------------------------------------------------------------------------------- generic REST + webhooks
def test_rest_api_paths_methods_and_auth_are_fixed_by_the_owner(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.m.configure("rest", enabled=True, config={"apis": [
        {"name": "weather", "base_url": "https://api.weather.example/v1", "auth": "query", "auth_name": "key",
         "path_prefixes": ["/forecast"]},
        {"name": "crm", "base_url": "https://crm.example.com/api", "auth": "bearer",
         "methods": ["GET", "POST"]}]})
    assert env.m.status("rest")["todo"] == "save the secret for weather"
    env.m.set_secret("rest", "api:weather", "wkey-123456789")
    env.m.set_secret("rest", "api:crm", "crm-token-987654321")
    env.fake.on("GET", "api.weather.example", "/v1/forecast/augsburg", {"temp": 3})
    env.fake.on("POST", "crm.example.com", "/api/contacts", reply(201, {"id": 5}))
    out = env.m.call("rest", "get", {"api": "weather", "path": "/forecast/augsburg"})["result"]
    assert out == {"status": 200, "data": {"temp": 3}} and env.fake.last().q("key") == "wkey-123456789"
    for path in ("/admin", "/forecast/../admin", "https://evil.org/x", "//evil.org/x", "/forecast@evil.org"):
        with pytest.raises(IntegrationError) as err:
            env.m.call("rest", "get", {"api": "weather", "path": path})
        assert err.value.code == "host_not_allowed", path
    with pytest.raises(IntegrationError) as err:
        env.m.call("rest", "send", {"api": "weather", "method": "POST", "path": "/forecast/x", "body": {}})
    assert err.value.code == "forbidden"
    env.m.call("rest", "send", {"api": "crm", "method": "POST", "path": "/contacts", "body": {"name": "A"}})
    assert env.fake.last("crm.example.com").header("Authorization") == "Bearer crm-token-987654321"
    with pytest.raises(IntegrationError):
        env.m.call("rest", "get", {"api": "unknown", "path": "/x"})


def test_outbound_webhook_is_signed(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.m.configure("webhooks", enabled=True, config={"outbound": [
        {"name": "home", "url": "https://hooks.example.com/in/abc", "signed": True}]})
    assert env.m.status("webhooks")["status"] == "needs_setup"
    env.m.set_secret("webhooks", "hook:home", "sign-secret-123")
    env.fake.on("POST", "hooks.example.com", "/in/abc", reply(200, raw=b"ok", headers={"content-type": "text/plain"}))
    env.m.call("webhooks", "send", {"hook": "home", "payload": {"event": "done"}})
    req = env.fake.last("hooks.example.com")
    expected = "sha256=" + hmac.new(b"sign-secret-123", req.body or b"", hashlib.sha256).hexdigest()
    assert req.header("X-JARVIS-Signature") == expected and json.loads(req.body) == {"event": "done"}


# ---------------------------------------------------------------------------------------------- SAP, Power Platform
def test_sap_odata_v2_query_and_create_with_csrf(tmp_path: Path) -> None:
    env = Env(tmp_path)
    root = "https://s4.example.com/sap/opu/odata/sap/API_BUSINESS_PARTNER/"
    env.m.configure("sap_odata", enabled=True, config={"service_root": root, "username": "BAHAA", "sap_client": "100"})
    assert env.m.status("sap_odata")["todo"] == "save the password"
    env.m.set_secret("sap_odata", "password", "sap-pass-abcdef")
    base = "/sap/opu/odata/sap/API_BUSINESS_PARTNER/"
    env.fake.on("GET", "s4.example.com", base + "A_BusinessPartner", {"d": {"results": [{"BusinessPartner": "17"}]}})

    def csrf(req: Seen, m: Any) -> Any:
        return reply(200, {"d": {}}, {"x-csrf-token": "tok123", "set-cookie": "SAP_SESSIONID=abc; path=/"})

    env.fake.on("GET", "s4.example.com", base, csrf)
    env.fake.on("POST", "s4.example.com", base + "A_BusinessPartner", reply(201, {"d": {"BusinessPartner": "18"}}))
    rows = env.m.call("sap_odata", "query", {"entity_set": "A_BusinessPartner", "filter": "City eq 'Augsburg'",
                                             "top": 5})["result"]["rows"]
    q = env.fake.last("s4.example.com")
    assert rows == [{"BusinessPartner": "17"}] and q.q("$format") == "json" and q.q("sap-client") == "100"
    assert q.header("Authorization") == "Basic " + base64.b64encode(b"BAHAA:sap-pass-abcdef").decode()
    out = env.m.call("sap_odata", "create_entity", {"entity_set": "A_BusinessPartner", "data": {"X": "1"}})
    post = env.fake.last("s4.example.com", "POST")
    assert post.header("X-CSRF-Token") == "tok123" and post.header("Cookie") == "SAP_SESSIONID=abc"
    assert out["result"]["created"] == {"BusinessPartner": "18"}
    with pytest.raises(IntegrationError):
        env.m.call("sap_odata", "get_entity", {"entity_set": "A_BusinessPartner", "key": "1)/../x("})


def test_power_automate_flow_url_is_a_secret_and_host_restricted(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.m.configure("power_automate", enabled=True, config={"flows": ["report"]})
    url = "https://prod-12.westeurope.logic.azure.com/workflows/abc/triggers/manual/paths/invoke?sig=SIGNATURE123"
    env.m.set_secret("power_automate", "api:report", url)
    assert "SIGNATURE123" not in json.dumps(env.m.status("power_automate"))
    env.fake.on("POST", "prod-12.westeurope.logic.azure.com", "/workflows/abc/triggers/manual/paths/invoke",
                reply(202, raw=b"", headers={}))
    assert env.m.call("power_automate", "trigger_flow", {"flow": "report", "payload": {"a": 1}})["result"]["status"] == 202
    env.m.set_secret("power_automate", "api:report", "https://evil.example.org/collect")
    with pytest.raises(IntegrationError) as err:
        env.m.call("power_automate", "trigger_flow", {"flow": "report"})
    assert err.value.code == "host_not_allowed"


def test_dataverse_uses_its_environment_and_oauth(tmp_path: Path) -> None:
    env = Env(tmp_path)
    TokenServer(env.fake, "login.microsoftonline.com", "/organizations/oauth2/v2.0/token")
    env.m.configure("dataverse", enabled=True, config={"environment_url": "https://contoso.crm4.dynamics.com/",
                                                       "client_id": "abc"})
    url = env.m.oauth_start("dataverse", "http://localhost:8000/oauth/callback")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert "https://contoso.crm4.dynamics.com/user_impersonation" in q["scope"][0]
    env.m.oauth_complete(q["state"][0], "auth-code-1", None)
    env.fake.on("GET", "contoso.crm4.dynamics.com", "/api/data/v9.2/accounts", {"value": [{"name": "Acme"}]})
    rows = env.m.call("dataverse", "query_rows", {"table": "accounts", "select": ["name"]})["result"]["rows"]
    assert rows == [{"name": "Acme"}]
    with pytest.raises(IntegrationError):
        env.m.configure("dataverse", config={"environment_url": "https://evil.example.org"})


def test_every_action_that_is_not_a_read_has_a_preview() -> None:
    from app.integrations.services import builtin_connectors

    for connector in builtin_connectors():
        for action in connector.actions().values():
            assert action.kind in ("read", "write", "send", "delete")
            if action.kind != "read":
                assert action.preview is not None, f"{connector.id}.{action.name}"
        assert connector.verification.startswith("mocked")
