# Fake-mode command grammar (release 0.3)

The fake provider is deterministic: it understands only these commands. Natural-language
flexibility needs a real model provider (not part of 0.1). Matching ignores case, extra spaces,
trailing `? ! . ؟`, Arabic diacritics/tatweel and alef variants. IDs accept Western (1) and
Arabic-Indic (١) digits. Text after the colon is stored exactly as typed (NFC-normalized).

| Intent | English | Deutsch | العربية | Tool | Permission |
|---|---|---|---|---|---|
| Time | `what time is it` · `time` | `wie spät ist es` · `uhrzeit` | `كم الساعة` · `الوقت` | get_time | allow |
| Add task | `add task: <title>` · `add a task: <title>` · `task: <title>` | `aufgabe: <Titel>` · `neue aufgabe: <Titel>` | `أضف مهمة: <العنوان>` · `مهمة: <العنوان>` | create_task | allow (direct user intent) |
| List tasks | `list tasks` · `tasks` | `aufgaben` · `zeige aufgaben` | `المهام` · `اعرض المهام` | list_tasks | allow |
| Tasks + notes | `list tasks and notes` | `aufgaben und notizen` | `المهام والملاحظات` | list_tasks + list_notes | allow |
| Complete task | `complete task <id>` · `mark task <id> as done` · `done <id>` | `erledige <Nr>` · `aufgabe <Nr> erledigt` | `أنجز المهمة <رقم>` · `أكمل المهمة <رقم>` | complete_task | allow (direct user intent) |
| Save note | `remember: <text>` · `note: <text>` · `save an explicit note: <text>` | `merke: <Text>` · `notiz: <Text>` | `تذكر: <النص>` · `ملاحظة: <النص>` | save_note | allow (direct user intent) |
| List notes | `list notes` · `notes` | `notizen` · `zeige notizen` | `الملاحظات` · `اعرض الملاحظات` | list_notes | allow |
| Delete note | `delete note <id>` · `forget note <id>` | `lösche notiz <Nr>` · `notiz <Nr> löschen` | `احذف الملاحظة <رقم>` | delete_note | **confirm** |
| Clear history | `clear history` | `verlauf löschen` | `امسح السجل` | clear_history | **confirm** |
| Search memory | `search memory: <words>` · `what do you remember about <x>` | `suche im gedächtnis: <x>` · `erinnerst du dich an <x>` | `ابحث في الذاكرة: <x>` · `ماذا تتذكر عن <x>` | search_memory | allow |
| List memories | `memories` | `erinnerungen` · `gedächtnis` | `الذكريات` · `ذكرياتي` | list_memories | allow |
| Save preference / project | `preference: <text>` · `project: <text>` | `vorliebe: <Text>` · `projekt: <Text>` | `تفضيل: <النص>` · `مشروع: <النص>` | save_memory | allow (explicit); sensitive → consent |
| Forget memory | `forget memory <id>` | `vergiss erinnerung <Nr>` | `انس الذكرى <الرقم>` | forget_memory | **confirm** |
| Help | `help` | `hilfe` | `مساعدة` | — | — |

## 0.3 commands (files, computer, screen, web, developer)
Paths are virtual: `<folder label>/<relative path>` as shown in **Files** (e.g. `uni/Statistik/skript.pdf`).
Text after the colon is passed unchanged.

| Intent | English | Deutsch | العربية | Tool | Default decision |
|---|---|---|---|---|---|
| Authorized folders | `folders` | `ordner` | `المجلدات` | list_authorized_folders | allow |
| Find files | `find files: <words>` | `dateien suchen: <Wörter>` | `ابحث عن ملفات: <كلمات>` | search_files | allow |
| Read document | `read: <file>` | `lies: <Datei>` | `اقرأ: <ملف>` | read_document | allow |
| Summarize | `summarize: <file>` | `zusammenfassen: <Datei>` | `لخص: <ملف>` | summarize_document | allow |
| Duplicates | `duplicates: <folder>` | `duplikate: <Ordner>` | `المكررات: <مجلد>` | find_duplicates | allow (read-only) |
| Organize | `organize: <folder>` | `ordnen: <Ordner>` | `نظم: <مجلد>` | propose_organization | allow (proposal only; executing asks) |
| Analyze project | `analyze project: <folder>` | `projekt analysieren: <Ordner>` | `حلل المشروع: <مجلد>` | analyze_project | allow |
| Run tests | `run tests: <folder>` | `tests ausführen: <Ordner>` | `شغل الاختبارات: <مجلد>` | run_tests | **confirm** (CODE_EXECUTION) |
| Open VS Code | `open vscode: <folder>` | `öffne vscode: <Ordner>` | `افتح vscode: <مجلد>` | launch_app | **confirm** (APP_LAUNCH) |
| Research | `research: <topic>` | `recherchiere: <Thema>` | `ابحث في الانترنت: <موضوع>` | research_topic | allow (public web) |
| Screenshot | `screenshot` | `bildschirmfoto` | `لقطة شاشة` | capture_screen | **confirm** (SCREEN_CAPTURE) |
| Windows | `windows` · `list windows` | `fenster` | `النوافذ` | list_windows | allow |
| System status | `system status` | `systemstatus` | `حالة النظام` | system_status | allow |

Everything else in 0.3 (window control, typing, browser forms, code changes, reports, cloud screenshot analysis)
needs a real model; the tools, permissions and approvals are the same.

Anything else returns a fixed "unknown command" reply in the detected language (Arabic script → Arabic,
German keywords/umlauts → German, otherwise English). No tool is called for unknown input.

The source of truth is `app/providers/fake.py` (`KEYWORDS`, `TEXT_RULES`, `ID_RULES`, `V3_RULES`) and
`tests/test_fake_provider.py`.

With a real provider (Gemini/OpenAI) none of this grammar is needed: write naturally in Arabic, German or
English. In fake mode, free-text requests to the Study, Research, Developer, File, Computer, Vision, Browser and System
agents get an honest "needs a real provider" reply; the commands above work offline.
