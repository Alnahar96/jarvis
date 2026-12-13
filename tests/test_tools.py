"""Tool schemas, timezone conversion, persistence helpers, executor idempotency and retry rules."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.db import Database
from app.policy import Permission
from app.tools import ToolArgs, ToolContext, ToolError, ToolRegistry, ToolSpec, TransientToolError
from app.tools import build_default_registry
from app.tools.executor import execute_tool
from app.tools.notes import NoteIdArgs, SaveNoteArgs
from app.tools.tasks import CreateTaskArgs, TaskIdArgs
from app.tools.time_tool import GetTimeArgs, get_time

from .conftest import FakeClock, make_settings


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "t.db")
    database.migrate()
    return database


@pytest.fixture
def cfg(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


def run(db: Database, cfg: Settings, name: str, raw: dict, clock=None, key=None, session_id=None):
    spec = build_default_registry().get(name)
    assert spec is not None
    args = spec.args_model.model_validate(raw)
    return execute_tool(db, spec, args, settings=cfg, clock=clock or FakeClock(), session_id=session_id,
                        idempotency_key=key)


# ------------------------------------------------------------------ schemas
V4_TOOLS = ["update_plan", "read_menu", "open_menu", "list_dialogs", "reveal_in_explorer"]
V6_TOOLS = ["list_monitors", "compare_screenshots"]
V7_TOOLS = ["list_integrations", "integration_read", "integration_write",  # 0.7.0 additions (explicit)
            "list_external_tools", "external_tool", "list_workflows", "workflow_status", "create_workflow",
            "start_workflow", "cancel_workflow_run", "close_window", "desktop_sequence", "edit_document"]
V3_TOOLS = [
    "analyze_errors", "analyze_project", "analyze_screenshot", "apply_code_change", "ask_documents", "browser_click",
    "browser_fill", "browser_open", "browser_read", "browser_submit", "capture_screen", "compare_documents",
    "compare_versions", "copy_file", "copy_to_clipboard", "create_folder", "create_project_report", "create_report",
    "create_research_report", "create_zip", "documentation_gaps", "download_file", "explain_code", "extract_archive",
    "extract_info", "extract_tables", "fetch_page", "file_info", "find_code_issues", "find_duplicates", "focus_window",
    "generate_document", "git_diff", "git_log", "git_status", "index_folder", "inspect_archive", "install_dependencies",
    "invoke_control", "launch_app", "list_apps", "list_authorized_folders", "list_folder", "list_windows",
    "locate_on_screen", "mouse_click", "move_file", "open_path", "organize_folder", "press_keys",
    "propose_code_change", "propose_organization", "read_clipboard", "read_document", "rename_file",
    "research_topic", "run_tests", "running_apps", "search_files", "set_control_text", "set_volume", "study_material",
    "summarize_document", "system_status", "trash_files", "type_text", "undo_file_batch", "web_search",
    "window_elements", "window_state", "write_text_file",
]


def test_registry_contains_exactly_the_expected_tools() -> None:
    assert build_default_registry().names() == sorted([
        "get_time", "create_task", "list_tasks", "complete_task",
        "save_note", "list_notes", "delete_note", "clear_history",
        "search_memory", "list_memories", "save_memory", "forget_memory", *V3_TOOLS, *V4_TOOLS, *V6_TOOLS,
        *V7_TOOLS,
    ])
    # no dangerous capabilities were added
    assert not {"run_shell", "read_file", "write_file", "fetch_url", "send_email"} & set(build_default_registry().names())


def test_registry_exports_json_schemas_for_providers() -> None:
    schemas = {s["name"]: s for s in build_default_registry().schemas()}
    assert schemas["create_task"]["input_schema"]["properties"]["title"]["maxLength"] == 200
    assert schemas["create_task"]["input_schema"]["additionalProperties"] is False


@pytest.mark.parametrize(
    ("model", "raw"),
    [
        (CreateTaskArgs, {"title": ""}),
        (CreateTaskArgs, {"title": "   "}),
        (CreateTaskArgs, {"title": "x" * 201}),
        (CreateTaskArgs, {"title": "bad\x00title"}),
        (CreateTaskArgs, {"title": "line\nbreak"}),
        (CreateTaskArgs, {"title": "ok", "shell": "rm -rf /"}),
        (TaskIdArgs, {"task_id": "1"}),
        (TaskIdArgs, {"task_id": True}),
        (TaskIdArgs, {"task_id": 0}),
        (TaskIdArgs, {"task_id": 2**40}),
        (SaveNoteArgs, {"text": "x" * 1001}),
        (NoteIdArgs, {"note_id": -1}),
        (GetTimeArgs, {"timezone": "../../etc/passwd"}),
    ],
)
def test_invalid_arguments_are_rejected(model: type[ToolArgs], raw: dict) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(raw)


def test_arguments_are_immutable_and_normalized() -> None:
    args = CreateTaskArgs.model_validate({"title": "  Café  "})
    assert args.title == "Café"  # NFC-normalized, stripped
    with pytest.raises(ValidationError):
        args.title = "changed"  # type: ignore[misc]


# ------------------------------------------------------------------ time (FR-02)
@pytest.mark.parametrize(
    ("utc", "tz", "expected"),
    [
        (datetime(2026, 12, 10, 3, 25, tzinfo=timezone.utc), "Europe/Berlin", "2026-12-10T04:25:00+01:00"),
        (datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc), "Europe/Berlin", "2026-07-01T14:00:00+02:00"),
        (datetime(2026, 3, 29, 1, 30, tzinfo=timezone.utc), "Europe/Berlin", "2026-03-29T03:30:00+02:00"),
        (datetime(2026, 12, 10, 3, 25, tzinfo=timezone.utc), "Asia/Riyadh", "2026-12-10T06:25:00+03:00"),
    ],
)
def test_get_time_converts_to_iana_timezone(db: Database, cfg: Settings, utc, tz, expected) -> None:
    with db.read() as conn:
        out = get_time(ToolContext(conn, cfg, FakeClock(utc)), GetTimeArgs(timezone=tz))
    assert out["iso"] == expected
    assert out["timezone"] == tz


def test_get_time_uses_configured_default(db: Database, tmp_path: Path) -> None:
    cfg = make_settings(tmp_path, timezone="America/New_York")
    with db.read() as conn:
        out = get_time(ToolContext(conn, cfg, FakeClock()), GetTimeArgs())
    assert out["timezone"] == "America/New_York" and out["iso"].endswith("-05:00")


def test_get_time_unknown_zone_is_a_tool_error(db: Database, cfg: Settings) -> None:
    with db.read() as conn, pytest.raises(ToolError) as err:
        get_time(ToolContext(conn, cfg, FakeClock()), GetTimeArgs(timezone="Mars/Olympus"))
    assert err.value.code == "invalid_timezone"


# ------------------------------------------------------------------ tasks & notes
def test_task_lifecycle_and_utc_storage(db: Database, cfg: Settings) -> None:
    created = run(db, cfg, "create_task", {"title": "Study integration", "due_at": "2026-12-11T09:00:00"})
    assert created["task_id"] == 1
    assert created["due_at"] == "2026-12-11T08:00:00+00:00"  # naive -> Europe/Berlin -> stored UTC
    assert run(db, cfg, "complete_task", {"task_id": 1}) == {"task_id": 1, "status": "done"}
    assert run(db, cfg, "complete_task", {"task_id": 1}) == {"task_id": 1, "status": "already_done"}
    listed = run(db, cfg, "list_tasks", {"status": "done"})
    assert listed["count"] == 1 and listed["tasks"][0]["completed_at"].endswith("+00:00")
    with pytest.raises(ToolError) as err:
        run(db, cfg, "complete_task", {"task_id": 42})
    assert err.value.code == "not_found"


def test_unicode_roundtrip(db: Database, cfg: Settings) -> None:
    texts = ["أفضّل العربية", "Prüfung für Integration – größer", "emoji 🚀 and 中文"]
    for text in texts:
        run(db, cfg, "save_note", {"text": text})
    assert [n["text"] for n in run(db, cfg, "list_notes", {})["notes"]] == texts


def test_delete_note(db: Database, cfg: Settings) -> None:
    run(db, cfg, "save_note", {"text": "x"})
    assert run(db, cfg, "delete_note", {"note_id": 1})["status"] == "deleted"
    with pytest.raises(ToolError):
        run(db, cfg, "delete_note", {"note_id": 1})


# ------------------------------------------------------------------ idempotency & retries
def test_mutation_with_same_idempotency_key_runs_once(db: Database, cfg: Settings) -> None:
    first = run(db, cfg, "create_task", {"title": "Once"}, key="k-123456789")
    second = run(db, cfg, "create_task", {"title": "Once"}, key="k-123456789")
    assert first == second
    assert run(db, cfg, "list_tasks", {})["count"] == 1


def test_idempotency_key_reuse_with_other_arguments_is_refused(db: Database, cfg: Settings) -> None:
    run(db, cfg, "create_task", {"title": "A"}, key="k-abcdefgh")
    with pytest.raises(ToolError) as err:
        run(db, cfg, "create_task", {"title": "B"}, key="k-abcdefgh")
    assert err.value.code == "idempotency_conflict"
    assert run(db, cfg, "list_tasks", {})["count"] == 1


def test_failed_mutation_rolls_back(db: Database, cfg: Settings) -> None:
    def broken(ctx: ToolContext, args: ToolArgs) -> dict:
        ctx.conn.execute("INSERT INTO notes (text, created_at) VALUES ('half', 'x')")
        raise ToolError("boom")

    spec = ToolSpec("broken", "", ToolArgs, Permission.ALLOW_WITH_INTENT, True, broken)
    with pytest.raises(ToolError):
        execute_tool(db, spec, ToolArgs(), settings=cfg, clock=FakeClock(), session_id=None)
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0


def _flaky(mutating: bool) -> tuple[ToolSpec, list[int]]:
    calls: list[int] = []

    def handler(ctx: ToolContext, args: ToolArgs) -> dict:
        calls.append(1)
        if len(calls) == 1:
            raise TransientToolError()
        return {"ok": True}

    perm = Permission.ALLOW_WITH_INTENT if mutating else Permission.ALLOW
    return ToolSpec("flaky", "", ToolArgs, perm, mutating, handler), calls


def test_safe_reads_are_retried_once(db: Database, cfg: Settings) -> None:
    spec, calls = _flaky(mutating=False)
    assert execute_tool(db, spec, ToolArgs(), settings=cfg, clock=FakeClock(), session_id=None) == {"ok": True}
    assert len(calls) == 2


def test_mutations_are_never_retried(db: Database, cfg: Settings) -> None:
    spec, calls = _flaky(mutating=True)
    with pytest.raises(ToolError) as err:
        execute_tool(db, spec, ToolArgs(), settings=cfg, clock=FakeClock(), session_id=None)
    assert err.value.code == "transient_failure"
    assert len(calls) == 1


def test_confirm_tools_must_show_their_target() -> None:
    registry = ToolRegistry()
    with pytest.raises(ValueError):
        registry.register(ToolSpec("x", "", ToolArgs, Permission.CONFIRM, True, lambda c, a: {}))


def test_migrations_are_idempotent_and_versioned(tmp_path: Path) -> None:
    from app.db import SCHEMA_VERSION

    database = Database(tmp_path / "m.db")
    assert database.migrate() == SCHEMA_VERSION
    assert database.migrate() == SCHEMA_VERSION
    assert database.schema_version() == SCHEMA_VERSION
    with database.read() as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_upgrade_from_release_0_1_preserves_records(tmp_path: Path) -> None:
    """A database created by v0.1.0 (schema v1) must keep all records after upgrading."""
    import sqlite3

    from app.db import MIGRATIONS, SCHEMA_VERSION, _statements

    path = tmp_path / "v01.db"
    conn = sqlite3.connect(path)
    for stmt in _statements(MIGRATIONS[0]):
        conn.execute(stmt)
    conn.execute("PRAGMA user_version = 1")
    conn.execute("INSERT INTO tasks (title, status, created_at) VALUES ('Study integration', 'open', 'x')")
    conn.execute("INSERT INTO notes (text, created_at) VALUES ('Prefer Arabic', 'x')")
    conn.execute("INSERT INTO sessions (id, created_at) VALUES ('s1', 'x')")
    conn.execute("INSERT INTO messages (session_id, role, content, created_at) VALUES ('s1', 'user', 'hi', 'x')")
    conn.commit()
    conn.close()

    database = Database(path)
    assert database.migrate() == SCHEMA_VERSION
    with database.read() as c:
        assert c.execute("SELECT title FROM tasks").fetchone()[0] == "Study integration"
        assert c.execute("SELECT text FROM notes").fetchone()[0] == "Prefer Arabic"
        assert c.execute("SELECT content FROM messages").fetchone()[0] == "hi"
