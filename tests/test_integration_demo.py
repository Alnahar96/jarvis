"""Blueprint section 03 demo scenario, end to end, offline, with a restart on the same database."""

from __future__ import annotations

from pathlib import Path

from app.main import create_app

from .conftest import Browser, FakeClock, make_settings, pending_approval


def test_full_offline_demo_with_restart(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)

    # --- first run
    b1 = Browser(create_app(settings, clock=FakeClock()))
    time_reply = b1.ok("What time is it?")
    assert time_reply["actions"][0]["status"] == "ok" and "Europe/Berlin" in time_reply["reply"]
    task = b1.ok("Add a task: Study integration")["actions"][0]["result"]
    assert task["title"] == "Study integration"
    assert "Study integration" in b1.ok("List tasks")["reply"]
    note = b1.ok("Save an explicit note: Prefer Arabic")["actions"][0]["result"]
    assert note["text"] == "Prefer Arabic"
    session_id = b1.session_id

    # --- restart: brand-new app instance (new auth tokens), same SQLite file (FR-08)
    b2 = Browser(create_app(settings, clock=FakeClock()))
    assert b2.csrf != b1.csrf
    b2.session_id = session_id
    listing = b2.ok("List tasks and notes")
    assert "Study integration" in listing["reply"] and "Prefer Arabic" in listing["reply"]
    history = b2.get(f"/api/sessions/{session_id}/messages").json()["messages"]
    assert len(history) == 10  # 4 turns before restart + 1 after, user + assistant each

    done = b2.ok(f"complete task {task['task_id']}")
    assert done["actions"][0]["result"]["status"] == "done"

    approval = pending_approval(b2.ok(f"delete note {note['note_id']}"))
    assert b2.decide(approval["id"]).json()["action"]["status"] == "ok"
    assert b2.get("/api/notes").json()["count"] == 0
    assert b2.get("/api/tasks").json()["tasks"][0]["status"] == "done"

    # --- audit: every provider call went to the local fake provider; nothing external
    audit = b2.get("/api/audit?limit=500").json()
    assert audit["summary"]["external_provider_calls"] == 0
    provider_events = [e for e in audit["events"] if e["event_type"] == "provider_call"]
    assert provider_events and all(e["provider"] == "fake" and not e["external"] for e in provider_events)
    tools_used = {e["tool"] for e in audit["events"] if e["event_type"] == "tool_call"}
    assert tools_used == {"get_time", "create_task", "list_tasks", "save_note", "list_notes",
                          "complete_task", "delete_note"}
    # audit rows contain metadata only - no note text
    assert "Prefer Arabic" not in str(audit["events"])
