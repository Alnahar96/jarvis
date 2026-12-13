# Project status - release 0.7.0 (2026-12-13)

**Classification: not production-ready.** Real Windows acceptance testing has not happened yet: nothing in 0.6 or
0.7 has run on Windows, no connector has been used with a real account, no live AI model, no real microphone,
no GPU. 0.7.0 was developed on `dev/0.7.0`; tags `v0.6.0` (8598de3) and `v0.6.1` are unchanged. Development stops
at this checkpoint (no v0.8.0).

## Verified results 0.7.0 (executed 2026-12-13, real output; details in TEST_REPORT.md)
| Check | Result |
|---|---|
| Automated tests (with official MCP SDK interop) | **797 passed, 0 failed, 3 skipped** (opt-in live tests) |
| Acceptance | AC-01 ... AC-67 VERIFIED; MAN-01 ... MAN-33 pending |
| Browser UI | 52/52 |
| Database | 4/4 (schema v8) |
| Clean clone + fresh install + all checks | 795 passed / 5 skipped, criteria met, UI 52/52, DB 4/4 |
| Upgrade from v0.6.0 data | real v0.6.0 code from the tag -> 0.7.0: no data lost |
| Light mode, real process | 0.63 s start, 67.4 MB idle (0.6: 61.6 MB) |

## 0.7.0 capability status
| Area | Implemented | Tested how | Live / Windows |
|---|---|---|---|
| Integration layer (HTTP client, OAuth, credentials, webhooks, health) | yes | automated against imitations; real HTTP for inbound webhooks | Credential Manager untested (MAN-31) |
| 13 connectors | yes | **mocked** (imitations of each API) | **none live-verified** (MAN-30) |
| MCP client, servers, plugins | yes | real processes; official SDK 2.3.0 interop (stdio + HTTP); Linux sandbox | Windows untested (MAN-32) |
| Workflow engine | yes | automated incl. restart recovery and an agent task through the real orchestrator | real model and multi-day schedules not observed |
| Desktop: discovery, close, sequences | yes | simulated desktop, built shortcut files | Windows untested (MAN-33) |
| Documents: edit with preview, originals kept | yes | real text and Word files | - |
| Windows diagnostics (0.6.1) | yes | Linux real, Windows probes canned | MAN-29 |
| Private mode across all new parts | yes | automated (integrations + MCP + workflows at once) | MAN-26 on Windows |

Remaining limitations: [LIMITATIONS.md](LIMITATIONS.md) (section 0.7.0).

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
5. **Real accounts (0.7.0)**: set up the services you want (Google OAuth client, Entra ID app, GitHub token, local
   n8n) and run MAN-30/MAN-31; an MCP server and a plugin on Windows (MAN-32); desktop discovery/close/sequence
   (MAN-33). Until then every connector stays labelled "mocked".

## Exact commands (Windows)
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Dev -Voice -HandsFree
powershell -ExecutionPolicy Bypass -File .\start.ps1          # setup page opens
.venv\Scripts\python scripts\windows_acceptance.py
.venv\Scripts\python scripts\acceptance.py
powershell -ExecutionPolicy Bypass -File .\diagnose.ps1       # sanitized zip in data\
powershell -ExecutionPolicy Bypass -File .\doctor.ps1 -Export  # 0.6.1+: checks + debug package for VS Code
```

## Next three tasks (after the owner's Windows results)
1. Fix what the Windows CI run, W-01 ... W-22 and MAN-21 ... MAN-33 reveal (Windows fixes on `hotfix/0.6.x`
   first, then merged).
2. Measure real multilingual retrieval; keep or drop the dense model based on the numbers.
3. Tune outcomes and limits with a real model (how often plans/criteria are declared; nudge wording).
