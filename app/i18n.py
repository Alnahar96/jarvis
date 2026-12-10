"""Language detection and reply templates for English, German and Arabic (FR-01)."""

from __future__ import annotations

import re

ARABIC_RE = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
GERMAN_HINT_RE = re.compile(
    r"[äöüßÄÖÜ]|\b(?:ich|du|wie|was|ist|und|nicht|bitte|aufgabe|aufgaben|notiz|notizen|uhr|"
    r"uhrzeit|hilfe|lösche|verlauf|merke|erledige|erledigt|zeige|meine)\b",
    re.IGNORECASE,
)
LANGUAGES = ("en", "de", "ar")


def detect_language(text: str) -> str:
    if ARABIC_RE.search(text):
        return "ar"
    if GERMAN_HINT_RE.search(text):
        return "de"
    return "en"


MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "time": "It is {time} on {date} ({tz}).",
        "task_created": "Task #{id} created: {title}",
        "tasks_header": "Your tasks:",
        "tasks_empty": "You have no tasks.",
        "state_open": "open",
        "state_done": "done",
        "task_line": "#{id} [{state}] {title}",
        "task_completed": "Task #{id} marked complete.",
        "task_already_done": "Task #{id} was already complete.",
        "note_saved": "Note #{id} saved: {text}",
        "notes_header": "Your notes:",
        "notes_empty": "You have no saved notes.",
        "note_line": "#{id} {text}",
        "note_deleted": "Note #{id} deleted.",
        "history_cleared": "Conversation history cleared.",
        "pending": "Confirmation required: {summary}. Use the Confirm button below to proceed.",
        "denied": "Not allowed: {reason}.",
        "not_found": "{what} #{id} was not found.",
        "failed": "The action failed ({code}).",
        "rejected": "Cancelled. Nothing was changed.",
        "done_generic": "Done: {tool}.",
        "partial": (
            "Stopped after the maximum number of tool rounds. "
            "Only the actions listed below were actually executed."
        ),
        "provider_failed_partial": (
            "The model provider failed ({code}) after some actions ran. "
            "Only the actions listed below were actually executed."
        ),
        "summary_delete_note": "Delete note #{id}: “{text}”",
        "summary_clear_history": "Clear this conversation's history ({n} messages)",
        "what_task": "Task",
        "what_note": "Note",
        "reason_unknown_tool": "this tool is not available",
        "reason_invalid_arguments": "invalid arguments",
        "reason_too_many_calls": "too many actions in one step",
        "help": (
            "Fake mode understands these fixed commands:\n"
            "• what time is it\n"
            "• add task: <title>\n"
            "• list tasks   (or: list tasks and notes)\n"
            "• complete task <id>\n"
            "• remember: <text>   (or: note: <text>)\n"
            "• list notes\n"
            "• delete note <id>   (asks for confirmation)\n"
            "• clear history   (asks for confirmation)\n"
            "German: hilfe · Arabic: مساعدة"
        ),
        "unknown": (
            "Fake mode only understands fixed commands. Type \"help\" to see them. "
            "(Free-form conversation needs a real model provider.)"
        ),
    },
    "de": {
        "time": "Es ist {time} Uhr am {date} ({tz}).",
        "task_created": "Aufgabe #{id} erstellt: {title}",
        "tasks_header": "Deine Aufgaben:",
        "tasks_empty": "Du hast keine Aufgaben.",
        "state_open": "offen",
        "state_done": "erledigt",
        "task_completed": "Aufgabe #{id} als erledigt markiert.",
        "task_already_done": "Aufgabe #{id} war bereits erledigt.",
        "note_saved": "Notiz #{id} gespeichert: {text}",
        "notes_header": "Deine Notizen:",
        "notes_empty": "Du hast keine gespeicherten Notizen.",
        "note_deleted": "Notiz #{id} gelöscht.",
        "history_cleared": "Gesprächsverlauf gelöscht.",
        "pending": "Bestätigung erforderlich: {summary}. Klicke unten auf „Bestätigen“, um fortzufahren.",
        "denied": "Nicht erlaubt: {reason}.",
        "not_found": "{what} #{id} wurde nicht gefunden.",
        "failed": "Die Aktion ist fehlgeschlagen ({code}).",
        "rejected": "Abgebrochen. Es wurde nichts geändert.",
        "done_generic": "Erledigt: {tool}.",
        "partial": (
            "Nach der maximalen Anzahl an Tool-Runden angehalten. "
            "Nur die unten aufgeführten Aktionen wurden tatsächlich ausgeführt."
        ),
        "provider_failed_partial": (
            "Der Modellanbieter ist fehlgeschlagen ({code}), nachdem einige Aktionen liefen. "
            "Nur die unten aufgeführten Aktionen wurden tatsächlich ausgeführt."
        ),
        "summary_delete_note": "Notiz #{id} löschen: „{text}“",
        "summary_clear_history": "Verlauf dieses Gesprächs löschen ({n} Nachrichten)",
        "what_task": "Aufgabe",
        "what_note": "Notiz",
        "reason_unknown_tool": "dieses Werkzeug ist nicht verfügbar",
        "reason_invalid_arguments": "ungültige Argumente",
        "reason_too_many_calls": "zu viele Aktionen in einem Schritt",
        "help": (
            "Im Fake-Modus verstehe ich diese festen Befehle:\n"
            "• wie spät ist es\n"
            "• aufgabe: <Titel>\n"
            "• aufgaben   (oder: aufgaben und notizen)\n"
            "• erledige <Nr>\n"
            "• merke: <Text>   (oder: notiz: <Text>)\n"
            "• notizen\n"
            "• lösche notiz <Nr>   (mit Bestätigung)\n"
            "• verlauf löschen   (mit Bestätigung)"
        ),
        "unknown": (
            "Im Fake-Modus verstehe ich nur feste Befehle. Schreibe „hilfe“, um sie zu sehen. "
            "(Freie Unterhaltung erfordert einen echten Modellanbieter.)"
        ),
    },
    "ar": {
        # LRI ... PDI isolates keep digits/dates in left-to-right order inside Arabic text
        # (otherwise the bidi algorithm displays 2026-12-10 as 10-12-2026).
        "time": "الساعة الآن ⁦{time}⁩ بتاريخ ⁦{date}⁩ (⁦{tz}⁩).",
        "task_created": "تمت إضافة المهمة رقم {id}: {title}",
        "tasks_header": "مهامك:",
        "tasks_empty": "لا توجد لديك مهام.",
        "state_open": "مفتوحة",
        "state_done": "منجزة",
        "task_completed": "تم تسجيل المهمة رقم {id} كمنجزة.",
        "task_already_done": "المهمة رقم {id} منجزة بالفعل.",
        "note_saved": "تم حفظ الملاحظة رقم {id}: {text}",
        "notes_header": "ملاحظاتك:",
        "notes_empty": "لا توجد لديك ملاحظات محفوظة.",
        "note_deleted": "تم حذف الملاحظة رقم {id}.",
        "history_cleared": "تم مسح سجل المحادثة.",
        "pending": "هذا الإجراء يتطلب تأكيدًا: {summary}. اضغط زر «تأكيد» بالأسفل للمتابعة.",
        "denied": "غير مسموح: {reason}.",
        "not_found": "لم يتم العثور على {what} رقم {id}.",
        "failed": "فشل تنفيذ الإجراء ({code}).",
        "rejected": "تم الإلغاء. لم يتم تغيير أي شيء.",
        "done_generic": "تم: {tool}.",
        "partial": "توقفت بعد الحد الأقصى لعدد جولات الأدوات. الإجراءات المذكورة أدناه فقط هي التي نُفذت فعلًا.",
        "provider_failed_partial": (
            "فشل مزوّد النموذج ({code}) بعد تنفيذ بعض الإجراءات. "
            "الإجراءات المذكورة أدناه فقط هي التي نُفذت فعلًا."
        ),
        "summary_delete_note": "حذف الملاحظة رقم {id}: «{text}»",
        "summary_clear_history": "مسح سجل هذه المحادثة ({n} رسالة)",
        "what_task": "المهمة",
        "what_note": "الملاحظة",
        "reason_unknown_tool": "هذه الأداة غير متاحة",
        "reason_invalid_arguments": "معطيات غير صالحة",
        "reason_too_many_calls": "عدد كبير جدًا من الإجراءات في خطوة واحدة",
        "help": (
            "في الوضع التجريبي (fake) أفهم هذه الأوامر المحددة:\n"
            "• كم الساعة\n"
            "• أضف مهمة: <العنوان>\n"
            "• المهام   (أو: المهام والملاحظات)\n"
            "• أنجز المهمة <الرقم>\n"
            "• تذكر: <النص>   (أو: ملاحظة: <النص>)\n"
            "• الملاحظات\n"
            "• احذف الملاحظة <الرقم>   (يتطلب تأكيدًا)\n"
            "• امسح السجل   (يتطلب تأكيدًا)"
        ),
        "unknown": (
            "في الوضع التجريبي (fake) أفهم أوامر محددة فقط. اكتب «مساعدة» لعرضها. "
            "(المحادثة الحرة تتطلب مزوّد نموذج حقيقي.)"
        ),
    },
}


def t(lang: str, key: str, default: str | None = None, **values: object) -> str:
    table = MESSAGES.get(lang, MESSAGES["en"])
    template = table.get(key) or MESSAGES["en"].get(key)
    if template is None:
        return default if default is not None else key
    return template.format(**values)
