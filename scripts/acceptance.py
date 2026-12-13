"""Automated acceptance checklist for milestones 0.2 ... 0.6 (standard library only).

Runs the automated test suite (offline, mocked providers) and the live process demo, maps the results
to the milestone's acceptance criteria and prints which criteria are VERIFIED (automated, mocked where
stated), FAILED, or still need a MANUAL check by the owner.

    .venv\\Scripts\\python scripts\\acceptance.py
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# criterion id -> (description, evidence kind, list of "file::test-name-prefix")
CRITERIA: list[tuple[str, str, str, list[str]]] = [
    ("AC-01", "Release 0.1 behaviour preserved (regression suite)", "automated",
     ["test_api_chat::", "test_api_security::", "test_integration_demo::", "test_policy::", "test_tools::"]),
    ("AC-02", "Gemini adapter: structured tool calling, thought signatures, Arabic", "automated (mocked HTTP)",
     ["test_providers_real::test_gemini_tool_call_roundtrip_in_arabic",
      "test_providers_real::test_gemini_parallel_calls_keep_signature_on_first_part"]),
    ("AC-03", "OpenAI adapter (Responses API, store=false)", "automated (mocked HTTP)",
     ["test_providers_real::test_openai_responses_api_roundtrip"]),
    ("AC-04", "Paid usage disabled by default; no automatic switch to a billable provider", "automated",
     ["test_config::test_openai_is_billable_and_blocked_by_default",
      "test_providers_real::test_no_automatic_failover_to_a_billable_provider",
      "test_providers_real::test_selecting_billable_provider_is_refused_without_paid_flag"]),
    ("AC-05", "Request limits, token tracking, timeouts, retry limits, cost estimates", "automated (mocked HTTP)",
     ["test_providers_real::test_daily_request_budget", "test_providers_real::test_paid_cost_limit",
      "test_providers_real::test_rate_limit_exhausted", "test_providers_real::test_gemini_usage_and_cost",
      "test_orchestrator::test_provider_timeout"]),
    ("AC-06", "Model tool arguments validated; destructive actions still need confirmation", "automated (mocked)",
     ["test_providers_real::test_gemini_malformed_arguments", "test_providers_real::test_gemini_cannot_delete",
      "test_agents::test_destructive_actions_still_need_confirmation"]),
    ("AC-07", "Voice: engines, consent for external audio, validation, chat integration", "automated (engines mocked)",
     ["test_voice::"]),
    ("AC-08", "Memory: persistence, ranking, FTS5 + local embeddings, dedup, summaries, retention",
     "automated", ["test_memory::test_notes_become", "test_memory::test_search_ranks", "test_memory::test_duplicate",
                   "test_memory::test_long_conversations", "test_memory::test_retention", "test_memory::test_arabic"]),
    ("AC-09", "Memory privacy: consent, secrets refused, cloud only with authorization, edit/delete/export",
     "automated", ["test_memory::test_sensitive", "test_memory::test_secrets", "test_memory::test_private_memories",
                   "test_memory::test_model_cannot_silently", "test_memory::test_edit_and_delete",
                   "test_memory::test_export"]),
    ("AC-10", "Agents: routing, explicit permissions, limits, honest capability reporting", "automated (stub models)",
     ["test_agents::test_multilingual_rule_routing", "test_agents::test_agent_cannot_use_tools",
      "test_agents::test_max_delegations", "test_agents::test_turn_call_budget", "test_agents::test_fake_mode_agents",
      "test_agents::test_llm_router"]),
    ("AC-11", "Prompt-injection resistance and unauthorized tool requests", "automated (stub models)",
     ["test_agents::test_injected_instructions", "test_memory::test_injected_memories",
      "test_orchestrator::test_unknown_tool_proposal"]),
    ("AC-12", "Final scenario: spoken AR/DE -> real provider -> memories -> agent -> task -> stored -> reply -> audit",
     "automated end-to-end (STT + Gemini mocked; TTS in browser)", ["test_acceptance::"]),
    # ---------------------------------------------------------------- 0.3
    ("AC-14", "Security core: scopes enforced in code, authorized folders, traversal/symlink/protected files, STOP",
     "real integration (filesystem) + automated", ["test_v3_security::"]),
    ("AC-15", "File intelligence: 16 formats, OCR, incremental index, search by name/content/meaning, summaries",
     "real integration (real files, Tesseract)", ["test_v3_files::test_every", "test_v3_files::test_ocr",
                                                  "test_v3_files::test_incremental", "test_v3_files::test_search",
                                                  "test_v3_files::test_local_summary", "test_v3_files::test_compare",
                                                  "test_v3_files::test_broken"]),
    ("AC-16", "File management: verified copy/move/rename, overwrite + delete confirmation, undo, organize preview",
     "real integration (filesystem, recycle bin)", ["test_v3_files::test_copy", "test_v3_files::test_overwrite",
                                                   "test_v3_files::test_organize", "test_v3_files::test_upload"]),
    ("AC-17", "Archives (zip slip, links, bombs) and PDF/DOCX/CSV generation incl. Arabic",
     "real integration", ["test_v3_files::test_archives", "test_v3_files::test_generated",
                          "test_v3_files::test_report"]),
    ("AC-18", "Cloud data boundary: private folder content never sent; secrets redacted", "automated (mocked Gemini)",
     ["test_v3_files::test_document_text", "test_v3_acceptance::test_scenario_a_private",
      "test_v3_acceptance::test_scenario_f"]),
    ("AC-19", "Computer control: allowlist, verification, protected windows, limits, timeouts, STOP",
     "automated SIMULATION (MockDesktop; Windows backend untested)", ["test_v3_desktop_vision::test_launch",
                                                                      "test_v3_desktop_vision::test_app_failure",
                                                                      "test_v3_desktop_vision::test_desktop_control",
                                                                      "test_v3_desktop_vision::test_keyboard",
                                                                      "test_v3_desktop_vision::test_action_budget",
                                                                      "test_v3_desktop_vision::test_emergency",
                                                                      "test_v3_desktop_vision::test_volume"]),
    ("AC-20", "Screen vision: approval, OCR, error detection, redaction, retention, cloud only after approval",
     "automated (rendered screen + real OCR)", ["test_v3_desktop_vision::test_screenshot",
                                                "test_v3_desktop_vision::test_screen_text",
                                                "test_v3_desktop_vision::test_cloud_screenshot"]),
    ("AC-21", "Real screen capture + OCR on an X display (Linux build workspace)", "real integration (Xvfb + Chrome)",
     ["test_v3_desktop_vision::test_real_screen_capture"]),
    ("AC-22", "Web research: URL policy, private-address blocking, citations, provenance, injection defence",
     "automated (simulated web pages; safety checks real)", ["test_v3_web_dev::test_url_policy",
                                                             "test_v3_web_dev::test_private",
                                                             "test_v3_web_dev::test_redirects",
                                                             "test_v3_web_dev::test_research",
                                                             "test_v3_web_dev::test_injected_page",
                                                             "test_v3_web_dev::test_gemini_grounded",
                                                             "test_v3_web_dev::test_search_services"]),
    ("AC-23", "Controlled browser: separate profile, sensitive fields refused, submit only after approval",
     "real integration (Playwright + Chrome, local site)", ["test_v3_web_dev::test_real_browser"]),
    ("AC-24", "Code execution (0.5: off by default, trusted-only): temporary copy, no secrets, limits, STOP kills;"
              " NOT a security boundary (network blocked only by a Linux namespace)",
     "real integration (subprocess, rlimits, network namespace on Linux)", ["test_v3_web_dev::test_tests_run",
                                                                            "test_v3_web_dev::test_sandbox",
                                                                            "test_v3_web_dev::test_only_fixed",
                                                                            "test_v3_web_dev::test_code_execution"]),
    ("AC-25", "Developer tools: diffs before changes, read-only git without hooks, log analysis, version compare",
     "real integration (git, filesystem)", ["test_v3_web_dev::test_code_changes", "test_v3_web_dev::test_git",
                                           "test_v3_web_dev::test_error_and_log", "test_v3_web_dev::test_compare",
                                           "test_v3_files::test_project_analysis"]),
    ("AC-26", "Runs: state machine, timeline, batch approval per task, cancellation, action budget",
     "automated", ["test_v3_security::test_run_state", "test_v3_security::test_task_specific",
                   "test_v3_security::test_cancelled", "test_v3_security::test_action_budget"]),
    ("AC-27", "Scenarios A-H end to end", "automated end-to-end (Gemini HTTP mocked, desktop simulated)",
     ["test_v3_acceptance::"]),
    # ---------------------------------------------------------------- milestone 0.4
    ("AC-28", "Execution engine: stop at approvals and resume with real results, plans/replans, loop protection,"
              " pause/resume, budgets, final report", "automated (AI responses mocked)", ["test_v4_engine::"]),
    ("AC-29", "Restart recovery: interrupted runs are paused and resumed without repeating completed steps",
     "real process state + database (AI mocked)",
     ["test_v4_engine::test_restart_recovery", "test_v4_workflows::test_workflow_7"]),
    ("AC-30", "Knowledge: watched folders, hybrid RRF search, persistent vectors; cross-language only through AI query"
              " translations (the multilingual model is NOT verified - see AC-46)",
     "real files + SQLite; multilingual model SIMULATED", ["test_v4_knowledge::"]),
    ("AC-31", "Research: publication dates, source checks, PDF discovery, PDF/DOCX reports with clickable links",
     "real document generation; web SIMULATED", ["test_v4_research::"]),
    ("AC-32", "Desktop: menus, dialogs, Explorer; per-tool permission overrides; owner domain lists",
     "desktop SIMULATED (MockDesktop); policy automated", ["test_v4_control_security::"]),
    ("AC-33", "Windows setup: setup wizard (hidden keys, .env only), diagnostics without secrets, Windows acceptance"
              " script dry run", "automated (PowerShell scripts themselves NOT executed here)",
     ["test_v4_setup::", "test_v4_windows_script::"]),
    ("AC-34", "Optional local AI provider (Ollama): documented request shape, free, local", "Ollama HTTP MOCKED",
     ["test_v4_ollama::"]),
    ("AC-35", "Personal-assistant workflows 1-7 end to end", "AI mocked, desktop simulated, OCR/files/sandbox real",
     ["test_v4_workflows::", "test_v4_research::test_research_report_exports"]),
    # ---------------------------------------------------------------- milestone 0.5 (requirements 1-12, audit)
    ("AC-36", "Approval continuation from the persisted engine state across a hard restart (SIGKILL)",
     "REAL server process + real Ollama adapter over HTTP (model decisions scripted)",
     ["test_v5_e2e::test_approval_continuation", "test_v5_e2e::test_rejection_after_restart"]),
    ("AC-37", "Crash recovery with side effects: durable op ids, write-ahead effect log, reconciliation, uncertain"
              " outcomes need a fresh approval (AUDIT-004)", "REAL process deaths (SIGKILL, os._exit at named points)",
     ["test_v5_e2e::test_crash", "test_v5_e2e::test_partially", "test_v5_e2e::test_hard_kill",
      "test_v5_e2e::test_uncertain_desktop", "test_v4_engine::test_restart_recovery"]),
    ("AC-38", "Cancellation requested vs confirmed; non-cooperative tools; delayed writes refused; hard kill of child"
              " processes verified (AUDIT-002)", "real threads and processes",
     ["test_v5_cancellation::"]),
    ("AC-39", "Untrusted code execution off by default; trusted-only mode labelled NOT isolated; test processes die"
              " with the operation and with JARVIS (AUDIT-003)", "real subprocesses (Linux)",
     ["test_v3_web_dev::test_code_execution_is_off", "test_v3_web_dev::test_legacy_approval",
      "test_v3_web_dev::test_trusted_only", "test_v3_web_dev::test_approval_card_states",
      "test_v3_web_dev::test_test_processes_die", "test_v5_e2e::test_test_processes_do_not_survive"]),
    ("AC-40", "Objective-level outcomes (COMPLETED / PARTIALLY_COMPLETED / FAILED / BLOCKED / CANCELLED /"
              " UNKNOWN_OUTCOME) from checked deliverables and criteria (AUDIT-001)", "automated (AI mocked)",
     ["test_v5_outcomes::"]),
    ("AC-41", "Malformed, incomplete, hostile model output; wrong tool choice; failing plans; seeded random"
              " invariants", "REAL server process for transport/structure cases; real adapter + orchestrator",
     ["test_v5_model_failures::"]),
    ("AC-42", "Light profile (default), feature switches, heavy libraries loaded only on use",
     "measured in a fresh interpreter", ["test_v5_light::"]),
    ("AC-43", "Sanitized diagnostics export: no keys, names, paths or contents (planted data)", "automated",
     ["test_v5_diagnostics::"]),
    ("AC-44", "First-run wizard: provider + key test, microphone, folders, desktop check", "API automated;"
              " page checked in headless Chrome by scripts/ui_check.py", ["test_v5_setup_wizard::"]),
    ("AC-45", "Database: fresh, 0.3 upgrade with data, concurrent writers, hard-killed writer", "real SQLite",
     ["test_v5_db::"]),
    ("AC-46", "Embedding verification tooling: method-separated benchmark, offline install with hash checks;"
              " baselines measured. REAL MODEL NOT VERIFIED HERE (download blocked)", "baselines real; model MANUAL",
     ["test_v5_embeddings::"]),
    ("AC-47", "Core workflow: documents -> search with page citation -> approved summary -> CHECKED deliverable",
     "REAL server process, isolated parser, real PDF (model decisions scripted)",
     ["test_v5_e2e::test_core_workflow"]),
    # 0.5.1 targeted corrections (independent review)
    ("AC-48", "Operation-level completion: a failure is settled only by a LATER success of the SAME operation "
              "(tool + resources / normalized arguments); an earlier success never settles a later uncertain "
              "operation", "automated (AI mocked)", ["test_v51_operations::test_success_on_file_b",
                                                     "test_v51_operations::test_a_later_retry",
                                                     "test_v51_operations::test_chronology",
                                                     "test_v51_operations::test_settles_compares",
                                                     "test_v51_operations::test_grammar_command",
                                                     "test_v51_operations::test_an_earlier_success",
                                                     "test_v51_operations::test_a_later_success_on_another"]),
    ("AC-49", "Deliverables parsed and structurally validated (PDF, DOCX/XLSX/PPTX package structure, JSON, ZIP); "
              "format reported apart from content; unverifiable criteria never counted as met",
     "real files, real parsers in the isolated worker", ["test_v51_validation::"]),
    ("AC-50", "Uncertain effects bound to the affected resources: an equivalent change by another tool or argument "
              "spelling needs reconciliation or a fresh approval; also after a real crash",
     "automated + REAL server process (os._exit)", ["test_v51_operations::test_an_equivalent",
                                                    "test_v51_operations::test_the_same_operation",
                                                    "test_v51_operations::test_a_folder_level",
                                                    "test_v51_operations::test_uncertainty_from",
                                                    "test_v51_operations::test_explicit_reconciliation",
                                                    "test_v51_operations::test_a_fresh_approval",
                                                    "test_v51_operations::test_an_operation_recorded_by_050",
                                                    "test_v51_operations::test_an_approved_050",
                                                    "test_v51_e2e::"]),
    ("AC-51", "Isolated worker memory limit: budget independent of the interpreter's startup mappings; memory "
              "exhaustion while a library loads reported as worker_memory_limit (root cause of the review's "
              "worker_error)", "real child processes (Linux RLIMIT_AS)",
     ["test_v5_cancellation::test_isolated_worker_memory_cap",
      "test_v5_cancellation::test_memory_exhaustion_while_a_library_loads",
      "test_v5_cancellation::test_memory_budget_does_not_depend"]),
    # ---------------------------------------------------------------- 0.6.0
    ("AC-52", "Hardware detection: every item with source and certainty; a failing probe is reported, not fatal; "
              "GPU acceleration only when a library tested it", "automated (Linux probes real, Windows parsers with "
              "sample output)", ["test_v6_modes::test_hardware_profile", "test_v6_modes::test_gpu_acceleration",
                                 "test_v6_modes::test_parsers_with", "test_v6_modes::test_a_failing_probe",
                                 "test_v6_modes::test_browser_reports", "test_v6_modes::test_sampling_is_cheap"]),
    ("AC-53", "Scenario 11 - six operating modes and custom profiles: policies applied at once, explicit .env wins, "
              "survive a restart, permissions never change, Auto never touches privacy or Private, no flapping",
     "automated", ["test_v6_modes::test_six_modes", "test_v6_modes::test_switching", "test_v6_modes::test_explicit",
                   "test_v6_modes::test_mode_and_custom", "test_v6_modes::test_legacy", "test_v6_modes::test_custom",
                   "test_v6_modes::test_auto", "test_v6_modes::test_profile_setting"]),
    ("AC-54", "Scenario 12 - private mode: no connection off the computer while private documents are processed "
              "(socket-level monitor); every egress point refuses and audits; a running task stops using the cloud; "
              "cloud screenshot analysis hidden", "automated + socket monitor",
     ["test_v6_private::", "test_v6_screen::test_private_mode_hides"]),
    ("AC-55", "Scenario 15 - resource pressure (RAM, CPU, battery): background work paused, new tasks limited, "
              "busy refusal, idle models unloaded, a running task is never interrupted", "automated (sampled values "
              "injected)", ["test_v6_resources::"]),
    ("AC-56", "Voice (server): local 'Hey JARVIS' on synthetic speech, activation phrases AR/DE/EN, offline speech "
              "output in three languages, global mute, audio stream refused without session/CSRF/origin",
     "real models + eSpeak NG audio (synthetic voice, not a human)", ["test_v6_voice::"]),
    ("AC-57", "Voice (browser): VAD with noise tracking, end of speech, pre-roll, barge-in, sentence splitting; "
              "VAD on real speech levels", "Node test runner on the real browser module", ["test_v6_handsfree_js::"]),
    ("AC-58", "Scenario 3 building blocks - screen: monitor/window capture, excluded apps and sensitive regions "
              "masked before OCR, local description with errors and dialogs, comparison, owner-started watch (memory "
              "only, mode policy, STOP)", "fake capture + real Tesseract OCR", ["test_v6_screen::"]),
    ("AC-59", "Desktop: tray menu, global hotkeys (conflicts reported), quick window, one shared emergency stop",
     "automated with fakes + pystray dummy backend", ["test_v6_desktop::"]),
    # ---------------------------------------------------------------- 0.6.1
    ("AC-60", "Windows doctor: checks (Python, packages, native libraries, .env, folder, port, processes, database, "
              "GPU/driver, microphones/speakers, microphone privacy, policies), repair plan previews every change and "
              "changes nothing until applied, process stops always ask, crash reports and export are redacted",
     "real checks on Linux; Windows probes against canned outputs", ["test_v61_doctor::"]),
    # ---------------------------------------------------------------- 0.7.0
    ("AC-61", "Integration layer: host allowlist, checked redirects, retries only for safe requests, Retry-After, "
              "rate limits, timeouts, size caps, structured errors without secrets, OAuth 2.0 with PKCE and single-use "
              "state, secrets in the OS credential store, inbound webhooks (token, HMAC, size, rate)",
     "unit + integration against local imitations", ["test_v7_integrations::"]),
    ("AC-62", "Connectors Gmail, Google Calendar, Drive, Outlook, Teams, OneDrive, GitHub, n8n, REST, webhooks, SAP "
              "OData, Power Automate, Dataverse build the documented requests; every non-read action has a preview",
     "MOCKED: local imitations of each API (no real account used)", ["test_v7_connectors::"]),
    ("AC-63", "Integration tools under the permission system: reads and writes separated, writes always confirmed "
              "with the exact preview, results untrusted, Private mode refused before asking, API never returns "
              "secrets, OAuth callback is the only cross-site exception, feature switch",
     "automated", ["test_v7_integration_tools::"]),
    ("AC-64", "MCP client and plugins: protocol, tool review with change detection, schema check, minimal "
              "environment, no shells, timeout/crash/STOP kill the server, Private mode stops servers, network "
              "sandbox (Linux), plugin install/activate/deactivate/remove, tamper and archive-escape protection",
     "real child processes; interop with the official MCP SDK when JARVIS_TEST_MCP_PYTHON is set", ["test_v7_mcp::"]),
    ("AC-65", "Workflow engine: dependencies, sequential + parallel bounded by mode, approvals, untrusted data from "
              "earlier steps/triggers, retries only for reads, restart recovery, cancel/STOP, time/token/task "
              "budgets, loop protection, schedules (local time, DST), webhook and folder triggers, agent tasks",
     "automated incl. one end-to-end agent run through the real orchestrator", ["test_v7_workflows::"]),
    ("AC-66", "Desktop: app discovery (Start Menu .lnk, App Paths, Store apps), polite close, multi-step sequences "
              "approved once and stopped by STOP; documents: find/replace edits with diff preview, originals kept",
     "simulated desktop + built shortcut files; real documents", ["test_v7_desktop_documents::"]),
    ("AC-67", "Security across features: Private mode for integrations + MCP + workflows at once, injected webhook "
              "instructions cannot send, secrets absent from exports, API needs the owner's session, capacity "
              "limits under concurrent calls; upgrade from v0.6.0 data without loss",
     "automated; upgrade uses the real v0.6.0 code from the git tag", ["test_v7_security::", "test_v7_upgrade::"]),
]

MANUAL = [
    ("MAN-01", "Live Gemini call with your key (opt-in): $env:JARVIS_LIVE_TESTS='1'; pytest -m live"),
    ("MAN-02", "Real microphone in Chrome/Edge: Arabic and German push-to-talk recognition quality"),
    ("MAN-03", "Text-to-speech voices installed on Windows for Arabic/German (Settings > Voice > Test)"),
    ("MAN-04", "Optional local Whisper: pip install -e \".[voice]\" and a first transcription (model download)"),
    ("MAN-05", "Windows install from ZIP, scripts\\check_env.py, restart behaviour, screen reader (NVDA/Narrator)"),
    ("MAN-06", "Windows desktop backend: list windows, launch VS Code with a folder, focus/minimize (docs/WINDOWS_SETUP.md)"),
    ("MAN-07", "Windows overlay STOP window appears during automation and stops it"),
    ("MAN-08", "Windows screenshot of the active window + OCR (Tesseract or Windows OCR)"),
    ("MAN-09", "Browser with Microsoft Edge channel (no Playwright download) on Windows"),
    ("MAN-10", "Code execution (JARVIS_CODE_EXECUTION=trusted_only) on Windows: Job Object limits; NOT isolated,"
               " network NOT blocked"),
    ("MAN-11", "Live web search: Wikipedia (free) or Gemini 2.5 grounding with your key"),
    ("MAN-12", "Live cloud screenshot analysis with your key (redacted image, approval dialog)"),
    ("MAN-13", "install.ps1 / start.ps1 / stop.ps1 / configure.ps1 / diagnose.ps1 on Windows (docs/WINDOWS_SETUP.md)"),
    ("MAN-14", "scripts\\windows_acceptance.py on Windows (W-01 ... W-22) and send the report"),
    ("MAN-15", "A real multi-step task with Gemini: plan -> approvals -> continuation -> report (docs/USER_GUIDE.md)"),
    ("MAN-16", "Optional: Ollama with a local model (tool calls with a small model)"),
    ("MAN-18", "Push to GitHub: the 'ci' workflow (windows-latest) runs install.ps1, tests, start/stop, database,"
               " diagnostics - first real Windows execution"),
    ("MAN-19", "Real multilingual retrieval: CI job 'embeddings' (workflow_dispatch) or embedding_model.py install"
               " + verify_embeddings.py on the laptop"),
    ("MAN-20", "Browser setup wizard on the laptop with the real microphone, Gemini key and desktop check"),
    ("MAN-17", "Optional: install.ps1 -Embeddings, JARVIS_EMBEDDINGS=local, cross-language search AR<->DE"),
    ("MAN-21", "Your voice: 'Hey JARVIS' with your microphone (Hybrid mode, install.ps1 -HandsFree) - hit rate in 20"
               " tries, false activations during 30 min of talk/TV"),
    ("MAN-22", "Scenario 1: hands-free conversation with local Whisper - Arabic question, interrupt the spoken answer"
               " (speakers, not headphones), continue in German"),
    ("MAN-23", "Activation phrases 'يا جارفس' / 'Hallo JARVIS' with local Whisper"),
    ("MAN-24", "Speech output on Windows: eSpeak NG and Windows voices in AR/DE/EN, speaker selection"),
    ("MAN-25", "Scenario 11 on the laptop: System -> modes, measured idle RAM/CPU per mode (scripts/measure.py)"),
    ("MAN-26", "Scenario 12 on the laptop: Private mode with the network connected - Audit shows no provider_call"
               " EXTERNAL, Resource Monitor shows no python.exe connection except 127.0.0.1"),
    ("MAN-27", "Screen on Windows: second monitor, window capture, password manager blacked out, sensitive region,"
               " watch until an error dialog appears; display scaling (125 %/150 %)"),
    ("MAN-28", "Tray icon, Ctrl+Alt+J / Ctrl+Alt+M / Ctrl+Alt+End, quick window as a small app window"),
    ("MAN-29", "doctor.ps1 on the laptop: compare GPU/driver, microphones, speakers with Device Manager; doctor.ps1"
               " -Export and send the zip"),
    ("MAN-30", "Each connector with your own account (docs/INTEGRATIONS.md): Google OAuth client, Entra ID app, "
               "GitHub token, local n8n - 'Test connection', one read, one write with the preview"),
    ("MAN-31", "Windows Credential Manager: save a connector secret, restart JARVIS, secret still there; it appears "
               "under Windows Credentials as jarvis:<service>:<kind>"),
    ("MAN-32", "An MCP server on Windows (e.g. npx @modelcontextprotocol/server-filesystem) and a plugin zip: "
               "review tools, call one, STOP during a call, Private mode stops it"),
    ("MAN-33", "Desktop on Windows: 'Discover apps' lists Start Menu/Store apps; close Notepad with unsaved text "
               "(dialog reported); a desktop sequence in Notepad stopped with STOP"),
]


def run_pytest(junit: Path) -> int:
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={junit}"]
    return subprocess.run(cmd, cwd=ROOT, check=False).returncode


def results_from(junit: Path) -> dict[str, str]:
    outcome: dict[str, str] = {}
    for case in ET.parse(junit).getroot().iter("testcase"):
        module = case.get("classname", "").split(".")[-1]
        name = case.get("name", "")
        status = "passed"
        if case.find("failure") is not None or case.find("error") is not None:
            status = "failed"
        elif case.find("skipped") is not None:
            status = "skipped"
        outcome[f"{module}::{name}"] = status
    return outcome


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    with tempfile.TemporaryDirectory() as tmp:
        junit = Path(tmp) / "junit.xml"
        print("Running the automated test suite ...")
        run_pytest(junit)
        results = results_from(junit)
    print("Running the live process demo (fake provider, restart) ...")
    demo = subprocess.run([sys.executable, "scripts/demo.py"], cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=False)
    demo_ok = demo.returncode == 0

    print("\nMilestones 0.2 + 0.3 + 0.4 + 0.5 + 0.5.1 + 0.6.0 + 0.6.1 + 0.7.0 acceptance checklist")
    print("=" * 78)
    failed = 0
    for cid, description, kind, selectors in CRITERIA:
        matched = {k: v for k, v in results.items() if any(k.startswith(sel) for sel in selectors)}
        if not matched:
            status = "NO TESTS"
            failed += 1
        elif any(v == "failed" for v in matched.values()):
            status = "FAILED"
            failed += 1
        elif all(v == "skipped" for v in matched.values()):
            status = "BLOCKED"  # environment limitation (e.g. no Tesseract / Xvfb on this machine)
        else:
            status = "VERIFIED"
        passed = sum(v == "passed" for v in matched.values())
        print(f"[{status:8}] {cid} {description}\n           evidence: {kind}; {passed}/{len(matched)} tests passed")
    print(f"[{'VERIFIED' if demo_ok else 'FAILED':8}] AC-13 Live server process demo incl. restart (scripts/demo.py)")
    failed += 0 if demo_ok else 1
    total = len(results)
    print("-" * 78)
    print(f"All tests: {sum(v == 'passed' for v in results.values())} passed, "
          f"{sum(v == 'failed' for v in results.values())} failed, "
          f"{sum(v == 'skipped' for v in results.values())} skipped (opt-in live tests / missing tools) of {total}")
    print("\nStill to be checked manually by the owner (not verifiable in an automated, offline run):")
    for cid, description in MANUAL:
        print(f"[MANUAL  ] {cid} {description}")
    print("\nResult:", "AUTOMATED CRITERIA MET" if failed == 0 else f"{failed} CRITERIA NOT MET")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
