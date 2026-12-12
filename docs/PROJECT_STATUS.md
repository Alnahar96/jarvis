# Project status - release 0.6.0 (2026-12-11)

**Classification: not production-ready.** 0.6.0 is the first checkpoint of the Master Development Specification:
operating modes, hardware detection, voice pipeline, screen awareness, desktop experience and resource management
foundation (owner decision: this one checkpoint, then stop for review). Every feature's status:
[FEATURE_MATRIX.md](FEATURE_MATRIX.md). **Still nothing has run on Windows**, no live AI model, no real
microphone, no real embedding model, no GPU.

## Verified results 0.6.0 (executed 2026-12-11, real output)
| Check | Command | Result |
|---|---|---|
| Automated tests | `python -m pytest -q -p no:cacheprovider` | **670 passed, 0 failed, 2 skipped** (opt-in live tests) |
| Acceptance | `python scripts/acceptance.py` | AC-01 ... AC-59 VERIFIED; MAN-01 ... MAN-28 pending |
| Browser UI | `python scripts/ui_check.py` | 39/39 (incl. hands-free with a fake microphone playing eSpeak audio) |
| Database | `python scripts/db_check.py` | 4/4 (schema unchanged, v7) |
| Clean clone + fresh install + all checks | see TEST_REPORT.md | 668 passed / 4 skipped, criteria met, UI 39/39, DB 4/4 |
| Light mode, real process | `python scripts/measure.py --profile light` | 0.63 s start, 61.6 MB idle (0.5.1: 0.53 s, 59.4 MB) |
| Private mode | socket-level monitor in tests | no non-loopback connection attempted |

## 0.6.0 capability status (details and evidence: FEATURE_MATRIX.md)
| Area | Capability | Label |
|---|---|---|
| Modes | Eco / Light / Hybrid / Power / Private / Auto, custom profiles, permissions untouched | Real (Auto: Sim) |
| Modes | GPU use for JARVIS's own models | Not implemented (no GPU to test) |
| Privacy | Private mode enforced at every JARVIS egress point | Real (Linux); laptop MAN-26 |
| Resources | pressure levels, background pause, task slots, busy refusal, idle unloads | Sim (injected samples) |
| Hardware | detection with source and certainty | Real on Linux; Windows probes Untested (W-17, W-18) |
| Voice | local "Hey JARVIS" | Real models on synthetic speech; human voice MAN-21 |
| Voice | hands-free (VAD, end of speech, barge-in), local-only | Real in Chrome with a fake microphone; real microphone MAN-22 |
| Voice | eSpeak NG output AR/DE/EN; Windows voices | Real; Windows voices Untested (W-19) |
| Screen | monitor/window capture, exclusions and regions masked before OCR, comparison, watch | Sim capture + real OCR; Windows MAN-27 |
| Desktop | tray, global hotkeys | Sim; Windows W-20/W-21, MAN-28 |
| Desktop | quick window, STOP inside every dialog | Real (Chrome) |

## Earlier results (0.5.1, kept for reference)
### Verified results (executed 2026-12-11 for 0.5.1)
| Check | Command | Result |
|---|---|---|
| Automated tests | `python -m pytest -q -p no:cacheprovider` | **582 passed, 0 failed, 2 skipped** (opt-in live tests) |
| Acceptance | `python scripts/acceptance.py` | AC-01 ... AC-51 VERIFIED |
| Defects of the review reproduced on the 0.5.0 code | worktree of tag v0.5.0 | findings 1-3 reproduced; finding 4: mechanism reproduced (9/9), the reviewer's exact failure not; all fixed |
| 0.5.0 database opened by 0.5.1 | real 0.5.0-written database | schema 6 -> 7, every row kept, quick_check ok |
| Browser UI incl. setup wizard | `python scripts/ui_check.py` | 19/19 |
| Database operations | `python scripts/db_check.py` | 4/4 (fresh, 0.3 upgrade with data, concurrency, killed writer) |
| Live process demo | `python scripts/demo.py` | 26/26; latency median 72 ms, p95 115 ms |
| Light profile, 300 documents | `python scripts/measure.py --idle-check` | 0.53 s start, 59 MB idle, 91 MB after work, worker freed when idle |
| Retrieval baselines | `python scripts/verify_embeddings.py --no-dense` | no cross-language retrieval without the model (Recall@5 0.125 / 0.0) |
| Static checks | `ruff`, `actionlint` | clean (the CI workflow itself has not run) |

### Capability status (0.5.1)
Labels: **Real-P** = verified against a real server process (hard kills, HTTP) · **Real** = verified with real
execution · **Sim** = automated with mocked AI or simulated parts · **Untested** = implemented, never executed
(Windows) · **Not verified** = tooling ready, decisive measurement blocked · **Blocked** = needs credentials/hardware.

| Area | Capability | Label |
|---|---|---|
| Engine | approval continuation from persisted state across a restart | Real-P (AI decisions mocked) |
| Engine | crash recovery with side effects, no blind repeats | Real-P (files reconciled; desktop/browser = unknown -> fresh approval) |
| Engine | objective-level outcomes (completed / partial / failed / blocked / cancelled / unknown) | Sim (AI mocked; checks real) |
| Engine | operation-level matching of failures, retries and uncertain operations (0.5.1) | Sim (AI mocked; journal and checks real) |
| Engine | uncertain effects bound to resources: no repeat by other tool/arguments without reconciliation or approval (0.5.1) | Real-P (crash via os._exit; Linux) |
| Files | deliverables parsed + structurally validated (PDF, DOCX/XLSX/PPTX, JSON, ZIP, text) (0.5.1) | Real (Linux) |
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
1. **Run on Windows**: push to GitHub (CI, MAN-18) and/or on the laptop `install.ps1 -Voice -HandsFree` ->
   `start.ps1` -> setup page -> `scripts\windows_acceptance.py` (W-01 ... W-22). Send the reports.
2. **Real model**: a Gemini key entered in the setup page (never in chat), one multi-step task (MAN-15).
3. **Real embeddings**: CI job `embeddings`, or allow `huggingface.co` for this workspace, or
   `embedding_model.py fetch` on any PC with internet + `install` on the laptop (MAN-19).
4. **Real voice**: MAN-21 ... MAN-24 with your microphone and speakers (wake word, hands-free, barge-in).

## Exact commands (Windows)
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Dev -Voice -HandsFree
powershell -ExecutionPolicy Bypass -File .\start.ps1          # setup page opens
.venv\Scripts\python scripts\windows_acceptance.py
.venv\Scripts\python scripts\acceptance.py
powershell -ExecutionPolicy Bypass -File .\diagnose.ps1       # sanitized zip in data\
```

## Next three tasks (after the owner's Windows results)
1. Fix what the Windows CI run, W-01 ... W-22 and MAN-21 ... MAN-28 reveal.
2. Measure real multilingual retrieval; keep or drop the dense model based on the numbers.
3. Tune outcomes and limits with a real model (how often plans/criteria are declared; nudge wording).
