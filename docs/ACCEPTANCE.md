# Acceptance checklist — milestone 0.2

Automated part: `.venv\Scripts\python scripts\acceptance.py` (runs the full offline suite + live process demo
and prints this checklist with real results). Evidence types: **automated** = real code paths, no network;
**mocked** = provider HTTP / speech engine replaced by scripted fakes; **manual** = needs the owner's machine.

| ID | Criterion | Evidence | Result (2026-12-10, build workspace) |
|---|---|---|---|
| AC-01 | 0.1 behaviour preserved | 112 regression tests | VERIFIED |
| AC-02 | Gemini structured tool calling, thought signatures, Arabic | mocked HTTP | VERIFIED |
| AC-03 | OpenAI Responses API mapping, store=false | mocked HTTP | VERIFIED |
| AC-04 | Paid usage off by default, no automatic billable failover | automated | VERIFIED |
| AC-05 | Limits, token tracking, timeouts, retries, cost estimates | mocked HTTP | VERIFIED |
| AC-06 | Model arguments validated; destructive actions confirmed | mocked | VERIFIED |
| AC-07 | Voice engines, external-audio consent, validation, chat integration | engines mocked | VERIFIED |
| AC-08 | Memory persistence, ranking, dedup, summaries, retention | automated | VERIFIED |
| AC-09 | Memory privacy: consent, secrets refused, authorization, edit/delete/export | automated | VERIFIED |
| AC-10 | Agents: routing, permissions, limits, honest capabilities | stub models | VERIFIED |
| AC-11 | Prompt injection and unauthorized tool requests | stub models | VERIFIED |
| AC-12 | Final scenario (spoken AR/DE → Gemini → memories → agent → task → stored → reply → audit) | STT + Gemini mocked; TTS verified separately in browser | VERIFIED (mocked) |
| AC-13 | Live server process demo incl. restart | real process, fake provider | VERIFIED |
| UI-01 | Voice UI, settings, memory manager, usage/agent/audit panels, EN/DE/AR RTL | headless Chrome 158 with fake mic / stubbed speech | VERIFIED |
| MAN-01 | Live Gemini call with the owner's key | `pytest -m live` | **PENDING (owner)** |
| MAN-02 | Real Arabic/German speech recognition quality | microphone + Chrome/Edge | **PENDING (owner)** |
| MAN-03 | TTS voices on Windows | Settings → Voice → Test | **PENDING (owner)** |
| MAN-04 | Local Whisper with a real model | `pip install -e ".[voice]"` | **PENDING (owner)** |
| MAN-05 | Windows install, restart, screen reader | docs/WINDOWS.md | **PENDING (owner)** |

## Final acceptance scenario — manual run (after MAN-01)
1. `.env`: Gemini key, `JARVIS_PROVIDER=gemini`. Start JARVIS, open Chrome/Edge.
2. Memory → add preference "أفضّل الردود القصيرة" and tick "Cloud AI may use this".
3. Settings → Voice: engine browser (on-device) or local_whisper; read replies aloud: after voice input.
4. Press 🎤, say: "ذكرني بمراجعة مادة التكامل غدًا الساعة العاشرة" (or German: "Erinnere mich morgen um 10 Uhr an die Statistik-Prüfung").
5. Expect: Personal assistant agent, `create_task` ok with due date, memory used, Arabic/German spoken reply.
6. Tasks shows the reminder; Memory → category task shows "Created task …"; Audit shows voice_input →
   agent_route → memory_retrieval → provider_call (gemini, EXTERNAL) → tool_call → agent_run → memory_write.
