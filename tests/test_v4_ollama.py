"""0.4 optional local provider (Ollama). The Ollama server is MOCKED (documented request/response shapes);
no local model runs in the build workspace."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.config import Settings
from app.main import create_app
from app.providers.http import HttpResponse
from app.providers.ollama import OllamaProvider, is_local

from .conftest import Browser, FakeClock, make_settings
from .mocks import MockTransport


def ollama_call(name: str, args: dict[str, Any]) -> HttpResponse:
    return HttpResponse(200, {"model": "qwen3:4b", "message": {"role": "assistant", "content": "",
                                                              "tool_calls": [{"function": {"name": name, "arguments": args}}]},
                              "done": True, "prompt_eval_count": 120, "eval_count": 12})


def ollama_text(text: str) -> HttpResponse:
    return HttpResponse(200, {"model": "qwen3:4b", "message": {"role": "assistant", "content": text},
                              "done": True, "prompt_eval_count": 200, "eval_count": 30})


def browser_for(tmp_path: Path, transport: MockTransport, **kw: Any) -> Browser:
    cfg = make_settings(tmp_path, provider="ollama", ollama_model="qwen3:4b", **kw)
    return Browser(create_app(cfg, transport=transport, clock=FakeClock()))


def test_ollama_runs_tools_locally_with_the_documented_request_shape(tmp_path: Path) -> None:
    transport = MockTransport(ollama_call("create_task", {"title": "Statistik lernen"}), ollama_text("Erledigt."))
    b = browser_for(tmp_path, transport)
    reply = b.ok("Erstelle eine Aufgabe: Statistik lernen")
    assert reply["reply"] == "Erledigt." and reply["actions"][0]["status"] == "ok"
    first, second = transport.bodies()
    assert transport.calls[0]["url"] == "http://127.0.0.1:11434/api/chat"
    assert first["stream"] is False and first["model"] == "qwen3:4b"
    assert first["messages"][0]["role"] == "system" and first["tools"][0]["type"] == "function"
    assistant, tool = second["messages"][-2:]
    assert assistant["tool_calls"][0]["function"] == {"name": "create_task", "arguments": {"title": "Statistik lernen"}}
    assert tool["role"] == "tool" and '"status": "ok"' in tool["content"]
    assert reply["provider"]["external"] is False and reply["provider"]["name"] == "ollama"
    usage = b.get("/api/usage").json()
    assert usage.get("today", {}).get("requests", 0) == 0  # local calls do not count against cloud budgets


def test_ollama_is_free_and_selectable_without_paid_usage(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, ollama_model="llama3.2:3b")
    from app.providers.policy import is_billable, provider_problem

    assert provider_problem(settings, "ollama") is None and is_billable(settings, "ollama") is False
    assert "needs a local model" in (provider_problem(make_settings(tmp_path / "x"), "ollama") or "")
    with pytest.raises(ValueError):
        Settings(_env_file=None, db_path=tmp_path / "y.db", provider="ollama")  # no model configured


def test_remote_ollama_counts_as_external(tmp_path: Path) -> None:
    assert is_local("http://127.0.0.1:11434") and is_local("http://localhost:11434")
    assert not is_local("http://192.168.1.20:11434")
    provider = OllamaProvider("http://192.168.1.20:11434", "m")
    assert provider.external is True


def test_ollama_check_lists_local_models_without_generating() -> None:
    import asyncio

    transport = MockTransport(HttpResponse(200, {"models": [{"name": "qwen3:4b"}, {"name": "llama3.2:latest"}]}))
    result = asyncio.run(OllamaProvider("http://127.0.0.1:11434", "llama3.2", transport=transport).check())
    assert result["model_available"] is True and transport.calls[0]["url"].endswith("/api/tags")


def test_unparseable_ollama_arguments_are_refused_by_the_policy(tmp_path: Path) -> None:
    broken = HttpResponse(200, {"message": {"role": "assistant", "content": "",
                                            "tool_calls": [{"function": {"name": "create_task",
                                                                         "arguments": "{not json"}}]}})
    transport = MockTransport(broken, ollama_text("Sorry."))
    reply = browser_for(tmp_path, transport).ok("add a task")
    assert reply["actions"][0]["status"] == "denied" and reply["actions"][0]["error_code"] == "invalid_arguments"
