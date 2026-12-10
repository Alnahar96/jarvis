# Project status

| | |
|---|---|
| Version | **0.2.0** |
| Milestone | Phases 1.1 (real providers), 2 (voice), 3 (advanced memory), 4 (agents) — implemented; owner verification pending |
| Date | 2026-12-10 |
| Default provider | `fake` (offline). Gemini and OpenAI adapters implemented and **mock-tested only** |
| Build environment | Linux x86_64 cloud workspace, Python 3.12.3, headless Chrome 158. No API keys; provider hosts unreachable from the workspace. **Not run on Windows yet.** |
| Costs | $0 — no provider API calls were made |
| Schema | v3 (migrations v2, v3 preserve and migrate 0.1 data) |

## Verified results (executed 2026-12-10, real output)
| Check | Command | Result |
|---|---|---|
| Baseline before changes | 0.1.0 suite + demo | 186 passed; demo 14/14 |
| Automated tests | `python -m pytest -q -W error` | **301 passed, 0 failed, 2 skipped** (opt-in live tests) |
| Acceptance checklist | `python scripts/acceptance.py` | **13/13 automated criteria VERIFIED**; 5 manual items pending |
| Live process demo (fake provider, restart) | `python scripts/demo.py` | **17/17 checks**; 0 external provider calls |
| Browser UI (headless Chrome 158) | Playwright scripts (not in repo) | chat, approvals, agent panel, memory manager + consent, settings, usage, EN/DE/AR RTL, keyboard tab order; voice: disclosure, browser STT (stubbed recognizer, cloud and on-device paths), fake-microphone recording → 16 kHz WAV → upload → transcript → chat, cancel, TTS invocation (stubbed). Only console entry: the expected 409 of the consent check |
| Fake-mode latency incl. HTTP (this machine) | demo | median 14.4 ms, p95 16.8 ms, n=11 |
| Cold start / memory | `python -m app` | 0.37 s to healthy; RSS 51.7 MB |
| faster-whisper API compatibility | inspected faster-whisper 1.2.1 | constructor/transcribe signature match; model download blocked here |

Tests per file: acceptance 2 · agents 38 · api_chat 28 · api_security 27 · config 18 · fake_provider 34 ·
integration_demo 1 · live_providers 3 (2 skipped) · memory 27 · orchestrator 14 · policy 23 · providers_real 26 ·
redaction 13 · tools 33 · voice 16.

### What is verified vs mocked vs untested
| Area | Verified (real code paths) | Mocked | Untested |
|---|---|---|---|
| Providers | policy gating, budgets, retries, error mapping, usage/cost records, UI selection | Gemini/OpenAI HTTP responses | live API acceptance of the request shapes; free-tier quotas |
| Voice | validation, engine selection, consent, chat integration, browser UI flows, WAV encoding in Chrome | Whisper model, Gemini STT HTTP, browser recognizer/voices | recognition accuracy (AR/DE), real TTS voices, Windows audio stack |
| Memory | storage, FTS5, embeddings, ranking, consent, authorization, retention, export, migration | — | relevance quality on a large personal corpus |
| Agents | routing rules (EN/DE/AR), permissions, limits, contracts, audit, honesty | model routing/agent replies (stub models) | quality of real-model agent answers |
| Final scenario | full chain with audit trail | STT + Gemini | spoken run with a real key (docs/ACCEPTANCE.md) |

### Defects found and fixed during this milestone
1. Schema compactor stripped the tool parameter named `title` (Gemini would never have seen it).
2. Arabic article prefixes caused false memory similarity (0.11 → ~0); embedder now stems (hashing-v2).
3. Reply-style preferences were never retrieved for unrelated queries; now standing context.
4. Approvals for escalated intent tools would have crashed (no summarizer) — generic summary added.
5. Several test-design errors (scripted responses consumed by setup, duplicate `index` in order check).

## Exact commands (Windows PowerShell)
```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]" -c constraints.txt   # optional voice: ".[dev,voice]"
.venv\Scripts\python -m pytest -q
.venv\Scripts\python scripts\acceptance.py
.venv\Scripts\python scripts\demo.py
.venv\Scripts\python -m app        # http://127.0.0.1:8000
$env:JARVIS_LIVE_TESTS="1"; .venv\Scripts\python -m pytest -q -m live   # needs your Gemini key in .env
```

## Decisions
ADR 0001–0004 (0.1), 0005 superseded, **0006** provider policy, **0007** memory, **0008** agents, **0009** voice.

## Security
See [THREAT_MODEL.md](THREAT_MODEL.md). No open critical defects known. No independent review.

## Outstanding blockers and limitations
See [LIMITATIONS.md](LIMITATIONS.md). Blockers: live provider verification, real speech evaluation, Windows run.

## Next three tasks (need owner action/approval)
1. **Owner verification on Windows** (docs/ACCEPTANCE.md MAN-01…05): install, `acceptance.py`, live Gemini test
   with a free-tier key, spoken Arabic/German scenario, TTS voices. Report failures with request IDs.
2. **Fix whatever the live run reveals** (most likely: provider request-shape details, model availability,
   free-tier quotas), then record measured latency/cost on the laptop.
3. **Decide the next milestone** (not approved yet): e.g. streaming progress in the UI, consent-gated cloud
   embeddings for semantic memory, or read-only Google Calendar/Gmail (blueprint Phase 3 integrations).
