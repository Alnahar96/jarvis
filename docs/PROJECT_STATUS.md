# Project status - release 0.5.0 (2026-12-11)

**Classification: not production-ready.** 0.5 fixes the five findings of the independent v0.4.0 audit and the twelve
reliability requirements (details, evidence and remaining limits per item: [AUDIT_RESPONSE.md](AUDIT_RESPONSE.md)).
Everything that could run in the Linux build workspace was run, much of it against a real `python -m app` process
that was killed hard and restarted. **Nothing has run on Windows, no live AI model and no real embedding model has
been called.**

## Verified results (executed 2026-12-11, real output)
| Check | Command | Result |
|---|---|---|
| Automated tests | `python -m pytest -q -p no:cacheprovider` | **535 passed, 0 failed, 2 skipped** (opt-in live tests) |
| Acceptance | `python scripts/acceptance.py` | AC-01 ... AC-47 VERIFIED |
| Browser UI incl. setup wizard | `python scripts/ui_check.py` | 19/19 |
| Database operations | `python scripts/db_check.py` | 4/4 (fresh, 0.3 upgrade with data, concurrency, killed writer) |
| Live process demo | `python scripts/demo.py` | 26/26; latency median 58 ms, p95 109 ms |
| Light profile, 300 documents | `python scripts/measure.py --idle-check` | 0.53 s start, 59 MB idle, 91 MB after work, worker freed when idle |
| Retrieval baselines | `python scripts/verify_embeddings.py --no-dense` | no cross-language retrieval without the model (Recall@5 0.125 / 0.0) |
| Static checks | `ruff`, `actionlint` | clean (the CI workflow itself has not run) |

## Capability status
Labels: **Real-P** = verified against a real server process (hard kills, HTTP) · **Real** = verified with real
execution · **Sim** = automated with mocked AI or simulated parts · **Untested** = implemented, never executed
(Windows) · **Not verified** = tooling ready, decisive measurement blocked · **Blocked** = needs credentials/hardware.

| Area | Capability | Label |
|---|---|---|
| Engine | approval continuation from persisted state across a restart | Real-P (AI decisions mocked) |
| Engine | crash recovery with side effects, no blind repeats | Real-P (files reconciled; desktop/browser = unknown -> fresh approval) |
| Engine | objective-level outcomes (completed / partial / failed / blocked / cancelled / unknown) | Sim (AI mocked; checks real) |
| Engine | cancellation requested vs confirmed, no effects after cancel, hard kill of child processes | Real (Linux) |
| Engine | robustness against malformed, hostile, hanging model output | Real-P + seeded random |
| Engine | quality of a real model's plans | Blocked (MAN-15) |
| Security | code execution off by default; trusted-only, labelled not isolated | Real (Linux); Windows Job Object Untested |
| Security | permissions, approvals, injection defences, redaction, audit, budgets, domain lists | Real |
| Knowledge | indexing (isolated parser), watcher, hybrid keyword/character search, citations, summaries | Real |
| Knowledge | multilingual semantic retrieval (real model) | **Not verified** (download blocked; MAN-19) |
| Research | parsing, dates, source checks, PDF/DOCX with links | Real; live web search Blocked |
| Windows | desktop automation, overlay, Explorer, Edge channel, screenshots | Untested (W-03 ... W-13) |
| Setup | browser setup wizard (AI, microphone, folders, desktop check) | Real in headless Chrome (fake mic); Windows/real mic Untested |
| Setup | install/start/stop/configure/diagnose.ps1 | Untested (first execution = CI or MAN-13) |
| Setup | Windows GitHub Actions CI | Written + linted, never run (MAN-18) |
| Setup | sanitized diagnostics zip | Real (planted data); Windows facts Untested |
| Performance | light profile, lazy loading, feature switches | Real on Linux; laptop numbers via W-16 |
| Voice | real speech | Blocked (no microphone; unchanged since 0.2) |

## Blockers (need the owner)
1. **Run on Windows**: push to GitHub (CI, MAN-18) and/or on the laptop `install.ps1` -> `start.ps1` -> setup page ->
   `scripts\windows_acceptance.py` (W-01 ... W-16). Send the reports.
2. **Real model**: a Gemini key entered in the setup page (never in chat), one multi-step task (MAN-15).
3. **Real embeddings**: CI job `embeddings`, or allow `huggingface.co` for this workspace, or
   `embedding_model.py fetch` on any PC with internet + `install` on the laptop (MAN-19).

## Exact commands (Windows)
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Dev
powershell -ExecutionPolicy Bypass -File .\start.ps1          # setup page opens
.venv\Scripts\python scripts\windows_acceptance.py
.venv\Scripts\python scripts\acceptance.py
powershell -ExecutionPolicy Bypass -File .\diagnose.ps1       # sanitized zip in data\
```

## Next three tasks (after the owner's Windows results)
1. Fix what the Windows CI run and W-01 ... W-16 reveal.
2. Measure real multilingual retrieval; keep or drop the dense model based on the numbers.
3. Tune outcomes and limits with a real model (how often plans/criteria are declared; nudge wording).
