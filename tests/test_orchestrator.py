"""Agent loop limits and provider-failure behaviour, using scripted stub providers."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.main import create_app
from app.providers.base import ProviderError, ProviderRequest, ProviderResponse, ToolCall

from .conftest import Browser, FakeClock, make_settings


class Scripted:
    """Returns the scripted responses in order; records every request it receives."""

    name = "stub"
    kind = "real"
    model = "stub-model"
    external = False

    def __init__(self, *responses: ProviderResponse | Exception, external: bool = False, delay: float = 0) -> None:
        self.responses = list(responses)
        self.requests: list[ProviderRequest] = []
        self.external = external
        self.delay = delay

    async def complete(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item


def call(name: str, **arguments: object) -> ProviderResponse:
    return ProviderResponse(tool_calls=(ToolCall(id=f"c_{name}", name=name, arguments=dict(arguments)),))


def browser_for(tmp_path: Path, provider: Scripted, **settings: object) -> Browser:
    return Browser(create_app(make_settings(tmp_path, **settings), provider=provider, clock=FakeClock()))


def test_loop_stops_after_max_tool_rounds(tmp_path: Path) -> None:
    provider = Scripted(call("get_time"))  # a model that never stops calling tools
    b = browser_for(tmp_path, provider, max_tool_rounds=4)
    reply = b.ok("loop forever")
    assert reply["partial"] is True and reply["error_code"] == "max_tool_rounds"
    assert len(reply["actions"]) == 4
    assert len(provider.requests) == 5  # 4 tool rounds + 1 call whose proposal is refused
    assert reply["reply_source"] == "system"


def test_final_answer_sees_actual_results(tmp_path: Path) -> None:
    provider = Scripted(call("create_task", title="Real"), ProviderResponse(text="done"))
    b = browser_for(tmp_path, provider)
    reply = b.ok("please add Real")
    assert reply["reply"] == "done" and reply["partial"] is False
    second_request = provider.requests[1]
    assert second_request.tool_results[0].status == "ok"
    assert second_request.tool_results[0].output["title"] == "Real"
    assert reply["provider"] == {"name": "stub", "kind": "real", "model": "stub-model", "external": False}


def test_unknown_tool_proposal_is_denied_and_audited(tmp_path: Path) -> None:
    provider = Scripted(call("run_shell", cmd="format c:"), ProviderResponse(text="ok"))
    b = browser_for(tmp_path, provider)
    reply = b.ok("do something")
    assert reply["actions"][0]["status"] == "denied"
    assert reply["actions"][0]["error_code"] == "unknown_tool"
    events = b.get("/api/audit").json()["events"]
    assert any(e["tool"] == "run_shell" and e["status"] == "denied" for e in events)


def test_malformed_arguments_from_model_are_denied(tmp_path: Path) -> None:
    provider = Scripted(call("complete_task", task_id="1; DROP TABLE tasks"), ProviderResponse(text="ok"))
    reply = browser_for(tmp_path, provider).ok("x")
    assert reply["actions"][0]["status"] == "denied"
    assert reply["actions"][0]["error_code"] == "invalid_arguments"


def test_model_cannot_delete_without_confirmation(tmp_path: Path) -> None:
    provider = Scripted(call("save_note", text="keep me"), ProviderResponse(text="saved"),
                        call("delete_note", note_id=1), ProviderResponse(text="asked"))
    b = browser_for(tmp_path, provider)
    b.ok("save")
    reply = b.ok("delete")
    assert reply["actions"][0]["status"] == "pending_approval"
    assert [n["text"] for n in b.get("/api/notes").json()["notes"]] == ["keep me"]


def test_too_many_calls_in_one_round_are_denied(tmp_path: Path) -> None:
    calls = tuple(ToolCall(id=f"c{i}", name="get_time", arguments={}) for i in range(6))
    provider = Scripted(ProviderResponse(tool_calls=calls), ProviderResponse(text="ok"))
    reply = browser_for(tmp_path, provider, max_calls_per_round=4).ok("x")
    statuses = [a["status"] for a in reply["actions"]]
    assert statuses == ["ok"] * 4 + ["denied"] * 2


def test_provider_timeout_returns_503_and_cancels(tmp_path: Path) -> None:
    provider = Scripted(ProviderResponse(text="late"), delay=1.0)
    b = browser_for(tmp_path, provider, provider_timeout_s=0.05)
    response = b.chat("hello")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "provider_timeout"
    assert "Traceback" not in response.text


def test_provider_error_returns_503(tmp_path: Path) -> None:
    b = browser_for(tmp_path, Scripted(ProviderError("upstream_500")))
    response = b.chat("hello")
    assert response.status_code == 503 and response.json()["error"]["code"] == "provider_error"


def test_unexpected_provider_exception_is_contained(tmp_path: Path) -> None:
    b = browser_for(tmp_path, Scripted(RuntimeError("secret internals sk-abcdefghijklmnop")))
    response = b.chat("hello")
    assert response.status_code == 503
    assert "secret internals" not in response.text and "sk-" not in response.text


def test_provider_failure_after_side_effects_reports_partial_completion(tmp_path: Path) -> None:
    provider = Scripted(call("create_task", title="Happened"), ProviderError("boom"))
    b = browser_for(tmp_path, provider)
    reply = b.ok("x")
    assert reply["partial"] is True and reply["error_code"] == "provider_error"
    assert reply["actions"][0]["status"] == "ok"
    assert b.get("/api/tasks").json()["count"] == 1


def test_request_deadline_is_enforced(tmp_path: Path) -> None:
    provider = Scripted(ProviderResponse(text="late"), delay=1.0)
    b = browser_for(tmp_path, provider, request_deadline_s=0.05)
    response = b.chat("hello")
    assert response.status_code == 503


def test_external_budget_blocks_new_calls(tmp_path: Path) -> None:
    provider = Scripted(ProviderResponse(text="hi", input_tokens=10, output_tokens=5), external=True)
    b = browser_for(tmp_path, provider, daily_request_budget=1)
    assert b.chat("one").status_code == 200
    blocked = b.chat("two")
    assert blocked.status_code == 429 and blocked.json()["error"]["code"] == "budget_exhausted"
    assert len(provider.requests) == 1  # the provider was not contacted again
    audit = b.get("/api/audit").json()
    assert audit["usage_today"]["requests"] == 1 and audit["usage_today"]["input_tokens"] == 10
    assert audit["summary"]["external_provider_calls"] == 1


def test_context_is_bounded(tmp_path: Path) -> None:
    provider = Scripted(ProviderResponse(text="ok"))
    b = browser_for(tmp_path, provider, history_messages=12, history_max_chars=600)
    for i in range(10):
        b.ok(f"message {i} " + "x" * 50)
    sent = provider.requests[-1].messages
    assert len(sent) <= 12
    assert sum(len(m.content) for m in sent) <= 600
    assert sent[-1].content.startswith("message 9")


@pytest.mark.parametrize("bad", [ProviderResponse(text=None, tool_calls=("not a call",))])  # type: ignore[arg-type]
def test_malformed_provider_response_is_rejected(tmp_path: Path, bad: ProviderResponse) -> None:
    response = browser_for(tmp_path, Scripted(bad)).chat("x")
    assert response.status_code == 503
