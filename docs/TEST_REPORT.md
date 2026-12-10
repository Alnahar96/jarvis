# Test report — release 0.3.0 (2026-12-10)

## Environment
| Item | Value |
|---|---|
| Machine | Linux build workspace (container), Python 3.12.3, no GPU |
| Real programs used | SQLite (FTS5), Tesseract 5.3.4 (eng/deu/ara), Xvfb, Chrome for Testing 158 + Playwright 1.65, git, Linux user/network namespaces (`unshare -rn`) |
| Not available | Windows, a physical display/microphone, Gemini/OpenAI keys, general internet (proxy allows package registries only) |

## Commands and results
| Command | Result |
|---|---|
| `python -m pytest -q -W error` | **422 passed, 0 failed, 2 skipped** in 60 s (skipped: opt-in live Gemini/OpenAI tests) |
| `python scripts/acceptance.py` | **AUTOMATED CRITERIA MET** — AC-01 … AC-27 VERIFIED; MAN-01 … MAN-12 left for the owner |
| `python scripts/demo.py` | **26/26** checks (live server process, restart, files, organize proposal unchanged on disk, run timeline, STOP/re-arm) |
| UI check (headless Chrome 158, Playwright) | **18/18** (STOP, timeline, approval preview, files, computer, permissions, Arabic RTL, mobile width; no console errors) |
| `ruff check --select F,E9,B006,B008 app tests scripts` | clean (includes the untested Windows modules) |
| Clean install from `jarvis-0.3.0.zip` (fresh venv, `pip install -e ".[dev,browser]" -c constraints.txt`) | acceptance: AUTOMATED CRITERIA MET, 422 passed, 0 failed, 2 skipped |
| Upgrade with real data | database created by the **0.2.0 release code** (schema 3: a task, notes, memories) opened by 0.3.0 → schema 4, all records present, new task created, managed folders added |
| Cold start / memory | 0.58 s to `/health`, RSS 64 MB |
| Fake-mode latency incl. HTTP (demo, n=15) | median 45 ms, p95 61 ms |

## Tests per area
| File | Tests | Area | Evidence type |
|---|---|---|---|
| test_v3_security.py | 30 | scopes, folders, path guard, symlinks, protected files, STOP, runs, budgets, injection | automated + real filesystem |
| test_v3_files.py | 36 | 16 formats, OCR, index, search, summaries, tables, compare, file management, undo, archives, generation, cloud boundary | real files, real Tesseract |
| test_v3_desktop_vision.py | 16 | computer control engine, allowlist, protected windows, verification, limits, STOP; screenshots, redaction, retention, cloud approval; real X11 capture | **simulated desktop** (MockDesktop); X11 capture real on Linux |
| test_v3_web_dev.py | 29 | URL policy, SSRF, redirects, search services/budget, research citations, downloads, real browser, sandbox, git, code changes, logs | mocked HTTP; real DNS/socket checks; real Playwright/Chrome on local pages; real subprocess sandbox |
| test_v3_acceptance.py | 10 | scenarios A–H end to end | Gemini HTTP mocked, desktop simulated |
| 0.1/0.2 suites (15 files) | 301 | regression: API, security, policy, tools, orchestrator, agents, memory, voice, providers, redaction | automated, providers mocked |
| test_live_providers.py | 3 | opt-in live calls | 2 skipped (no key); run with `JARVIS_LIVE_TESTS=1` |

Required test topics → where they are covered: file parsing (`test_v3_files`), filesystem permissions and path
traversal (`test_v3_security`), malicious archives (`test_archives_are_created_and_extracted_safely`), document
prompt injection (scenario H), browser prompt injection (`test_injected_page_cannot_make_jarvis_exfiltrate_or_read_unauthorized_files`),
desktop automation (`test_v3_desktop_vision`, simulated), screenshot privacy (redaction/retention/cloud approval
tests), orchestration and cancellation (`test_v3_security` runs/STOP, scenarios), permission enforcement
(policy/scope tests), code-execution isolation (sandbox tests), multilingual interaction (scenarios A, G; Arabic OCR,
Arabic PDF/DOCX generation), resource consumption (demo, sandbox limits, action budgets), budget enforcement
(`test_search_services_respect_the_zero_euro_budget`, 0.2 budget tests).

## Capability labels
| Capability | Label |
|---|---|
| Permission scopes, folders, path guard, STOP, runs/timeline, approvals | Verified with real integration (filesystem) / automated |
| File extraction (all formats), OCR with Tesseract, index, search, summaries, file management, archives, generation | Verified with real integration (Linux) |
| Windows OCR engine | Implemented but untested |
| Computer control engine (policies, limits, verification logic) | Verified through automated simulation |
| Windows desktop backend, STOP overlay window, volume via pycaw | Implemented but untested |
| System resource monitoring (psutil) | Verified with real integration (Linux) |
| Screen capture + OCR + error detection | Verified with real integration on Linux/X11; Windows capture untested |
| Gemini/OpenAI image analysis | Verified through automated simulation (documented request format, mocked HTTP) |
| Web fetcher safety (SSRF, redirects, limits) | Verified with real integration (DNS/sockets) + mocked pages |
| Live web search and fetching of public sites | Blocked by environment limitations |
| Controlled browser (Playwright) | Verified with real integration (Chrome 158, local pages); Edge channel untested |
| Code sandbox (Linux namespaces, rlimits) | Verified with real integration (Linux) |
| Code sandbox on Windows (Job Object, socket guard) | Implemented but untested |
| Git inspection, diffs, code-change approval | Verified with real integration |
| Scenarios A–H | Verified through automated simulation (Gemini mocked, desktop simulated, speech not real) |
| Real Gemini/OpenAI connectivity, real speech | Blocked by environment limitations (no keys, no internet, no microphone) |
| Continuation of a task after an approval; background file watcher | Not implemented |

## Defects found during testing (all fixed and covered by tests)
1. Scenario F sent a project diff containing a fake `sk-live` key to the cloud model → outbound secret redaction.
2. `find_duplicates` ignored files below 1 KB by default → default 0.
3. Python traceback parser picked a JavaScript error from mixed logs → uses the last frame's exception.
4. Playwright "interrupted by another navigation" after a blocked request → navigation settling.
5. STOP-killed sandbox runs were reported as failures, not cancellations; unclosed pipes → fixed.
6. Action budget counted actions twice across rounds → `max()` of run and turn counts.
7. Whitespace stripping removed trailing newlines from written file content → per-model config.
8. Pillow decompression-bomb warnings escaped as warnings → reported as `image_too_large`.
9. Deadlines split across PDF line breaks were missed → context window detection.
10. Routing misses (`.md` files to Memory, "windows" plural, URLs, "active window", "open VS Code") → rules.
11. UI: duplicate i18n key, capture button disabled by a `null` attribute → fixed.
12. Bot-challenge pages (e.g. "Client Challenge") were not detected as challenges → detection extended.

## Observations
- During one full acceptance run the workspace proxy recorded 3 refused connection attempts to `www.google.com`.
  Not reproduced when the browser, X11 and remaining tests were run separately; most likely background traffic of
  the raw Chrome instance in the X11 capture test. That test now starts Chrome with more background features
  disabled. JARVIS's own browser starts with Playwright's defaults plus background networking, sync, component
  updates and domain reliability disabled. Tests do not depend on internet access.
- A manual HTTPS fetch through the proxy returned a bot-challenge page for pypi.org and 403 for github.com; these
  are reported by JARVIS as `captcha_detected` / HTTP errors, never as content.

## What still needs a real run (owner)
MAN-01 … MAN-12 in [ACCEPTANCE.md](ACCEPTANCE.md): Windows install, desktop backend, overlay, OCR on Windows, Edge,
Windows sandbox, live Gemini (chat, grounding, vision), real microphone and voices.
