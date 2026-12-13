# Test report - release 0.7.0 (2026-12-13)

## 0.7.0 (integrations, extensions, workflows, desktop, documents) - executed 2026-12-13
Environment: Linux build container (Python 3.12.3, 2 vCPU, no GPU, no Windows, no microphone). GitHub and PyPI
reachable; outgoing HTTPS goes through the workspace's proxy, which answers for api.github.com itself.

| Check | Result |
|---|---|
| `python -m pytest -q -p no:cacheprovider` with `JARVIS_TEST_MCP_PYTHON` (official MCP SDK 2.3.0 in a separate venv) | **797 passed, 0 failed, 3 skipped** (opt-in live tests) - 256 s |
| same without `JARVIS_TEST_MCP_PYTHON` | the 2 SDK interop tests skip (795 passed, 5 skipped incl. the 2 `fastembed` tests where that optional extra is absent) |
| `python scripts/acceptance.py` | **AUTOMATED CRITERIA MET** - AC-01 ... AC-67 + AC-13 (live process demo); MAN-01 ... MAN-33 pending |
| `python scripts/ui_check.py` | **52/52** headless-Chrome checks (13 new: Integrations/Extensions/Workflows in Arabic and English, a workflow run waiting for approval, the owner's per-tool "ask" rule applied inside a workflow, approved run finished) |
| `python scripts/db_check.py` | **4/4** (fresh v8; 0.3 database v4 -> v8 with all rows) |
| Upgrade from v0.6.0 | `test_v7_upgrade`: the tagged v0.6.0 code (git archive) creates a data folder (task, chat, mode Light); 0.7.0 migrates v7 -> v8, integrity ok, task, messages and mode intact |
| Clean clone of `dev/0.7.0` (commit a1a35d4) + new venv + `pip install -e ".[dev,browser]" -c constraints.txt` + acceptance + UI + DB + doctor | **795 passed, 0 failed, 5 skipped** (3 opt-in live, 2 need the optional `fastembed`), AUTOMATED CRITERIA MET, UI 52/52, DB 4/4, doctor: 0 failed, 21 ok, 2 warnings, 3 skipped |
| `python scripts/measure.py --profile light` (real process) | startup 0.63 s (0.6: 0.63), idle **67.4 MB** (0.6: 61.6), parsing worker 97.9 MB, search median 93 ms, chat 107 ms |
| Heavy libraries after `create_app` | none of onnxruntime, numpy, Pillow, pystray, websockets, faster-whisper, torch, Playwright, python-docx, openpyxl, keyring, mcp |
| `ruff check --select F,E9,B006,B008 app tests scripts` | clean |
| Live GitHub public read (`JARVIS_LIVE_TESTS=1 pytest tests/test_live_integrations.py`) | **not possible here**: the workspace proxy refused the unauthenticated request itself (JARVIS reported it as `forbidden`). Not a GitHub result |

### New tests in 0.7.0 (114 automated + 1 opt-in live)
| File | Tests | What is real / simulated |
|---|---|---|
| `test_v7_integrations.py` | 23 | HTTP client rules, OAuth/PKCE, credentials, manager, inbound webhooks - against `tests/fake_services.py` (imitations) |
| `test_v7_connectors.py` | 14 | every connector's requests and answers against imitations of the APIs (**mocked**) |
| `test_v7_integration_tools.py` | 13 | policy decisions, previews, untrusted results, STOP, real HTTP API incl. OAuth callback and webhook endpoint |
| `test_v7_mcp.py` | 25 | real child processes (stub server written from the MCP specification); 2 tests against a server built with the official SDK 2.3.0 (stdio and Streamable HTTP); Linux network sandbox; plugins |
| `test_v7_workflows.py` | 21 | engine with real tools and DB; one agent task through the real orchestrator and server lifespan (offline test model) |
| `test_v7_desktop_documents.py` | 11 | simulated desktop; shortcut files built to the specification; real text and Word documents |
| `test_v7_security.py` | 6 | Private mode across features, injected webhook instructions, secrets in exports, API session, capacity under load |
| `test_v7_upgrade.py` | 1 | the released v0.6.0 code from its git tag |
| `test_live_integrations.py` | 1 (opt-in) | real api.github.com, public reads only |

### Existing tests changed in 0.7.0 (none removed, none weakened)
- `test_v51_operations::test_upgrade_*`: `user_version == SCHEMA_VERSION == 7` -> `== SCHEMA_VERSION >= 7` (v8 is the
  new migration; the v6 -> v7 step is still checked).
- `test_tools::test_registry_contains_exactly_the_expected_tools`: the exact list now includes the 13 new tools.

### Found and fixed while testing 0.7.0
- A POST with an `Idempotency-Key` was retried after a 5xx; most services ignore that header, so an e-mail or issue
  could have been created twice. Now writes are never retried unless a service is known to honour the key, and an
  unknown outcome is reported as such.
- MCP server processes died when the request thread that started them ended (`PR_SET_PDEATHSIG` is per thread on
  Linux). Removed for MCP servers (they exit when their input closes; tested by killing a JARVIS process). The same
  mechanism in the 0.5 isolated worker only causes extra restarts; documented, unchanged.
- A tool-list change announced by a server between two calls was not seen until a later call; pending server
  messages are now read before each call.
- Windows paths in app discovery were parsed with the host's path rules (wrong on Linux tests); now `ntpath`.
- Workflow tasks in Private mode first asked for approval and only then failed; integration and extension tools now
  refuse before asking.


## 0.6.1 (Windows diagnostics hotfix) - executed 2026-12-12
| Check | Result |
|---|---|
| `python -m pytest -q -p no:cacheprovider` | **683 passed, 0 failed, 2 skipped** (opt-in live provider tests) |
| `python scripts/acceptance.py` | AUTOMATED CRITERIA MET (AC-01 ... AC-60) |
| `python scripts/ui_check.py` / `db_check.py` | 39/39 / 4/4 |
| `python -m app.doctor` on this Linux machine | runs completely: 20 ok, 3 warnings (proxy variable, no wake models, ...), 3 skipped (audio tools, Windows checks) |
| New tests `test_v61_doctor.py` | 13: real portable checks; Windows probes against canned CIM/registry/PowerShell output; repair plans and applying them in a temporary copy; crash reports from a real HTTP 500 and a real thread crash in a child process; export redaction |

Found while testing 0.6.1: the export did not redact the JARVIS folder path; the first version of the test passed only
because pytest's long temporary folder name matched the key pattern. Fixed (`<JARVIS>`), test made exact. The
effect-gate scan caught the doctor's own writes; each is now marked with its reason.


## 0.6.0

0.6.0 results first; the 0.5.1 and 0.5.0 sections below are kept as they were executed for those releases.

## 0.6.0 (interaction and hardware awareness) - executed 2026-12-11
| Check | Result |
|---|---|
| `python -m pytest -q -p no:cacheprovider` | **670 passed, 0 failed, 2 skipped** (opt-in live provider tests) - 177 s |
| `python scripts/acceptance.py` | **AUTOMATED CRITERIA MET** - AC-01 ... AC-59 + AC-13 (live process demo); MAN-01 ... MAN-28 pending |
| `python scripts/ui_check.py` | **39/39** headless-Chrome checks (20 new: hands-free voice with a fake microphone, screen panel, dialog STOP, quick window, setup mode step) |
| `python scripts/db_check.py` | **4/4** (schema unchanged, v7) |
| Clean clone of commit 8a9adc7 + fresh venv + `pip install -e ".[dev,browser]" -c constraints.txt` + acceptance + UI + DB, wake models downloaded fresh from GitHub (SHA-256 verified) | **668 passed, 0 failed, 4 skipped** (2 opt-in live, 2 need the optional `fastembed`), AUTOMATED CRITERIA MET, UI 39/39, DB 4/4 |
| `python scripts/measure.py --profile light` (real process) | startup 0.63 s (0.5.1: 0.53), idle 61.6 MB (59.4), 300 documents indexed in 3.9 s (3.88), search median 93.5 ms (102.4), chat 67.8 ms (63.0), parsing worker 97.5 MB (97.8) |
| Heavy libraries in a Light-mode server after using the dashboard | none of onnxruntime, numpy, Pillow, pystray, websockets, faster-whisper, torch, Playwright, Tesseract wrapper; only `espeakng_loader` (a path helper) |
| Wake word cost (detector loaded, 10 s of noise) | +80 MB RSS, load 176 ms, 30 ms CPU per second of audio (earlier run 20.7 ms); max noise score 0.117 |
| `python scripts/windows_acceptance.py --simulate --readonly` | dry run; W-17 runs here (Linux probes), W-18 ... W-21 report "Windows only", W-22 needs the models in `data/` - **not a Windows result** |
| `ruff check --select F,E9,B006,B008 app tests scripts` | clean |

### New tests in 0.6 (88 collected pytest tests from 76 functions, plus 11 Node tests of the browser module)
| File | Tests | What is real |
|---|---|---|
| `test_v6_modes.py` | 24 | mode manager, settings application, persistence; hardware probes real on Linux, Windows parsers with sample output |
| `test_v6_private.py` | 8 | every egress point; a socket-level monitor records any non-loopback connection attempt |
| `test_v6_resources.py` | 12 | resource manager, slots, watcher pause, model unloads; pressure values injected |
| `test_v6_voice.py` | 19 | real wake-word models on eSpeak NG speech (synthetic), real WebSocket handler, real eSpeak synthesis; Whisper output scripted |
| `test_v6_handsfree_js.py` | 1 (runs 11 Node tests) | the real `handsfree.js` module: VAD, noise tracking, end of speech, pre-roll, barge-in, silence timeout, sentence splitting, WAV; VAD on real speech levels (eSpeak AR/DE/EN, up to 9.7 s) |
| `test_v6_screen.py` | 14 | real Tesseract OCR and image comparison on fake screens; window list from the simulated desktop |
| `test_v6_desktop.py` | 10 | tray menu model and actions on the real server; pystray's own menu classes (dummy backend); fake hotkey backend |

### Wake-word measurements (real models, synthetic voice)
| Input (eSpeak NG) | Score |
|---|---|
| "Hey Jarvis" (normal, rate 140, rate 180) | 0.995 / 0.998 / 0.999 |
| "Good morning, how are you" | 0.001 |
| 3 s silence / random noise | ≤ 0.117 |
| "Hallo Jarvis" | 0.542 (borderline; German speakers may prefer the activation-phrase mode) |

### Voice pipeline in Chrome (fake microphone playing eSpeak audio; recognition scripted)
Click -> wake word detected -> command after end of speech -> chat -> spoken reply: 5.0 s for a 1.5 s silence +
"Hey Jarvis" + "what time is it" + 0.9 s end-of-speech timer. End of speech measured 900-920 ms (setting 900 ms);
first audio of the reply 48-56 ms (eSpeak on the server); scripted recognition 2.9-3.3 ms.

### Defects found and fixed during 0.6 testing
1. **uvicorn had no WebSocket library** - the wake-word stream answered 404 on a real server; the TestClient tests had
   passed because TestClient implements WebSockets itself. Found by the browser check. `websockets` added (extra +
   availability check).
2. `DELETE /api/screen/watch` was routed to `/api/screen/{shot_id}` (404). Found by the browser check.
3. **STOP unreachable while a modal dialog was open** (since 0.3): `showModal()` makes the page inert. Every dialog
   now has its own STOP strip. Found by the browser check.
4. The setup page's `.meter` style crushed the dashboard's resource meters (since 0.5). Found in a screenshot.
5. Hands-free "listen right away" would have uploaded every utterance to Gemini if Gemini was the push-to-talk
   engine; Cancel/Esc did not stop hands-free; it never timed out. Found while writing VOICE_SETUP.md against the code.
6. `JARVIS_WAKE_THRESHOLD` was ignored (never declared); the wake-word availability check imported onnxruntime on
   every voice-config request (Light-mode cost).
7. pystray integration: actions with default arguments are rejected by pystray's argument counting; overriding
   `update_menu` on the icon broke its `menu` setter. Found by the test with pystray's dummy backend.
8. VAD: noise present when the microphone opened, or a fan switched on later, caused endless 30 s "utterances".
   Replaced by minimum-statistics noise tracking. Found by the Node tests.
9. Hotkey parser accepted non-ASCII keys (no Windows virtual-key code). Screen error detection recognized only
   tracebacks. Private mode: an outbound tool reached an approval card before refusal; misleading pause reason.

### Not executed (needs the owner's machine) - see ACCEPTANCE.md
Windows tray, global hotkeys, Windows voices, Windows hardware and monitor probes, real microphone and speakers
(wake word with a human voice, hands-free, barge-in with echo), local Whisper with a real model, a GPU, Private
mode with Windows network monitoring, display scaling. The Windows CI workflow has still never run.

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
