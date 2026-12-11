"""0.4 execution engine: approvals resume the run, plans and replans, loop protection, pause/resume, restart
recovery, budgets and the final report. Models are scripted (mocked AI responses); tools and the database are real.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from app.providers.base import ProviderRequest, ProviderResponse, ToolCall

from .v3helpers import V3, Script, call, calls, text


def _resume(env: V3, run_id: str, session_id: str | None = None):  # type: ignore[no-untyped-def]
    return env.post(f"/api/runs/{run_id}/resume", {"session_id": session_id or env.b.session_id})


def _told(request: ProviderRequest, tool: str) -> dict:
    """What the model was told about the last result of `tool` (as the provider adapter would send it)."""
    for trace in reversed(request.rounds):
        for result in trace.results:
            if result.name == tool:
                return result.for_model() | {"error_code": result.error_code}
    raise AssertionError(f"{tool} not in rounds")


def test_approval_stops_the_run_and_the_decision_resumes_it_with_the_real_result(tmp_path: Path) -> None:
    provider = Script(call("generate_document", path="jarvis-output/plan.md", format="md", title="Plan",
                           content="# Plan\n- step one\n"),
                      text("The plan is saved as jarvis-output/plan.md."))
    env = V3(tmp_path, provider)
    reply = env.b.ok("write my plan to a markdown file")
    assert reply["run_state"] == "awaiting_approval" and reply["awaiting_approval"] is True
    assert len(provider.requests) == 1  # the model is not asked again while the action waits
    approval = reply["actions"][0]["approval"]

    decided = env.b.decide(approval["id"]).json()
    assert decided["action"]["status"] == "ok"
    cont = decided["continuation"]
    assert cont["reply"].startswith("The plan is saved") and cont["run_state"] == "completed"
    told = _told(provider.requests[1], "generate_document")
    assert told["status"] == "ok" and told["output"]["path"] == "jarvis-output/plan.md"
    assert "Files: jarvis-output/plan.md" in cont["reply"]

    run = env.run(reply["run_id"])
    assert run["state"] == "completed" and run["report"]["artifacts"] == ["jarvis-output/plan.md"]
    assert run["report"]["actions"]["ok"] == 1 and run["report"]["approvals"]["approved"] == 1
    kinds = [e["kind"] for e in run["events"]]
    assert kinds.index("approval_requested") < kinds.index("approval_decided") < kinds.index("resumed")
    messages = env.b.get(f"/api/sessions/{env.b.session_id}/messages").json()["messages"]
    assert messages[-1]["content"] == cont["reply"]


def test_rejection_is_reported_to_the_model_and_the_objective_is_blocked(tmp_path: Path) -> None:
    provider = Script(call("generate_document", path="jarvis-output/x.md", format="md", title="X", content="x"),
                      text("Understood, nothing was written."))
    env = V3(tmp_path, provider)
    reply = env.b.ok("save the text as file x.md")
    decided = env.b.decide(reply["actions"][0]["approval"]["id"], "reject").json()
    told = _told(provider.requests[1], "generate_document")
    assert told["status"] == "denied" and told["error_code"] == "rejected_by_owner"
    # 0.5 (AUDIT-001): 0.4 called this run "completed"; the requested file was never written -> BLOCKED
    assert decided["continuation"]["run_state"] == "failed"
    assert env.run(reply["run_id"])["outcome"] == "BLOCKED"
    assert not (env.settings.data_path("output") / "x.md").exists()


def test_plan_is_recorded_and_revised_after_a_failure(tmp_path: Path) -> None:
    env = V3(tmp_path)
    env.folder("uni", access="read")
    provider = Script(
        call("update_plan", steps=[{"title": "Read the syllabus", "status": "in_progress"},
                                   {"title": "Summarize it"}]),
        call("read_document", path="uni/syllabus.pdf"),
        call("update_plan", steps=[{"title": "Read the syllabus", "status": "failed"},
                                   {"title": "List the folder instead", "status": "in_progress"}],
             reason="file not found"),
        call("list_folder", path="uni"),
        text("The syllabus does not exist; the folder is empty."),
    )
    env.app.state.services.providers._override = provider
    reply = env.b.ok("summarize uni/syllabus.pdf")
    # 0.5 (AUDIT-001): the objective (a summary) was not achieved even though list_folder succeeded; the run
    # ends 'failed' with outcome PARTIALLY_COMPLETED (0.4 reported 'completed').
    assert reply["run_state"] == "failed" and reply["reply"].startswith("The syllabus does not exist")
    run = env.run(reply["run_id"])
    model_plan = run["plan"]["model_plan"]
    assert model_plan["version"] == 2 and model_plan["reason"] == "file not found"
    assert [e for e in run["events"] if e["kind"] == "replan"]
    assert "Task execution" in provider.requests[0].system  # engine rules for real models
    assert run["report"]["actions"]["failed"] == 1 and run["report"]["replans"] == 1
    assert run["outcome"] == "PARTIALLY_COMPLETED"
    assert any("read_document failed" in u for u in run["outcome_detail"]["unfinished"])


def test_a_failed_call_is_not_executed_again_with_the_same_arguments(tmp_path: Path) -> None:
    env = V3(tmp_path)
    env.folder("uni", access="read")
    same = call("read_document", path="uni/missing.pdf")
    provider = Script(same, same, text("I could not find the file."))
    env.app.state.services.providers._override = provider
    reply = env.b.ok("read the document uni/missing.pdf")
    assert [(a["status"], a["error_code"]) for a in reply["actions"]][1] == ("denied", "repeated_failed_call")
    # 0.5 (AUDIT-001): nothing succeeded -> FAILED, stated after the model's own words
    assert reply["reply"].startswith("I could not find the file.") and "Outcome: not achieved." in reply["reply"]
    assert env.run(reply["run_id"])["outcome"] == "FAILED"
    assert "every call failed" in provider.requests[2].system  # the replan note


def test_identical_mutating_call_is_never_executed_twice(tmp_path: Path) -> None:
    provider = Script(call("create_task", title="Pay rent"), call("create_task", title="Pay rent"), text("Done."))
    env = V3(tmp_path, provider)
    reply = env.b.ok("add a task to pay rent")
    assert [a["status"] for a in reply["actions"]] == ["ok", "denied"]
    assert reply["actions"][1]["error_code"] == "repeated_call"
    assert env.b.get("/api/tasks").json()["count"] == 1


def test_owner_pause_stops_between_steps_and_resume_continues(tmp_path: Path) -> None:
    env = V3(tmp_path)

    class Pausing(Script):
        async def complete(self, request: ProviderRequest) -> ProviderResponse:
            if len(self.requests) == 1:  # while the 2nd model call runs, the owner presses Pause
                run_id = env.hub.runs.recent(None, 1)[0]["id"]
                env.post(f"/api/runs/{run_id}/pause", {})
            return await super().complete(request)

    provider = Pausing(call("create_task", title="One"), call("create_task", title="Two"), text("Both created."))
    env.app.state.services.providers._override = provider
    reply = env.b.ok("create two tasks")
    assert reply["paused"] == "paused_by_owner" and reply["run_state"] == "paused"
    assert env.b.get("/api/tasks").json()["count"] == 2  # the step in progress finished; nothing started after
    resumed = _resume(env, reply["run_id"]).json()
    assert resumed["run_state"] == "completed" and resumed["reply"] == "Both created."
    assert env.b.get("/api/tasks").json()["count"] == 2


def test_expired_approval_is_reported_when_the_run_is_resumed(tmp_path: Path) -> None:
    provider = Script(call("generate_document", path="jarvis-output/late.md", format="md", title="L", content="l"),
                      text("The approval expired; nothing was written."))
    env = V3(tmp_path, provider)
    reply = env.b.ok("save the text as file late.md")
    assert _resume(env, reply["run_id"]).status_code == 409  # still pending
    env.clock.advance(env.settings.approval_ttl_s + 1)
    resumed = _resume(env, reply["run_id"]).json()
    # 0.5 (AUDIT-001): nothing was written because the approval expired -> BLOCKED, not "completed"
    assert resumed["run_state"] == "failed" and env.run(reply["run_id"])["outcome"] == "BLOCKED"
    told = _told(provider.requests[1], "generate_document")
    assert told["status"] == "denied" and told["error_code"] == "approval_expired"


def test_decide_all_continues_the_run_once_with_all_results(tmp_path: Path) -> None:
    provider = Script(calls(("generate_document", {"path": "jarvis-output/a.md", "format": "md", "title": "A",
                                                   "content": "a"}),
                            ("generate_document", {"path": "jarvis-output/b.md", "format": "md", "title": "B",
                                                   "content": "b"})),
                      text("Both files written."))
    env = V3(tmp_path, provider)
    reply = env.b.ok("create the markdown files a.md and b.md")
    assert [a["status"] for a in reply["actions"]] == ["pending_approval", "pending_approval"]
    body = env.post(f"/api/runs/{reply['run_id']}/decide-all",
                    {"session_id": env.b.session_id, "decision": "approve"}).json()
    assert body["continuation"]["reply"].startswith("Both files written.") and body["state"] == "completed"
    assert len(provider.requests) == 2
    assert sorted(env.run(reply["run_id"])["report"]["artifacts"]) == ["jarvis-output/a.md", "jarvis-output/b.md"]


def test_whole_run_budget_stops_the_run_with_a_report(tmp_path: Path) -> None:
    zones = ["UTC", "Asia/Tokyo", "Asia/Riyadh", "Europe/Berlin", "Europe/London"]
    provider = Script(*[call("get_time", timezone=z) for z in zones])
    env = V3(tmp_path, provider, run_max_provider_calls=3)
    reply = env.b.ok("time everywhere")
    assert reply["error_code"] == "run_limit_reached" and reply["run_state"] == "failed"
    assert len(provider.requests) == 3
    report = env.run(reply["run_id"])["report"]
    assert report["actions"]["ok"] == 3 and report["state"] == "failed"


class _Crash(BaseException):
    """Simulates the process dying (not an Exception, so nothing inside JARVIS can catch it)."""


def test_restart_recovery_resumes_an_interrupted_run_without_repeating_steps(tmp_path: Path) -> None:
    provider_a = Script(call("create_task", title="Before the crash"), call("get_time", timezone="UTC"))
    env_a = V3(tmp_path, provider_a)
    registry = env_a.app.state.services.registry
    spec = registry.get("get_time")

    def die(ctx, args):  # type: ignore[no-untyped-def]
        raise _Crash()

    registry._tools["get_time"] = replace(spec, handler=die)
    with pytest.raises(BaseException):  # noqa: B017 - the "process" dies; Starlette may wrap the exception
        env_a.b.ok("prepare my day")
    run_id = env_a.hub.runs.recent(None, 1)[0]["id"]
    row = env_a.hub.runs.row(run_id)
    assert row["state"] == "executing" and '"in_flight": [{' in row["engine_json"]

    # --- restart: a new application instance on the same database
    provider_b = Script(text("Your task is there; the time check was interrupted."))
    env_b = V3(tmp_path, provider_b)
    run = env_b.run(run_id)
    assert run["state"] == "paused" and run["paused_reason"] == "interrupted" and run["resumable"] is True
    resumed = _resume(env_b, run_id, row["session_id"])
    assert resumed.status_code == 200, resumed.text
    request = provider_b.requests[0]
    assert [r.results[0].status for r in request.rounds] == ["ok", "error"]
    # 0.5 (AUDIT-004): get_time is a database-transactional tool; its operation record shows it started but
    # never committed, so it is known NOT to have happened (0.4 could only say "unknown outcome").
    assert request.rounds[1].results[0].error_code == "not_executed_interrupted"
    assert "application was restarted" in request.system
    assert env_b.b.get("/api/tasks").json()["count"] == 1  # the completed step was not repeated
    # 0.5 (AUDIT-001): one of two attempted steps never ran -> partially completed, not 'completed'
    assert resumed.json()["run_state"] == "failed"
    assert env_b.run(run_id)["outcome"] == "PARTIALLY_COMPLETED"


def test_runs_without_engine_state_still_fail_after_a_restart(tmp_path: Path) -> None:
    env = V3(tmp_path)
    runs = env.hub.runs
    runs.create("run_00000000000000aa", session_id=None, request_id="r", goal="old")
    runs.transition("run_00000000000000aa", "planning")
    env2 = V3(tmp_path)
    assert env2.hub.runs.state("run_00000000000000aa") == "failed"


def test_resume_is_refused_for_other_sessions_and_finished_runs(tmp_path: Path) -> None:
    provider = Script(text("hello"))
    env = V3(tmp_path, provider)
    reply = env.b.ok("hi")
    assert _resume(env, reply["run_id"]).status_code == 409  # completed
    assert _resume(env, reply["run_id"], "s" * 20).status_code == 404
    assert env.post("/api/runs/run_xyz/resume", {"session_id": env.b.session_id}).status_code == 404


def test_fake_provider_approvals_settle_without_a_model_continuation(tmp_path: Path) -> None:
    env = V3(tmp_path)
    env.b.ok("note: keep me")
    reply = env.b.ok("delete note 1")
    decided = env.b.decide(reply["actions"][0]["approval"]["id"]).json()
    assert "continuation" not in decided and decided["run_state"] == "completed"
    assert env.run(reply["run_id"])["report"]["actions"]["ok"] == 1


def test_engine_state_round_trips_provider_metadata(tmp_path: Path) -> None:
    """Gemini thought signatures (call meta) must survive the checkpoint unchanged."""
    from app.engine import EngineState, LoopState, round_from, round_to
    from app.providers.base import ChatMessage, RoundTrace, ToolResult

    trace = RoundTrace(calls=(ToolCall("c1", "get_time", {"timezone": "UTC"}, meta={"thought_signature": "sig=="}),),
                       results=(ToolResult("c1", "get_time", {"timezone": "UTC"}, "ok", {"iso": "x"}),),
                       text="thinking", meta={"output": [{"type": "reasoning", "id": "r1"}]})
    assert round_from(round_to(trace)) == trace
    state = EngineState(session_id="s", request_id="r", user_message="u", lang="ar", reply_language=None,
                        idempotency_key=None, subtasks=[["personal_assistant", "u"]])
    state.loop = LoopState(agent="personal_assistant", task="u", history=[ChatMessage("user", "مرحبا")],
                           rounds=[trace])
    import json

    again = EngineState.from_json(json.loads(json.dumps(state.to_json())))
    assert again.loop is not None and again.loop.rounds == [trace] and again.loop.history[0].content == "مرحبا"
    _ = timedelta


def test_artifact_download_is_an_attachment_and_respects_folder_authorization(tmp_path: Path) -> None:
    env = V3(tmp_path)
    docs = env.folder("docs", access="read")
    (docs / "report.html").write_text("<script>alert(1)</script>", encoding="utf-8")
    (docs / ".env").write_text("JARVIS_GEMINI_API_KEY=abc", encoding="utf-8")
    ok = env.b.get("/api/files/download?path=docs/report.html")
    assert ok.status_code == 200 and ok.content.startswith(b"<script>")
    assert ok.headers["content-type"] == "application/octet-stream"
    assert ok.headers["content-disposition"].startswith("attachment;")
    assert ok.headers["x-content-type-options"] == "nosniff"
    assert env.b.get("/api/files/download?path=docs/.env").status_code in (403, 404, 422)
    assert env.b.get("/api/files/download?path=docs/../../etc/passwd").status_code in (400, 403, 404, 422)
    assert env.b.get("/api/files/download?path=other/x.txt").status_code in (403, 404, 422)
