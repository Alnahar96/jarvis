"""0.5 AUDIT-001: objective-level outcomes. A successful tool call is never enough to call a run COMPLETED."""

from __future__ import annotations

from pathlib import Path

from tests.v3helpers import V3, Script, call, text


def outcome(env: V3, reply: dict) -> tuple[str, dict]:
    run = env.run(reply["run_id"])
    return run["outcome"], run["outcome_detail"]


def approve_all(env: V3, reply: dict) -> dict:
    """Approve pending actions until the run stops asking (after reading a document, every change needs the owner:
    the document is untrusted content). Returns the final reply/state."""
    final = dict(reply)
    for _ in range(5):
        pending = [a for a in final.get("actions", []) if a["status"] == "pending_approval"]
        if not pending:
            break
        decided = env.b.decide(pending[0]["approval"]["id"]).json()
        cont = decided.get("continuation") or {}
        final = {**final, "actions": cont.get("actions", []), "reply": cont.get("reply", final["reply"]),
                 "run_state": decided.get("run_state", final["run_state"])}
    return final


def test_first_tool_succeeds_but_the_required_second_tool_fails(tmp_path: Path) -> None:
    """The regression the audit asked for: read OK, writing the requested PDF fails, the model claims success."""
    provider = Script(
        call("read_document", path="uni/notes.txt"),
        call("generate_document", path="jarvis-output/missing-folder/summary.pdf", format="pdf", title="Summary",
             content="..."),
        text("Done - I saved the summary as summary.pdf."),  # the model's claim is wrong
    )
    env = V3(tmp_path, provider)
    (env.folder("uni") / "notes.txt").write_text("Lecture 1: databases store data durably.", encoding="utf-8")
    reply = env.b.ok("Summarize uni/notes.txt and save it as summary.pdf")
    assert [a["status"] for a in reply["actions"]] == ["ok", "pending_approval"]
    final = approve_all(env, reply)
    assert env.run(reply["run_id"])["events"][-1]  # the approved write ran and failed
    reply = {**reply, **final}
    assert reply["run_state"] == "failed"  # 0.4 said "completed" here
    verdict, detail = outcome(env, reply)
    assert verdict == "PARTIALLY_COMPLETED"
    assert any(u.startswith("summary.pdf") for u in detail["unfinished"])          # the deliverable is missing
    assert any("generate_document failed" in u for u in detail["unfinished"])      # and the failure is open
    assert "Outcome: partially completed." in reply["reply"]                        # stated after the claim
    assert env.run(reply["run_id"])["report"]["outcome"] == "PARTIALLY_COMPLETED"


def test_requested_deliverable_never_attempted_is_not_completed(tmp_path: Path) -> None:
    provider = Script(call("read_document", path="uni/notes.txt"), text("Here is the summary: databases persist."))
    env = V3(tmp_path, provider)
    (env.folder("uni") / "notes.txt").write_text("Lecture 1: databases store data durably.", encoding="utf-8")
    reply = env.b.ok("Summarize uni/notes.txt and save it as summary.pdf")
    verdict, detail = outcome(env, reply)
    assert verdict == "PARTIALLY_COMPLETED" and reply["run_state"] == "failed"
    check = next(c for c in detail["checks"] if c.get("source") == "request")
    assert check["met"] is False and check["path"] == "summary.pdf"


def test_requested_deliverable_written_and_checked_is_completed(tmp_path: Path) -> None:
    provider = Script(
        call("read_document", path="uni/notes.txt"),
        call("generate_document", path="jarvis-output/summary.pdf", format="pdf", title="Summary",
             content="Databases store data durably."),
        text("Saved as jarvis-output/summary.pdf."),
    )
    env = V3(tmp_path, provider)
    (env.folder("uni") / "notes.txt").write_text("Lecture 1: databases store data durably.", encoding="utf-8")
    reply = approve_all(env, env.b.ok("Summarize uni/notes.txt and save it as summary.pdf"))
    verdict, detail = outcome(env, reply)
    assert verdict == "COMPLETED" and reply["run_state"] == "completed"
    check = next(c for c in detail["checks"] if c.get("source") == "request")
    assert check["met"] is True and check["path"] == "jarvis-output/summary.pdf"
    # 0.5.1: the evidence names the parsed structure (was: "pdf file, N bytes"); content is reported separately
    assert "well-formed PDF" in check["evidence"] and "written during this task" in check["evidence"]
    assert check["format"]["valid"] is True and check["content"].startswith("not checked")


def test_a_file_that_existed_before_the_task_does_not_count_as_the_deliverable(tmp_path: Path) -> None:
    provider = Script(text("summary.pdf is ready."))
    env = V3(tmp_path, provider)
    old = env.settings.data_path("output") / "summary.pdf"
    old.write_bytes(b"%PDF-1.4 old file")
    reply = env.b.ok("Create the report and save it as jarvis-output/summary.pdf")
    verdict, detail = outcome(env, reply)
    assert verdict == "PARTIALLY_COMPLETED" or verdict == "FAILED"
    assert detail["checks"][0]["evidence"] == "file exists but was not written during this task"


def test_acceptance_criteria_declared_in_the_plan_are_checked_by_jarvis(tmp_path: Path) -> None:
    plan = {"steps": [{"title": "Write the list", "status": "done"}],
            "deliverables": [{"path": "jarvis-output/list.md", "format": "md"}],
            "acceptance": [{"type": "file_contains", "path": "jarvis-output/list.md", "text": "Statistik"}]}
    good = Script(call("update_plan", **plan),
                  call("generate_document", path="jarvis-output/list.md", format="md", title="List",
                       content="1. Statistik lernen"), text("Done."))
    env = V3(tmp_path / "a", good)
    env.scope("FILE_WRITE", "allow")
    reply = env.b.ok("make my study list")
    verdict, detail = outcome(env, reply)
    assert verdict == "COMPLETED" and detail["basis"] == "requirements checked"
    assert {c["type"] for c in detail["checks"]} == {"file", "file_contains"}

    bad = Script(call("update_plan", **plan),
                 call("generate_document", path="jarvis-output/list.md", format="md", title="List",
                      content="1. Datenbanken"), text("Done."))
    env2 = V3(tmp_path / "b", bad)
    env2.scope("FILE_WRITE", "allow")
    reply2 = env2.b.ok("make my study list")
    verdict2, detail2 = outcome(env2, reply2)
    assert verdict2 == "PARTIALLY_COMPLETED"
    assert any("expected text not found" in u for u in detail2["unfinished"])


def test_open_plan_steps_keep_a_tracked_plan_from_completing(tmp_path: Path) -> None:
    provider = Script(call("update_plan", steps=[{"title": "Read", "status": "done"},
                                                 {"title": "Write the summary", "status": "in_progress"}]),
                      call("read_document", path="uni/notes.txt"), text("All done."))
    env = V3(tmp_path, provider)
    (env.folder("uni") / "notes.txt").write_text("x", encoding="utf-8")
    reply = env.b.ok("read uni/notes.txt and write a summary")
    verdict, detail = outcome(env, reply)
    assert verdict == "PARTIALLY_COMPLETED"
    assert "plan step not done: Write the summary" in detail["unfinished"]


def test_explicit_offline_commands_are_checked_one_by_one(tmp_path: Path) -> None:
    env = V3(tmp_path)  # offline grammar provider
    reply = env.b.ok("add task: buy milk")
    verdict, detail = outcome(env, reply)
    assert verdict == "COMPLETED" and detail["checks"][0] == {"type": "command", "tool": "create_task", "met": True,
                                                              "source": "request", "evidence": "succeeded"}


def test_several_requested_steps_without_a_plan_cannot_be_completed(tmp_path: Path) -> None:
    provider = Script(call("create_task", title="Statistik"), text("Done with everything."))
    env = V3(tmp_path, provider)
    reply = env.b.ok("add a task Statistik, then email the summary to my professor")
    verdict, detail = outcome(env, reply)
    assert verdict == "UNKNOWN_OUTCOME"
    assert "several steps" in detail["reason"]


def test_an_unverifiable_desktop_effect_is_unknown_not_completed(tmp_path: Path) -> None:
    from app.desktop.mock import MockDesktop

    desktop = MockDesktop()
    provider = Script(call("launch_app", app="notepad"), call("type_text", text="hello"), text("Typed."))
    env = V3(tmp_path, provider, desktop=desktop)
    env.scope("DESKTOP_CONTROL", "ask")
    reply = env.b.ok("open notepad and type hello")
    for _ in range(3):
        pending = [a for a in reply.get("actions", []) if a["status"] == "pending_approval"]
        if not pending:
            break
        reply = {**reply, **env.b.decide(pending[0]["approval"]["id"]).json().get("continuation", {})}
    run = env.run(env.hub.runs.recent(None, 1)[0]["id"])
    assert run["outcome"] == "UNKNOWN_OUTCOME"
    assert "type_text" in run["outcome_detail"]["reason"]


def test_permission_off_blocks_the_objective(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="jarvis-output/a.txt", content="x"), text("I could not write it."))
    env = V3(tmp_path, provider)
    env.scope("FILE_WRITE", "off")
    reply = env.b.ok("write x to jarvis-output/a.txt")
    verdict, detail = outcome(env, reply)
    assert verdict == "BLOCKED" and "needs the owner" in detail["reason"]


def test_a_question_answered_without_changes_is_completed(tmp_path: Path) -> None:
    provider = Script(call("get_time", timezone="Asia/Tokyo"), text("It is 10:00 in Tokyo."))
    env = V3(tmp_path, provider)
    reply = env.b.ok("what time is it in Tokyo?")
    verdict, detail = outcome(env, reply)
    assert verdict == "COMPLETED" and detail["basis"] == "answer"
    assert "Outcome:" not in reply["reply"]  # no footer when the checked outcome is COMPLETED


def test_open_plan_steps_get_one_nudge_before_the_final_answer(tmp_path: Path) -> None:
    provider = Script(call("update_plan", steps=[{"title": "Read", "status": "in_progress"},
                                                 {"title": "Answer", "status": "pending"}]),
                      call("read_document", path="uni/notes.txt"),
                      text("Done."),                                    # wants to finish: plan still open
                      call("update_plan", steps=[{"title": "Read", "status": "done"},
                                                 {"title": "Answer", "status": "done"}]),
                      text("Done, both steps finished."))
    env = V3(tmp_path, provider)
    (env.folder("uni") / "notes.txt").write_text("x", encoding="utf-8")
    reply = env.b.ok("read uni/notes.txt and answer")
    assert "open steps" in provider.requests[3].system and reply["reply"].startswith("Done, both steps")
    assert outcome(env, reply)[0] == "COMPLETED"
