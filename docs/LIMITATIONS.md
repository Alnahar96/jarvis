# Known limitations and outstanding blockers (0.4.0)

## Outstanding blockers (need the owner)
1. **Not run on Windows.** Built and tested on Linux (Python 3.12.3). The PowerShell scripts (`install.ps1`,
   `start.ps1`, `stop.ps1`, `configure.ps1`, `diagnose.ps1`) were **not executed** (no PowerShell in the build
   workspace; installing it was not permitted). The Windows desktop backend incl. the new menu/dialog functions,
   the STOP overlay, Windows OCR, Job Object limits and the Edge channel are implemented but **untested**; their
   logic is covered by simulated tests only. Run MAN-05 … MAN-10, MAN-13 and `scripts\windows_acceptance.py`.
2. **No live provider verification.** No API keys were available and the workspace cannot reach Google/OpenAI.
   Gemini/OpenAI chat, vision, Gemini grounding and Ollama are verified against the documented request formats with
   mocked HTTP only. How well a real model plans, uses `update_plan` and continues after approvals is untested
   (MAN-01, MAN-11, MAN-12, MAN-15, MAN-16).
3. **No live web search.** The workspace proxy blocks most sites (pypi.org returned a "Client Challenge" page,
   github.com 403). Fetcher, research and the browser were verified with local test servers and real DNS/socket
   checks, not against the public internet.
4. **No real speech evaluation** (unchanged from 0.2).
5. **Multilingual embedding model not downloaded** (Hugging Face blocked in the workspace): the dense retrieval
   path is tested with a simulated embedder only (MAN-17).

## Files
- "Search by meaning" uses the local hashing embeddings (morphological, character n-grams): it finds related
  word forms across files but not synonyms or translations. Cross-language questions ("Arabic question, German
  PDF") need a real model, which only sees authorized excerpts.
- Local summaries are extractive (key sentences, terms, deadlines, tables); fluent summaries and translations
  need a real model and a folder marked "cloud AI may read".
- Table detection in PDFs is heuristic (aligned text); complex tables may come out as plain text.
- OCR quality depends on scan quality; Arabic OCR with Tesseract is usable for clean print, poor for handwriting.
- Background watching is polling-based (default every 300 s, time-budgeted passes) and only for folders marked
  "watch"; very large folders may need several passes after big changes.
- Without a real model or the optional multilingual model, an Arabic query does not find a German-only document.
- Deleting uses the OS recycle bin; restoring from it is manual (JARVIS shows what to restore).
- Files larger than `JARVIS_FILE_MAX_MB` (50 MB) and indexes beyond `JARVIS_INDEX_MAX_FILES` (5000) are skipped.

## Computer control and screen
- Desktop control exists only on Windows; Linux/macOS run without it (honest "unavailable" replies).
- Windows blocks input into elevated (administrator) windows from a normal process; JARVIS does not bypass it.
- Window verification checks titles/process names; apps with unusual window titles may report `not_verified`
  even though they started (never reported as done).
- Screenshot redaction blacks out OCR-recognized lines that look sensitive (keys/credentials, e-mail addresses,
  IBANs, long digit sequences, values after labels such as password/Passwort/PIN/token) plus password fields
  that UI Automation reports. Text OCR cannot read is not redacted. Images, tiny fonts and unusual fonts may stay visible.
- No continuous screen watching or automatic UI-state polling (by design).
- Mouse clicks by coordinates are less reliable than UI Automation; DPI scaling on Windows is untested.

## Web and browser
- Free search is Wikipedia only (DE/EN/AR). Wikimedia rate-limits anonymous API clients (2026 policy); set
  `JARVIS_WEB_CONTACT` for a policy-compliant User-Agent with higher limits. General web search needs Gemini grounding (gemini-2.5-flash/-lite on
  the free tier; not Gemini 3 on the free tier), a self-hosted SearXNG, or Brave (billable, off by default).
- Pages that need JavaScript are read by the controlled browser, not the fetcher.
- Sites with CAPTCHAs or bot challenges are reported, never solved.
- With a system HTTPS proxy, DNS-rebinding protection relies on the proxy.

## Developer / code execution
- Only four fixed command templates run: `pytest`, `unittest`, `compileall`, `npm test` (with validated
  arguments). No arbitrary commands; Java/Maven/Gradle builds are not supported yet; dependency installation
  needs a separate approval.
- On Windows the sandbox blocks network for Python processes only and uses a Job Object for memory/process
  limits; it is **not** a security boundary against deliberately malicious code.
- Proposed code changes are kept in memory until applied; they are lost when JARVIS restarts.

## Orchestration / execution engine
- Runs never resume automatically after a restart: they wait as "paused (interrupted)" until you press Continue.
- A run continues with the provider family that started it; switching provider mid-task is unsupported.
- With the offline grammar there is no continuation after approvals (nothing to plan with); decisions settle the run.
- Calls that were executing during a crash have an unknown outcome; the model is told so but cannot always verify it.
- Loop protection is heuristic: a legitimately repeated identical action (e.g. pressing the same button twice) is
  refused - the model must vary arguments or you run the second step yourself.
- Default routing is keyword-based (`rules`); ambiguous requests go to the Personal Assistant.
- No streaming: the timeline refreshes by polling while a request runs; a request stays open until the run pauses,
  waits for approval or ends (default deadline 120 s per request).

## Unchanged from 0.2
- Free-tier quotas are per Google project and only visible in AI Studio; JARVIS's limits are local estimates.
- Cost figures are list-price estimates (`app/providers/pricing.py`), not bills.
- Reminders have no notifications while JARVIS is closed (no background execution).
- Sensitive-data detection is heuristic (EN/DE/AR); it errs towards asking.
- Same-user local processes are trusted; the database is not encrypted at rest (see THREAT_MODEL.md).
- Screen-reader testing has not been done.
- Firefox has no SpeechRecognition; use Chrome/Edge or local Whisper.
