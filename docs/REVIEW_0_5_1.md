# 0.5.1 - targeted corrections after the independent review of 0.5.0

Scope: the four remaining findings, nothing else. No new features, no redesign. Database schema v7 (one additive
migration; a real 0.5.0 database upgrades in place, every row kept). Everything below was executed in the Linux build
workspace on 2026-12-11; **nothing here has run on Windows**. "Measured on 0.5.0" means: the same scenario was run
against the unmodified v0.5.0 code (git worktree of tag v0.5.0, same Python environment).

Status legend: **Resolved** = fixed, regression tests pass, defect reproduced on 0.5.0 · **Resolved (Linux)** = as
before, but the mechanism is OS-specific and Windows is untested · **Partly resolved** = see remaining limitations.

---

## Finding 1 - Operation-level completion verification - Resolved

**Root cause.** `app/outcome.py` matched by tool name only, in three places: (1) a failed call counted as resolved if
*any* later call of the same tool succeeded; (2) a refused approval counted as resolved if the same tool succeeded
*at any time* (before or after); (3) an uncertain operation counted as resolved if *any* operation of the same tool in
the run had succeeded - no ordering, no arguments. Grammar commands ("organize: inbox") were met by any success of the
tool.

**Measured on 0.5.0.** `write_text_file work/a.txt` fails (target exists), `write_text_file work/b.txt` succeeds ->
outcome **COMPLETED**, failures `[]`.

**Implementation.**
- `app/opident.py` (new): a call's identity = tool + normalized arguments (paths resolved through the PathGuard and
  case-folded where the file system is case-insensitive, URLs normalized, window/app names case-folded, defaults
  filled from the tool's argument model, retry parameters such as `overwrite`/`limit` ignored) + the resources it is
  about (files, folders, records, URLs, windows) + the resources it may change (incl. the desktop/browser channel).
- Every tool timeline event carries the identity as digests (`ik`, `rk` - no paths in events); approvals too.
- `settles(failed, success)`: same tool AND (same normalized arguments OR the success covers every resource of the
  failure). Lookups (search queries) are identified by their arguments only. Events without identity (written by
  0.5.0) are never settled by guesswork.
- Chronology: event order. A failure is settled only by a success that comes *after* it; a refused approval only by a
  success after the owner's decision.
- Grammar commands are met only by a success of their own operation.
- Uncertain operations come from the operation journal of the run and are settled only by (a) explicit
  reconciliation (the real state is checked again) or (b) an owner-approved operation on the same resources that
  completed *after* the uncertainty arose (`operations.resolved_by`). An earlier success settles nothing.

**Files.** `app/opident.py` (new), `app/outcome.py`, `app/orchestrator.py` (identity per call, event digests, grammar
arguments), `app/approvals.py` (identity on approval events), `app/execution.py` (journal), `app/db.py` (v7).

**Regression tests** (`tests/test_v51_operations.py`): success on B never settles A · a retry of the same file with
another spelling and `overwrite` settles · an earlier success does not settle a later failure · `settles()` unit
cases (other file / other tool / no identity / different typed text) · grammar command met only by its own operation ·
an earlier success never settles a later uncertain operation · a later success on another file does not settle it.

**Evidence.** 0.5.0: COMPLETED for the B/A scenario; 0.5.1: PARTIALLY_COMPLETED with the open failure listed. All
tests pass (AC-48).

**Remaining limitations.** "Same resources" is not "same content": a retry that writes the same file with different
text settles the failure - whether the content is right is the job of acceptance criteria (`file_contains`).
Identity of desktop typing is its exact text; two different texts are different operations.

---

## Finding 2 - Deliverable validation - Resolved

**Root cause.** `check_file` checked existence, non-empty size and 4 magic bytes. `PK\x03\x04` + anything was a "valid"
DOCX/XLSX/PPTX/ZIP; JSON was never parsed. Found while fixing: `file_contains` read PDF/DOCX files as *raw bytes*
(compressed streams), so a content criterion could never be met for a real PDF or Word deliverable. And the verdict
rule "unverifiable and nothing met -> unknown, otherwise completed" let one met criterion carry an unverifiable one.

**Measured on 0.5.0.** junk `report.docx` (`PK\x03\x04junk...`): met = **True**; real PDF containing "dauerhaft",
`file_contains "dauerhaft"`: met = **False**; one met + one unverifiable criterion: **COMPLETED**.

**Implementation.** `app/files/validate.py` (new), run in the isolated worker (killable, memory-capped - deliverables
can be downloads):
- PDF: `%PDF-` header, `%%EOF` in the tail (truncation), parsed by pypdf, >= 1 page with a usable size; encrypted =
  well-formed but unreadable.
- DOCX/XLSX/PPTX: ZIP opened, entry names checked (no absolute/`..`/drive), declared sizes capped *before*
  decompressing (zip bombs), every entry CRC-checked; `[Content_Types].xml`, `_rels/.rels` -> officeDocument
  relationship -> main part present with the right content type and root element; DOCX: `w:body`; XLSX: >= 1 sheet,
  every sheet relationship resolves to a worksheet part; PPTX: >= 1 slide, every slide relationship resolves to a
  slide part. DTDs are rejected.
- JSON fully parsed; ZIP: >= 1 file, CRC, safe names; MD/TXT/CSV/HTML: strict UTF-8, no NUL, not blank; CSV parsed.
- A parser that crashes, times out or hits the memory limit = **could not be checked** (never "valid").
- The report keeps `format` (valid/invalid/not checked + what was found) apart from `content` ("not checked", "contains
  the expected text", "expected text not found", "text could not be read").
- Content criteria use the document extractor for PDF/DOCX/XLSX/PPTX; a scan without a text layer is "cannot be
  checked", not "not found".
- Verdict: any criterion that cannot be checked -> never COMPLETED; with everything else met -> UNKNOWN_OUTCOME with
  "check yourself: ..." items. Paths outside the authorized folders: a deliverable there is "not produced" (JARVIS
  cannot write there - checkable); `file_absent`/`folder_file_count` there are "cannot be checked".
- Files are parsed only after they are confirmed as written by this task.

**Files.** `app/files/validate.py` (new), `app/outcome.py`.

**Regression tests** (`tests/test_v51_validation.py`, 23): 8 formats well-formed; JARVIS's own PDF/DOCX/CSV/MD output
validates; 15 broken variants rejected with a reason (truncated PDF, PDF without pages, PK-magic-only DOCX, XLSX renamed
to DOCX, missing main part, malformed XML, DTD, sheet pointing nowhere, PPTX without slides, CRC corruption, empty ZIP,
zip-slip entry, invalid JSON, binary CSV, blank Markdown); zip bomb refused before decompression; hanging parser =
not checked; validation in the isolated worker; junk DOCX deliverable not met; format vs content reported separately;
scan without text = unverifiable; unverifiable + met = UNKNOWN_OUTCOME (real run and rule test); content of a Word
deliverable found through the extractor.

**Evidence.** The three 0.5.0 measurements above are False/True/UNKNOWN_OUTCOME in 0.5.1. AC-49.

**Remaining limitations.** Format validity is not content correctness (by design). Formats without a validator (e.g.
`.png`) report "format not checked". Office files are checked structurally, not rendered: a structurally valid file
that Office still refuses for another reason would pass.

---

## Finding 3 - Crash recovery and duplicate side effects - Resolved (Partly for 0.5.0-era records, see limits)

**Root cause.** The forced re-approval after a crash was keyed on the exact argument hash of the interrupted call (and a
desktop-wide flag). A different spelling of the same path, an extra argument, or another tool performing the same
change (copy instead of write, a manual move instead of the interrupted batch) was not recognized and ran under the
normal policy - directly, where the policy allows it. Approval-executed operations that failed with partial effects
were not recorded as uncertain in the journal at all (only their error code was renamed).

**Measured on 0.5.0.** uncertain write of `work/a.txt` (as recovery leaves it), then `move_file work/a.txt ->
work/archive/a.txt` with FILE_WRITE=allow: **executed directly, file moved**. Real-process test (crash inside an
approved `organize_folder`, restart, the model moves a remaining file by hand): **the run continued without asking**.

**Implementation.**
- The journal stores each operation's identity and the resources it may change (`operations.identity`,
  `resources_json`); for an uncertain operation these are combined with what its effect log shows it really touched
  and its channel (desktop, browser). Rows written by 0.5.0: arguments taken from their approval where one exists,
  otherwise the effect log.
- Before any changing call: every open uncertain operation (of any run) whose resources overlap the call's - a folder
  overlaps everything in it - is first **reconciled again** against the real state (never while its worker is still
  running); what is still unknown forces a **fresh approval** with a precise reason: `uncertain_repeat` (same
  operation), `uncertain_resource` (equivalent change by other means: "Changes something an interrupted action may
  already have changed - check first", EN/DE/AR), `uncertain_desktop`.
- An approved, completed operation settles the uncertain operations on the same resources that existed when the owner
  was asked (`resolved_by`); later uncertainty is not swallowed. Rejection settles nothing.
- Approval executions with partial effects now record `partial`/`unknown` on the operation.
- 0.4 checkpoints without operation ids become journal records, so the same rules apply.

**Files.** `app/execution.py` (journal: `writes_of`, `open_uncertain`, `rereconcile`, `settle`, `running_ops`),
`app/orchestrator.py` (`_uncertain_guard`, legacy records), `app/approvals.py` (reason stored, identity, settlement,
partial outcome), `app/opident.py`, `app/db.py` (v7: `operations.identity/resources_json/resolved_by`,
`pending_actions.reason`), `app/i18n.py`, `app/diagnose.py` (counts of unsettled/settled uncertain operations).

**Regression tests.** `tests/test_v51_operations.py`: another tool on the same file -> fresh approval, file untouched ·
same operation with another spelling -> `uncertain_repeat` · folder-level uncertainty covers files inside, not another
folder (which still runs) · uncertainty from another run binds · explicit reconciliation settles what can be checked ·
a fresh approval settles only what the owner was shown · 0.5.0 record bound through its effect log · approved 0.5.0
record bound through its approval arguments · every changing file tool declares which arguments it changes ·
diagnostics count unsettled operations without paths. `tests/test_v51_e2e.py`: real process, os._exit inside an
approved batch, restart, the model moves a remaining file with `move_file` and writes elsewhere -> the move waits for
the owner, the inbox is unchanged, the unrelated write ran.

**Evidence.** Both 0.5.0 measurements above wait for the owner in 0.5.1 (AC-50); the E2E test fails on 0.5.0.

**Remaining limitations.** Binding covers changes made through JARVIS's tools; uploads through the web page and
changes made outside JARVIS are not calls and are not gated. A 0.5.0-era operation executed directly by the engine (not
via an approval) is bound only to the files its effect log names, not to all its arguments. Desktop and browser
effects can never be reconciled from outside: they always need the owner. Binding is deliberately broad (a folder
covers its contents), so the owner may be asked more than strictly necessary.

---

## Finding 4 - `test_isolated_worker_memory_cap` returned `worker_error` - Resolved (Linux)

**Investigation.**
- Not reproduced in this workspace: the test passed alone and in the full suite; a sweep of caps from 16 to 256 MB
  always gave `worker_memory_limit`. The reviewer's exact environment is unknown, and 0.5.0 discarded the worker's
  message, so the original exception cannot be recovered.
- Test ordering: each test uses a fresh child process; the child gets only a filtered environment, its own cwd and no
  in-process limits - the code was checked for `setrlimit`/environment changes in the test process (none besides
  monkeypatched, restored ones). No ordering mechanism was found.
- Module imports: the worker sets the cap at start and imports the target module afterwards, i.e. under the cap.
  With the editable install used here, `pathlib` is preloaded; without it (`python -S`, plain installs) `pathlib`,
  `urllib.parse`, `ipaddress` and `math` load after the cap - on Python builds that ship `math` as a shared module
  (python.org, pyenv, Fedora/RHEL) that is a `dlopen` under the cap.
- Resource limits: `RLIMIT_AS` counts the whole address space, including what the interpreter maps at startup. That
  baseline differs by machine (17 MB here; on Fedora/RHEL with all language packs, glibc maps a 220+ MB locale archive
  for `LANG=en_US.UTF-8`), so the absolute 256 MB cap left a machine-dependent budget - sometimes almost none.
- **Mechanism, demonstrated:** when the address space is exhausted while a shared library loads, Linux/glibc reports
  `ImportError("...: failed to map segment from shared object")`, not `MemoryError`; the worker classified only
  `MemoryError` as a memory limit and returned the generic `worker_error`. Reproduced deterministically with a worker
  target that exhausts its budget and imports a C extension: **9 of 9 runs `worker_error` on 0.5.0**.

**Root cause (as far as determinable here).** A combination of (1) an absolute cap that includes environment-specific
startup mappings and (2) classification by exception type only, while memory exhaustion during imports surfaces as
`ImportError`/`OSError`. Which import failed on the reviewer's machine is not known (the detail was not recorded).

**Implementation.** `app/isolated_worker.py`: the cap is now (address space at worker start) + budget, so the budget
is the same on every machine; an existing lower hard limit stays in force. Memory exhaustion is recognized by evidence
when a cap is active: `MemoryError`, `ENOMEM`, "failed to map segment", "cannot allocate memory", "can't start new
thread" -> reported as `worker_memory_limit` with the original exception as `cause`. A prebuilt reply is sent if even
building the error reply runs out of memory. `app/execution.py` passes the cause on.

**Regression tests.** The original assertion is unchanged (it now prints what the worker reported). New, Linux:
exhaustion while `_sqlite3`/`_lzma` load -> `worker_memory_limit`; with a simulated 240 MB startup mapping the
128 MB budget still allows 64 MB and stops 512 MB. All three new tests fail on 0.5.0 and passed 10 consecutive runs.

**Remaining limitations.** The reviewer's original failure was not reproduced byte-for-byte. Windows: this worker has
no memory cap (documented since 0.5.0).

---

## Changed test expectations (0.5.1)
1. `test_v5_outcomes::test_requested_deliverable_written_and_checked_is_completed`: evidence text was "pdf file, N
   bytes"; now "well-formed PDF, 1 page(s)" plus `format.valid` and `content` assertions (stronger).
2. `test_v5_diagnostics::test_export_contains_no_secrets_and_no_private_data`: schema version literal 6 -> the
   current `SCHEMA_VERSION` (7).
3. `test_v5_cancellation::test_isolated_worker_memory_cap`: expectation unchanged; the assertion message now includes
   the worker's detail.

No expectation was relaxed. One change of mine was reverted because existing tests caught it: deliverables outside the
authorized folders briefly became "cannot be checked"; they are "not produced" (JARVIS cannot write there).

## Defects found during this work (fixed)
- `file_contains` never met for real PDF/DOCX deliverables (raw-byte search) - finding 2.
- Approval executions with partial effects were not recorded as uncertain in the journal - finding 3.
- First version of re-reconciliation would have settled an operation whose stopped worker was still running ("nothing
  logged yet" read as "not done") - caught by `test_unconfirmed_stop_...`; reconciliation now skips running operations.
- Timestamp comparison for settlement compared ISO strings of different formats - now parsed.

## Commands and results (2026-12-11, Linux build workspace)
| Command | Result |
|---|---|
| `python -m pytest -q -p no:cacheprovider` | 582 passed, 0 failed, 2 skipped (opt-in live tests) |
| `python scripts/acceptance.py` | AUTOMATED CRITERIA MET, AC-01 ... AC-51 |
| `python scripts/ui_check.py` / `db_check.py` / `demo.py` | 19/19 · 4/4 · 26/26 |
| 0.5.0 database (written by the 0.5.0 code) opened by 0.5.1 | schema 6 -> 7, all rows kept, `quick_check` ok |
| clean clone + fresh venv + `pip install -e ".[dev,browser]"` + acceptance / UI / DB | 580 passed, 4 skipped (2 live, 2 optional fastembed); criteria met; 19/19; 4/4 |
