"""0.4 personal-assistant workflows, end to end through the HTTP API with the execution engine.

REAL: routing, policy, scopes, approvals, the resumable engine, all tools, documents on disk, sandbox processes,
Tesseract OCR, database and restart recovery. MOCKED AI: Gemini responses are scripted through the real Gemini
adapter (mocked HTTP). SIMULATED: the Windows desktop (MockDesktop) and screen pixels (rendered image).
Workflow 3 (online research -> cited PDF report) is in tests/test_v4_research.py.
"""

from __future__ import annotations

import io
import shutil
from pathlib import Path
from typing import Any

import pytest

from .docfixtures import make_pdf, text_image
from .mocks import gemini_call, gemini_calls, gemini_text
from .test_v3_acceptance import HAS_TESSERACT, Env, lectures
from .test_v3_files import sample_project


def _approve_chain(env: Env, reply: dict[str, Any], limit: int = 6) -> dict[str, Any]:
    """Approve every action the run asks for, one decision at a time, until the run continues to its end."""
    pending = [a for a in reply["actions"] if a["status"] == "pending_approval"]
    last: dict[str, Any] = reply
    for _ in range(limit):
        if not pending:
            break
        decided = env.b.decide(pending[0]["approval"]["id"]).json()
        last = decided.get("continuation") or decided
        pending = [a for a in last.get("actions", []) if a["status"] == "pending_approval"]
    return last


# ------------------------------------------------------------------ Workflow 1
def test_workflow_1_university_documents_compared_into_a_bilingual_study_report(tmp_path: Path) -> None:
    report_md = ("# Studienbericht\n## Deutsch\nDatenbanken speichern Daten dauerhaft (uni/Datenbanken.pdf, S. 1); "
                 "der Mittelwert beschreibt die zentrale Tendenz (uni/Statistik.pdf, S. 1).\n"
                 "## العربية\nقاعدة البيانات تخزن البيانات بشكل دائم، والمتوسط يصف النزعة المركزية.")
    env = Env(tmp_path,
              gemini_call("update_plan", {"steps": [{"title": "Find the lecture PDFs"}, {"title": "Compare them"},
                                                    {"title": "Write the bilingual report"}]}),
              gemini_call("search_files", {"query": "Vorlesung", "folder": "uni", "extensions": ["pdf"],
                                           "also_queries": ["محاضرة", "lecture"]}),
              gemini_call("compare_documents", {"path_a": "uni/Datenbanken.pdf", "path_b": "uni/Statistik.pdf"}),
              gemini_call("generate_document", {"path": "jarvis-output/studienbericht.docx", "format": "docx",
                                                "title": "Studienbericht / تقرير الدراسة", "content": report_md}),
              gemini_text("Der zweisprachige Bericht liegt in jarvis-output/studienbericht.docx."))
    lectures(env, external_ai=True)
    reply = env.b.ok("ابحث عن ملفات المحاضرات في مجلد uni وقارنها واكتب تقريرًا دراسيًا بالألمانية والعربية")
    assert reply["run_state"] == "awaiting_approval"
    tools = [a["tool"] for a in reply["actions"]]
    assert tools == ["update_plan", "search_files", "compare_documents", "generate_document"]
    final = _approve_chain(env, reply)
    assert final["run_state"] == "completed" and "studienbericht.docx" in final["reply"]
    import docx

    doc = docx.Document(str(env.settings.data_path("output") / "studienbericht.docx"))
    texts = [p.text for p in doc.paragraphs]
    assert any("Datenbanken speichern" in t for t in texts) and any("قاعدة البيانات" in t for t in texts)
    arabic = next(p for p in doc.paragraphs if "قاعدة البيانات" in p.text)
    assert arabic._p.pPr is not None and arabic._p.pPr.find(
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}bidi") is not None
    run = env.b.get(f"/api/runs/{reply['run_id']}").json()
    assert run["report"]["artifacts"] == ["jarvis-output/studienbericht.docx"]
    assert run["plan"]["model_plan"]["steps"][2]["title"] == "Write the bilingual report"


# ------------------------------------------------------------------ Workflow 2
def test_workflow_2_project_inspected_fixed_and_tested_in_one_continued_task(tmp_path: Path) -> None:
    fixed = "def ok(x):\n    \"\"\"Return 2 for any input.\"\"\"\n    return 2\n"
    env = Env(tmp_path,
              gemini_calls(("analyze_project", {"path": "code/demo"}), ("find_code_issues", {"path": "code/demo"})),
              gemini_call("propose_code_change", {"path": "code/demo/app/calc.py", "new_content": fixed,
                                                  "description": "remove eval, bare except and the hard-coded key"}),
              gemini_text("PLACEHOLDER"), code_execution="trusted_only")  # 0.5: opt-in (AUDIT-003)
    project = sample_project(env.folder("code", external_ai=True, trusted_code=True))
    reply = env.b.ok("Inspect the Python project code/demo, find problems and propose a fix")
    proposal = reply["actions"][-1]["result"]
    assert reply["run_state"] == "completed" and proposal["applied"] is False
    # second request: apply the approved improvement, then run the tests - one task, continued after each approval
    env.transport.responses = [
        gemini_call("apply_code_change", {"proposal_id": proposal["proposal_id"]}),
        gemini_call("run_tests", {"path": "code/demo", "command": "pytest"}),
        gemini_text("Die Änderung ist angewendet und alle Tests bestehen."),
    ]
    second = env.b.ok("Apply the proposed change to code/demo and run its tests")
    assert [a["tool"] for a in second["actions"]] == ["apply_code_change"]
    final = _approve_chain(env, second)
    assert final["run_state"] == "completed" and "Tests bestehen" in final["reply"]
    assert (project / "app" / "calc.py").read_text() == fixed
    report = env.b.get(f"/api/runs/{second['run_id']}").json()["report"]
    assert report["approvals"]["approved"] == 2 and report["actions"]["failed"] == 0


# ------------------------------------------------------------------ Workflow 4
def test_workflow_4_documents_organized_with_a_reversible_plan(tmp_path: Path) -> None:
    env = Env(tmp_path,
              gemini_calls(("find_duplicates", {"path": "inbox"}), ("propose_organization", {"path": "inbox"})),
              gemini_call("organize_folder", {"path": "inbox", "trash_duplicates": True}),
              gemini_text("Ordnung hergestellt."))
    inbox = env.folder("inbox", external_ai=False)
    make_pdf(inbox / "Skript.pdf", ["Inhalt"])
    shutil.copy(inbox / "Skript.pdf", inbox / "Skript (Kopie).pdf")
    (inbox / "notes.txt").write_text("notizen", encoding="utf-8")
    before = sorted(p.name for p in inbox.iterdir())
    reply = env.b.ok("Organize the documents in inbox and remove duplicates")
    organize = reply["actions"][-1]
    assert organize["status"] == "pending_approval" and organize["approval"]["preview"]["count"] >= 4
    final = _approve_chain(env, reply)
    assert final["run_state"] == "completed" and (inbox / "PDF" / "Skript.pdf").exists()
    batch = env.b.get("/api/files/history").json()["operations"][0]["batch_id"]
    # undo: the reverse plan, again only after approval
    env.transport.responses = [gemini_call("undo_file_batch", {"batch_id": batch}), gemini_text("Rückgängig gemacht.")]
    undo = env.b.ok(f"Undo the file batch {batch} in inbox")
    assert undo["actions"][0]["status"] == "pending_approval"
    _approve_chain(env, undo)
    restored = sorted(p.name for p in inbox.iterdir() if p.is_file())
    assert "Skript.pdf" in restored and "notes.txt" in restored and set(restored) <= set(before)


# ------------------------------------------------------------------ Workflow 5
def test_workflow_5_application_opened_and_an_approved_multi_step_workflow(tmp_path: Path) -> None:
    env = Env(tmp_path,
              gemini_call("launch_app", {"app": "notepad", "path": "notes/todo.txt"}),
              gemini_call("set_control_text", {"window": "todo.txt", "element": "Text editor",
                                               "text": "1. Statistik lernen\n2. Abgabe Freitag"}),
              gemini_call("window_elements", {"window": "todo.txt"}),
              gemini_text("Notepad zeigt jetzt deine zwei Aufgaben."))
    notes = env.folder("notes", external_ai=True)
    (notes / "todo.txt").write_text("", encoding="utf-8")
    env.scope("DESKTOP_CONTROL", "ask")
    env.scope("SCREEN_CAPTURE", "allow")
    reply = env.b.ok("Open notes/todo.txt in the notepad app, write my two tasks into the window and check it")
    final = _approve_chain(env, reply)
    assert final["run_state"] == "completed" and "zwei Aufgaben" in final["reply"]
    window = next(w for w in env.desktop.windows if w.title.startswith("todo.txt"))
    editor = next(e for e in env.desktop.elements[window.handle] if e.name == "Text editor")
    assert editor.value == "1. Statistik lernen\n2. Abgabe Freitag"
    statuses = [a["status"] for a in env.b.get(f"/api/runs/{reply['run_id']}").json()["events"]
                if a["kind"] == "approval_decided"]
    # launching, typing and sending the window's contents to the cloud model each needed the owner
    assert statuses == ["approved", "approved", "approved"]


# ------------------------------------------------------------------ Workflow 6
@pytest.mark.skipif(not HAS_TESSERACT, reason="Tesseract not installed")
def test_workflow_6_screenshot_analysed_and_the_error_explained(tmp_path: Path) -> None:
    def screen(_bbox: Any) -> Any:
        return text_image('Traceback (most recent call last):\n  File "app.py", line 7, in <module>\n'
                          "    user = data['user_id']\nKeyError: 'user_id'", (1500, 300), 34)

    env = Env(tmp_path, gemini_call("capture_screen", {"target": "active_window"}),
              gemini_text("Der Schlüssel 'user_id' fehlt im Dictionary (KeyError in app.py, Zeile 7)."),
              capture=screen)
    reply = env.b.ok("Schau dir das aktive Fenster an und erkläre den Fehler")
    assert reply["actions"][0]["status"] == "pending_approval"  # screenshots are taken only after approval
    final = _approve_chain(env, reply)
    assert "KeyError" in final["reply"] and final["run_state"] == "completed"
    told = env.sent()
    assert "KeyError" in told and "user_id" in told  # the model saw the OCR text, not a guess


# ------------------------------------------------------------------ Workflow 7
def test_workflow_7_task_interrupted_by_a_restart_is_resumed(tmp_path: Path) -> None:
    env = Env(tmp_path,
              gemini_call("generate_document", {"path": "jarvis-output/plan.md", "format": "md", "title": "Plan",
                                                "content": "# Plan\n- Kapitel 1 lesen\n"}),
              gemini_text("Der Plan ist gespeichert."))
    reply = env.b.ok("Write my study plan to a markdown file")
    approval = reply["actions"][0]["approval"]["id"]
    session = env.b.session_id
    # --- the application stops here (e.g. the laptop restarts); a new process opens the same database
    from app.main import create_app

    from .conftest import Browser, FakeClock
    from .mocks import MockTransport

    transport = MockTransport(gemini_text("Der Plan ist gespeichert."))
    app2 = create_app(env.settings, clock=FakeClock(), transport=transport, desktop_backend=env.desktop)
    b2 = Browser(app2)
    run = b2.get(f"/api/runs/{reply['run_id']}").json()
    assert run["state"] == "awaiting_approval" and run["resumable"] is True
    decided = b2.client.post(f"/api/approvals/{approval}", json={"session_id": session, "decision": "approve"},
                             headers=b2.headers()).json()
    assert decided["continuation"]["reply"].startswith("Der Plan ist gespeichert.")
    assert "Files: jarvis-output/plan.md" in decided["continuation"]["reply"]
    assert decided["continuation"]["run_state"] == "completed"
    body = transport.calls[0]["body"]
    assert any("functionResponse" in part and part["functionResponse"]["name"] == "generate_document"
               for content in body["contents"] for part in content.get("parts", []))
    assert (env.settings.data_path("output") / "plan.md").read_text(encoding="utf-8").startswith("# Plan")
    _ = io
