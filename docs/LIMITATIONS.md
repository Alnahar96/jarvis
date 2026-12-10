# Known limitations and outstanding blockers (0.2.0)

## Outstanding blockers (need the owner)
1. **No live provider verification.** No API keys were available and the build workspace cannot reach
   Google/OpenAI. All Gemini/OpenAI behaviour is verified against the documented formats with mocks only.
   Run `pytest -m live` (docs/PROVIDERS.md) — if Gemini rejects a request shape, that is the first thing to fix.
2. **No real speech evaluation.** Recognition accuracy (Arabic/German) and TTS voice quality were not measured.
3. **Not run on Windows.** Built and tested on Linux with Python 3.12.3.

## Known limitations
- Free-tier quotas are per Google project and only visible in AI Studio; JARVIS's local limits are estimates.
- Cost figures are list-price estimates (`app/providers/pricing.py`, checked 2026-12-10), not bills. Unknown
  models have no price; set `JARVIS_PRICE_OVERRIDES`.
- Default routing is keyword-based (`rules`); ambiguous messages go to the Personal Assistant. Multi-subtask
  delegation needs `JARVIS_ROUTER=hybrid|llm` (extra model call).
- Research agent has **no web search**; it says so and answers only from memories and labelled general knowledge.
- Developer agent cannot read files or run code (by design for this milestone).
- Local embeddings are lexical/morphological, not true semantics (no synonym/translation matching).
  The Gemini embedding adapter is not wired into retrieval.
- Reminders are tasks with due dates; there are no notifications while JARVIS/the browser is closed
  (no background execution in this milestone).
- Sensitive-data detection is heuristic (keyword/pattern based, EN/DE/AR); it errs towards asking.
- No streaming: the UI shows elapsed time and the agent trail after the reply, not live step-by-step progress.
- Fake mode understands only the documented command grammar; Study/Research/Developer agents need a real model.
- Same-user local processes are trusted; the database is not encrypted at rest (see THREAT_MODEL.md).
- Screen-reader testing has not been done; keyboard navigation and ARIA roles were checked in Chrome only.
- Browser speech: Firefox has no SpeechRecognition by default; on-device recognition depends on browser support
  and a language-pack download.
