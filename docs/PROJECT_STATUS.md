# Project status

| | |
|---|---|
| Version | **0.1.0** |
| Phase | **Phase 0 + Phase 1 complete — stopped at the phase gate** (awaiting owner approval) |
| Date | 2026-12-10 |
| Provider | `fake` (deterministic, offline). No real provider adapter yet (owner decision, ADR 0005) |
| Build environment | Linux x86_64 cloud workspace, Python 3.12.3, Git 2.43.0. **Not yet run on the owner's Windows laptop.** |
| Costs | €0 — no model API calls were made; no paid services used |

## Implemented requirements
All Phase 1 MUST requirements FR-01…FR-08 and NFR-01…NFR-06 are implemented, each with automated tests.
Requirement → evidence mapping: [IMPLEMENTATION_CHECKLIST.md](IMPLEMENTATION_CHECKLIST.md).
Still open: the optional real-provider smoke test, which is blocked on the owner's choice of provider, and
manual checks on Windows (rendering, screen reader).

## Verified results (executed 2026-12-10, real output — not estimates)
| Check | Command | Result |
|---|---|---|
| Clean install (fresh venv) | `pip install -e ".[dev]"` | OK; versions recorded in `constraints.txt` |
| Automated tests | `python -m pytest -q -W error` | **186 passed, 0 failed, 0 warnings** (≈2.8 s) |
| Live demo, real server process + restart | `python scripts/demo.py` | **14/14 checks passed** |
| External provider calls during demo | audit summary | **0** (18 provider calls, all `fake`) |
| Browser UI (Chrome, headless) | Playwright script (not part of repo) | no console errors; CSRF sent on every mutation; Arabic bubbles `direction: rtl`; Tab order reaches all controls; history restored after reload (15 messages) |
| Fake-mode latency incl. HTTP (this machine) | `scripts/demo.py` | median 10.0 ms, p95 15.6 ms, n=9 |
| Cold start to healthy | `python -m app` | 0.42 s |
| Server memory (RSS) | `ps` | 49.8 MB |

Tests per file: api_chat 28 · api_security 27 · config 14 · fake_provider 34 · integration_demo 1 ·
orchestrator 14 · policy 23 · redaction 13 · tools 32.

Latency, startup and memory were measured on the cloud workspace, not on the owner's hardware. The
blueprint's "<1 s fake-mode response" target still needs confirming on the laptop.

### Defects found and fixed during verification
1. Test-helper bug: the idempotency test sent a different body on the retry. Fixed the test; the server behaviour was already correct.
2. UI: the hidden "reload" banner was visible, because CSS `display:flex` overrode `[hidden]`. Fixed in `style.css`.
3. UI: Arabic replies showed dates reversed (10-12-2026), caused by the Unicode bidi algorithm. Fixed with LTR isolates in the Arabic template.
4. UI: missing favicon caused a console 404. Fixed.

## Exact commands (Windows PowerShell, project root)
```powershell
py -3.12 scripts\check_env.py
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"          # optional: -c constraints.txt
.venv\Scripts\python -m pytest -q
.venv\Scripts\python scripts\demo.py
.venv\Scripts\python -m app                              # http://127.0.0.1:8000
```

## Demo steps (manual, in the browser)
`What time is it?` → `Add a task: Study integration` → `List tasks` → `Save an explicit note: Prefer Arabic`
→ Ctrl+C, restart, reload page → `List tasks and notes` → `complete task 1` → `delete note 1` → **Confirm**
→ Audit panel shows `external provider calls: 0`. Arabic/German: `كم الساعة؟`, `أضف مهمة: …`, `Wie spät ist es?`.
Screenshots: `docs/screenshots/` (pending confirmation, Arabic conversation, tasks & memory drawer).

## Decisions (ADRs)
0001 modular monolith (FastAPI + SQLite + plain JS) · 0002 deterministic two-phase fake provider ·
0003 local auth (cookie + CSRF + Origin/Host/loopback) · 0004 approvals, idempotency, partial results ·
0005 real provider deferred until the owner chooses.

Deviations from and additions to the blueprint (all documented):
- Extra endpoints: `GET /api/sessions/{id}/messages` (reload history) and `POST /api/approvals/{id}` (approval protocol).
- Extra tables: `pending_actions`, `usage_daily`. Extra columns: `messages.source`/`request_id`, `audit_events.event_type`/`provider`/`external`.
- `python -m app` is the recommended launcher; it enforces 127.0.0.1. The blueprint's uvicorn command still works.
- The test client dependency is `httpx2`, because Starlette 1.x deprecates `httpx` for its TestClient.

## Security issues / known limitations
No open critical defects are known. The accepted limitations are listed in [THREAT_MODEL.md](THREAT_MODEL.md).
The main ones: any same-user local process can obtain a session; the database is not encrypted at rest;
there is no retention cleanup for audit/idempotency rows yet; the rate limiter is in memory; and nothing
has been tested on Windows or with a screen reader yet. No independent security review has been done.

## Next three tasks (each needs owner approval)
1. **Owner verification on Windows:** run `check_env.py`, the tests, `demo.py` and the manual demo. Check Arabic/German rendering and keyboard use. Report any failures.
2. **Real provider (closes the Phase 1 optional gate item):** choose OpenAI or Anthropic, set a billing cap, put the key in `.env`, then implement one adapter plus an opt-in smoke test (ADR 0005).
3. **Phase 2 — Voice 0.2:** push-to-talk with recording indicator and cancel, plus independent STT/TTS adapters behind the same policy pipeline. Gate: bilingual demo, cancellation and permission tests.
