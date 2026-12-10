# Fake-mode command grammar (release 0.2)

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

Anything else returns a fixed "unknown command" reply in the detected language (Arabic script → Arabic,
German keywords/umlauts → German, otherwise English). No tool is called for unknown input.

The source of truth is `app/providers/fake.py` (`KEYWORDS`, `TEXT_RULES`, `ID_RULES`) and
`tests/test_fake_provider.py`.

With a real provider (Gemini/OpenAI) none of this grammar is needed: write naturally in Arabic, German or
English. In fake mode the Study, Research and Developer agents reply that they need a real provider.
