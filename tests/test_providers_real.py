"""Phase 1.1: Gemini (preferred) and OpenAI (optional) adapters - all MOCKED, no network.

These tests verify request/response mapping against the documented formats, structured tool calling,
argument validation, approvals, error handling, retries, budgets and cost tracking. They do not prove
that the live APIs accept the requests: that needs the opt-in live tests (tests/test_live_providers.py).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from app.main import create_app

from .conftest import Browser, FakeClock, make_settings, pending_approval
from .mocks import (
    GEMINI_KEY,
    NETWORK_DOWN,
    OPENAI_KEY,
    MockTransport,
    gemini_call,
    gemini_calls,
    gemini_text,
    http_error,
    openai_call,
    openai_text,
)


def gemini_browser(tmp_path: Path, transport: MockTransport, **settings: Any) -> Browser:
    cfg = make_settings(tmp_path, provider="gemini", gemini_api_key=GEMINI_KEY, **settings)
    return Browser(create_app(cfg, transport=transport, clock=FakeClock()))


def openai_browser(tmp_path: Path, transport: MockTransport, **settings: Any) -> Browser:
    cfg = make_settings(tmp_path, provider="openai", openai_api_key=OPENAI_KEY, allow_paid_usage=True,
                        daily_cost_limit_usd=settings.pop("daily_cost_limit_usd", 1.0), **settings)
    return Browser(create_app(cfg, transport=transport, clock=FakeClock()))


# ------------------------------------------------------------------ Gemini request/response mapping
def test_gemini_tool_call_roundtrip_in_arabic(tmp_path: Path) -> None:
    transport = MockTransport(
        gemini_call("create_task", {"title": "مراجعة مادة التكامل"}, signature="sig-A", call_id="fc-1"),
        gemini_text("تمت إضافة المهمة: مراجعة مادة التكامل"),
    )
    b = gemini_browser(tmp_path, transport)
    reply = b.ok("أضف مهمة لمراجعة مادة التكامل من فضلك")

    assert reply["reply"] == "تمت إضافة المهمة: مراجعة مادة التكامل"
    assert reply["provider"] == {"name": "gemini", "kind": "real", "model": "gemini-3.5-flash", "external": True}
    assert reply["actions"][0]["tool"] == "create_task" and reply["actions"][0]["status"] == "ok"
    assert b.get("/api/tasks").json()["tasks"][0]["title"] == "مراجعة مادة التكامل"

    first, second = transport.calls
    assert first["url"].endswith("/v1beta/models/gemini-3.5-flash:generateContent")
    assert GEMINI_KEY not in first["url"] and first["headers"]["x-goog-api-key"] == GEMINI_KEY
    body = first["body"]
    assert "Arabic" in body["systemInstruction"]["parts"][0]["text"]
    names = {d["name"] for d in body["tools"][0]["functionDeclarations"]}
    assert {"create_task", "delete_note", "get_time"} <= names
    decl = next(d for d in body["tools"][0]["functionDeclarations"] if d["name"] == "create_task")
    assert "title" not in decl["parametersJsonSchema"]  # presentation keys stripped
    assert decl["parametersJsonSchema"]["properties"]["title"]["maxLength"] == 200
    assert body["toolConfig"]["functionCallingConfig"]["mode"] == "AUTO"
    assert body["contents"][-1] == {"role": "user", "parts": [{"text": "أضف مهمة لمراجعة مادة التكامل من فضلك"}]}

    contents = second["body"]["contents"]
    model_turn, result_turn = contents[-2], contents[-1]
    assert model_turn["role"] == "model"
    assert model_turn["parts"][0]["thoughtSignature"] == "sig-A"  # echoed unchanged (required by Gemini 3+)
    assert model_turn["parts"][0]["functionCall"] == {"name": "create_task", "args": {"title": "مراجعة مادة التكامل"},
                                                       "id": "fc-1"}
    assert result_turn["role"] == "user"
    response_part = result_turn["parts"][0]["functionResponse"]
    assert response_part["name"] == "create_task" and response_part["id"] == "fc-1"
    assert response_part["response"]["status"] == "ok"


def test_gemini_parallel_calls_keep_signature_on_first_part(tmp_path: Path) -> None:
    transport = MockTransport(gemini_calls(("list_tasks", {}), ("list_notes", {})), gemini_text("Here you go."))
    b = gemini_browser(tmp_path, transport)
    reply = b.ok("show my tasks and notes")
    assert [a["tool"] for a in reply["actions"]] == ["list_tasks", "list_notes"]
    parts = transport.calls[1]["body"]["contents"][-2]["parts"]
    assert parts[0]["thoughtSignature"] == "sig-parallel" and "thoughtSignature" not in parts[1]


def test_gemini_malformed_arguments_are_denied(tmp_path: Path) -> None:
    transport = MockTransport(gemini_call("complete_task", {"task_id": "first one"}), gemini_text("Sorry."))
    reply = gemini_browser(tmp_path, transport).ok("complete my first task")
    assert reply["actions"][0]["status"] == "denied" and reply["actions"][0]["error_code"] == "invalid_arguments"
    sent = transport.calls[1]["body"]["contents"][-1]["parts"][0]["functionResponse"]["response"]
    assert sent == {"status": "denied", "error_code": "invalid_arguments"}


def test_gemini_unknown_tool_is_denied(tmp_path: Path) -> None:
    transport = MockTransport(gemini_call("run_shell", {"cmd": "del C:\\"}), gemini_text("I cannot do that."))
    reply = gemini_browser(tmp_path, transport).ok("delete my files")
    assert reply["actions"][0]["status"] == "denied" and reply["actions"][0]["error_code"] == "unknown_tool"


def test_gemini_cannot_delete_without_confirmation(tmp_path: Path) -> None:
    transport = MockTransport(
        gemini_call("save_note", {"text": "Prefer Arabic"}), gemini_text("Saved."),
        gemini_call("delete_note", {"note_id": 1}), gemini_text("Understood, I kept the note."),
    )
    b = gemini_browser(tmp_path, transport)
    b.ok("remember that I prefer Arabic")
    reply = b.ok("forget that note")
    approval = pending_approval(reply)
    assert "Prefer Arabic" in approval["summary"]
    assert b.get("/api/notes").json()["count"] == 1
    assert len(transport.calls) == 3 and reply["run_state"] == "awaiting_approval"  # 0.4: stops at the approval
    decided = b.decide(approval["id"], "reject").json()
    # 0.5 (AUDIT-001): the owner refused the only step, so the objective ("forget that note") is BLOCKED
    assert decided["continuation"]["reply"].startswith("Understood, I kept the note.")
    assert "Outcome: blocked" in decided["continuation"]["reply"]
    told = transport.calls[3]["body"]["contents"][-1]["parts"][0]["functionResponse"]["response"]
    assert told["status"] == "denied" and told["error_code"] == "rejected_by_owner"
    assert b.get("/api/notes").json()["count"] == 1


def test_gemini_usage_and_cost_are_tracked_as_free_tier(tmp_path: Path) -> None:
    transport = MockTransport(gemini_text("Hallo!", tokens=(1000, 100)))
    b = gemini_browser(tmp_path, transport)
    b.ok("Hallo")
    usage = b.get("/api/usage").json()
    row = usage["breakdown"][0]
    assert row["provider"] == "gemini" and row["input_tokens"] == 1000 and row["output_tokens"] == 100
    assert row["billed_cost_usd"] == 0.0  # free tier
    assert row["list_cost_usd"] == pytest.approx((1000 * 1.50 + 100 * 9.00) / 1_000_000)
    audit = b.get("/api/audit").json()
    assert audit["summary"]["external_provider_calls"] == 1
    assert any(e["provider"] == "gemini" and e["external"] for e in audit["events"])


# ------------------------------------------------------------------ failures, retries, no failover
def test_rate_limit_is_retried_once_then_succeeds(tmp_path: Path) -> None:
    transport = MockTransport(http_error(429, retry_after="0"), gemini_text("ok"))
    reply = gemini_browser(tmp_path, transport).ok("hi")
    assert reply["reply"] == "ok" and len(transport.calls) == 2


def test_rate_limit_exhausted_returns_429(tmp_path: Path) -> None:
    transport = MockTransport(http_error(429, retry_after="0"))
    response = gemini_browser(tmp_path, transport).chat("hi")
    assert response.status_code == 429 and response.json()["error"]["code"] == "provider_rate_limited"
    assert len(transport.calls) == 2  # 1 try + JARVIS_PROVIDER_MAX_RETRIES=1


def test_server_error_retried_once(tmp_path: Path) -> None:
    transport = MockTransport(http_error(503), gemini_text("recovered"))
    assert gemini_browser(tmp_path, transport).ok("hi")["reply"] == "recovered"


def test_auth_error_is_not_retried(tmp_path: Path) -> None:
    transport = MockTransport(http_error(403))
    response = gemini_browser(tmp_path, transport).chat("hi")
    assert response.status_code == 503 and response.json()["error"]["code"] == "provider_auth_failed"
    assert len(transport.calls) == 1


def test_retries_can_be_disabled(tmp_path: Path) -> None:
    transport = MockTransport(http_error(500))
    gemini_browser(tmp_path, transport, provider_max_retries=0).chat("hi")
    assert len(transport.calls) == 1


def test_network_failure(tmp_path: Path) -> None:
    transport = MockTransport(NETWORK_DOWN)
    response = gemini_browser(tmp_path, transport).chat("hi")
    assert response.status_code == 503 and response.json()["error"]["code"] == "provider_unreachable"


def test_safety_block_is_reported(tmp_path: Path) -> None:
    from app.providers.http import HttpResponse

    transport = MockTransport(HttpResponse(200, {"promptFeedback": {"blockReason": "SAFETY"}}))
    response = gemini_browser(tmp_path, transport).chat("hi")
    assert response.json()["error"]["code"] == "provider_blocked"


def test_no_automatic_failover_to_a_billable_provider(tmp_path: Path) -> None:
    transport = MockTransport(http_error(500))
    b = gemini_browser(tmp_path, transport, openai_api_key=OPENAI_KEY, allow_paid_usage=True,
                       daily_cost_limit_usd=5.0)
    assert b.chat("hi").status_code == 503
    assert all("generativelanguage.googleapis.com" in call["url"] for call in transport.calls)
    assert b.get("/api/providers").json()["active"]["name"] == "gemini"


def test_api_keys_never_appear_in_logs_or_errors(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    transport = MockTransport(http_error(401))
    response = gemini_browser(tmp_path, transport).chat("hi")
    logging.getLogger("jarvis").warning("debug dump with %s", GEMINI_KEY)
    assert GEMINI_KEY not in response.text and GEMINI_KEY not in caplog.text


# ------------------------------------------------------------------ budgets
def test_daily_request_budget_blocks_external_calls(tmp_path: Path) -> None:
    transport = MockTransport(gemini_text("one"))
    b = gemini_browser(tmp_path, transport, daily_request_budget=1)
    assert b.chat("first").status_code == 200
    blocked = b.chat("second")
    assert blocked.status_code == 429 and blocked.json()["error"]["code"] == "budget_exhausted"
    assert len(transport.calls) == 1


def test_daily_token_budget_blocks_external_calls(tmp_path: Path) -> None:
    transport = MockTransport(gemini_text("big", tokens=(900, 200)))
    b = gemini_browser(tmp_path, transport, daily_token_budget=1000)
    assert b.chat("first").status_code == 200
    assert b.chat("second").json()["error"]["code"] == "budget_exhausted"


def test_paid_cost_limit_blocks_further_calls(tmp_path: Path) -> None:
    transport = MockTransport(openai_text("hello", tokens=(1000, 1000)))
    b = openai_browser(tmp_path, transport, daily_cost_limit_usd=0.001)
    assert b.chat("first").status_code == 200  # costs 0.00525 USD at list price
    blocked = b.chat("second")
    assert blocked.status_code == 429 and blocked.json()["error"]["code"] == "cost_limit_reached"
    assert len(transport.calls) == 1
    row = b.get("/api/usage").json()["breakdown"][0]
    assert row["billable"] == 1 and row["billed_cost_usd"] == pytest.approx(0.00525)


# ------------------------------------------------------------------ OpenAI mapping
def test_openai_responses_api_roundtrip(tmp_path: Path) -> None:
    transport = MockTransport(openai_call("create_task", {"title": "Steuererklärung"}), openai_text("Erledigt."))
    b = openai_browser(tmp_path, transport)
    reply = b.ok("Erstelle eine Aufgabe: Steuererklärung")
    assert reply["actions"][0]["status"] == "ok" and reply["reply"] == "Erledigt."

    first, second = transport.calls
    assert first["url"] == "https://api.openai.com/v1/responses"
    assert first["headers"]["Authorization"] == f"Bearer {OPENAI_KEY}"
    body = first["body"]
    assert body["store"] is False and body["include"] == ["reasoning.encrypted_content"]
    assert "German" in body["instructions"]
    tool = next(t for t in body["tools"] if t["name"] == "create_task")
    assert tool["type"] == "function" and tool["strict"] is False and "parameters" in tool

    items = second["body"]["input"]
    kinds = [item.get("type", item.get("role")) for item in items]
    assert kinds[-3:] == ["reasoning", "function_call", "function_call_output"]
    assert items[-1]["call_id"] == "call_1" and '"status": "ok"' in items[-1]["output"]


def test_openai_unparseable_arguments_are_denied(tmp_path: Path) -> None:
    transport = MockTransport(openai_call("create_task", "{not json"), openai_text("Sorry."))
    reply = openai_browser(tmp_path, transport).ok("add a task")
    assert reply["actions"][0]["status"] == "denied"


# ------------------------------------------------------------------ provider settings API
def test_selecting_billable_provider_is_refused_without_paid_flag(tmp_path: Path) -> None:
    b = gemini_browser(tmp_path, MockTransport(gemini_text("x")), openai_api_key=OPENAI_KEY)
    response = b.client.post("/api/providers/select", json={"provider": "openai"}, headers=b.headers())
    assert response.status_code == 409 and "billable" in response.json()["error"]["detail"]
    status = b.get("/api/providers").json()
    openai_entry = next(p for p in status["providers"] if p["name"] == "openai")
    assert openai_entry["billable"] is True and openai_entry["selectable"] is False
    assert status["automatic_failover"] is False


def test_select_unconfigured_provider_refused(browser: Browser) -> None:
    response = browser.client.post("/api/providers/select", json={"provider": "gemini"}, headers=browser.headers())
    assert response.status_code == 409 and "API key" in response.json()["error"]["detail"]


def test_select_model_outside_allowed_list_refused(tmp_path: Path) -> None:
    b = gemini_browser(tmp_path, MockTransport(gemini_text("x")))
    response = b.client.post("/api/providers/select", json={"provider": "gemini", "model": "gemini-ultra-x"},
                             headers=b.headers())
    assert response.status_code == 409


def test_selection_persists_and_falls_back_safely(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path, gemini_api_key=GEMINI_KEY)  # env default: fake
    b = Browser(create_app(cfg, transport=MockTransport(gemini_text("x")), clock=FakeClock()))
    response = b.client.post("/api/providers/select", json={"provider": "gemini", "model": "gemini-3.1-flash-lite"},
                             headers=b.headers())
    assert response.status_code == 200 and response.json()["active"]["model"] == "gemini-3.1-flash-lite"
    # restart with the same key: selection kept
    b2 = Browser(create_app(cfg, transport=MockTransport(gemini_text("x")), clock=FakeClock()))
    assert b2.get("/api/providers").json()["active"]["name"] == "gemini"
    # restart without the key: falls back to the env provider (fake), never to another cloud provider
    b3 = Browser(create_app(make_settings(tmp_path), clock=FakeClock()))
    status = b3.get("/api/providers").json()
    assert status["active"]["name"] == "fake" and "ignored" in status["notice"]


def test_provider_check_uses_no_tokens(tmp_path: Path) -> None:
    from app.providers.http import HttpResponse

    listing = HttpResponse(200, {"models": [{"name": "models/gemini-3.5-flash",
                                             "supportedGenerationMethods": ["generateContent"]}]})
    transport = MockTransport(listing)
    b = gemini_browser(tmp_path, transport)
    result = b.client.post("/api/providers/check", json={"provider": "gemini"}, headers=b.headers()).json()
    assert result["model_available"] is True and result["supports_generate_content"] is True
    assert transport.calls[0]["method"] == "GET" and transport.calls[0]["url"].endswith("/models?pageSize=1000")
    assert b.get("/api/usage").json()["breakdown"] == []


def test_free_tier_data_use_notice_is_disclosed(tmp_path: Path) -> None:
    status = gemini_browser(tmp_path, MockTransport(gemini_text("x"))).get("/api/providers").json()
    assert "improve" in status["active"]["data_use"] and status["active"]["billable"] is False
