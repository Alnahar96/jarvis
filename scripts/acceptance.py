"""Automated acceptance checklist for the 0.2 milestone (standard library only).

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
]

MANUAL = [
    ("MAN-01", "Live Gemini call with your key (opt-in): $env:JARVIS_LIVE_TESTS='1'; pytest -m live"),
    ("MAN-02", "Real microphone in Chrome/Edge: Arabic and German push-to-talk recognition quality"),
    ("MAN-03", "Text-to-speech voices installed on Windows for Arabic/German (Settings > Voice > Test)"),
    ("MAN-04", "Optional local Whisper: pip install -e \".[voice]\" and a first transcription (model download)"),
    ("MAN-05", "Windows install from ZIP, scripts\\check_env.py, restart behaviour, screen reader (NVDA/Narrator)"),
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

    print("\nMilestone 0.2 acceptance checklist")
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
          f"{sum(v == 'skipped' for v in results.values())} skipped (opt-in live tests) of {total}")
    print("\nStill to be checked manually by the owner (not verifiable in an automated, offline run):")
    for cid, description in MANUAL:
        print(f"[MANUAL  ] {cid} {description}")
    print("\nResult:", "AUTOMATED CRITERIA MET" if failed == 0 else f"{failed} CRITERIA NOT MET")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
