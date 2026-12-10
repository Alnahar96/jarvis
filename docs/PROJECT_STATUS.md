# Project status

| | |
|---|---|
| Version | **0.3.0** — Computer Intelligence and Autonomous Tool Execution |
| Previous | 0.2.0 (real providers, voice, memory, agents) — still **not tested by the owner on Windows** |
| Date | 2026-12-10 |
| Default provider | `fake` (offline). Gemini/OpenAI adapters implemented, **mock-tested only** (no key, provider hosts unreachable from the build workspace) |
| Build environment | Linux x86_64 cloud workspace, Python 3.12.3, Chrome for Testing 158, Tesseract 5.3.4 (eng/deu/ara), Xvfb, git, user namespaces. **Not run on Windows.** |
| Costs | $0 — no provider API calls were made |
| Schema | v4 (adds folders, scopes, runs, documents, file journal, screenshots, web sources; 0.1/0.2 data preserved) |

## Verified results (executed 2026-12-10, real output)
| Check | Command | Result |
|---|---|---|
| Baseline before changes | 0.2.0 suite | 301 passed, 2 skipped |
| Automated tests | `python -m pytest -q -W error` | **422 passed, 0 failed, 2 skipped** (opt-in live tests) |
| Acceptance checklist | `python scripts/acceptance.py` | **27/27 automated criteria VERIFIED** (AC-01…AC-27); 12 manual items |
| Live process demo | `python scripts/demo.py` | **26/26 checks** incl. restart, 0.3 folder/search/summary/duplicates/organize-proposal/runs/STOP/system |
| Dashboard in a real browser | Playwright + headless Chrome 158 against a harness server | 18/18 UI checks: timeline, approval preview, organize after approval, files explorer/search/document view/injection warning, computer panel + screenshot with real OCR redaction, permissions, STOP + re-arm, Arabic RTL, German, mobile, no console errors |
| Static check | `ruff --select F,E9,B006,B008` | clean (incl. the untested Windows modules) |
| Cold start / memory | `python -m app` | 0.58 s to healthy; RSS 64 MB |
| Fake-mode latency incl. HTTP | demo | median 45 ms, p95 61 ms (n=15; more DB writes per turn for the timeline) |

Tests per file (0.3 new): v3_security 30 · v3_files 36 · v3_desktop_vision 16 · v3_web_dev 29 · v3_acceptance 10.
0.1/0.2 files unchanged in count; 5 tests were updated because 0.3 deliberately lifts 0.2 limits (tool-round cap 4 → 6,
agent timeout cap, agent list, research agent now has web tools, tool registry list).

## Capability status (the five labels requested)
**R** = verified with real integration · **S** = verified through automated simulation · **U** = implemented but untested ·
**B** = blocked by environment limitations · **N** = not implemented

| Capability | Status | Evidence / note |
|---|---|---|
| Extraction: PDF, DOCX, XLSX, PPTX, TXT, MD, CSV, JSON, XML, YAML, HTML, PY, JAVA, JS, TS, SQL | **R** | real generated files (`test_v3_files`) |
| OCR for PNG/JPEG and scanned PDFs (Arabic, German, English) | **R** (Tesseract, Linux) | `test_ocr_reads_arabic_german_and_scanned_pdfs`; Windows OCR (winrt) **U** |
| Search by name, extension, content, meaning; incremental index; change detection | **R** | FTS5 + local hashing embeddings |
| Summaries with page refs, structured facts, tables, comparison, study overview | **R** | deterministic local algorithms; quality on your real material **U** |
| Q&A about documents (excerpts → model answer) | tools **R**, answer **S** | Gemini mocked |
| Source-code analysis, issues, docs gaps, project reports | **R** | AST + patterns, no execution |
| File management (create, copy, move, rename, organize, duplicates, undo, journal) | **R** (Linux) | Windows paths/recycle bin **U** |
| Recycle bin instead of deletion | **R** (freedesktop trash) | Windows Recycle Bin via send2trash **U** |
| ZIP create, safe ZIP/TAR extraction (slip, links, bombs) | **R** | crafted malicious archives |
| PDF/DOCX/CSV/MD generation incl. Arabic shaping | **R** | re-read with pypdf/python-docx |
| Upload + analysis in the dashboard | **R** | Playwright |
| Desktop engine: allowlist, verification, protected windows, limits, timeouts, repetition, STOP | **S** | `MockDesktop` |
| Windows backend (windows, focus, UIA invoke/set text, SendInput, volume, clipboard) | **U** | ctypes/pywinauto; statically checked only |
| Always-on-top STOP overlay window | **U** | needs tkinter + a desktop (not available here) |
| System monitoring (CPU, RAM, disk, processes, battery) | **R** (Linux psutil) | Windows **U** |
| Screen capture + OCR + error detection | **R** on X11 (Xvfb + Chrome) | Windows `ImageGrab` **U** |
| Active-window capture, UI element lookup | **S** | window rect + UIA tree from the mock |
| Redaction before storage/transfer, retention, approval for cloud transfer | **R** (redaction/retention) / **S** (cloud call) | |
| Gemini/OpenAI image analysis | **S** | request bodies checked against the documented shapes |
| Controlled browser (own profile, request guard, fill/click/submit rules, CAPTCHA detection) | **R** | Playwright + Chrome, local site |
| Browser via Microsoft Edge channel (Windows default) | **U** | |
| Web search: Wikipedia, Gemini 2.5 grounding | **S** | scripted HTTP; **B** live: workspace allows only package registries |
| Web search: Brave (billable), SearXNG | **U** | Brave refused while paid usage is off (verified) |
| Safe fetching: URL policy, private-address blocking, redirects, provenance, citations | **R** (checks) / **S** (pages) | one manual real HTTPS fetch through the workspace proxy returned a bot-challenge page — now detected and skipped |
| Sandbox: isolated copy, scrubbed env, rlimits, network namespace, output/time limits, STOP kill | **R** (Linux) | Windows Job Object + Python socket guard **U** |
| Dependency installation into a sandbox venv | **U** | needs network |
| Read-only git (status/diff/log) without repository hooks | **R** | malicious `core.fsmonitor` not executed |
| Code change proposals as diffs, apply with backup, undo | **R** | |
| Task state machine, timeline, batch approval, cancellation, action budget | **R** (automated) | |
| Scenarios A–H | **S** end to end | real tools, mocked Gemini, simulated desktop/web |
| Spoken requests (voice) feeding 0.3 tools | **S** | browser STT text path; real speech **U** (since 0.2) |
| Real AI connectivity (Gemini/OpenAI) | **B** | no key; hosts unreachable from the workspace |
| Windows install and operation | **B** | no Windows machine available |
| Unrestricted computer control, smart home, autonomous background jobs, remote access | **N** | out of scope by decision |
| Form submission without approval, CAPTCHA solving, credential use | **N** | refused by design |

## Defects found and fixed during this milestone
1. **Secrets in code diffs reached the cloud model** (scenario F): any tool output sent to an external model now
   passes `redact_secrets` (API keys, tokens, private keys, `password=` values).
2. Tools that run outside DB transactions crashed (`db` passed twice) — found by the first launch test.
3. Action budget counted every action twice. 4. Content arguments lost their trailing newline (whitespace stripping).
5. Traceback parser picked a later JavaScript `TypeError` as the Python exception.
6. Deadline detection missed dates that a PDF had wrapped onto the next line.
7. Pillow decompression-bomb *warnings* escaped as parse errors. 8. Chrome error pages interrupted the next
   navigation after a blocked request. 9. Buttons could not be found by their text. 10. Sandbox left pipes open and
   reported STOP kills as normal exits. 11. Duplicate search ignored files < 1 KB. 12. A UI string key collided
   ("retention") and a `disabled=null` attribute disabled the screenshot button. 13. Router ties (file names vs
   notes, "windows" plural, active-window requests).

## Exact commands (Windows PowerShell)
```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev,browser,windows]" -c constraints.txt
.venv\Scripts\python scripts\check_env.py
.venv\Scripts\python -m pytest -q
.venv\Scripts\python scripts\acceptance.py
.venv\Scripts\python -m app                 # http://127.0.0.1:8000
```
Windows-specific verification steps: [WINDOWS.md](WINDOWS.md) and [ACCEPTANCE.md](ACCEPTANCE.md) (MAN-01…MAN-12).

## Decisions
ADR 0001–0009 (0.1/0.2), **0010** permission scopes, **0011** tools outside DB transactions, **0012** virtual paths,
**0013** zero-budget search, **0014** sandbox isolation limits.

## Security
[THREAT_MODEL.md](THREAT_MODEL.md), [SECURITY_PRIVACY.md](SECURITY_PRIVACY.md), [PERMISSIONS.md](PERMISSIONS.md).
No open critical defects known. No independent security review.

## Blockers and limitations
[LIMITATIONS.md](LIMITATIONS.md). Blockers: Windows run, live Gemini key, real speech, live web search.

## Next three tasks (need owner action/approval)
1. **Owner verification on Windows** (MAN-01…MAN-12): install with `.[dev,browser,windows]`, Tesseract with
   deu/ara, `acceptance.py`, then the Windows desktop/screen/browser checks in WINDOWS.md. Report failures with
   request IDs and run IDs (timeline).
2. **Fix what the Windows run reveals** — most likely in `app/desktop/windows.py` (focus rules, UIA element
   naming, DPI), Edge channel start-up, Job Object limits, Recycle Bin paths.
3. **Decide the next milestone** (not approved): e.g. continuation after approvals (model sees the approved result),
   a scheduler for reminders with notifications, or read-only Calendar/Gmail.
