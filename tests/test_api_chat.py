"""Chat API contract, history, idempotency, rate limiting and the approval protocol."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.main import create_app

from .conftest import Browser, FakeClock, make_settings, pending_approval


# ------------------------------------------------------------------ contract (FR-06, FR-07)
def test_chat_response_contract(browser: Browser) -> None:
    reply = browser.ok("What time is it?")
    assert set(reply) >= {"session_id", "request_id", "reply", "actions", "provider", "reply_source"}
    assert reply["request_id"].startswith("req_")
    assert reply["provider"] == {"name": "fake", "kind": "fake", "model": None, "external": False}
    assert reply["actions"][0]["tool"] == "get_time" and reply["actions"][0]["status"] == "ok"
    assert reply["reply"] == "It is 04:25 on 2026-12-10 (Europe/Berlin)."


def test_request_id_header_matches_body(browser: Browser) -> None:
    response = browser.chat("help")
    assert response.headers["x-request-id"] == response.json()["request_id"]


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("كم الساعة؟", "الساعة الآن ⁦04:25⁩ بتاريخ ⁦2026-12-10⁩ (⁦Europe/Berlin⁩)."),
        ("Wie spät ist es?", "Es ist 04:25 Uhr am 2026-12-10 (Europe/Berlin)."),
    ],
)
def test_multilingual_replies(browser: Browser, message: str, expected: str) -> None:
    assert browser.ok(message)["reply"] == expected


def test_arabic_and_german_content_preserved_end_to_end(browser: Browser) -> None:
    browser.ok("أضف مهمة: مراجعة مادة التكامل")
    browser.ok("aufgabe: Prüfung für Integration")
    titles = [t["title"] for t in browser.get("/api/tasks").json()["tasks"]]
    assert titles == ["مراجعة مادة التكامل", "Prüfung für Integration"]
    messages = browser.get(f"/api/sessions/{browser.session_id}/messages").json()["messages"]
    assert messages[0]["content"] == "أضف مهمة: مراجعة مادة التكامل"


# ------------------------------------------------------------------ input validation
@pytest.mark.parametrize(
    "body",
    [
        {},
        {"message": ""},
        {"message": "   "},
        {"message": "hi", "session_id": "not-a-uuid"},
        {"message": "hi", "extra": 1},
        {"message": 42},
    ],
)
def test_invalid_chat_input(browser: Browser, body: dict) -> None:
    response = browser.client.post("/api/chat", json=body, headers=browser.headers())
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"


def test_message_length_limit(tmp_path: Path) -> None:
    b = Browser(create_app(make_settings(tmp_path, max_message_chars=50), clock=FakeClock()))
    response = b.chat("x" * 51)
    assert response.status_code == 422 and response.json()["error"]["code"] == "message_too_long"


def test_unknown_session_is_404(browser: Browser) -> None:
    response = browser.chat("help", session_id="2f1c9a8e-1b2c-4d3e-8f4a-5b6c7d8e9f00")
    assert response.status_code == 404


def test_invalid_idempotency_key_rejected(browser: Browser) -> None:
    assert browser.chat("help", key="bad key!").status_code == 422


# ------------------------------------------------------------------ idempotency
def test_duplicate_request_does_not_duplicate_tasks(browser: Browser) -> None:
    # A real double-submit/retry resends the identical body (here: the first message, no session yet).
    first = browser.chat("add task: only once", key="key-0001-abcdef", new=True)
    second = browser.chat("add task: only once", key="key-0001-abcdef", new=True)
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert second.headers.get("idempotent-replay") == "true"
    assert browser.get("/api/tasks").json()["count"] == 1


def test_idempotency_key_reuse_for_different_request_conflicts(browser: Browser) -> None:
    browser.chat("add task: A", key="key-0002-abcdef")
    response = browser.chat("add task: B", key="key-0002-abcdef")
    assert response.status_code == 409
    assert browser.get("/api/tasks").json()["count"] == 1


# ------------------------------------------------------------------ history (FR-05)
def test_history_is_saved_and_can_be_cleared(browser: Browser) -> None:
    browser.ok("help")
    browser.ok("What time is it?")
    sid = browser.session_id
    messages = browser.get(f"/api/sessions/{sid}/messages").json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    assert messages[1]["source"] == "fake"
    response = browser.client.delete(f"/api/sessions/{sid}", headers=browser.headers())
    assert response.json() == {"session_id": sid, "status": "cleared", "deleted_messages": 4}
    assert browser.get(f"/api/sessions/{sid}/messages").status_code == 404
    assert browser.client.delete(f"/api/sessions/{sid}", headers=browser.headers()).status_code == 404


def test_clear_history_via_chat_needs_confirmation(browser: Browser) -> None:
    browser.ok("help")
    reply = browser.ok("clear history")
    approval = pending_approval(reply)
    assert approval["summary"] == "Clear this conversation's history (3 messages)"
    assert len(browser.get(f"/api/sessions/{browser.session_id}/messages").json()["messages"]) == 4
    result = browser.decide(approval["id"]).json()
    assert result["action"]["status"] == "ok"
    assert browser.get(f"/api/sessions/{browser.session_id}/messages").json()["messages"] == []


# ------------------------------------------------------------------ rate limiting
def test_rate_limit(tmp_path: Path) -> None:
    b = Browser(create_app(make_settings(tmp_path, rate_limit_per_minute=2), clock=FakeClock()))
    assert b.chat("help").status_code == 200
    assert b.chat("help").status_code == 200
    limited = b.chat("help")
    assert limited.status_code == 429 and limited.json()["error"]["code"] == "rate_limited"


# ------------------------------------------------------------------ approval protocol
def _note_with_pending_delete(browser: Browser) -> dict:
    browser.ok("remember: Prefer Arabic")
    reply = browser.ok("delete note 1")
    assert "Prefer Arabic" in reply["reply"]  # the target is shown before confirming
    return pending_approval(reply)


def test_approve_deletes_exactly_once(browser: Browser) -> None:
    approval = _note_with_pending_delete(browser)
    assert approval["id"].startswith("apr_")
    first = browser.decide(approval["id"])
    assert first.status_code == 200 and first.json()["action"]["status"] == "ok"
    assert browser.get("/api/notes").json()["count"] == 0
    replay = browser.decide(approval["id"])
    assert replay.status_code == 409 and replay.json()["error"]["code"] == "approval_already_used"


def test_reject_keeps_data(browser: Browser) -> None:
    approval = _note_with_pending_delete(browser)
    result = browser.decide(approval["id"], "reject").json()
    assert result["status"] == "rejected" and result["action"]["status"] == "rejected"
    assert browser.get("/api/notes").json()["count"] == 1
    assert browser.decide(approval["id"]).status_code == 409


def test_foreign_session_cannot_use_approval(browser: Browser) -> None:
    approval = _note_with_pending_delete(browser)
    owner_session = browser.session_id
    other = browser.ok("help", new=True)["session_id"]
    response = browser.decide(approval["id"], session_id=other)
    assert response.status_code == 403 and response.json()["error"]["code"] == "approval_foreign"
    browser.session_id = owner_session
    assert browser.get("/api/notes").json()["count"] == 1


def test_expired_approval_rejected(browser: Browser, clock: FakeClock) -> None:
    approval = _note_with_pending_delete(browser)
    clock.advance(301)
    response = browser.decide(approval["id"])
    assert response.status_code == 409 and response.json()["error"]["code"] == "approval_expired"
    assert browser.get("/api/notes").json()["count"] == 1
    assert browser.decide(approval["id"]).json()["error"]["code"] == "approval_already_used"


def test_client_cannot_alter_approved_arguments(browser: Browser) -> None:
    approval = _note_with_pending_delete(browser)
    response = browser.client.post(
        f"/api/approvals/{approval['id']}",
        json={"session_id": browser.session_id, "decision": "approve", "args": {"note_id": 99}},
        headers=browser.headers(),
    )
    assert response.status_code == 422
    assert browser.get("/api/notes").json()["count"] == 1


def test_tampered_stored_arguments_detected(browser: Browser) -> None:
    approval = _note_with_pending_delete(browser)
    db = browser.app.state.services.db
    with db.transaction() as conn:
        conn.execute("UPDATE pending_actions SET args_json = ? WHERE id = ?",
                     (json.dumps({"note_id": 2}), approval["id"]))
    response = browser.decide(approval["id"])
    assert response.status_code == 409 and response.json()["error"]["code"] == "approval_tampered"


def test_unknown_or_malformed_approval_ids(browser: Browser) -> None:
    browser.ok("help")
    assert browser.decide("apr_" + "x" * 24).status_code == 404
    assert browser.decide("../../etc").status_code in (404, 422)


def test_approval_requires_csrf(browser: Browser) -> None:
    approval = _note_with_pending_delete(browser)
    response = browser.client.post(f"/api/approvals/{approval['id']}",
                                   json={"session_id": browser.session_id, "decision": "approve"})
    assert response.status_code == 403
    assert browser.get("/api/notes").json()["count"] == 1


def test_delete_missing_note_reports_not_found_without_pending_action(browser: Browser) -> None:
    reply = browser.ok("delete note 77")
    assert reply["actions"][0]["status"] == "error" and reply["actions"][0]["error_code"] == "not_found"
    # 0.5 (AUDIT-001): the objective ("delete note 77") was not achieved; the checked outcome is appended.
    assert reply["reply"].startswith("Note #77 was not found.")
    assert "Outcome: not achieved." in reply["reply"] and reply["run_state"] == "failed"
    run = browser.client.get(f"/api/runs/{reply['run_id']}").json()
    assert run["outcome"] == "FAILED"
