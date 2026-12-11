# JARVIS 0.5.0 - response to the v0.4.0 audit and the v0.5 requirements

This document answers every finding of the independent v0.4.0 code audit (AUDIT-001 to AUDIT-005) and the twelve
v0.5 requirements. Each section gives the root cause, the exact files, the implementation, the regression tests,
the execution evidence that was actually produced, what remains limited, and a resolution status.

**Release classification: NOT production-ready.** The Windows-specific code paths (desktop automation, Job Objects,
the PowerShell scripts, the Windows CI workflow) have never been executed. No live AI provider and no real embedding
model has been called. Everything listed as "verified" below was verified on Linux (Python 3.12.3, 2 vCPU container).

Evidence commands (all run for this release, results in docs/TEST_REPORT.md):

```
.venv/bin/python -m pytest -q -p no:cacheprovider       536 passed, 2 skipped (opt-in live tests)
.venv/bin/python scripts/acceptance.py                  AC-01 ... AC-47 VERIFIED
.venv/bin/python scripts/ui_check.py                    19/19 (headless Chrome, incl. setup wizard)
.venv/bin/python scripts/db_check.py                    4/4
.venv/bin/python scripts/demo.py                        26/26
.venv/bin/python scripts/verify_embeddings.py --no-dense    baselines measured (real model NOT run)
.venv/bin/python scripts/measure.py --idle-check        light profile measured
actionlint .github/workflows/ci.yml                     no problems (workflow NOT executed)
```

Status labels: **Resolved** (implemented, tested, evidence produced here), **Resolved - Windows unverified**
(implemented and tested on Linux; the Windows path is written but has never run), **Not verified** (tooling exists,
the decisive measurement could not be made here).

---

## AUDIT-001 - Unsafe completion semantics - **Resolved**

**Root cause.** `Orchestrator.finalize` (0.4, app/orchestrator.py ~532-563) set a run to `completed` when no tool
failure remained *or* when at least one call succeeded. Tool success was treated as evidence that the owner's
objective was achieved; a required later step could fail (or never be attempted) and the run still said "completed".

**Files.** `app/outcome.py` (new), `app/orchestrator.py` (`finalize`, `_assess`, `_outcome_footer`,
`_settle_after_approvals`, `_open_plan_steps`, plan nudge), `app/runs.py` (`OUTCOMES`, `set_outcome`, `_public`),
`app/db.py` (migration v6: `runs.outcome`, `runs.outcome_json`), `app/tools/engine_tools.py` (`update_plan` gains
`deliverables` and `acceptance`), `app/prompts.py` (engine rule 1), `app/engine.py` (`plan_nudged`),
`app/i18n.py`, `app/static/dashboard.js`, `app/static/i18n.js`, `app/static/style.css`.

**Implementation.** A separate `outcome` field (database compatibility: the lifecycle `state` keeps its meaning) with
COMPLETED, PARTIALLY_COMPLETED, FAILED, BLOCKED, CANCELLED and UNKNOWN_OUTCOME. `outcome.Assessor` decides from
evidence JARVIS gathers itself, never from the model's wording:
- deliverables named in the request ("... save it as summary.pdf") and deliverables declared in the plan are checked
  on disk: authorized folder, exists, non-empty, correct format (magic bytes), and *written by this run* (from the
  effect log - not from file timestamps);
- structured acceptance criteria from `update_plan` (`file_exists`, `file_contains`, `file_absent`,
  `folder_file_count`) are checked by JARVIS; free-text criteria are reported as not machine-checkable;
- commands the offline grammar parsed from the request must each have succeeded;
- open plan steps (once the model tracks statuses) are unfinished; before the final answer the engine reminds the
  model once to finish or mark them;
- failed, refused, rejected and expired actions are unresolved unless the same tool later succeeded;
- several requested steps ("..., then ...") without a recorded plan cannot be COMPLETED; an action whose effect
  cannot be verified (keystrokes, desktop input) makes the outcome UNKNOWN_OUTCOME.
A run is `completed` only with outcome COMPLETED; every other outcome ends `failed` with the outcome as error code.
The checked outcome is appended to the reply ("Outcome: partially completed. Open: ...") and shown in the timeline
and the report.

**Regression tests.** `tests/test_v5_outcomes.py` (12): *first tool succeeds, required second tool fails, model
claims success* -> PARTIALLY_COMPLETED with the missing deliverable and the open failure listed; deliverable never
attempted; deliverable written and checked; pre-existing file does not count; plan criteria met / not met; open plan
steps; one nudge; explicit commands; multi-step without plan; unverifiable desktop effect; permission off ->
BLOCKED; answered question -> COMPLETED. Plus `test_v5_e2e::test_core_workflow...` (real process).

**Evidence.** All pass (TEST_REPORT.md). `scripts/ui_check.py` shows the outcome in the browser.

**Changed test expectations (semantics changed on purpose, not to hide a failure):**

| Test | 0.4 expectation | 0.5 expectation | Why |
|---|---|---|---|
| test_api_chat::test_delete_missing_note_reports_not_found... | reply text only | reply + "Outcome: not achieved", outcome FAILED | the requested deletion did not happen |
| test_v4_engine::test_plan_is_recorded_and_revised_after_a_failure | `completed` | `failed`, PARTIALLY_COMPLETED | the requested summary was never produced |
| test_v4_engine::test_a_failed_call_is_not_executed_again... | reply text only | reply + outcome line, FAILED | nothing succeeded |
| test_v4_engine::test_restart_recovery_resumes... | `interrupted_unknown_outcome`, `completed` | `not_executed_interrupted`, PARTIALLY_COMPLETED | the journal now *proves* the DB tool never committed; one of two steps never ran |
| test_v4_engine::test_rejection_is_reported... (renamed ..._objective_is_blocked) | `completed` | `failed`, BLOCKED | the owner refused the only step |
| test_v4_engine::test_expired_approval_is_reported... | `completed` | `failed`, BLOCKED | the approval expired; nothing was written |
| test_providers_real::test_gemini_cannot_delete_without_confirmation | exact reply | reply + "Outcome: blocked" | the owner refused the deletion |

**Remaining limitations.** Whether a deliverable's *content* is correct is not judged (only existence, format,
freshness, optional text). A request without named deliverables, without a plan and with one strongly verified
action is COMPLETED on the basis "verified actions" - the report says no explicit criteria existed. Deliverable
detection in the request uses phrase patterns (EN/DE/AR); unusual phrasing is not recognised.

---

## AUDIT-002 - Thread cancellation unresolved - **Resolved** (thread limits documented)

**Root cause.** `_handle_call` used `asyncio.wait_for(asyncio.to_thread(...))`. A timeout stopped the *waiting*,
not the thread; a cancel token is only checked by cooperative code; the run was then marked cancelled while the
operation could still change files.

**Files.** `app/execution.py` (new: `WorkerRegistry`, `OpContext`, `perform`, `refuse_if_cancelled`,
`ProcessRunner`, `kill_process_tree`), `app/isolated_worker.py` (new), `app/orchestrator.py` (`_handle_call`),
`app/approvals.py` (`_execute_deferred`), `app/api_v3.py` (`/api/runs/{id}/cancel`, `/api/stop`, `/api/workers`),
`app/runs.py` (`stopping` state, `request_cancel`, `confirm_cancel`), `app/hub.py`, `app/files/manage.py`,
`app/files/archive.py`, `app/files/extract.py` (`extract_guarded`), `app/files/index.py`,
`app/desktop/engine.py` (`_act`), `app/web/browser.py` (`_effect`), `app/web/research.py`, `app/tools/file_tools.py`,
`app/dev/sandbox.py`, `app/db.py` (migration v6).

**Implementation.**
- Every tool runs in a tracked worker. Cancel has two phases: *requested* (token cancelled, side effects revoked,
  child processes killed) and *confirmed* (the thread has really ended and its processes are reaped). Runs show
  `stopping` until confirmation; `/api/runs/{id}/cancel` and STOP return `cancel_confirmed` and `still_running`.
- **No side effect after cancellation:** every change of the owner's files, every desktop input and every browser
  interaction goes through `execution.perform()`, which refuses to start once cancellation was requested and logs the
  refusal. A source scan test proves that JARVIS code changes user files nowhere else.
- **Hard cancellation** for work that can block inside third-party code: document parsing runs in a separate process
  (`python -m app.isolated_worker`, JSON lines - no pickle) that is killed on cancel/timeout; termination is verified
  (exit code known, process reaped). The process tree is killed (Windows: `taskkill /T`, because a venv's
  `python.exe` is a launcher with the real interpreter as its child). Test-runner processes are registered the same way.

**Regression tests.** `tests/test_v5_cancellation.py` (9): non-cooperative tool times out, then tries a delayed file
write -> refused, nothing written, stop confirmed; unconfirmed stop reported as still running and the outcome is
UNKNOWN_OUTCOME; cancel endpoint distinguishes requested/confirmed and emits `cancel_requested` then
`cancel_confirmed`; STOP reports confirmation; child process killed on timeout and on cancel, PID gone, delayed write
never happens; memory cap; parsing in the isolated process; source scan for ungated writes.
`test_v3_web_dev::test_test_processes_die_with_the_operation_when_it_is_cancelled`.

**Evidence.** All pass on Linux.

**Remaining limitations.** A Python thread still cannot be killed: a non-cooperative thread keeps running until its
blocking call returns (it can no longer change anything through JARVIS code, and the run stays `stopping` until it
ends). The gate covers JARVIS's own code paths; a third-party library writing files on its own inside a tool thread
would not be gated - that is why such work runs in the killable child process. The Windows kill paths are untested.

---

## AUDIT-003 - Unsafe default code execution - **Resolved** (no OS sandbox available; execution disabled by default)

**Root cause.** `code_execution` defaulted to `approval`: after one approval, project tests ran as the owner's user.
Isolation was a working copy plus resource limits; network blocking was a Linux namespace when available, otherwise
a Python socket hook that the code can bypass. That is not a security boundary.

**Files.** `app/config.py`, `app/dev/sandbox.py`, `app/tools/dev_tools.py`, `app/orchestrator.py`
(`_hidden_tools`, `tool_disabled`), `app/permissions/paths.py` and `app/api_v3.py` (`trusted_code` folder flag),
`app/db.py` (migration v6 column), `app/outcome.py`, `app/static/dashboard.js`, `scripts/windows_acceptance.py`
(W-14).

**Implementation.** No genuine OS sandbox is available in this version (Windows: no AppContainer/Windows Sandbox
integration; Linux: no bubblewrap integration; `unshare` working in the development container only because it runs
as root says nothing about a laptop). Therefore:
- `JARVIS_CODE_EXECUTION=off` is the default; `run_tests` and `install_dependencies` are not offered to the model and
  are refused if proposed (`tool_disabled`). The 0.4 value `approval` maps to `off`.
- `trusted_only` (explicit opt-in) runs tests only for folders the owner marked "trusted code" (own code), after an
  approval whose text says "NOT isolated - runs with your user rights". Damage control remains (temporary copy,
  scrubbed environment without keys, CPU/memory/file-size limits, process-tree kill on timeout/cancel/STOP and when
  JARVIS dies - Linux `PR_SET_PDEATHSIG`, Windows Job Object). The status reports `security_boundary: false`; the
  socket hook is described as "NOT blocked (only a Python hook the code can bypass)".

**Regression tests.** `test_v3_web_dev`: off by default and not offered; legacy value maps to off; trusted-only needs
the folder flag (tests and dependency installs); approval card says NOT isolated; processes die with the operation.
`test_v5_e2e::test_test_processes_do_not_survive_a_hard_kill_of_jarvis` (SIGKILL of the server kills the test).

**Evidence.** All pass on Linux.

**Remaining limitations.** Untrusted code cannot be run safely by JARVIS at all. Windows Job Object assignment
happens after process start (a child started in that instant is not in the job; the tree kill by PID covers it).
Windows paths untested.

---

## AUDIT-004 - Crash recovery depends on model compliance - **Resolved** (desktop/browser effects stay "unknown")

**Root cause.** After a restart the engine marked in-flight calls "outcome unknown" and *asked the model* to check
before repeating. Nothing stopped a repeat; completed calls of the interrupted round lost their results; approved
actions interrupted mid-execution were indistinguishable from failures; copies were not atomic.

**Files.** `app/execution.py` (`OperationJournal`, `check_effect`, `file_intent`, `write_new_file`,
`commit_temp_file`, `fault`), `app/db.py` (tables `operations`, `effect_log`), `app/orchestrator.py`
(op ids in the checkpoint, `_apply_interrupted`, `_apply_decisions`, forced approvals, `_effects_outcome`),
`app/engine.py` (`uncertain`, `uncertain_desktop`), `app/approvals.py`, `app/hub.py` (`recover_operations`),
`app/main.py` (startup recovery), `app/files/manage.py` (atomic copy, gated effects), `app/files/archive.py`,
`app/web/research.py`, `app/tools/file_tools.py`, `app/api_v3.py` (atomic uploads).

**Implementation.**
- *Durable operation ids:* every proposed call gets an `op_id` that is checkpointed with the round before anything
  runs; `operations` records `started` before execution and `succeeded/failed/cancelled` after. Database tools
  commit their result record in the same transaction as their change (no record = provably rolled back).
- *Per-action checkpoints / write-ahead log:* each side effect writes its intent (real target, expected SHA-256,
  previous SHA-256, temp file) before it happens and is marked done after. File changes are a single atomic step
  (temp file + rename; copies are now atomic too).
- *Reconciliation:* at startup every `started` operation is reconciled against the disk - `done`, `not_done`,
  `partial` or `unknown` - and interrupted approvals get their real outcome.
- *Unknown outcomes are never retried automatically:* the model is told exactly what is known; repeating an uncertain
  call (and any desktop action after an uncertain desktop action) requires a **fresh approval** labelled "May
  already have happened before an interruption"; a verified-done mutating call is not executed twice.

**Regression tests (real process deaths).** `tests/test_v5_e2e.py`: crash after the side effect but before the
success record (reconciled `done`, the repeat is refused, file unchanged, outcome COMPLETED); crash after the intent
before the effect (`not_done`, temp file removed, may run again); crash during approval execution (approval
reconciled `ok`, cannot be reused, model told); partially completed batch (`partial`, repeating needs a fresh
approval, nothing further happens); external SIGKILL while the operation runs (reconciled); uncertain desktop effect
(`unknown`, normally-direct action now needs approval, executed once). Plus `test_v4_engine::test_restart_recovery`.

**Evidence.** All pass, with real `SIGKILL`/`os._exit` of the `python -m app` process.

**Remaining limitations.** Desktop input, browser actions and external requests cannot be checked from outside:
after a crash they stay `unknown` (handled by the fresh-approval rule). A crash between approval creation and the end
of the same round can leave a pending approval the next resume does not link to its call. Power-loss durability
relies on SQLite `synchronous=FULL` (WAL default), not tested with real power loss.

---

## AUDIT-005 - Semantic retrieval not verified - **Not verified** (tooling ready; model download blocked here)

**Root cause.** The dense multilingual path was tested only with simulated vectors; the docs described
cross-language retrieval without separating keyword, character similarity, dense vectors and AI query translations.

**Files.** `scripts/verify_embeddings.py` (new), `scripts/embedding_model.py` (new),
`tests/data/multilingual_benchmark.json` (new: 8 topics x AR/DE/EN, paraphrased queries), `tests/test_v5_embeddings.py`
(new), `app/files/index.py` (`search(only=...)` to evaluate one method), `app/files/embeddings.py` (offline model,
honest docstring), `.github/workflows/ci.yml` (job `embeddings`), `docs/EMBEDDINGS.md`.

**Implementation.** The benchmark measures each method separately (Recall@1/3/5, MRR, any-language and
*cross-language*, latency, model load and embedding time, memory); AI query translations are excluded.
`semantic_retrieval_verified` becomes true only if the real model ran and finds a relevant document in another
language in the top 5 for at least 80% of queries. Offline procedure: `embedding_model.py fetch` packs the model
with a SHA-256 manifest on a machine with internet; `install` verifies every file, installs into `data/models` and
proves an offline embedding (fastembed `specific_model_path` + `local_files_only`).

**Evidence.** Pinned fastembed 0.9.1 lists `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (dim 384,
0.22 GB, source Hugging Face). Baselines measured: cross-language Recall@5 keyword 0.125, character 0.0 - without the
model JARVIS has **no** cross-language retrieval apart from AI-written query translations. The real-model run failed
here: `huggingface.co` is blocked by this environment's network settings (HTTP 403).

**Remaining limitations.** Real semantic retrieval quality is unknown until the owner runs the CI job `embeddings`,
or `embedding_model.py install` + `verify_embeddings.py` on the laptop. Until then the documentation does not claim
it.

---

## User requirements 1-12

| # | Requirement | What was done | Evidence | Status |
|---|---|---|---|---|
| 1 | Approval continuation with the real orchestrator and persisted context | Real `python -m app` process, approval pending, SIGKILL, restart, approve: continuation from `runs.engine_json`; model receives the original task, its earlier tool call and the real result | `test_v5_e2e::test_approval_continuation...`, `...rejection_after_restart...` | Resolved |
| 2 | Crash recovery with side effects | AUDIT-004 | AUDIT-004 tests | Resolved |
| 3 | Thread cancellation; verify termination | AUDIT-002 | AUDIT-002 tests | Resolved (threads cannot be killed: documented) |
| 4 | Genuine boundary or disable | AUDIT-003: off by default | AUDIT-003 tests | Resolved |
| 5 | No semantic claim without a real model | AUDIT-005; docs reworded | baselines measured | Not verified (blocked) |
| 6 | Malformed / incomplete / wrong AI output, wrong tools, failed plans | `test_v5_model_failures.py`: real process against a misbehaving model server (invalid JSON, arrays, HTML, cut-off bodies, dropped connections, 500/404, error objects, empty answers, wrong structures, unknown/denied tools, traversal, wrong types, 20 calls, 400 KB arguments, hanging model -> pause -> resume, wrong tool + failing plan, prompt injection) + seeded random runs with invariants | 8 tests; extra sweep 600 random sessions, 0 violations | Resolved |
| 7 | Windows GitHub Actions CI | `.github/workflows/ci.yml` (Windows, Linux, optional embeddings); `install.ps1 -NonInteractive`; `scripts/db_check.py` | actionlint clean; db_check 4/4 | **Written, never executed** (needs a push to GitHub) |
| 8 | Sanitized Windows diagnostics | `app/diagnose.py` rewritten: one zip (report.json, summary.txt, log-tail.txt), Windows/hardware/DB/provider checks, problem hints; UI download | `test_v5_diagnostics.py` with planted keys, names, paths, e-mail, IP, document names | Resolved (Windows facts untested) |
| 9 | Simple first-run wizard | `/setup`: AI provider + key/model test, microphone test, folders, desktop check, finish; hint in the main UI; start.ps1 opens it | `test_v5_setup_wizard.py` (6); ui_check 8 browser checks incl. fake microphone | Resolved (real microphone/Windows untested) |
| 10 | Light mode for 16 GB / older i5 / no GPU | `JARVIS_PROFILE=light` default: longer watch interval, smaller budgets, Ollama `num_ctx` 4096 + `keep_alive` 2m, parsing worker 768 MB cap and exits after 60 s idle | measured: 59 MB idle, 91 MB after work, worker 98 MB freed after idle | Resolved on Linux; laptop numbers via W-16 |
| 11 | Advanced features optional, loaded on demand | `JARVIS_FEATURE_*` switches (desktop, browser, web, screen, voice); Pillow, document parsers, browser and embeddings load on first use; the Windows UI Automation stack is loaded on first use (Windows path untested) | `test_v5_light.py` (fresh interpreter: no heavy library after startup) | Resolved (Windows lazy load unverified) |
| 12 | Few genuinely working E2E workflows | 10 real-process E2E tests incl. the core documents workflow; bugs they found were fixed | `test_v5_e2e.py` | Resolved (AI decisions scripted) |

## Defects found by the new tests and fixed in 0.5

1. A file task naming `work/notes.txt` was routed to the memory agent (the word "notes"), which cannot write files -
   words inside explicit paths no longer count as intents (found by the first real-process E2E test).
2. A cut-off provider response (`http.client.IncompleteRead`) escaped as an unexpected error.
3. The Ollama parser crashed on `tool_calls` given as an object or with non-object items; all provider parsers now
   turn malformed replies into `provider_malformed_response`.
4. A call the owner had rejected could be proposed and approved again after the run resumed (failure counters were
   reset on resume).
5. The 0.4 file journal was written after the change: a crash in between lost the undo information; copies were not
   atomic (a crash could leave a half-copied file under the final name).
6. The first isolated-worker implementation (multiprocessing spawn) re-imported the parent's `__main__` and received
   pickled replies from the process that parses untrusted documents - replaced by a JSON-lines subprocess.
7. On Windows, killing a venv `python.exe` leaves the real interpreter running (launcher) - tree kills everywhere.
8. Test code used `os.kill(pid, 0)` (terminates a process on Windows) and a `/tmp` fallback - fixed.
9. Rejected/expired approvals were invisible to completion checks (they never produce a tool result) - now counted.
10. Found by the clean-clone check, not by the tests in the build workspace: `data/` in `.gitignore` also matched
    `tests/data/`, so the retrieval benchmark was missing from every clone (one test failed only there). Fixed with
    `!tests/data/`; `tests/test_v5_release_files.py` now fails if any source/test/doc file is ignored by git.
