# Known limitations and outstanding blockers (0.3.0)

## Outstanding blockers (need the owner)
1. **Not run on Windows.** Built and tested on Linux (Python 3.12.3). The Windows desktop backend
   (`app/desktop/windows.py`), the STOP overlay, Windows OCR, Job Object limits and the Edge browser channel are
   implemented but **untested**; their logic is covered by simulated tests only. Run MAN-05 … MAN-10.
2. **No live provider verification.** No API keys were available and the workspace cannot reach Google/OpenAI.
   Gemini/OpenAI chat, vision (`describe_image`) and Gemini grounding are verified against the documented request
   formats with mocked HTTP only. Run MAN-01, MAN-11, MAN-12.
3. **No live web search.** The workspace proxy blocks most sites (pypi.org returned a "Client Challenge" page,
   github.com 403). Fetcher, research and the browser were verified with local test servers and real DNS/socket
   checks, not against the public internet.
4. **No real speech evaluation** (unchanged from 0.2).

## Files
- "Search by meaning" uses the local hashing embeddings (morphological, character n-grams): it finds related
  word forms across files but not synonyms or translations. Cross-language questions ("Arabic question, German
  PDF") need a real model, which only sees authorized excerpts.
- Local summaries are extractive (key sentences, terms, deadlines, tables); fluent summaries and translations
  need a real model and a folder marked "cloud AI may read".
- Table detection in PDFs is heuristic (aligned text); complex tables may come out as plain text.
- OCR quality depends on scan quality; Arabic OCR with Tesseract is usable for clean print, poor for handwriting.
- The index is updated on demand (search/index button), not by a background file watcher.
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
- Free search is Wikipedia only (DE/EN/AR). General web search needs Gemini grounding (gemini-2.5-flash/-lite on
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

## Orchestration
- After an approval, the result is shown and recorded, but the model does not automatically continue the task
  with that result (continuation after approvals is a candidate for the next milestone).
- Default routing is keyword-based (`rules`); ambiguous requests go to the Personal Assistant.
- No streaming: the timeline refreshes by polling while a request runs.

## Unchanged from 0.2
- Free-tier quotas are per Google project and only visible in AI Studio; JARVIS's limits are local estimates.
- Cost figures are list-price estimates (`app/providers/pricing.py`), not bills.
- Reminders have no notifications while JARVIS is closed (no background execution).
- Sensitive-data detection is heuristic (EN/DE/AR); it errs towards asking.
- Same-user local processes are trusted; the database is not encrypted at rest (see THREAT_MODEL.md).
- Screen-reader testing has not been done.
- Firefox has no SpeechRecognition; use Chrome/Edge or local Whisper.
