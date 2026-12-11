"""0.5 end-to-end tests against a REAL JARVIS process (python -m app), killed and restarted for real.

The model is a local HTTP server speaking the documented Ollama API (tests/e2e_harness.py); JARVIS uses its real
Ollama adapter. Crashes are real process deaths: either a hard kill from outside (SIGKILL / TerminateProcess) or
os._exit at a named point inside JARVIS (JARVIS_FAULT_INJECTION), which skips every cleanup handler exactly like
a crash. Nothing here is simulated except the model's decisions.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e_harness import FakeOllama, JarvisProcess, say, tool, wait_until

pytestmark = pytest.mark.e2e


@pytest.fixture
def model() -> Iterator[FakeOllama]:
    fake = FakeOllama()
    yield fake
    fake.close()


@pytest.fixture
def jarvis(tmp_path: Path, model: FakeOllama) -> Iterator[JarvisProcess]:
    proc = JarvisProcess(tmp_path, model)
    yield proc
    proc.kill()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ops(j: JarvisProcess, run_id: str) -> list[dict]:
    with j.db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM operations WHERE run_id = ? ORDER BY started_at",
                                              (run_id,)).fetchall()]


def latest_run(j: JarvisProcess) -> str:
    """The run a crashed request was working on (the HTTP response never arrived)."""
    with j.db() as conn:
        row = conn.execute("SELECT id, session_id FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1").fetchone()
    j.session_id = j.session_id or row["session_id"]
    return row["id"]


def resume(j: JarvisProcess, run_id: str) -> dict:
    response = j.post(f"/api/runs/{run_id}/resume", {"session_id": j.session_id})
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------- requirement 1: approval continuation
def test_approval_continuation_survives_a_hard_restart(jarvis: JarvisProcess, model: FakeOllama) -> None:
    jarvis.start()
    work = jarvis.folder("work")
    (work / "notes.txt").write_text("v1", encoding="utf-8")
    model.push(tool("write_text_file", path="work/notes.txt", content="v2", overwrite=True))
    reply = jarvis.chat("Replace the content of work/notes.txt with v2")
    run_id = reply["run_id"]
    assert reply["run_state"] == "awaiting_approval" and reply["awaiting_approval"] is True
    approval_id = reply["actions"][0]["approval"]["id"]
    assert (work / "notes.txt").read_text("utf-8") == "v1"  # nothing happened before the decision

    jarvis.kill()  # hard: no shutdown handler runs
    jarvis.start()
    run = jarvis.run(run_id)
    assert run["state"] == "awaiting_approval" and run["resumable"] is True

    model.push(say("Done: work/notes.txt now contains v2."))
    body = jarvis.approve(approval_id)
    # the approved action ran in the new process ...
    assert body["action"]["status"] == "ok" and (work / "notes.txt").read_text("utf-8") == "v2"
    # ... and the task continued by itself from the persisted engine state, with the real orchestrator
    assert body["continuation"]["reply"].startswith("Done: work/notes.txt now contains v2.")
    assert body["run_state"] == "completed"
    continued = model.requests[-1]
    users = [m["content"] for m in continued["messages"] if m["role"] == "user"]
    assert users[-1] == "Replace the content of work/notes.txt with v2"  # the original task, from the database
    assistant = [m for m in continued["messages"] if m["role"] == "assistant" and m.get("tool_calls")]
    assert assistant[-1]["tool_calls"][0]["function"]["name"] == "write_text_file"
    result = model.tool_messages()[-1]
    assert result["status"] == "ok" and result["output"]["verified"] is True  # the REAL outcome of the approval
    assert "Task execution" in model.system()  # engine rules of the real orchestrator
    final = jarvis.run(run_id)
    assert final["outcome"] == "COMPLETED" and final["report"]["approvals"]["approved"] == 1


def test_rejection_after_restart_is_reported_to_the_model_and_blocks_the_objective(
        jarvis: JarvisProcess, model: FakeOllama) -> None:
    jarvis.start()
    work = jarvis.folder("work")
    (work / "notes.txt").write_text("v1", encoding="utf-8")
    model.push(tool("write_text_file", path="work/notes.txt", content="v2", overwrite=True))
    reply = jarvis.chat("Replace the content of work/notes.txt with v2")
    jarvis.kill()
    jarvis.start()
    model.push(say("Understood, I left the file unchanged."))
    body = jarvis.approve(reply["actions"][0]["approval"]["id"], "reject")
    assert model.tool_messages()[-1] == {"status": "denied", "error_code": "rejected_by_owner"}
    assert (work / "notes.txt").read_text("utf-8") == "v1"
    run = jarvis.run(reply["run_id"])
    assert body["run_state"] == "failed" and run["outcome"] == "BLOCKED"


# ---------------------------------------------------------------------- AUDIT-004: crash recovery
def test_crash_after_the_side_effect_before_the_success_record_is_reconciled_not_repeated(
        jarvis: JarvisProcess, model: FakeOllama) -> None:
    jarvis.start(JARVIS_FAULT_INJECTION="after_effect:write_text_file")
    work = jarvis.folder("work")
    jarvis.scope("FILE_WRITE", "allow")  # writes run directly (default: ask)
    model.push(tool("write_text_file", path="work/plan.md", content="# Plan\n- step 1\n"))
    with pytest.raises(Exception):  # noqa: B017 - the server dies in the middle of the request
        jarvis.chat("Write my plan to work/plan.md")
    assert jarvis.wait_exit() == 137
    # the side effect happened, the success record did not
    assert (work / "plan.md").read_text("utf-8") == "# Plan\n- step 1\n"
    before = sha(work / "plan.md")
    run_id = latest_run(jarvis)
    with jarvis.db() as conn:
        assert conn.execute("SELECT status FROM operations WHERE run_id = ?", (run_id,)).fetchone()["status"] == "started"

    jarvis.start(JARVIS_FAULT_INJECTION="")  # restart without the fault
    op = ops(jarvis, run_id)[0]
    assert op["status"] == "interrupted" and op["outcome"] == "done"  # verified on disk: expected SHA-256 present
    assert json.loads(op["reconciliation_json"])["effects"][0]["state"] == "done"
    run = jarvis.run(run_id)
    assert run["state"] == "paused" and run["paused_reason"] == "interrupted"

    # the model (wrongly) tries the same write again: it is NOT executed silently
    model.push(tool("write_text_file", path="work/plan.md", content="# Plan\n- step 1\n"), say("The plan is saved."))
    resumed = resume(jarvis, run_id)
    told = model.tool_messages(-2)[-1]  # what the model learned about the interrupted call
    assert told["status"] == "ok" and told["output"]["reconciled"] is True
    actions = resumed["actions"] if "actions" in resumed else []
    run = jarvis.run(run_id)
    repeat = [e for e in run["events"] if e["kind"] == "tool" and e["tool"] == "write_text_file"]
    assert repeat[-1]["status"] == "denied"  # identical mutating call after a verified success: refused
    assert sha(work / "plan.md") == before and len(list(work.iterdir())) == 1
    assert run["state"] == "completed" and run["outcome"] == "COMPLETED", (run["outcome_detail"], actions)


def test_crash_after_the_intent_before_the_effect_is_known_not_done(jarvis: JarvisProcess, model: FakeOllama) -> None:
    jarvis.start(JARVIS_FAULT_INJECTION="after_intent:write_text_file")
    work = jarvis.folder("work")
    jarvis.scope("FILE_WRITE", "allow")
    model.push(tool("write_text_file", path="work/plan.md", content="hello"))
    with pytest.raises(Exception):  # noqa: B017
        jarvis.chat("Write hello to work/plan.md")
    jarvis.wait_exit()
    assert not (work / "plan.md").exists()
    jarvis.start(JARVIS_FAULT_INJECTION="")
    run_id = latest_run(jarvis)
    assert ops(jarvis, run_id)[0]["outcome"] == "not_done"
    assert not [p for p in work.iterdir() if "jarvis-tmp" in p.name]  # the half-finished temp file was removed
    model.push(tool("write_text_file", path="work/plan.md", content="hello"), say("Written."))
    resume(jarvis, run_id)
    assert model.tool_messages(-2)[-1]["error_code"] == "not_executed_interrupted"
    assert (work / "plan.md").read_text("utf-8") == "hello"  # known not done -> may run again normally
    assert jarvis.run(run_id)["outcome"] == "COMPLETED"


def test_crash_during_approval_execution_is_recovered_without_executing_twice(
        jarvis: JarvisProcess, model: FakeOllama) -> None:
    jarvis.start()
    work = jarvis.folder("work")
    (work / "a.txt").write_text("old", encoding="utf-8")
    model.push(tool("write_text_file", path="work/a.txt", content="new", overwrite=True))
    reply = jarvis.chat("Overwrite work/a.txt with new")
    approval_id = reply["actions"][0]["approval"]["id"]
    jarvis.stop()
    jarvis.start(JARVIS_FAULT_INJECTION="after_effect:write_text_file")
    with pytest.raises(Exception):  # noqa: B017 - dies while executing the approved action
        jarvis.approve(approval_id)
    jarvis.wait_exit()
    assert (work / "a.txt").read_text("utf-8") == "new"
    jarvis.start(JARVIS_FAULT_INJECTION="")
    with jarvis.db() as conn:
        row = conn.execute("SELECT status, action_status FROM pending_actions WHERE id = ?", (approval_id,)).fetchone()
    assert (row["status"], row["action_status"]) == ("approved", "ok")  # reconciled from the disk
    # the approval cannot be used again
    again = jarvis.post(f"/api/approvals/{approval_id}", {"session_id": jarvis.session_id, "decision": "approve"})
    assert again.status_code == 409
    model.push(say("a.txt now says new."))
    resume(jarvis, reply["run_id"])
    told = model.tool_messages()[-1]
    assert told["status"] == "ok" and told["output"]["reconciled"] is True
    assert (work / "a.txt").read_text("utf-8") == "new"


def test_partially_completed_batch_is_uncertain_and_repeating_it_needs_fresh_approval(
        jarvis: JarvisProcess, model: FakeOllama) -> None:
    jarvis.start(JARVIS_FAULT_INJECTION="after_effect_2:organize_folder")
    inbox = jarvis.folder("inbox")
    for name in ("a.pdf", "b.txt", "c.csv"):
        (inbox / name).write_bytes(b"%PDF-1.4 x" if name.endswith(".pdf") else b"x")
    model.push(tool("organize_folder", path="inbox", strategy="by_type"))
    reply = jarvis.chat("Organize my inbox folder by type")
    approval_id = reply["actions"][0]["approval"]["id"]
    with pytest.raises(Exception):  # noqa: B017
        jarvis.approve(approval_id)
    jarvis.wait_exit()
    before = sorted(p.relative_to(inbox).as_posix() for p in inbox.rglob("*") if p.is_file())
    jarvis.start(JARVIS_FAULT_INJECTION="")
    with jarvis.db() as conn:
        op = dict(conn.execute("SELECT * FROM operations WHERE approval_id = ?", (approval_id,)).fetchone())
        row = conn.execute("SELECT action_status, error_code FROM pending_actions WHERE id = ?", (approval_id,)).fetchone()
    assert op["outcome"] == "partial"
    assert (row["action_status"], row["error_code"]) == ("error", "interrupted_partially_done")
    model.push(tool("organize_folder", path="inbox", strategy="by_type"))
    resumed = resume(jarvis, reply["run_id"])
    # the same batch again is never executed automatically: it waits for a fresh decision
    assert resumed["run_state"] == "awaiting_approval"
    pending = [a for a in jarvis.run(reply["run_id"])["approvals"] if a["status"] == "pending"]
    assert pending[0]["tool"] == "organize_folder"
    assert pending[0]["summary"].startswith("May already have happened before an interruption")
    after = sorted(p.relative_to(inbox).as_posix() for p in inbox.rglob("*") if p.is_file())
    assert after == before  # nothing more happened without the owner


def test_hard_kill_from_outside_during_a_mutating_operation(jarvis: JarvisProcess, model: FakeOllama) -> None:
    jarvis.start(JARVIS_FAULT_INJECTION="sleep_after_effect:write_text_file", JARVIS_FAULT_SLEEP_S="30")
    work = jarvis.folder("work")
    jarvis.scope("FILE_WRITE", "allow")
    model.push(tool("write_text_file", path="work/report.md", content="# Report\n"))
    import threading

    errors: list[BaseException] = []

    def ask() -> None:
        try:
            jarvis.chat("Write the report to work/report.md")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    worker = threading.Thread(target=ask, daemon=True)
    worker.start()
    wait_until(lambda: (work / "report.md").exists(), timeout=20)
    proc_pid = jarvis.proc.pid
    jarvis.kill()  # SIGKILL from outside while the operation is still running
    worker.join(10)
    assert jarvis.proc.returncode != 0
    import psutil

    assert not psutil.pid_exists(proc_pid) or psutil.Process(proc_pid).status() == psutil.STATUS_ZOMBIE
    jarvis.start(JARVIS_FAULT_INJECTION="")
    with jarvis.db() as conn:
        op = dict(conn.execute("SELECT * FROM operations ORDER BY started_at DESC LIMIT 1").fetchone())
        effect = dict(conn.execute("SELECT * FROM effect_log WHERE op_id = ?", (op["op_id"],)).fetchone())
    assert op["status"] == "interrupted" and op["outcome"] == "done"
    assert effect["status"] == "reconciled_done"


def test_uncertain_desktop_action_is_never_repeated_without_a_fresh_approval(
        jarvis: JarvisProcess, model: FakeOllama) -> None:
    jarvis.start(JARVIS_FAULT_INJECTION="after_effect:copy_to_clipboard")
    model.push(tool("copy_to_clipboard", text="IBAN draft"))  # allowed directly for a direct request
    with pytest.raises(Exception):  # noqa: B017 - dies right after the desktop effect
        jarvis.chat("Copy 'IBAN draft' to my clipboard")
    jarvis.wait_exit()
    jarvis.start(JARVIS_FAULT_INJECTION="")
    run_id = latest_run(jarvis)
    assert ops(jarvis, run_id)[0]["outcome"] == "unknown"  # a desktop effect cannot be checked from outside
    model.push(tool("copy_to_clipboard", text="IBAN draft"))
    resumed = resume(jarvis, run_id)
    assert model.tool_messages()[-1]["error_code"] == "interrupted_unknown_outcome"
    # normally executed directly - after an uncertain outcome it waits for the owner
    assert resumed["run_state"] == "awaiting_approval"
    pending = [a for a in jarvis.run(run_id)["approvals"] if a["status"] == "pending"]
    assert pending[0]["tool"] == "copy_to_clipboard"
    assert pending[0]["summary"].startswith("May already have happened before an interruption")
    with jarvis.db() as conn:
        clipboard_effects = conn.execute("SELECT COUNT(*) FROM effect_log WHERE kind = 'desktop_input'").fetchone()[0]
    assert clipboard_effects == 1  # the clipboard was written once, never silently again


@pytest.mark.skipif(not os.path.exists("/proc"), reason="checks /proc; Windows relies on the Job Object (untested)")
def test_test_processes_do_not_survive_a_hard_kill_of_jarvis(jarvis: JarvisProcess, model: FakeOllama) -> None:
    import time

    jarvis.start(JARVIS_CODE_EXECUTION="trusted_only", JARVIS_CODE_TIMEOUT_S="300")
    code = jarvis.home / "files" / "code"
    (code / "demo" / "tests").mkdir(parents=True)
    marker = jarvis.home / "pid.txt"
    (code / "demo" / "tests" / "test_slow.py").write_text(
        f"import os, time\n\ndef test_sleep():\n    open({str(marker)!r}, 'w').write(str(os.getpid()))\n"
        "    time.sleep(120)\n", encoding="utf-8")
    response = jarvis.post("/api/folders", {"path": str(code), "label": "code", "access": "readwrite",
                                            "trusted_code": True})
    assert response.status_code == 200, response.text
    model.push(tool("run_tests", path="code/demo", command="pytest"))
    reply = jarvis.chat("run the tests of the project code/demo")
    approval_id = reply["actions"][0]["approval"]["id"]
    import threading

    def approve() -> None:
        try:
            jarvis.post(f"/api/approvals/{approval_id}", {"session_id": jarvis.session_id, "decision": "approve"})
        except OSError:
            pass  # the server is killed while this request runs

    threading.Thread(target=approve, daemon=True).start()
    wait_until(lambda: marker.exists() and marker.read_text().strip(), timeout=60)
    pid = int(marker.read_text())
    os.kill(pid, 0)  # the test process is running now
    jarvis.kill()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
            with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
                if fh.read().split()[2] == "Z":
                    break
        except OSError:
            break
        time.sleep(0.1)
    else:
        raise AssertionError(f"test process {pid} survived the hard kill of JARVIS")


def test_core_workflow_documents_to_a_verified_summary(jarvis: JarvisProcess, model: FakeOllama) -> None:
    """The main everyday workflow, end to end in a real process: PDFs in a folder -> indexed by the isolated
    parser -> found -> read -> the owner approves writing -> the requested PDF exists and is CHECKED."""
    from tests.docfixtures import make_pdf

    jarvis.start()
    uni = jarvis.folder("uni")
    make_pdf(uni / "Datenbanken.pdf", ["Datenbanken speichern Daten dauerhaft.", "Transaktionen sind atomar."])
    make_pdf(uni / "Statistik.pdf", ["Der Mittelwert beschreibt die zentrale Tendenz."])
    folder_id = next(f["id"] for f in jarvis.get("/api/folders").json()["folders"] if f["label"] == "uni")
    indexed = jarvis.post(f"/api/folders/{folder_id}/index").json()
    assert indexed.get("added") == 2 and not indexed.get("errors"), indexed
    model.push(tool("search_files", query="Transaktionen atomar", folder="uni"),
               tool("read_document", path="uni/Datenbanken.pdf"),
               tool("generate_document", path="jarvis-output/zusammenfassung.pdf", format="pdf",
                    title="Zusammenfassung", content="Datenbanken: dauerhaft, Transaktionen atomar (S. 2)."))
    reply = jarvis.chat("Finde meine Notizen zu Transaktionen und speichere eine Zusammenfassung als "
                        "zusammenfassung.pdf")
    hits = model.tool_messages(1)[0]["output"]["results"]
    assert hits[0]["path"] == "uni/Datenbanken.pdf" and hits[0]["page"] == 2  # citation: file + page
    pending = reply["actions"][-1]
    assert pending["status"] == "pending_approval"  # writing after reading a document needs the owner
    model.push(say("Die Zusammenfassung liegt in jarvis-output/zusammenfassung.pdf."))
    decided = jarvis.approve(pending["approval"]["id"])
    assert decided["run_state"] == "completed"
    run = jarvis.run(reply["run_id"])
    assert run["outcome"] == "COMPLETED"
    check = next(c for c in run["outcome_detail"]["checks"] if c.get("source") == "request")
    assert check["met"] is True and check["path"] == "jarvis-output/zusammenfassung.pdf"
    out = jarvis.home / "data" / "output" / "zusammenfassung.pdf"
    assert out.read_bytes().startswith(b"%PDF")
