# Project status — release 0.4.0 (2026-12-10)

**Milestone 0.4 (persistent, context-aware desktop assistant) is implemented.** Everything that could run in the
Linux build workspace was run; everything else is labelled. Nothing on Windows, no live AI service and no live web
search has been verified yet.

## Verified results (executed 2026-12-10, real output)
| Check | Command | Result |
|---|---|---|
| Automated tests | `python -m pytest -q` | **473 passed, 0 failed, 2 skipped** (opt-in live tests) |
| Acceptance | `python scripts/acceptance.py` | AC-01 … AC-35 VERIFIED (evidence type per criterion) |
| Live process demo | `python scripts/demo.py` | 26/26 (start, chat, files, STOP, timeline, restart) |
| Browser UI | `python scripts/ui_check.py` | 12/12 (approval → continuation, report, pause → Continue, per-tool rules, Arabic RTL, phone) |
| Static check | `ruff --select F,E9,B006,B008` | clean (incl. the untested Windows modules) |
| Cold start / memory | `python -m app` | 0.56 s to healthy; RSS 65 MB |
| Fake-mode latency incl. HTTP | demo | median 59 ms, p95 78 ms (n = 15) |
| Database upgrade | v4 database with runs/events → v5 | all rows and timeline events kept, foreign keys intact |

## Capability status
Labels: **Real** = verified with real execution · **Sim** = verified through automated simulation or mocked AI ·
**Untested** = implemented, not executed (Windows) · **Blocked** = needs network/credentials/hardware ·
**Not impl.** = not implemented. Details per capability: [TEST_REPORT.md](TEST_REPORT.md).

| Phase | Capability | Label |
|---|---|---|
| 1 Engine | plan, tools, approvals, **automatic continuation**, replanning, loop protection, budgets, reports | Sim (AI mocked; engine, DB, tools real) |
| 1 Engine | persistent state, pause/resume, timeouts, **restart recovery** | Sim (real DB + process state, AI mocked) |
| 1 Engine | quality of a real model's plans | Blocked (needs key; MAN-15) |
| 2 Windows | apps, windows, UI Automation, menus, dialogs, Explorer, input, clipboard, volume, STOP overlay | Untested (logic Sim; W-checks ready) |
| 2 Windows | screenshot analysis | Real on Linux/X11 + OCR; Windows Untested |
| 2 Windows | browser navigation/interaction | Real (Playwright + Chrome); Edge channel Untested |
| 3 Knowledge | recursive indexing, watcher, incremental updates, deletion detection, chunks + metadata | Real |
| 3 Knowledge | hybrid keyword + semantic search (RRF), citations with pages, duplicates, local summaries, comparison | Real |
| 3 Knowledge | cross-language retrieval via model translations | Sim |
| 3 Knowledge | multilingual embeddings (local model) | Implemented; model download Blocked here; Sim |
| 4 Research | extraction, dates, source checks, PDF discovery/analysis, reports PDF/DOCX with links | Real parsing/generation; web Sim |
| 4 Research | real internet search | Blocked (network / key) |
| 5 Workflows | 1-7 (study report, project fix, cited report, reversible organize, app workflow, screenshot error, resume after restart) | Sim end to end (AI mocked, desktop simulated) |
| 6 Security | least privilege, deny by default, per-folder/per-tool rules, redaction, injection defences, previews, undo, audit, budgets, network lists | Real |
| 6 Security | isolated code execution | Real on Linux; Windows Untested (Python-level network guard is **not** an OS boundary) |
| 7 Setup | install.ps1, start.ps1, stop.ps1, configure.ps1, diagnose.ps1 | Untested (not executed) |
| 7 Setup | setup wizard, API key configuration, diagnostics, dependency checks | Real (Python) |
| 7 Setup | optional local AI (Ollama) | Sim (HTTP mocked) |
| – | real speech recognition / voices | Blocked (no microphone; unchanged since 0.2) |

## Blockers (need the owner)
1. Run on Windows: `install.ps1` (MAN-13) and `scripts\windows_acceptance.py` (MAN-14); send the report file.
2. A Gemini key for MAN-01/11/12/15 (free tier; never paste it into chat - the setup wizard asks for it hidden).
3. Optional: Ollama (MAN-16), multilingual model (MAN-17).
Full list: [LIMITATIONS.md](LIMITATIONS.md).

## Exact commands
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Dev      # -Dev adds pytest for the checks below
powershell -ExecutionPolicy Bypass -File .\start.ps1
.venv\Scripts\python scripts\windows_acceptance.py
.venv\Scripts\python scripts\acceptance.py
powershell -ExecutionPolicy Bypass -File .\diagnose.ps1
```

## Next three tasks (after the owner's Windows results)
1. Fix whatever MAN-13/MAN-14 reveal (scripts, desktop backend, overlay, Edge, OCR on Windows).
2. Tune the engine with a real model (MAN-15): plan quality, continuation wording, limits for a low-end laptop.
3. Only with approval: next capabilities (e.g. calendar/e-mail read-only connectors, scheduled tasks).
