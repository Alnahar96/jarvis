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
        "summary_generic": "Run {tool} with {args}",
        "label_sensitive_consent": "Consent needed to store sensitive information",
        "label_memory_consent": "The assistant wants to remember this",
        "label_scope_ask": "Needs your permission",
        "label_overwrite": "Overwrite an existing file",
        "label_unverified_url": "Open a web address that did not come from you or a search result",
        "reason_scope_off": "the owner switched off this capability ({scope})",
        "reason_emergency_stop_active": "automation is stopped (emergency stop) until you re-arm it",
        "reason_max_actions_per_run": "the action limit for this task was reached",
        "reason_cancelled": "the task was cancelled",
        "label_tool_ask": "You asked to confirm this tool every time",
        "reason_tool_off": "You switched this tool off in Permissions.",
        "run_paused": "Paused ({reason}). Completed steps are kept; press Continue in the timeline to resume.",
        "run_reason_paused_by_owner": "paused by you",
        "run_reason_deadline": "time limit of this request reached",
        "run_reason_round_limit": "step limit of this request reached",
        "run_reason_call_budget": "model call limit of this request reached",
        "run_reason_provider_failed": "the AI provider is not responding",
        "run_reason_private_mode": "private mode is on and this task uses a cloud AI provider - choose a local model "
                                   "(Ollama) or leave private mode, then continue",
        "run_reason_interrupted": "interrupted by a restart",
        "run_limit_reached": "Stopped: the task reached its limit ({limit}). Results so far are in the report.",
        "run_repeated_failures": "Stopped: several steps in a row failed. Results so far are in the report.",
        "run_awaiting": "Waiting for your approval before continuing.",
        "report_files": "Files: {files}",
        "outcome_COMPLETED": "Outcome: completed (checked).",
        "outcome_PARTIALLY_COMPLETED": "Outcome: partially completed.",
        "outcome_FAILED": "Outcome: not achieved.",
        "outcome_BLOCKED": "Outcome: blocked - needs your decision or permission.",
        "outcome_CANCELLED": "Outcome: cancelled.",
        "outcome_UNKNOWN_OUTCOME": "Outcome: could not be verified - please check the result yourself.",
        "outcome_open": "Open: {items}",
        "label_uncertain_repeat": "May already have happened before an interruption - repeat?",
        "label_uncertain_desktop": "The screen may have changed after an interrupted action",
        "label_uncertain_resource": "Changes something an interrupted action may already have changed - check first",
        "run_stopping": "Stop requested - waiting for running actions to end.",
        "run_not_resumable": "This task cannot be continued.",
        "run_cancelled": "The task was cancelled. Actions already completed are listed in the timeline.",
        "label_intent_unverified": "Please confirm (request came from untrusted content)",
        "summary_save_sensitive": "Store {kind} information: “{text}”",
        "summary_save_memory": "Save to memory ({category}): “{text}”",
        "summary_forget_memory": "Forget memory #{id}: “{text}”",
        "sensitivity_health": "health",
        "sensitivity_financial": "financial",
        "sensitivity_identity_document": "identity document",
        "sensitivity_beliefs": "beliefs",
        "sensitivity_sexual_orientation": "sexual orientation",
        "sensitivity_private_address": "private address",
        "category_preference": "preference",
        "category_semantic": "fact",
        "category_project": "project",
        "category_task": "task",
        "category_episodic": "event",
        "category_conversation": "conversation",
        "memories_header": "Memories:",
        "memories_empty": "No matching memories found.",
        "memory_line": "#{id} [{category}] {text}",
        "memory_saved": "Saved to memory #{id} ({category}).",
        "memory_duplicate": "This is already in memory (#{id}).",
        "memory_forgotten": "Memory #{id} forgotten.",
        "note_duplicate": "Note #{id} already exists: {text}",
        "reason_secret_not_stored": "passwords, keys and card numbers are never stored",
        "reason_agent_not_permitted": "this agent is not allowed to use that tool",
        "reason_consent_required": "consent is required first",
        "what_memory": "Memory",
        "agent_needs_real_provider": ("The {agent} needs a real AI provider (Gemini or OpenAI). Offline fake mode "
                                      "only understands fixed commands - type \"help\"."),
        "agent_failed": "The {agent} could not finish ({code}).",
        "agent_skipped": "The {agent} was not run again (limit per request).",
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
            "• search memory: <words> · memories · forget memory <id>\n"
            "• preference: <text> · project: <text>   (saved to memory)\n"
            "• folders · find files: <words> · read: <file> · summarize: <file>\n"
            "• duplicates: <folder> · organize: <folder>   (proposal first)\n"
            "• analyze project: <folder> · run tests: <folder> · open vscode: <folder>\n"
            "• research: <topic> · screenshot · windows · system status\n"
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
        "summary_generic": "{tool} ausführen mit {args}",
        "label_sensitive_consent": "Einwilligung zum Speichern sensibler Daten nötig",
        "label_memory_consent": "Der Assistent möchte sich das merken",
        "label_scope_ask": "Braucht deine Erlaubnis",
        "label_overwrite": "Vorhandene Datei überschreiben",
        "label_unverified_url": "Webadresse öffnen, die nicht von dir oder aus einer Suche stammt",
        "reason_scope_off": "diese Fähigkeit ist ausgeschaltet ({scope})",
        "reason_emergency_stop_active": "die Automatisierung ist gestoppt (Not-Aus), bis du sie wieder freigibst",
        "reason_max_actions_per_run": "das Aktionslimit für diese Aufgabe ist erreicht",
        "reason_cancelled": "die Aufgabe wurde abgebrochen",
        "label_tool_ask": "Du willst dieses Werkzeug jedes Mal bestätigen",
        "reason_tool_off": "Du hast dieses Werkzeug in den Berechtigungen ausgeschaltet.",
        "run_paused": "Pausiert ({reason}). Erledigte Schritte bleiben erhalten; im Ablauf mit Fortsetzen weitermachen.",
        "run_reason_paused_by_owner": "von dir pausiert",
        "run_reason_deadline": "Zeitlimit dieser Anfrage erreicht",
        "run_reason_round_limit": "Schrittlimit dieser Anfrage erreicht",
        "run_reason_call_budget": "Limit der Modellaufrufe dieser Anfrage erreicht",
        "run_reason_provider_failed": "der KI-Anbieter antwortet nicht",
        "run_reason_private_mode": "der private Modus ist an und diese Aufgabe nutzt einen Cloud-KI-Anbieter - wähle "
                                   "ein lokales Modell (Ollama) oder verlasse den privaten Modus und mache dann weiter",
        "run_reason_interrupted": "durch einen Neustart unterbrochen",
        "run_limit_reached": "Angehalten: Die Aufgabe hat ihr Limit erreicht ({limit}). Bisherige Ergebnisse stehen im Bericht.",
        "run_repeated_failures": "Angehalten: Mehrere Schritte nacheinander sind fehlgeschlagen. Bisherige Ergebnisse stehen im Bericht.",
        "run_awaiting": "Ich warte auf deine Freigabe, bevor ich weitermache.",
        "report_files": "Dateien: {files}",
        "outcome_COMPLETED": "Ergebnis: erledigt (geprüft).",
        "outcome_PARTIALLY_COMPLETED": "Ergebnis: teilweise erledigt.",
        "outcome_FAILED": "Ergebnis: nicht erreicht.",
        "outcome_BLOCKED": "Ergebnis: blockiert - braucht deine Entscheidung oder Erlaubnis.",
        "outcome_CANCELLED": "Ergebnis: abgebrochen.",
        "outcome_UNKNOWN_OUTCOME": "Ergebnis: nicht überprüfbar - bitte prüfe das Ergebnis selbst.",
        "outcome_open": "Offen: {items}",
        "label_uncertain_repeat": "Ist vor einer Unterbrechung womöglich schon passiert - wiederholen?",
        "label_uncertain_desktop": "Der Bildschirm hat sich nach einer unterbrochenen Aktion womöglich verändert",
        "label_uncertain_resource": "Ändert etwas, das eine unterbrochene Aktion womöglich schon geändert hat - erst prüfen",
        "run_stopping": "Stopp angefordert - warte, bis laufende Aktionen beendet sind.",
        "run_not_resumable": "Diese Aufgabe kann nicht fortgesetzt werden.",
        "run_cancelled": "Die Aufgabe wurde abgebrochen. Bereits erledigte Aktionen stehen im Ablauf.",
        "label_intent_unverified": "Bitte bestätigen (Anfrage stammt aus nicht vertrauenswürdigem Inhalt)",
        "summary_save_sensitive": "{kind}-Information speichern: „{text}“",
        "summary_save_memory": "Im Gedächtnis speichern ({category}): „{text}“",
        "summary_forget_memory": "Erinnerung #{id} vergessen: „{text}“",
        "sensitivity_health": "Gesundheits",
        "sensitivity_financial": "Finanz",
        "sensitivity_identity_document": "Ausweis",
        "sensitivity_beliefs": "Weltanschauungs",
        "sensitivity_sexual_orientation": "Orientierungs",
        "sensitivity_private_address": "Adress",
        "category_preference": "Vorliebe",
        "category_semantic": "Fakt",
        "category_project": "Projekt",
        "category_task": "Aufgabe",
        "category_episodic": "Ereignis",
        "category_conversation": "Gespräch",
        "memories_header": "Erinnerungen:",
        "memories_empty": "Keine passenden Erinnerungen gefunden.",
        "memory_saved": "Im Gedächtnis gespeichert (#{id}, {category}).",
        "memory_duplicate": "Das ist bereits gespeichert (#{id}).",
        "memory_forgotten": "Erinnerung #{id} vergessen.",
        "note_duplicate": "Notiz #{id} existiert bereits: {text}",
        "reason_secret_not_stored": "Passwörter, Schlüssel und Kartennummern werden nie gespeichert",
        "reason_agent_not_permitted": "dieser Agent darf das Werkzeug nicht verwenden",
        "reason_consent_required": "zuerst ist eine Einwilligung nötig",
        "what_memory": "Erinnerung",
        "agent_needs_real_provider": ("Der {agent} braucht einen echten KI-Anbieter (Gemini oder OpenAI). Im "
                                      "Offline-Fake-Modus gibt es nur feste Befehle - schreibe „hilfe“."),
        "agent_failed": "Der {agent} konnte nicht abschließen ({code}).",
        "agent_skipped": "Der {agent} wurde nicht erneut ausgeführt (Limit pro Anfrage).",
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
            "• verlauf löschen   (mit Bestätigung)\n"
            "• suche im gedächtnis: <Wörter> · erinnerungen · vergiss erinnerung <Nr>\n"
            "• vorliebe: <Text> · projekt: <Text>\n"
            "• ordner · dateien suchen: <Wörter> · lies: <Datei> · zusammenfassen: <Datei>\n"
            "• duplikate: <Ordner> · ordnen: <Ordner>   (erst Vorschlag)\n"
            "• projekt analysieren: <Ordner> · tests ausführen: <Ordner> · öffne vscode: <Ordner>\n"
            "• recherchiere: <Thema> · bildschirmfoto · fenster · systemstatus"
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
        "summary_generic": "تنفيذ {tool} بالمعطيات {args}",
        "label_sensitive_consent": "مطلوب موافقتك لحفظ معلومات حساسة",
        "label_memory_consent": "يريد المساعد تذكّر هذا",
        "label_scope_ask": "يحتاج إلى إذنك",
        "label_overwrite": "استبدال ملف موجود",
        "label_unverified_url": "فتح عنوان ويب لم يأتِ منك أو من نتيجة بحث",
        "reason_scope_off": "هذه القدرة معطّلة ({scope})",
        "reason_emergency_stop_active": "الأتمتة متوقفة (إيقاف طارئ) حتى تعيد تفعيلها",
        "reason_max_actions_per_run": "تم بلوغ حد الإجراءات لهذه المهمة",
        "reason_cancelled": "تم إلغاء المهمة",
        "label_tool_ask": "طلبت تأكيد هذه الأداة في كل مرة",
        "reason_tool_off": "لقد أوقفت هذه الأداة في الأذونات.",
        "run_paused": "متوقفة مؤقتًا ({reason}). الخطوات المكتملة محفوظة؛ اضغط «متابعة» في المخطط الزمني للاستئناف.",
        "run_reason_paused_by_owner": "أوقفتها أنت",
        "run_reason_deadline": "تم بلوغ الحد الزمني لهذا الطلب",
        "run_reason_round_limit": "تم بلوغ حد الخطوات لهذا الطلب",
        "run_reason_call_budget": "تم بلوغ حد استدعاءات النموذج لهذا الطلب",
        "run_reason_provider_failed": "مزود الذكاء الاصطناعي لا يستجيب",
        "run_reason_private_mode": "الوضع الخاص مفعّل وهذه المهمة تستخدم مزود ذكاء اصطناعي سحابيًا - اختر نموذجًا "
                                   "محليًا (Ollama) أو اخرج من الوضع الخاص ثم تابع",
        "run_reason_interrupted": "انقطعت بسبب إعادة التشغيل",
        "run_limit_reached": "توقفت: بلغت المهمة حدها ({limit}). النتائج حتى الآن موجودة في التقرير.",
        "run_repeated_failures": "توقفت: فشلت عدة خطوات متتالية. النتائج حتى الآن موجودة في التقرير.",
        "run_awaiting": "أنتظر موافقتك قبل المتابعة.",
        "report_files": "الملفات: {files}",
        "outcome_COMPLETED": "النتيجة: اكتمل (تم التحقق).",
        "outcome_PARTIALLY_COMPLETED": "النتيجة: اكتمل جزئيًا.",
        "outcome_FAILED": "النتيجة: لم يتحقق الهدف.",
        "outcome_BLOCKED": "النتيجة: متوقف - يحتاج إلى قرارك أو إذنك.",
        "outcome_CANCELLED": "النتيجة: أُلغي.",
        "outcome_UNKNOWN_OUTCOME": "النتيجة: تعذّر التحقق - يُرجى فحص النتيجة بنفسك.",
        "outcome_open": "ما زال مفتوحًا: {items}",
        "label_uncertain_repeat": "ربما حدث هذا قبل الانقطاع - هل تريد التكرار؟",
        "label_uncertain_desktop": "ربما تغيّرت الشاشة بعد إجراء منقطع",
        "label_uncertain_resource": "يغيّر شيئًا ربما غيّره إجراء منقطع من قبل - تحقّق أولًا",
        "run_stopping": "طُلب الإيقاف - بانتظار انتهاء الإجراءات الجارية.",
        "run_not_resumable": "لا يمكن متابعة هذه المهمة.",
        "run_cancelled": "تم إلغاء المهمة. الإجراءات المكتملة مدرجة في المخطط الزمني.",
        "label_intent_unverified": "يرجى التأكيد (الطلب مصدره محتوى غير موثوق)",
        "summary_save_sensitive": "حفظ معلومات {kind}: «{text}»",
        "summary_save_memory": "حفظ في الذاكرة ({category}): «{text}»",
        "summary_forget_memory": "نسيان الذكرى رقم {id}: «{text}»",
        "sensitivity_health": "صحية",
        "sensitivity_financial": "مالية",
        "sensitivity_identity_document": "وثائق هوية",
        "sensitivity_beliefs": "معتقدات",
        "sensitivity_sexual_orientation": "خاصة بالميول",
        "sensitivity_private_address": "عنوان خاص",
        "category_preference": "تفضيل",
        "category_semantic": "معلومة",
        "category_project": "مشروع",
        "category_task": "مهمة",
        "category_episodic": "حدث",
        "category_conversation": "محادثة",
        "memories_header": "الذكريات:",
        "memories_empty": "لم يتم العثور على ذكريات مطابقة.",
        "memory_saved": "تم الحفظ في الذاكرة (رقم {id}، {category}).",
        "memory_duplicate": "هذا محفوظ بالفعل (رقم {id}).",
        "memory_forgotten": "تم نسيان الذكرى رقم {id}.",
        "note_duplicate": "الملاحظة رقم {id} موجودة بالفعل: {text}",
        "reason_secret_not_stored": "كلمات المرور والمفاتيح وأرقام البطاقات لا تُحفظ أبدًا",
        "reason_agent_not_permitted": "هذا الوكيل غير مسموح له باستخدام هذه الأداة",
        "reason_consent_required": "الموافقة مطلوبة أولًا",
        "what_memory": "الذكرى",
        "agent_needs_real_provider": ("{agent} يحتاج إلى مزوّد ذكاء اصطناعي حقيقي (Gemini أو OpenAI). في الوضع "
                                      "التجريبي دون اتصال تعمل الأوامر المحددة فقط - اكتب «مساعدة»."),
        "agent_failed": "تعذّر على {agent} الإكمال ({code}).",
        "agent_skipped": "لم يتم تشغيل {agent} مرة أخرى (الحد لكل طلب).",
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
            "• امسح السجل   (يتطلب تأكيدًا)\n"
            "• ابحث في الذاكرة: <كلمات> · الذكريات · انس الذكرى <الرقم>\n"
            "• تفضيل: <النص> · مشروع: <النص>\n"
            "• المجلدات · ابحث عن ملفات: <كلمات> · اقرأ: <ملف> · لخص: <ملف>\n"
            "• المكررات: <مجلد> · نظم: <مجلد>   (اقتراح أولًا)\n"
            "• حلل المشروع: <مجلد> · شغل الاختبارات: <مجلد> · افتح vscode: <مجلد>\n"
            "• ابحث في الانترنت: <موضوع> · لقطة شاشة · النوافذ · حالة النظام"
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
