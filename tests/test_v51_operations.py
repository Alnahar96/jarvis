"""0.5.1 findings 1 and 3: operation-level completion matching and resource-bound crash protection.

Finding 1: a successful call must settle only an earlier failure of the SAME operation (same tool + same affected
resources or normalized arguments, later in time); an earlier success never settles a later uncertain operation.
Finding 3: an uncertain effect is bound to the resources it may have changed, so the model cannot repeat it by
changing arguments or switching to an equivalent tool without reconciliation or a fresh approval.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.opident import PATH_ARGS, WRITES, file_key, identify, settles
from app.outcome import Assessor
from app.util import iso
from tests.v3helpers import V3, Script, call, calls, text


def outcome(env: V3, run_id: str) -> tuple[str, dict]:
    run = env.run(run_id)
    return run["outcome"], run["outcome_detail"]


def assess_again(env: V3, run_id: str) -> tuple[str, dict]:
    """Assess a run's outcome now (after the test changed the journal)."""
    orchestrator = env.app.state.services.orchestrator
    return orchestrator._assess(run_id, None, cancelled=False)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def uncertain_op(env: V3, *, tool: str, args: dict, run_id: str | None = None, outcome: str = "unknown",
                 op_id: str = "op_crashed_1", effect: dict | None = None) -> str:
    """An operation exactly as a crash leaves it after startup recovery: interrupted, outcome uncertain, with a
    logged side effect whose real state cannot be determined (an operation without any logged effect is known
    NOT to have happened - the effect gate logs the intent first - and is reconciled as not done)."""
    hub = env.hub
    spec = env.app.state.services.registry.get(tool)
    ident = identify(tool, args, spec=spec, guard=hub.guard)
    hub.journal.start(op_id, run_id=run_id, tool=tool, signature=None, mutating=True, identity=ident)
    if effect is None and isinstance(args.get("path"), str) and tool != "organize_folder":
        # the target was being replaced; what is there now matches neither the old nor the new content
        target = hub.guard.resolve(args["path"], must_exist=False)
        effect = {"kind": "file_write", "status": "intent",
                  "intent": {"virtual": target.virtual, "path": str(target.path), "atomic": True, "tmp": None,
                             "sha256": _sha(b"never written"), "previous_sha256": _sha(b"previous")}}
    elif effect is None:  # a batch: one move finished before the crash, the rest is unknown
        folder = hub.guard.resolve(args["path"], must_exist=False)
        effect = {"kind": "file_move", "status": "done",
                  "intent": {"virtual": f"{folder.virtual}/PDF/a.pdf", "src": str(folder.path / "a.pdf"),
                             "dst": str(folder.path / "PDF" / "a.pdf"), "sha256": None, "previous_sha256": None}}
    hub.journal.effect(op_id, effect["kind"], effect["intent"], effect.get("status", "intent"))
    with hub.db.transaction() as conn:
        conn.execute("UPDATE operations SET status = 'interrupted', outcome = ?, finished_at = ? WHERE op_id = ?",
                     (outcome, iso(hub.journal.clock()), op_id))
    return op_id


def op_row(env: V3, op_id: str) -> dict:
    with env.hub.db.read() as conn:
        return dict(conn.execute("SELECT * FROM operations WHERE op_id = ?", (op_id,)).fetchone())


# ====================================================================== finding 1: outcome matching
def test_success_on_file_b_never_settles_a_failure_on_file_a(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="work/a.txt", content="new"),   # fails: a.txt exists
                      call("write_text_file", path="work/b.txt", content="b"),     # succeeds, other file
                      text("Both files are written."))
    env = V3(tmp_path, provider)
    (env.folder("work") / "a.txt").write_text("old", encoding="utf-8")
    env.scope("FILE_WRITE", "allow")
    reply = env.b.ok("write the files in work")
    assert [a["status"] for a in reply["actions"]] == ["error", "ok"]
    verdict, detail = outcome(env, reply["run_id"])
    # 0.5.0: COMPLETED - the later write_text_file success "resolved" the failure on another file
    assert verdict == "PARTIALLY_COMPLETED", detail
    assert detail["failures"] == [{"tool": "write_text_file", "error": "target_exists"}]


def test_a_later_retry_of_the_same_operation_settles_the_failure(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="work/a.txt", content="new"),                  # target exists
                      call("write_text_file", path="work\\a.txt", content="new", overwrite=True),  # same file
                      text("Replaced."))
    env = V3(tmp_path, provider)
    (env.folder("work") / "a.txt").write_text("old", encoding="utf-8")
    env.scope("FILE_WRITE", "allow")
    reply = env.b.ok("replace work/a.txt")
    approval = next(a for a in reply["actions"] if a["status"] == "pending_approval")["approval"]
    env.b.decide(approval["id"])
    verdict, detail = outcome(env, reply["run_id"])
    assert (env.home / "work" / "a.txt").read_text(encoding="utf-8") == "new"
    assert detail["failures"] == [] and verdict == "COMPLETED", detail


def test_chronology_an_earlier_success_does_not_settle_a_later_failure(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="work/n.txt", content="one"),    # ok
                      call("write_text_file", path="work/n.txt", content="two"),    # fails: now it exists
                      text("Written twice."))
    env = V3(tmp_path, provider)
    env.folder("work")
    env.scope("FILE_WRITE", "allow")
    reply = env.b.ok("write work/n.txt twice")
    assert [a["status"] for a in reply["actions"]] == ["ok", "error"]
    verdict, detail = outcome(env, reply["run_id"])
    assert verdict == "PARTIALLY_COMPLETED" and detail["failures"][0]["error"] == "target_exists"


def test_settles_compares_identity_not_tool_names() -> None:
    a = identify("write_text_file", {"path": "work/a.txt", "content": "x"}).event_detail()
    a_again = identify("write_text_file", {"path": "work/./a.txt", "content": "y", "overwrite": True}).event_detail()
    b = identify("write_text_file", {"path": "work/b.txt", "content": "x"}).event_detail()
    failed = {"tool": "write_text_file", **a}
    assert settles(failed, {"tool": "write_text_file", **a_again})          # same file, corrected parameters
    assert not settles(failed, {"tool": "write_text_file", **b})            # other file
    assert not settles(failed, {"tool": "copy_file", **a})                  # other tool
    assert not settles({"tool": "write_text_file"}, {"tool": "write_text_file", **a})  # no identity: never
    typed = identify("type_text", {"text": "hello"}).event_detail()
    other = identify("type_text", {"text": "goodbye"}).event_detail()
    assert not settles({"tool": "type_text", **typed}, {"tool": "type_text", **other})  # input is the operation


def test_grammar_command_is_met_only_by_its_own_operation(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="work/other.txt", content="x"), text("ok"))
    env = V3(tmp_path, provider)
    env.folder("work")
    env.scope("FILE_WRITE", "allow")
    reply = env.b.ok("write something")
    row = env.hub.runs.row(reply["run_id"])
    events = env.run(reply["run_id"])["events"]
    env.hub.extras.setdefault("registry", env.app.state.services.registry)
    assessor = Assessor(env.hub)
    verdict, detail = assessor.assess(row, events, None, cancelled=False, error_code=None, reply="ok",
                                      grammar_calls=[("write_text_file", {"path": "work/wanted.txt", "content": "x"})])
    command = next(c for c in detail["checks"] if c["type"] == "command")
    assert command["met"] is False and verdict != "COMPLETED"  # 0.5.0: met (same tool name)


def test_an_earlier_success_never_settles_a_later_uncertain_operation(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="work/a.txt", content="x"), text("Written."))
    env = V3(tmp_path, provider)
    env.folder("work")
    env.scope("FILE_WRITE", "allow")
    reply = env.b.ok("write work/a.txt")
    assert outcome(env, reply["run_id"])[0] == "COMPLETED"
    # later in the same run, an operation on the same file became uncertain (e.g. an unconfirmed stop)
    uncertain_op(env, tool="write_text_file", args={"path": "work/a.txt", "content": "y", "overwrite": True},
                 run_id=reply["run_id"])
    verdict, detail = assess_again(env, reply["run_id"])
    # 0.5.0: the earlier success of the same tool counted as "resolved"
    assert verdict == "UNKNOWN_OUTCOME" and detail["uncertain"] == ["write_text_file"], detail


def test_a_later_success_on_another_file_does_not_settle_an_uncertain_operation(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="work/b.txt", content="x"), text("Written."))
    env = V3(tmp_path, provider)
    env.folder("work")
    env.scope("FILE_WRITE", "allow")
    reply = env.b.ok("write work/b.txt")
    with env.hub.db.transaction() as conn:  # the uncertain operation on a.txt happened earlier in this run
        conn.execute("UPDATE operations SET started_at = '2026-01-01T00:00:00Z' WHERE run_id = ?", (reply["run_id"],))
    uncertain_op(env, tool="write_text_file", args={"path": "work/a.txt", "content": "y"}, run_id=reply["run_id"])
    assert assess_again(env, reply["run_id"])[0] == "UNKNOWN_OUTCOME"


# ====================================================================== finding 3: resource-bound protection
def test_an_equivalent_change_with_another_tool_needs_a_fresh_approval(tmp_path: Path) -> None:
    provider = Script(call("copy_file", source="work/src.txt", target="work/a.txt", overwrite=True),
                      text("Copied."))
    env = V3(tmp_path, provider)
    work = env.folder("work")
    (work / "src.txt").write_text("source", encoding="utf-8")
    (work / "a.txt").write_text("half", encoding="utf-8")
    env.scope("FILE_WRITE", "allow")
    op = uncertain_op(env, tool="write_text_file", args={"path": "work/a.txt", "content": "x", "overwrite": True})
    reply = env.b.ok("put the source text into work/a.txt")
    action = reply["actions"][0]
    # 0.5.0 only guarded the exact same call (signature): copy_file ran directly
    assert action["status"] == "pending_approval" and action["approval"]["reason"] == "uncertain_resource"
    assert action["approval"]["summary"].startswith("Changes something an interrupted action may already have")
    assert (work / "a.txt").read_text(encoding="utf-8") == "half"  # nothing happened without the owner
    assert op_row(env, op)["resolved_by"] is None


def test_the_same_operation_with_other_argument_spelling_is_a_repeat(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="Work\\a.txt", content="x", overwrite=True), text("Done."))
    env = V3(tmp_path, provider)
    env.folder("work")
    env.scope("FILE_WRITE", "allow")
    uncertain_op(env, tool="write_text_file", args={"path": "work/a.txt", "content": "x", "overwrite": True})
    reply = env.b.ok("write work/a.txt")
    action = reply["actions"][0]
    assert action["status"] == "pending_approval" and action["approval"]["reason"] == "uncertain_repeat"


def test_a_folder_level_uncertainty_covers_files_inside_it_and_nothing_else(tmp_path: Path) -> None:
    provider = Script(calls(("write_text_file", {"path": "inbox/Text/new.txt", "content": "x"}),
                            ("write_text_file", {"path": "other/new.txt", "content": "x"})),
                      text("Done."))
    env = V3(tmp_path, provider)
    env.folder("inbox")
    env.folder("other")
    env.scope("FILE_WRITE", "allow")
    uncertain_op(env, tool="organize_folder", args={"path": "inbox", "strategy": "by_type"}, outcome="partial")
    reply = env.b.ok("write two files")
    assert [a["status"] for a in reply["actions"]] == ["pending_approval", "ok"]  # inside / outside the folder
    assert reply["actions"][0]["approval"]["reason"] == "uncertain_resource"
    assert (env.home / "other" / "new.txt").exists() and not (env.home / "inbox" / "Text" / "new.txt").exists()


def test_uncertainty_from_another_run_binds_too(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="work/a.txt", content="x", overwrite=True), text("Done."))
    env = V3(tmp_path, provider)
    env.folder("work")
    env.scope("FILE_WRITE", "allow")
    uncertain_op(env, tool="write_text_file", args={"path": "work/a.txt", "content": "x"}, run_id="run_from_before")
    reply = env.b.ok("write work/a.txt")  # a NEW task touching the same file
    assert reply["actions"][0]["status"] == "pending_approval"


def test_explicit_reconciliation_settles_what_can_now_be_checked(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="work/a.txt", content="again", overwrite=True), text("Done."))
    env = V3(tmp_path, provider)
    work = env.folder("work")
    target = work / "a.txt"
    target.write_text("final content", encoding="utf-8")
    env.scope("FILE_WRITE", "allow")
    # the logged intent says: the write would produce exactly the bytes that are on disk now -> it happened
    resolved = env.hub.guard.resolve("work/a.txt", must_exist=False)
    intent = {"virtual": "work/a.txt", "path": str(resolved.path), "atomic": True, "tmp": None,
              "sha256": hashlib.sha256(b"final content").hexdigest(), "previous_sha256": None}
    op = uncertain_op(env, tool="write_text_file", args={"path": "work/a.txt", "content": "final content"},
                      effect={"kind": "file_write", "intent": intent, "status": "unknown"})
    reply = env.b.ok("write work/a.txt")
    assert op_row(env, op)["resolved_by"] == "reconciled" and op_row(env, op)["outcome"] == "done"
    action = reply["actions"][0]  # normal policy again (an overwrite asks): no "may already have happened" card
    assert action["status"] != "pending_approval" or not action["approval"]["reason"].startswith("uncertain_")


def test_a_fresh_approval_settles_only_what_the_owner_was_shown(tmp_path: Path) -> None:
    provider = Script(call("write_text_file", path="work/a.txt", content="x", overwrite=True), text("Done."))
    env = V3(tmp_path, provider)
    env.folder("work")
    env.scope("FILE_WRITE", "allow")
    first = uncertain_op(env, tool="write_text_file", args={"path": "work/a.txt", "content": "x"})
    reply = env.b.ok("write work/a.txt")
    approval = reply["actions"][0]["approval"]
    # a second uncertainty on the same file arises AFTER the owner was asked
    second = uncertain_op(env, tool="write_text_file", args={"path": "work/a.txt", "content": "z"}, op_id="op_late")
    with env.hub.db.transaction() as conn:
        conn.execute("UPDATE operations SET finished_at = '2099-01-01T00:00:00Z' WHERE op_id = ?", (second,))
    env.b.decide(approval["id"])
    assert op_row(env, first)["resolved_by"] == f"op_ap_{approval['id']}"
    assert op_row(env, second)["resolved_by"] is None


def test_every_changing_file_tool_declares_which_arguments_it_changes() -> None:
    from app.tools import build_default_registry

    registry = build_default_registry()
    missing = [s.name for s in registry._tools.values()
               if s.mutating and any(a in PATH_ARGS for a in s.args_model.model_fields) and s.name not in WRITES]
    assert missing == []


def test_identity_normalizes_paths_and_urls(tmp_path: Path) -> None:
    env = V3(tmp_path)
    env.folder("work")
    guard = env.hub.guard
    assert file_key("work/a.txt", guard) == file_key("work//a.txt", guard) == file_key("work\\a.txt", guard) \
        == file_key("Work/a.txt/", guard)
    a = identify("fetch_page", {"url": "HTTPS://Example.org:443/x#part"})
    b = identify("fetch_page", {"url": "https://example.org/x"})
    assert a.key == b.key
    assert json.loads(json.dumps(a.event_detail()))["rk"]  # digests only, never paths or URLs in events
    assert "example" not in json.dumps(a.event_detail())


def _legacy_row(env: V3, *, tool: str, approval_id: str | None, effect: dict) -> str:
    """An uncertain operation recorded by 0.5.0 (no stored identity/resources) after an upgrade."""
    hub = env.hub
    hub.journal.start("op_050", run_id=None, tool=tool, signature=None, mutating=True, approval_id=approval_id)
    hub.journal.effect("op_050", effect["kind"], effect["intent"], effect["status"])
    with hub.db.transaction() as conn:
        conn.execute("UPDATE operations SET status = 'interrupted', outcome = 'unknown', finished_at = ?"
                     " WHERE op_id = 'op_050'", (iso(hub.journal.clock()),))
    assert op_row(env, "op_050")["resources_json"] is None
    return "op_050"


def test_an_operation_recorded_by_050_is_bound_through_its_effect_log(tmp_path: Path) -> None:
    """Measured on the 0.5.0 code: move_file ran directly and moved the uncertain file."""
    provider = Script(call("move_file", source="work/a.txt", target="work/archive/a.txt"), text("Moved."))
    env = V3(tmp_path, provider)
    work = env.folder("work")
    (work / "a.txt").write_text("half", encoding="utf-8")
    (work / "archive").mkdir()
    env.scope("FILE_WRITE", "allow")
    target = env.hub.guard.resolve("work/a.txt", must_exist=False)
    _legacy_row(env, tool="write_text_file", approval_id=None, effect={
        "kind": "file_write", "status": "intent",
        "intent": {"virtual": "work/a.txt", "path": str(target.path), "atomic": True, "tmp": None,
                   "sha256": _sha(b"never"), "previous_sha256": _sha(b"previous")}})
    reply = env.b.ok("move work/a.txt into work/archive")
    action = reply["actions"][0]
    assert action["status"] == "pending_approval" and action["approval"]["reason"] == "uncertain_resource"
    assert not (work / "archive" / "a.txt").exists()


def test_an_approved_050_operation_is_bound_through_its_approval_arguments(tmp_path: Path) -> None:
    provider = Script(call("organize_folder", path="inbox", strategy="by_type"),
                      call("write_text_file", path="inbox/Text/new.txt", content="x"), text("Done."))
    env = V3(tmp_path, provider)
    inbox = env.folder("inbox")
    (inbox / "a.pdf").write_bytes(b"%PDF-1.4 x")
    env.scope("FILE_WRITE", "allow")
    first = env.b.ok("organize my inbox folder")
    approval = first["actions"][0]["approval"]["id"]  # organize asks; 0.5.0 executed it and crashed mid-batch
    folder = env.hub.guard.resolve("inbox", must_exist=False)
    _legacy_row(env, tool="organize_folder", approval_id=approval, effect={
        "kind": "file_move", "status": "done",
        "intent": {"virtual": "inbox/PDF/a.pdf", "src": str(folder.path / "x.pdf"),
                   "dst": str(folder.path / "PDF" / "x.pdf"), "sha256": None, "previous_sha256": None}})
    reply = env.b.ok("write inbox/Text/new.txt", )
    action = reply["actions"][-1]
    assert action["tool"] == "write_text_file" and action["status"] == "pending_approval"
    assert action["approval"]["reason"] == "uncertain_resource"  # the folder came from the approval's arguments


def test_diagnostics_count_unsettled_operations_without_paths(tmp_path: Path) -> None:
    from app.diagnose import export, problems

    env = V3(tmp_path)
    env.folder("geheim")
    uncertain_op(env, tool="write_text_file", args={"path": "geheim/plan.txt", "content": "x"})
    path, report = export(env.settings, out_dir=tmp_path / "out")
    assert report["database"]["uncertain_open"] == {"write_text_file": 1}
    assert any("still unsettled" in p for p in problems(report))
    import zipfile

    with zipfile.ZipFile(path) as z:
        blob = b"".join(z.read(n) for n in z.namelist())
    assert b"geheim" not in blob and b"plan.txt" not in blob


def test_a_050_database_upgrades_to_v7_and_keeps_every_operation(tmp_path: Path, monkeypatch) -> None:
    """Database compatibility: a schema-v6 (0.5.0) database with operations and approvals migrates in place.
    (Also verified once with a database written by the real 0.5.0 code: rows kept, quick_check ok.)"""
    import app.db as dbm

    path = tmp_path / "jarvis.db"
    monkeypatch.setattr(dbm, "SCHEMA_VERSION", 6)  # released migrations are never edited: v1..v6 = 0.5.0
    old = dbm.Database(path)
    old.migrate()
    with old.transaction() as conn:
        conn.execute("INSERT INTO sessions (id, created_at) VALUES ('s1', '2026-12-10T00:00:00Z')")
        conn.execute("INSERT INTO pending_actions (id, session_id, request_id, tool, args_json, args_hash, summary,"
                     " status, created_at, expires_at) VALUES ('apr_1', 's1', 'r1', 'organize_folder',"
                     " '{\"path\": \"inbox\"}', 'h', 'Organize inbox', 'approved', '2026-12-10T00:00:00Z',"
                     " '2026-12-10T01:00:00Z')")
        conn.execute("INSERT INTO operations (op_id, approval_id, tool, mutating, status, outcome, started_at)"
                     " VALUES ('op_ap_apr_1', 'apr_1', 'organize_folder', 1, 'interrupted', 'partial',"
                     " '2026-12-10T00:00:00Z')")
    with old.read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
    monkeypatch.undo()
    new = dbm.Database(path)
    new.migrate()
    with new.read() as conn:
        # 0.7.0: later migrations follow (v8 = 0.7.0); this test still covers the v6 -> v7 step
        assert conn.execute("PRAGMA user_version").fetchone()[0] == dbm.SCHEMA_VERSION >= 7
        op = dict(conn.execute("SELECT * FROM operations").fetchone())
        approval = dict(conn.execute("SELECT * FROM pending_actions").fetchone())
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    assert (op["op_id"], op["outcome"], op["identity"], op["resources_json"], op["resolved_by"]) == \
        ("op_ap_apr_1", "partial", None, None, None)
    assert approval["summary"] == "Organize inbox" and approval["reason"] is None
