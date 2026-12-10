from __future__ import annotations

import asyncio

import pytest

from app.providers.base import ChatMessage, ProviderRequest, ToolResult
from app.providers.fake import FakeProvider, parse_command


@pytest.mark.parametrize(
    ("text", "lang", "calls"),
    [
        ("What time is it?", "en", (("get_time", {}),)),
        ("Wie spät ist es?", "de", (("get_time", {}),)),
        ("كم الساعة؟", "ar", (("get_time", {}),)),
        ("كَمِ السَّاعَةُ الآنَ؟", "ar", (("get_time", {}),)),
        ("Add a task: Study integration", "en", (("create_task", {"title": "Study integration"}),)),
        ("aufgabe: Bewerbung schreiben", "de", (("create_task", {"title": "Bewerbung schreiben"}),)),
        ("أضف مهمة: مراجعة الامتحان", "ar", (("create_task", {"title": "مراجعة الامتحان"}),)),
        ("List tasks", "en", (("list_tasks", {}),)),
        ("Aufgaben", "de", (("list_tasks", {}),)),
        ("المهام", "ar", (("list_tasks", {}),)),
        ("List tasks and notes", "en", (("list_tasks", {}), ("list_notes", {}))),
        ("Save an explicit note: Prefer Arabic", "en", (("save_note", {"text": "Prefer Arabic"}),)),
        ("remember: Prefer Arabic", "en", (("save_note", {"text": "Prefer Arabic"}),)),
        ("merke: Termin am Montag", "de", (("save_note", {"text": "Termin am Montag"}),)),
        ("تذكّر: أفضّل العربية", "ar", (("save_note", {"text": "أفضّل العربية"}),)),
        ("complete task 1", "en", (("complete_task", {"task_id": 1}),)),
        ("mark task 12 as done", "en", (("complete_task", {"task_id": 12}),)),
        ("erledige 3", "de", (("complete_task", {"task_id": 3}),)),
        ("أنجز المهمة ٤", "ar", (("complete_task", {"task_id": 4}),)),
        ("delete note 2", "en", (("delete_note", {"note_id": 2}),)),
        ("lösche notiz 2", "de", (("delete_note", {"note_id": 2}),)),
        ("احذف الملاحظة رقم ٢", "ar", (("delete_note", {"note_id": 2}),)),
        ("clear history", "en", (("clear_history", {}),)),
        ("امسح السجل", "ar", (("clear_history", {}),)),
    ],
)
def test_grammar(text: str, lang: str, calls: tuple) -> None:
    parsed = parse_command(text)
    assert parsed.lang == lang
    assert parsed.calls == calls


@pytest.mark.parametrize(("text", "lang"), [("help", "en"), ("hilfe", "de"), ("مساعدة", "ar")])
def test_help(text: str, lang: str) -> None:
    parsed = parse_command(text)
    assert parsed.calls == () and parsed.text_key == "help" and parsed.lang == lang


@pytest.mark.parametrize(("text", "lang"), [("tell me a joke", "en"), ("Was kannst du?", "de"), ("مرحبا", "ar")])
def test_unknown_text_gets_language_matched_fallback(text: str, lang: str) -> None:
    parsed = parse_command(text)
    assert parsed.calls == () and parsed.text_key == "unknown" and parsed.lang == lang


def test_command_payload_preserves_unicode_exactly() -> None:
    title = "Lernen: Integration 🚀 – ÄÖÜ ß – مرحبا"
    parsed = parse_command(f"add task: {title}")
    assert parsed.calls[0][1]["title"] == title


def _request(text: str, results: tuple[ToolResult, ...] = (), round_no: int = 0) -> ProviderRequest:
    return ProviderRequest(messages=(ChatMessage("user", text),), tools=(), tool_results=results, round=round_no)


def test_fake_is_deterministic_and_two_phase() -> None:
    provider = FakeProvider()
    first = asyncio.run(provider.complete(_request("add task: A")))
    again = asyncio.run(provider.complete(_request("add task: A")))
    assert first == again
    assert first.text is None and first.tool_calls[0].name == "create_task"

    result = ToolResult("call_1", "create_task", {"title": "A"}, "ok", {"task_id": 7, "title": "A", "due_at": None})
    final = asyncio.run(provider.complete(_request("add task: A", (result,), 1)))
    assert final.tool_calls == ()
    assert final.text == "Task #7 created: A"


def test_fake_reports_actual_failures_not_success() -> None:
    provider = FakeProvider()
    result = ToolResult("call_1", "complete_task", {"task_id": 99}, "error", error_code="not_found")
    final = asyncio.run(provider.complete(_request("complete task 99", (result,), 1)))
    assert final.text == "Task #99 was not found."


def test_fake_is_not_external() -> None:
    provider = FakeProvider()
    assert provider.external is False and provider.kind == "fake" and provider.model is None
