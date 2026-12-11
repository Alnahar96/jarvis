# Test report - release 0.5.1 (2026-12-11)

0.5.1 additions are in the next section; the 0.5.0 results below were re-run on the 0.5.1 code where stated.

## 0.5.1 (targeted corrections) - executed 2026-12-11
| Check | Result |
|---|---|
| `python -m pytest -q -p no:cacheprovider` (0.5.1 code) | **582 passed, 0 failed, 2 skipped** (opt-in live provider tests) |
| `python scripts/acceptance.py` | AUTOMATED CRITERIA MET - AC-01 ... AC-51 |
| `scripts/ui_check.py` / `db_check.py` / `demo.py` | 19/19 · 4/4 · 26/26 |
| New tests | 46: `test_v51_operations.py` (19), `test_v51_validation.py` (23), `test_v51_e2e.py` (1, real process), `test_v5_cancellation.py` (+3 memory-limit) |
| Same scenarios on the unmodified 0.5.0 code (git worktree of v0.5.0) | B/A failure -> 0.5.0 **COMPLETED** (0.5.1 PARTIALLY_COMPLETED); move of an uncertain file by another tool -> 0.5.0 **executed** (0.5.1 waits for the owner); real-process crash E2E -> **fails on 0.5.0**; junk `.docx` -> 0.5.0 **met**; PDF `file_contains` -> 0.5.0 **never met**; met + unverifiable -> 0.5.0 **COMPLETED**; memory exhaustion while a library loads -> 0.5.0 **worker_error 9/9** |
| Memory-limit tests, 10 consecutive runs | 10/10 passed |
| Database written by the real 0.5.0 code, opened by 0.5.1 | schema 6 -> 7, every row kept (runs, operations, approvals, events, effect log), quick_check ok |
| Clean clone + fresh venv + `pip install -e ".[dev,browser]" -c constraints.txt` + acceptance + UI + DB checks | **580 passed, 0 failed, 4 skipped** (2 opt-in live, 2 need the optional `fastembed`), AUTOMATED CRITERIA MET, UI 19/19, DB 4/4 |

Details per finding: [REVIEW_0_5_1.md](REVIEW_0_5_1.md).

## Environment
| Item | Value |
|---|---|
| Machine | Linux build workspace (container, 2 logical CPUs, no GPU), Python 3.12.3 |
| Real programs used | SQLite (FTS5, WAL), Tesseract 5.3.4 (eng/deu/ara), Chrome + Playwright (headless, fake audio device), Xvfb, git, Linux namespaces, real `python -m app` server processes killed with SIGKILL |
| Not available | Windows and PowerShell (installing PowerShell was not permitted), a GitHub runner, a real microphone/desktop, Gemini/OpenAI keys, Ollama, Hugging Face (blocked: HTTP 403), general internet |

## Evidence types
- **Real process** - JARVIS started exactly like a user starts it (`python -m app`), driven over HTTP, killed hard
  (SIGKILL / `os._exit` at a named point = crash without cleanup) and restarted on the same data.
- **Real execution** - the real component ran (files, SQLite, parsers, OCR, child processes, git, Chrome).
- **Mocked AI decisions** - what the model *decides* is scripted. In the real-process tests it arrives through the
  real Ollama adapter over HTTP from a local server that implements the documented Ollama API (and can misbehave);
  elsewhere a scripted provider object is used. Model *quality* is never claimed.
- **Simulated** - the Windows desktop (`MockDesktop`), web pages (local transport), the embedding model in older tests.
- **Untested Windows functionality / manual / credentials needed** - listed at the end.

## Commands and results
| Command | Result |
|---|---|
| `python -m pytest -q -p no:cacheprovider` | **536 passed, 0 failed, 2 skipped** (opt-in live provider tests) |
| Clean install: `git clone` -> new venv -> `pip install -e ".[dev,browser]" -c constraints.txt` -> `acceptance.py`, `ui_check.py`, `db_check.py` | **534 passed, 0 failed, 4 skipped** (2 opt-in live, 2 need the optional `fastembed`), AUTOMATED CRITERIA MET, UI 19/19, DB 4/4. The first clean run failed (benchmark file hidden by `.gitignore`) - fixed, defect 10 |
| `python scripts/acceptance.py` | **AUTOMATED CRITERIA MET** - AC-01 ... AC-47 VERIFIED; MAN-01 ... MAN-20 pending |
| `python scripts/ui_check.py` | **19/19** headless-Chrome checks (0.4 dashboard + 0.5 setup wizard incl. microphone via Chrome's fake audio device, Arabic RTL, no console errors); run 3 times in a row after fixing a timing race in the check itself |
| `python scripts/db_check.py` | **4/4** (fresh schema v6 in WAL; 0.3 database with data upgraded, every row kept; 4 concurrent writers, 800/800 rows; database intact after a hard-killed writer) |
| `python scripts/demo.py` | **26/26** (server process, restart, files, STOP, timeline); latency median 57.7 ms, p95 108.7 ms (n=15) |
| `python scripts/windows_acceptance.py --simulate --readonly` | dry run passes, incl. new W-16 (**not** a Windows result) |
| `python scripts/verify_embeddings.py --no-dense` | baselines measured (below); the real-model run failed: `huggingface.co` blocked |
| `python scripts/measure.py --idle-check` | light profile measured (below) |
| `ruff check --select F,E9,B006,B008 app tests scripts` | clean |
| `actionlint .github/workflows/ci.yml` | no problems - **the workflow has not run** |
| Extra robustness sweep (15 seeds x 40 random model sessions) | 600 sessions, 0 invariant violations, 0 unexpected tool errors |

## New tests in 0.5 (63)
| File | Tests | What |
|---|---|---|
| `test_v5_e2e.py` | 10 | real process: approval continuation and rejection across SIGKILL; crash after effect / after intent / during approval / mid-batch / external SIGKILL; uncertain desktop effect; test processes die with JARVIS; core documents workflow |
| `test_v5_cancellation.py` | 9 | non-cooperative tools, delayed write after timeout refused, requested vs confirmed, cancel endpoint, STOP, child-process hard kill (timeout, cancel, memory cap), isolated parsing, source scan |
| `test_v5_outcomes.py` | 12 | objective-level outcomes incl. the audit's regression (first tool OK, required second tool fails) |
| `test_v5_model_failures.py` | 8 | transport garbage, wrong structures, hanging model, wrong tool + failing plan, prompt injection, 3 seeded random runs |
| `test_v5_setup_wizard.py` | 6 | setup page, provider choice, key never returned, Ollama absent, desktop check, folders |
| `test_v5_light.py` | 4 | profiles, no heavy library at startup (fresh interpreter), Ollama options, feature switches |
| `test_v5_diagnostics.py` | 3 | planted keys/names/paths/e-mail/IP/document names never leave; UI download |
| `test_v5_embeddings.py` | 3 | baselines cannot cross languages; pinned fastembed knows the model; tampered offline model refused |
| `test_v5_db.py` | 1 | database operations check |
| `test_v5_release_files.py` | 1 | no source, fixture, script or doc is hidden by `.gitignore` (found by the clean-clone check) |
| `test_v5_env_example.py` | 1 | the shipped `.env.example` keeps the light profile and code execution off |
| `test_v3_web_dev.py` (added) | 5 | code execution off by default, legacy value, trusted-only folder flag, "NOT isolated" approval, processes die with the operation |

Changed test expectations (semantic changes required by the audit) are listed in docs/AUDIT_RESPONSE.md.

## Measurements (Linux container, 2 vCPU - the laptop's numbers come from W-16 / the CI job)
| Light profile, 300 generated documents (txt/md/pdf/docx) | Value |
|---|---|
| Start to `/health` | 0.53 s |
| Memory idle / after indexing / after searches | 59 MB / 62 MB / 91 MB |
| Indexing 300 documents (isolated parser) | 3.9 s, 0 errors |
| Parsing worker while busy / 60 s after the last document | 98 MB / 0 MB (exited) |
| Search, median / max (10 queries, AR/DE/EN) | 102 ms / 153 ms |
| Chat round trip (offline provider) | 63 ms |

Multilingual retrieval baselines (`docs/measurements-embeddings-baselines.json`, 24 docs, 24 paraphrased queries):

| Method | Recall@5 any language | Recall@5 other language | MRR other language |
|---|---|---|---|
| keyword (FTS5/BM25) | 0.708 | 0.125 | 0.043 |
| character (hashing) | 0.458 | 0.000 | 0.000 |
| hybrid without the model | 0.708 | 0.125 | 0.043 |
| dense model | **not run** (download blocked) | | |

## Capability labels
| Capability | Label |
|---|---|
| Approval continuation from persisted state across a hard restart | Verified with a real process (AI decisions mocked over HTTP) |
| Crash recovery with side effects (files: reconciled; desktop/browser: unknown -> fresh approval) | Verified with real process deaths |
| Cancellation requested vs confirmed; effect gate; hard kill of child processes | Verified with real threads/processes (Linux) |
| Objective-level outcomes | Verified (automated; AI mocked) |
| Robustness against malformed/hostile model output | Verified with a real process + seeded random tests |
| Code execution off by default; trusted-only mode | Verified on Linux; Windows Job Object untested |
| Light profile, lazy loading, feature switches | Verified/measured on Linux; laptop numbers pending (W-16) |
| Sanitized diagnostics | Verified (planted data); Windows-specific facts untested |
| Browser setup wizard | Verified in headless Chrome (fake microphone); real microphone/Windows: manual (MAN-20) |
| Windows CI workflow | **Written and linted, never executed** (MAN-18) |
| Multilingual semantic retrieval | **Not verified** - model download blocked; baselines show no cross-language capability without it (MAN-19) |
| Real model planning quality (Gemini/Ollama) | Requires credentials / manual verification (MAN-15, MAN-16) |
| Windows desktop automation, overlay, Explorer, Edge channel | Untested Windows functionality (MAN-06 ... MAN-09, W-03 ... W-13) |
| install/start/stop/configure/diagnose.ps1 | Untested Windows functionality (not executed here; first run = CI or MAN-13) |
| Voice | Mocked; real speech needs manual verification (MAN-02 ... MAN-04) |

## Defects found and fixed during 0.5 testing
See "Defects found by the new tests" in docs/AUDIT_RESPONSE.md (10 items: misrouted file tasks, cut-off provider
responses, Ollama parser crash, re-proposable rejected actions, non-atomic copies and late file journal, pickle from
the parsing process, Windows launcher process kills, Windows-unsafe test code, rejected approvals invisible to the
outcome, test fixtures missing from clones because of `.gitignore`).

## What still needs a real run (owner)
1. Push the repository to GitHub - the `ci` workflow is the first real Windows execution (MAN-18).
2. On the laptop: `install.ps1`, `start.ps1` (setup page opens), `scripts\windows_acceptance.py` (W-01 ... W-16).
3. Real model: Gemini key in the setup page, one multi-step task (MAN-15); optionally Ollama (MAN-16).
4. Real multilingual retrieval: CI job `embeddings`, or `embedding_model.py install` + `verify_embeddings.py` (MAN-19).
