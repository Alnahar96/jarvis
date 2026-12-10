"""Deterministic, offline fake provider with a documented command grammar (docs/COMMAND_GRAMMAR.md).

It behaves like a tool-calling model: round 0 proposes structured tool calls parsed from the user's
command; the next round turns the server's *actual* tool results into a reply. Same input -> same
output. It never touches the network.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from ..i18n import detect_language, t
from ..replies import format_tool_result
from .base import ProviderRequest, ProviderResponse, ToolCall

_TASHKEEL = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_TRAILING_PUNCT = re.compile(r"[\s?!.؟،,]+$")


def fold(text: str) -> str:
    """Normalization for keyword matching only (never applied to stored content)."""
    s = unicodedata.normalize("NFC", text).strip().lower()
    s = _TASHKEEL.sub("", s)
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    s = re.sub(r"\s+", " ", s)
    return _TRAILING_PUNCT.sub("", s)


# Exact commands, written in folded form.
KEYWORDS: dict[str, dict[str, tuple[str, ...]]] = {
    "time": {
        "en": ("what time is it", "what's the time", "whats the time", "what is the time", "time",
               "current time"),
        "de": ("wie spät ist es", "wie spaet ist es", "wie viel uhr ist es", "wieviel uhr ist es",
               "uhrzeit"),
        "ar": ("كم الساعة", "كم الساعة الان", "ما الوقت", "ما الوقت الان", "الوقت"),
    },
    "list_tasks": {
        "en": ("list tasks", "list my tasks", "tasks", "show tasks", "show my tasks", "my tasks"),
        "de": ("aufgaben", "zeige aufgaben", "zeig aufgaben", "aufgaben anzeigen", "meine aufgaben"),
        "ar": ("المهام", "اعرض المهام", "عرض المهام", "مهامي"),
    },
    "list_notes": {
        "en": ("list notes", "list my notes", "notes", "show notes", "show my notes", "my notes"),
        "de": ("notizen", "zeige notizen", "zeig notizen", "notizen anzeigen", "meine notizen"),
        "ar": ("الملاحظات", "اعرض الملاحظات", "عرض الملاحظات", "ملاحظاتي"),
    },
    "list_all": {
        "en": ("list tasks and notes", "show tasks and notes", "tasks and notes"),
        "de": ("aufgaben und notizen", "zeige aufgaben und notizen"),
        "ar": ("المهام والملاحظات", "اعرض المهام والملاحظات"),
    },
    "clear_history": {
        "en": ("clear history", "clear conversation", "clear chat history", "clear the history"),
        "de": ("verlauf löschen", "lösche verlauf", "lösche den verlauf", "verlauf leeren"),
        "ar": ("امسح السجل", "مسح السجل", "امسح المحادثة", "احذف السجل"),
    },
    "list_memories": {
        "en": ("memories", "list memories", "show memories", "my memories", "what do you remember"),
        "de": ("erinnerungen", "gedächtnis", "zeige erinnerungen", "was weißt du über mich"),
        "ar": ("الذكريات", "ذكرياتي", "الذاكره", "اعرض الذكريات", "ماذا تتذكر"),
    },
    "system_status": {
        "en": ("system status", "status of the system", "cpu usage"),
        "de": ("systemstatus", "system status", "auslastung"),
        "ar": ("حالة النظام", "حاله النظام"),
    },
    "capture_screen": {
        "en": ("screenshot", "what is on my screen", "inspect the active window"),
        "de": ("bildschirmfoto", "was ist auf meinem bildschirm"),
        "ar": ("لقطة شاشة", "لقطه شاشه", "ماذا يوجد على شاشتي"),
    },
    "list_windows": {
        "en": ("windows", "list windows", "open windows"),
        "de": ("fenster", "offene fenster"),
        "ar": ("النوافذ", "النوافذ المفتوحة"),
    },
    "list_authorized_folders": {
        "en": ("folders", "my folders", "authorized folders"),
        "de": ("ordner", "meine ordner", "freigegebene ordner"),
        "ar": ("المجلدات", "مجلداتي"),
    },
    "help": {
        "en": ("help", "commands"),
        "de": ("hilfe", "befehle"),
        "ar": ("مساعدة", "الاوامر"),
    },
}

# Commands with free text after a colon, matched on the original text (content is preserved).
_COLON = r"\s*[:：]\s*(?P<arg>.+)$"
_COLON_OPTIONAL = r"\s*[:：]?\s*(?P<arg>.+?)[\s?؟.!]*$"
TEXT_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (tool, lang, re.compile(pattern + (_COLON_OPTIONAL if tool == "search_memory" else _COLON),
                            re.IGNORECASE | re.DOTALL))
    for tool, lang, pattern in (
        ("create_task", "en",
         r"^(?:please\s+)?(?:add(?:\s+a)?(?:\s+new)?\s+task|create(?:\s+a)?\s+task|new\s+task|task)"),
        ("create_task", "de",
         r"^(?:neue\s+aufgabe|aufgabe(?:\s+hinzufügen)?|füge\s+(?:eine\s+)?aufgabe\s+hinzu)"),
        ("create_task", "ar", r"^(?:[أاإ]ضف\s+مهمة(?:\s+جديدة)?|مهمة(?:\s+جديدة)?)"),
        ("save_note", "en",
         r"^(?:please\s+)?(?:remember(?:\s+this)?|(?:save|add)(?:\s+an?)?(?:\s+explicit)?\s+note|note)"),
        ("save_note", "de", r"^(?:merke(?:\s+dir)?|notiz|speichere(?:\s+eine)?\s+notiz)"),
        ("save_note", "ar", "^(?:تذكّ?ر|[اإأ]حفظ\\s+ملاحظة|ملاحظة)"),
        ("search_memory", "en", r"^(?:search memory|recall|what do you remember about|what do you know about)"),
        ("search_memory", "de", r"^(?:suche im gedächtnis|erinnerst du dich an|was weißt du über)"),
        ("search_memory", "ar", r"^(?:[اإأ]بحث في الذاكرة|ماذا تتذكر عن|ماذا تعرف عن)"),
        ("save_memory:preference", "en", r"^(?:preference|my preference)"),
        ("save_memory:preference", "de", r"^(?:vorliebe|präferenz)"),
        ("save_memory:preference", "ar", r"^(?:تفضيل|[أا]فضلي)"),
        ("save_memory:project", "en", r"^(?:project|project note)"),
        ("save_memory:project", "de", r"^(?:projekt|projektnotiz)"),
        ("save_memory:project", "ar", r"^(?:مشروع|ملاحظة مشروع)"),
    )
)

# Commands with a numeric ID, matched on folded text. \d also matches Arabic-Indic digits.
_ID = r"\s*#?\s*(?P<id>\d+)"
ID_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (tool, lang, re.compile(pattern))
    for tool, lang, pattern in (
        ("complete_task", "en", r"^(?:mark\s+)?(?:task)?" + _ID + r"\s+(?:as\s+)?(?:complete|completed|done)$"),
        ("complete_task", "en", r"^(?:complete|finish|done)(?:\s+task)?" + _ID + r"$"),
        ("complete_task", "de", r"^(?:erledige|erledigt)(?:\s+aufgabe)?" + _ID + r"$"),
        ("complete_task", "de", r"^aufgabe" + _ID + r"\s+(?:ist\s+)?erledigt$"),
        ("complete_task", "ar", r"^(?:انجز|اكمل)(?:\s+المهمة)?(?:\s*رقم)?" + _ID + r"$"),
        ("delete_note", "en", r"^(?:delete|remove|forget)\s+note" + _ID + r"$"),
        ("delete_note", "de", r"^(?:lösche|entferne)\s+(?:die\s+)?notiz" + _ID + r"$"),
        ("delete_note", "de", r"^notiz" + _ID + r"\s+löschen$"),
        ("delete_note", "ar", r"^(?:احذف|امسح)\s+(?:ال)?ملاحظة(?:\s*رقم)?" + _ID + r"$"),
        ("forget_memory", "en", r"^(?:forget|delete|remove)\s+memory" + _ID + r"$"),
        ("forget_memory", "de", r"^(?:vergiss|lösche)\s+(?:die\s+)?erinnerung" + _ID + r"$"),
        ("forget_memory", "ar", r"^(?:انس|انسى|احذف)\s+(?:ال)?ذكر[ىي](?:\s*رقم)?" + _ID + r"$"),
    )
)


# 0.3 offline commands (docs/COMMAND_GRAMMAR.md): "<command>: <argument>".
V3_RULES: tuple[tuple[str, str, re.Pattern[str], str, dict[str, Any]], ...] = tuple(
    (tool, lang, re.compile(pattern + _COLON, re.IGNORECASE | re.DOTALL), key, extra)
    for tool, lang, pattern, key, extra in (
        ("search_files", "en", r"^(?:find files|search files)", "query", {}),
        ("search_files", "de", r"^(?:dateien suchen|suche dateien)", "query", {}),
        ("search_files", "ar", r"^(?:ابحث عن ملفات|ابحث في الملفات)", "query", {}),
        ("summarize_document", "en", r"^summari[sz]e", "path", {}),
        ("summarize_document", "de", r"^zusammenfassen", "path", {}),
        ("summarize_document", "ar", r"^لخص", "path", {}),
        ("read_document", "en", r"^read", "path", {}),
        ("read_document", "de", r"^lies", "path", {}),
        ("read_document", "ar", r"^اقرأ", "path", {}),
        ("find_duplicates", "en", r"^duplicates", "path", {}),
        ("find_duplicates", "de", r"^duplikate", "path", {}),
        ("find_duplicates", "ar", r"^المكررات", "path", {}),
        ("propose_organization", "en", r"^organi[sz]e", "path", {}),
        ("propose_organization", "de", r"^ordnen", "path", {}),
        ("propose_organization", "ar", r"^نظم", "path", {}),
        ("analyze_project", "en", r"^analy[sz]e project", "path", {}),
        ("analyze_project", "de", r"^projekt analysieren", "path", {}),
        ("analyze_project", "ar", r"^حلل المشروع", "path", {}),
        ("launch_app", "en", r"^open (?:vs ?code|code)", "path", {"app": "vscode"}),
        ("launch_app", "de", r"^(?:öffne|oeffne) (?:vs ?code|code)", "path", {"app": "vscode"}),
        ("launch_app", "ar", r"^افتح (?:vs ?code|code)", "path", {"app": "vscode"}),
        ("research_topic", "en", r"^research", "topic", {}),
        ("research_topic", "de", r"^recherchiere", "topic", {}),
        ("research_topic", "ar", r"^ابحث في الانترنت", "topic", {}),
        ("run_tests", "en", r"^run tests", "path", {}),
        ("run_tests", "de", r"^tests ausführen", "path", {}),
        ("run_tests", "ar", r"^شغل الاختبارات", "path", {}),
    )
)


@dataclass(frozen=True)
class ParsedCommand:
    lang: str
    calls: tuple[tuple[str, dict[str, Any]], ...] = field(default_factory=tuple)
    text_key: str | None = None  # "help" or "unknown" when no tool is needed


def parse_command(text: str) -> ParsedCommand:
    folded = fold(text)
    for intent, by_lang in KEYWORDS.items():
        for lang, phrases in by_lang.items():
            if folded in phrases:
                if intent == "help":
                    return ParsedCommand(lang, text_key="help")
                if intent == "time":
                    return ParsedCommand(lang, (("get_time", {}),))
                if intent == "list_all":
                    return ParsedCommand(lang, (("list_tasks", {}), ("list_notes", {})))
                if intent == "capture_screen":
                    return ParsedCommand(lang, (("capture_screen", {"target": "active_window"}),))
                return ParsedCommand(lang, ((intent, {}),))

    stripped = unicodedata.normalize("NFC", text).strip()
    for tool, lang, pattern in TEXT_RULES:
        match = pattern.match(stripped)
        if match:
            arg = match.group("arg").strip()
            if tool == "search_memory":
                return ParsedCommand(lang, ((tool, {"query": arg[:200]}),))
            if tool.startswith("save_memory:"):
                return ParsedCommand(lang, (("save_memory", {"content": arg, "category": tool.split(":")[1]}),))
            key = "title" if tool == "create_task" else "text"
            return ParsedCommand(lang, ((tool, {key: arg}),))

    for tool, lang, pattern, key, extra in V3_RULES:
        match = pattern.match(stripped)
        if match:
            return ParsedCommand(lang, ((tool, {key: match.group("arg").strip()[:300], **extra}),))

    for tool, lang, pattern in ID_RULES:
        match = pattern.match(folded)
        if match:
            ident = int(match.group("id"))  # int() understands Arabic-Indic digits too
            key = {"complete_task": "task_id", "delete_note": "note_id", "forget_memory": "memory_id"}[tool]
            return ParsedCommand(lang, ((tool, {key: ident}),))

    return ParsedCommand(detect_language(text), text_key="unknown")


class FakeProvider:
    name = "fake"
    kind = "fake"
    external = False
    model: str | None = None

    async def complete(self, request: ProviderRequest) -> ProviderResponse:
        user_text = next((m.content for m in reversed(request.messages) if m.role == "user"), "")
        command = parse_command(user_text)

        if request.tool_results:
            reply = "\n\n".join(format_tool_result(command.lang, r) for r in request.tool_results)
            return ProviderResponse(text=reply)

        if command.calls:
            calls = tuple(
                ToolCall(id=f"call_{index + 1}", name=name, arguments=dict(arguments))
                for index, (name, arguments) in enumerate(command.calls)
            )
            return ProviderResponse(tool_calls=calls)

        return ProviderResponse(text=t(command.lang, command.text_key or "unknown"))
