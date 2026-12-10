# Test report — release 0.4.0 (2026-12-10)

## Environment
| Item | Value |
|---|---|
| Machine | Linux build workspace (container), Python 3.12.3, no GPU |
| Real programs used | SQLite (FTS5), Tesseract 5.3.4 (eng/deu/ara), Xvfb, Chrome 158 + Playwright 1.65, git, Linux user/network namespaces |
| Not available | Windows, PowerShell (installing it was not permitted), a display/microphone, Gemini/OpenAI keys, Ollama, Hugging Face downloads, general internet (proxy allows package registries only) |

## Evidence types used below
- **Real execution** - the real component ran (files, OCR, SQLite, sandbox processes, git, Chrome, document generation).
- **Mocked AI responses** - the model's replies are scripted; JARVIS's provider adapters, policy, engine and tools run for real.
- **Simulated execution** - the Windows desktop (`MockDesktop`), screen pixels (rendered image), web pages (local
  transport), the multilingual embedding model (concept embedder) are stand-ins.
- **Untested Windows functionality / manual verification / API credentials needed** - listed at the end.

## Commands and results
| Command | Result |
|---|---|
| `python -m pytest -q` | **473 passed, 0 failed, 2 skipped** (the 2 skipped are opt-in live provider tests) |
| `python scripts/acceptance.py` | **AUTOMATED CRITERIA MET** - AC-01 … AC-35 VERIFIED (each with its evidence type); MAN-01 … MAN-17 pending |
| `python scripts/demo.py` | **26/26** checks (live server process, restart, files, STOP, timeline) |
| `python scripts/ui_check.py` | **12/12** browser checks (approval → automatic continuation, report + download, pause → Continue, per-tool rules, Arabic RTL, phone width, no console errors) |
| `python scripts/windows_acceptance.py --simulate` | dry run of the Windows checks with the simulated backend (tested in `test_v4_windows_script.py`; **not** a Windows result) |
| `ruff check --select F,E9,B006,B008 app tests scripts` | clean (includes the untested Windows modules) |
| Cold start / memory | 0.56 s to `/health`, RSS 65 MB |
| Fake-mode latency incl. HTTP (demo, n=15) | median 59 ms, p95 78 ms (more database writes per round for checkpoints) |
| Clean install from `jarvis-0.4.0.zip` (fresh venv, `pip install -e ".[dev,browser]" -c constraints.txt`) | acceptance: AUTOMATED CRITERIA MET, 473 passed / 0 failed / 2 skipped; UI check 12/12 |
| Upgrade with real data | database created by the **0.3.0 release code** (schema 4: task, note, 3 runs with 25 timeline events, one run waiting for approval) opened by 0.4.0 → schema 5, all rows and events kept; the old waiting run is not resumable (no checkpoint) but its approval can still be decided |

## New tests in 0.4 (50)
| File | Tests | What | Evidence |
|---|---|---|---|
| test_v4_engine.py | 15 | approval stop + automatic continuation, rejection/expiry reported, plan + replan, repeated failed call refused, duplicate mutating call refused, owner pause/resume, decide-all, run budget, **restart recovery**, legacy runs, resume authorization, fake-provider settlement, checkpoint round trip incl. Gemini signatures, artifact download security | mocked AI; real DB, tools, files |
| test_v4_knowledge.py | 7 | query variants across languages, dense embeddings (simulated), fallback when the model is missing, RRF fusion, **folder watcher** (new/changed/deleted), watcher lifecycle, tool wiring | real files + SQLite; model simulated |
| test_v4_research.py | 3 | dates from meta/JSON-LD/PDF, source checks, PDF discovery and reading, **PDF and DOCX reports with clickable links** | real generation (PDF annotations and DOCX hyperlinks checked); web simulated |
| test_v4_control_security.py | 6 | read menu (no clicks), open menu (approval), dialogs untrusted + protected flag, reveal in Explorer, **per-tool rules**, **domain lists incl. redirects** | desktop simulated; policy real |
| test_v4_setup.py | 6 | setup wizard (keys hidden, .env only, backup, folder authorization, OpenAI consent + cap), unsafe folder refused, .env injection refused, diagnostics without keys | real file writes |
| test_v4_ollama.py | 5 | documented request/response shape, free + selectable, remote URL = external, model check, malformed arguments refused | Ollama HTTP mocked |
| test_v4_windows_script.py | 2 | Windows acceptance script dry run and read-only mode | simulated backend; real sandbox step |
| test_v4_workflows.py | 6 | workflows 1, 2, 4, 5, 6, 7 end to end (workflow 3 in test_v4_research) | mocked AI (real Gemini adapter), simulated desktop, real OCR/files/sandbox |

Regression: the 422 tests of 0.1-0.3 still pass; 10 of them were updated deliberately for the new semantics (round limit per
request, pause instead of partial failure, loop protection, approval stops the model) - see CHANGELOG "Changed".

## Capability labels
| Capability | Label |
|---|---|
| Execution engine: continuation after approvals, pause/resume, restart recovery, loop protection, budgets, reports | Verified through automated simulation (AI responses mocked; engine, DB and tools real) |
| Real model planning quality (Gemini/OpenAI/Ollama following `update_plan` and continuing sensibly) | Requires API credentials / manual verification (MAN-15, MAN-16) |
| File understanding, OCR, index, hybrid search, watcher, duplicates, summaries, comparison, citations | Verified with real execution (Linux) |
| Cross-language retrieval via model translations | Verified through automated simulation (translations scripted) |
| Multilingual embedding model | Implemented; model download blocked here - simulated embedder only (MAN-17) |
| Research dates, source checks, PDF reading, PDF/DOCX reports with links | Verified with real execution for parsing/generation; web simulated |
| Live internet search | Blocked by environment limitations; needs network (Wikipedia) or a key (Gemini grounding) |
| Windows desktop: windows, UI Automation, menus, dialogs, Explorer, input, clipboard, volume, overlay | Untested Windows functionality (simulated logic verified; `windows_acceptance.py` W-03 … W-13) |
| Screenshot + OCR | Verified with real execution on Linux/X11; Windows capture untested |
| Controlled browser | Verified with real execution (Chrome 158, local pages); Edge channel untested |
| Sandbox | Verified with real execution on Linux (namespaces, rlimits); Windows Job Object/socket guard untested (W-14) |
| Per-tool rules, domain lists, permissions, approvals | Verified with real execution (policy and API) |
| install.ps1 / start.ps1 / stop.ps1 / configure.ps1 / diagnose.ps1 | Untested Windows functionality (not executed; reviewed only) - MAN-13 |
| Setup wizard, diagnostics | Verified with real execution (Python) |
| Ollama provider | Verified through mocked HTTP; real local model needs manual verification (MAN-16) |
| Voice | Unchanged from 0.2: mocked; real speech needs manual verification (MAN-02 … MAN-04) |

## Defects found and fixed during 0.4 testing
1. The research source check used the key-term helper with the wrong return type (crashed research) → fixed.
2. Arabic "ابحث عن ملفات …" routed to the personal assistant (date words outweighed "files") → explicit file-search rule.
3. Tests from 0.3 asserted that the model is told "pending approval" - by design no longer true; updated.
4. The X11 test's Chrome made background connections to www.google.com through the workspace proxy → the test browser
   now has no network at all.
5. Continuation replies showed the wrong provider badge in the UI → provider info added to continuation responses.
6. The report counted `update_plan` bookkeeping as actions → excluded.
7. UI check: waiting via `wait_for_function` violated JARVIS's own CSP (no eval) → the check uses locators instead
   (the CSP stays strict).

## What still needs a real run (owner)
MAN-01 … MAN-17 in [ACCEPTANCE.md](ACCEPTANCE.md); start with MAN-13 (installation) and MAN-14
(`scripts\windows_acceptance.py`), then MAN-15 (a real multi-step task with Gemini).
