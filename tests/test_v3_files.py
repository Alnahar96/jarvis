"""0.3 file intelligence and file management - all with real files generated in the test."""

from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from app.files.extract import ExtractionError, extract
from app.files.generate import render
from app.files.ocr import get_ocr
from app.tool_errors import ToolError

from .docfixtures import make_docx, make_pdf, make_pptx, make_scanned_pdf, make_xlsx, make_zip, text_image
from .v3helpers import V3, Script, call, calls, text

HAS_TESSERACT = shutil.which("tesseract") is not None


def lecture_folder(env: V3, name: str = "uni", **kw: object) -> Path:
    uni = env.folder(name, **kw)  # type: ignore[arg-type]
    make_pdf(uni / "datenbanken.pdf", [
        "1. Einführung\nEine Datenbank ist ein System zur dauerhaften Speicherung von Daten. "
        "Die Abgabe der Hausarbeit ist am 15.01.2027.",
        "2. Normalisierung\nNormalisierung reduziert Redundanz in relationalen Tabellen. "
        "Die dritte Normalform verhindert transitive Abhängigkeiten.",
    ], title="Datenbanken Vorlesung")
    make_docx(uni / "projekt.docx", "Projektbericht", ["Das Projekt analysiert Verkaufsdaten.", "Ziel ist ein Dashboard."],
              [["Name", "Note"], ["Ali", "1.3"]])
    make_xlsx(uni / "noten.xlsx", [["Fach", "Note"], ["Datenbanken", 1.7], ["Statistik", 2.3]])
    make_pptx(uni / "slides.pptx", [("Machine Learning", "Supervised learning uses labelled data"),
                                    ("Evaluation", "Accuracy precision recall")])
    (uni / "readme.md").write_text("# Kurs\n\nDieser Kurs behandelt Datenbanken und SQL.\n", encoding="utf-8")
    return uni


# ------------------------------------------------------------------ extraction
@pytest.mark.parametrize("name", ["a.pdf", "b.docx", "c.xlsx", "d.pptx", "e.txt", "f.md", "g.csv", "h.json", "i.xml",
                                  "j.yaml", "k.html", "l.py", "m.java", "n.js", "o.ts", "p.sql"])
def test_every_supported_text_format_extracts(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    content = {
        "e.txt": "plain text line\nsecond", "f.md": "# Title\n\nBody text\n", "g.csv": "a;b\n1;2\n",
        "h.json": '{"key": [1, 2]}', "i.xml": "<root><item>value</item></root>", "j.yaml": "key: value\nlist: [1, 2]\n",
        "k.html": "<html><head><title>T</title></head><body><h1>Head</h1><p>Para</p><table><tr><td>a</td><td>b</td>"
                  "</tr><tr><td>1</td><td>2</td></tr></table></body></html>",
        "l.py": 'def add(a, b):\n    """Add."""\n    return a + b\n', "m.java": "public class Main {\n  public void run() {}\n}\n",
        "n.js": "export function hello() { return 1 }\n", "o.ts": "export const f = (x: number) => x\n",
        "p.sql": "CREATE TABLE users (id INT);\n",
    }.get(name)
    if name == "a.pdf":
        make_pdf(path, ["Seite eins Text", "Seite zwei Text"])
    elif name == "b.docx":
        make_docx(path, "Heading", ["Paragraph"], [["x", "y"]])
    elif name == "c.xlsx":
        make_xlsx(path, [["h1", "h2"], [1, 2]])
    elif name == "d.pptx":
        make_pptx(path, [("Slide", "Body"), ("Second", "More")])
    else:
        path.write_text(content or "", encoding="utf-8")
    doc = extract(path)
    assert doc.text.strip(), name
    if name in ("a.pdf", "d.pptx"):
        assert doc.pages[1].number == 2  # page / slide numbers kept for references
    if name in ("b.docx", "c.xlsx", "g.csv", "k.html"):
        assert doc.tables and doc.tables[0].rows
    if name in ("l.py", "m.java", "n.js", "p.sql"):
        assert doc.outline, name


@pytest.mark.skipif(not HAS_TESSERACT, reason="Tesseract not installed")
def test_ocr_reads_arabic_german_and_scanned_pdfs(tmp_path: Path) -> None:
    from app.config import Settings

    ocr = get_ocr(Settings(_env_file=None))
    assert ocr is not None
    text_image("مرحبا بالعالم\nHallo Welt Prüfung").save(tmp_path / "x.png")
    doc = extract(tmp_path / "x.png", ocr=ocr)
    assert doc.ocr_used and "Hallo Welt" in doc.text and "مرحبا" in doc.text
    make_scanned_pdf(tmp_path / "scan.pdf", "Scanned exam notes\nNormalization reduces redundancy")
    scanned = extract(tmp_path / "scan.pdf", ocr=ocr)
    assert scanned.ocr_used and "Normalization" in scanned.text
    assert "scanned_pdf_no_ocr" in extract(tmp_path / "scan.pdf", ocr=None).warnings  # honest without OCR


def test_broken_encrypted_and_oversized_inputs_fail_cleanly(tmp_path: Path) -> None:
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4 not really")
    (tmp_path / "broken.docx").write_bytes(b"PK\x03\x04garbage")
    for name in ("broken.pdf", "broken.docx"):
        with pytest.raises(ExtractionError):
            extract(tmp_path / name)
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.encrypt("secret")
    with open(tmp_path / "locked.pdf", "wb") as fh:
        writer.write(fh)
    with pytest.raises(ExtractionError) as exc:
        extract(tmp_path / "locked.pdf")
    assert exc.value.code == "encrypted"
    Image.new("L", (9000, 9000)).save(tmp_path / "huge.png")  # 81 MP > the decompression-bomb limit
    with pytest.raises(ExtractionError) as exc:
        extract(tmp_path / "huge.png")
    assert exc.value.code == "image_too_large"
    (tmp_path / "bomb.xml").write_text('<!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>')
    assert "xml_entities_not_expanded" in extract(tmp_path / "bomb.xml").warnings


# ------------------------------------------------------------------ index and search
def test_incremental_index_detects_new_changed_touched_and_deleted_files(tmp_path: Path) -> None:
    env = V3(tmp_path)
    uni = lecture_folder(env)
    folder = env.hub.folders.by_label("uni")
    first = env.hub.index.refresh_folder(folder)
    assert first.added == 5 and first.errors == 0
    assert env.hub.index.refresh_folder(folder).unchanged == 5
    (uni / "readme.md").write_text("# Kurs\n\nNeuer Inhalt über Transaktionen.\n", encoding="utf-8")
    os.utime(uni / "slides.pptx")  # touched, content unchanged
    (uni / "noten.xlsx").unlink()
    report = env.hub.index.refresh_folder(folder)
    assert (report.updated, report.removed, report.unchanged) == (1, 1, 3)
    hits = env.hub.index.search("Transaktionen", folder_ids=[folder.id])
    assert hits[0]["path"] == "uni/readme.md"


@pytest.mark.parametrize(("query", "mode", "expected"), [
    ("datenbanken", "name", "uni/datenbanken.pdf"),
    ("Normalisierung Redundanz", "content", "uni/datenbanken.pdf"),
    ("redundanz tabellen normalform", "semantic", "uni/datenbanken.pdf"),
    ("labelled data supervised", "auto", "uni/slides.pptx"),
    ("Verkaufsdaten Dashboard", "auto", "uni/projekt.docx"),
])
def test_search_by_name_content_and_meaning(tmp_path: Path, query: str, mode: str, expected: str) -> None:
    env = V3(tmp_path)
    lecture_folder(env)
    env.hub.index.refresh_folder(env.hub.folders.by_label("uni"))
    hits = env.hub.index.search(query, mode=mode)
    assert hits and hits[0]["path"] == expected, hits[:2]
    assert hits[0]["page"] is not None or mode == "name"


def test_search_by_extension_and_arabic_content(tmp_path: Path) -> None:
    env = V3(tmp_path)
    uni = lecture_folder(env)
    (uni / "ملخص.txt").write_text("قواعد البيانات العلائقية تستخدم الجداول والمفاتيح الأساسية", encoding="utf-8")
    env.hub.index.refresh_folder(env.hub.folders.by_label("uni"))
    assert {h["path"] for h in env.hub.index.search("", exts=["pdf"], mode="name")} == {"uni/datenbanken.pdf"}
    hits = env.hub.index.search("الجداول العلائقية", mode="auto")
    assert hits[0]["path"] == "uni/ملخص.txt"


# ------------------------------------------------------------------ cloud data boundary
def test_document_text_reaches_a_cloud_model_only_for_shared_folders(tmp_path: Path) -> None:
    provider = Script(calls(("read_document", {"path": "private/datenbanken.pdf"}),
                            ("read_document", {"path": "shared/datenbanken.pdf"})), text("..."), external=True)
    env = V3(tmp_path, provider)
    lecture_folder(env, "private", external_ai=False)
    lecture_folder(env, "shared", external_ai=True)
    reply = env.b.ok("read the document datenbanken.pdf in both folders")
    private, shared = (a["result"] for a in reply["actions"])
    assert private["content_withheld"] is True and "content" not in private
    assert "Speicherung" in shared["content"] and shared["content"].startswith('<data source="document"')
    sent = str(provider.requests[-1].tool_results)
    assert sent.count("Speicherung") == 1  # only the shared folder's copy left the machine


def test_local_summary_has_page_references_terms_and_deadlines(tmp_path: Path) -> None:
    provider = Script(call("summarize_document", path="uni/datenbanken.pdf"), text("ok"))
    env = V3(tmp_path, provider)
    lecture_folder(env)
    result = env.b.ok("summarize the pdf datenbanken.pdf")["actions"][0]["result"]
    pages = {item["page"] for item in result["summary"]}
    assert pages <= {1, 2} and pages
    assert any("Normalisierung" in t for t in result["key_terms"]) or "Normalisierung" in str(result["summary"])
    assert result["facts"]["deadlines"][0]["date"] == "15.01.2027"
    assert "no AI" in result["method"]


def test_compare_tables_and_structured_info(tmp_path: Path) -> None:
    env = V3(tmp_path)
    uni = lecture_folder(env)
    make_pdf(uni / "datenbanken_v2.pdf", ["1. Einführung\nEine Datenbank ist ein System zur dauerhaften Speicherung "
                                          "von Daten.", "2. Indexe\nB-Bäume beschleunigen Suchen."])
    provider = Script(calls(("compare_documents", {"path_a": "uni/datenbanken.pdf", "path_b": "uni/datenbanken_v2.pdf"}),
                            ("extract_tables", {"path": "uni/projekt.docx"}),
                            ("extract_info", {"path": "uni/datenbanken.pdf"})), text("ok"))
    env.app.state.services.providers._override = provider
    compare, tables, info = (a["result"] for a in env.b.ok("compare the pdf files")["actions"])
    assert 0 < compare["content_similarity"] < 1 and not compare["identical"]
    assert tables["tables"][0]["rows"][1] == ["Ali", "1.3"]
    assert info["facts"]["deadlines"][0]["page"] == 1


# ------------------------------------------------------------------ file management
def test_copy_move_rename_are_verified_journaled_and_undoable(tmp_path: Path) -> None:
    env = V3(tmp_path)
    work = env.folder("work")
    (work / "a.txt").write_text("alpha")
    (work / "sub").mkdir()
    env.scope("FILE_WRITE", "allow")
    provider = Script(calls(("copy_file", {"source": "work/a.txt", "target": "work/sub"}),
                            ("rename_file", {"path": "work/sub/a.txt", "new_name": "b.txt"}),
                            ("move_file", {"source": "work/a.txt", "target": "work/c.txt"})), text("done"))
    env.app.state.services.providers._override = provider
    actions = env.b.ok("copy then rename and move the files")["actions"]
    assert [a["status"] for a in actions] == ["ok", "ok", "ok"]
    assert all(a["result"]["verified"] for a in actions)
    assert (work / "sub" / "b.txt").read_text() == "alpha" and (work / "c.txt").exists() and not (work / "a.txt").exists()
    batch = actions[2]["result"]["batch_id"]
    assert env.post("/api/files/undo", {"batch_id": batch}).json()["verified"] is True
    assert (work / "a.txt").exists() and not (work / "c.txt").exists()
    history = env.b.get("/api/files/history").json()["operations"]
    assert {h["op"] for h in history} >= {"copy", "rename", "move"} and any(h["status"] == "undone" for h in history)


def test_overwrite_needs_confirmation_and_keeps_a_backup(tmp_path: Path) -> None:
    env = V3(tmp_path)
    work = env.folder("work")
    (work / "notes.txt").write_text("original")
    env.scope("FILE_WRITE", "allow")
    provider = Script(calls(("write_text_file", {"path": "work/notes.txt", "content": "new"}),
                            ("write_text_file", {"path": "work/notes.txt", "content": "new", "overwrite": True})),
                      text("..."))
    env.app.state.services.providers._override = provider
    reply = env.b.ok("write the file notes.txt")
    refused, pending = reply["actions"]
    assert refused["status"] == "error" and refused["error_code"] == "target_exists"
    assert pending["status"] == "pending_approval" and pending["approval"]["reason"] == "overwrite"
    assert (work / "notes.txt").read_text() == "original"
    outcome = env.b.decide(pending["approval"]["id"]).json()
    assert outcome["action"]["status"] == "ok" and (work / "notes.txt").read_text() == "new"
    batch = outcome["action"]["result"]["batch_id"]
    env.post("/api/files/undo", {"batch_id": batch})
    assert (work / "notes.txt").read_text() == "original"  # restored from the backup


def test_organize_proposes_first_executes_only_after_approval_and_rejects_changed_plans(tmp_path: Path) -> None:
    env = V3(tmp_path)
    inbox = env.folder("inbox")
    make_pdf(inbox / "lecture.pdf", ["x"])
    make_docx(inbox / "cv.docx", "CV", ["text"])
    (inbox / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    shutil.copy(inbox / "lecture.pdf", inbox / "lecture copy.pdf")
    provider = Script(calls(("find_duplicates", {"path": "inbox"}), ("propose_organization", {"path": "inbox"}),
                            ("organize_folder", {"path": "inbox", "trash_duplicates": True})), text("plan"))
    env.app.state.services.providers._override = provider
    reply = env.b.ok("find duplicate files in inbox and organize the folder")
    dups, plan, execute = reply["actions"]
    assert dups["result"]["duplicate_groups"] == 1
    assert plan["result"]["changed_anything"] is False and "inbox/PDF" in plan["result"]["proposed_folders"]
    assert execute["status"] == "pending_approval"
    preview = execute["approval"]["preview"]
    assert {o["op"] for o in preview["operations"]} == {"mkdir", "move", "trash"}
    assert sorted(os.listdir(inbox)) == sorted(["lecture.pdf", "cv.docx", "photo.png", "lecture copy.pdf"])
    outcome = env.b.decide(execute["approval"]["id"]).json()
    assert outcome["action"]["status"] == "ok" and outcome["action"]["result"]["verified"] is True
    assert (inbox / "PDF").is_dir() and (inbox / "Documents" / "cv.docx").exists() and (inbox / "Images" / "photo.png").exists()
    assert sum(1 for p in (inbox / "PDF").iterdir()) == 1  # the duplicate went to the recycle bin
    # A plan that changed between approval and execution is refused.
    (inbox / "new.txt").write_text("late")
    provider.responses = [call("organize_folder", path="inbox"), text("plan")]
    pending = env.b.ok("organize the folder inbox again")["actions"][0]
    (inbox / "later.txt").write_text("another")
    refused = env.b.decide(pending["approval"]["id"]).json()
    assert refused["action"]["status"] == "error" and refused["action"]["error_code"] == "plan_changed_since_approval"


def test_archives_are_created_and_extracted_safely(tmp_path: Path) -> None:
    env = V3(tmp_path)
    work = env.folder("work")
    (work / "docs").mkdir()
    (work / "docs" / "a.txt").write_text("a")
    (work / "docs" / ".env").write_text("SECRET=1")
    hub = env.hub
    from app.files import archive

    made = archive.create_zip(hub.guard, ["work/docs"], "work/docs.zip")
    assert made["verified"] and made["files"] == 1  # the protected .env was not packed
    out = archive.extract_archive(hub.guard, "work/docs.zip", "work/unpacked")
    assert out["verified"] and (work / "unpacked" / "docs" / "a.txt").read_text() == "a"
    with pytest.raises(ToolError) as exc:
        archive.extract_archive(hub.guard, "work/docs.zip", "work/unpacked")  # never overwrites
    assert exc.value.code == "target_not_empty"
    make_zip(work / "slip.zip", {"../../evil.txt": b"x"})
    with pytest.raises(ToolError) as exc:
        archive.extract_archive(hub.guard, "work/slip.zip", None)
    assert exc.value.code == "archive_path_traversal" and not (tmp_path / "evil.txt").exists()
    make_zip(work / "abs.zip", {"/etc/evil": b"x"})
    with pytest.raises(ToolError):
        archive.extract_archive(hub.guard, "work/abs.zip", None)
    make_zip(work / "link.zip", {"ok.txt": b"ok"}, symlink=("link", "/etc/passwd"))
    linked = archive.extract_archive(hub.guard, "work/link.zip", None)
    assert linked["skipped"][0]["reason"] == "symlink" and not (work / "link" / "link").exists()
    with zipfile.ZipFile(work / "bomb.zip", "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("zeros.bin", b"\0" * (20 * 1024 * 1024))
    with pytest.raises(ToolError) as exc:
        archive.extract_archive(hub.guard, "work/bomb.zip", None)
    assert exc.value.code == "suspicious_ratio"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        info = tarfile.TarInfo("../outside.txt")
        info.size = 1
        tf.addfile(info, io.BytesIO(b"x"))
    (work / "evil.tar").write_bytes(buf.getvalue())
    with pytest.raises(ToolError):
        archive.extract_archive(hub.guard, "work/evil.tar", None)


def test_generated_documents_are_valid_multilingual_and_formula_safe(tmp_path: Path) -> None:
    env = V3(tmp_path)
    env.folder("out")
    env.scope("FILE_WRITE", "allow")
    content = "# Zusammenfassung\n\n- Normalisierung\n\n## شرح\n\nقواعد البيانات تخزن البيانات.\n\n| a | b |\n|---|---|\n| 1 | 2 |"
    provider = Script(calls(*[("generate_document", {"path": f"out/r.{fmt}", "format": fmt, "title": "Bericht",
                                                     "content": content}) for fmt in ("pdf", "docx", "md")],
                            ("generate_document", {"path": "out/t.csv", "format": "csv", "title": "t",
                                                   "rows": [["name", "=HYPERLINK(\"x\")"], ["Ü", "م"]]})), text("ok"))
    env.app.state.services.providers._override = provider
    actions = env.b.ok("create the documents as pdf docx md and csv")["actions"]
    assert [a["result"]["verified"] for a in actions] == [True] * 4
    assert "قواعد البيانات" in extract(env.home / "out" / "r.pdf").text
    assert "قواعد البيانات" in extract(env.home / "out" / "r.docx").text
    csv_text = (env.home / "out" / "t.csv").read_text(encoding="utf-8-sig")
    assert "'=HYPERLINK" in csv_text and "Ü" in csv_text
    with pytest.raises(ValueError):
        render("pdf", "x", None, None) if False else render("xls", "x", "y", None)


def test_report_from_documents_cites_its_sources(tmp_path: Path) -> None:
    env = V3(tmp_path)
    lecture_folder(env)
    env.folder("out")
    env.scope("FILE_WRITE", "allow")
    provider = Script(call("create_report", path="out/report.md", format="md", title="Kurs",
                           sources=["uni/datenbanken.pdf", "uni/slides.pptx"]), text("ok"))
    env.app.state.services.providers._override = provider
    result = env.b.ok("create a report from the pdf and pptx files")["actions"][0]["result"]
    report = (env.home / "out" / "report.md").read_text(encoding="utf-8")
    assert result["verified"] and "## Sources" in report and "uni/datenbanken.pdf" in report
    assert "[page 2]" in report or "[page 1]" in report


def test_upload_is_indexed_and_bad_uploads_are_refused(tmp_path: Path) -> None:
    env = V3(tmp_path, upload_max_mb=1)
    pdf = make_pdf(tmp_path / "u.pdf", ["Upload Test Inhalt über Netzwerke."])
    response = env.b.client.post("/api/files/upload?name=Skript.pdf", content=pdf.read_bytes(),
                                 headers={**env.b.headers(), "Content-Type": "application/octet-stream"})
    assert response.status_code == 200, response.text
    assert response.json()["document"]["path"] == "uploads/Skript.pdf"
    for name in ("../x.pdf", "evil.exe", ".hidden.pdf"):
        bad = env.b.client.post(f"/api/files/upload?name={name}", content=b"x",
                                headers={**env.b.headers(), "Content-Type": "application/octet-stream"})
        assert bad.status_code == 422, name
    big = env.b.client.post("/api/files/upload?name=big.txt", content=b"x" * (2 * 1024 * 1024),
                            headers={**env.b.headers(), "Content-Type": "application/octet-stream"})
    assert big.status_code == 413


# ------------------------------------------------------------------ project intelligence
def sample_project(root: Path) -> Path:
    project = root / "demo"
    (project / "app").mkdir(parents=True)
    (project / "tests").mkdir()
    (project / "app" / "__init__.py").write_text("")
    (project / "app" / "calc.py").write_text(
        'import os\n\ndef divide(a, b=[]):\n    try:\n        return a / b\n    except:\n        pass\n\n'
        'def ok(x):\n    """Documented."""\n    if x == None:\n        return 0\n    return eval("1+1")\n'
        'API_KEY = "sk-live-1234567890abcdefghijklmnop"\n', encoding="utf-8")
    (project / "main.py").write_text("from app.calc import ok\nprint(ok(1))\n")
    (project / "tests" / "test_calc.py").write_text("from app.calc import ok\n\ndef test_ok():\n    assert ok(1) == 2\n")
    (project / "pyproject.toml").write_text('[project]\nname = "demo"\ndependencies = ["requests>=2"]\n')
    return project


def test_project_analysis_finds_structure_issues_and_doc_gaps(tmp_path: Path) -> None:
    env = V3(tmp_path)
    sample_project(env.folder("code"))
    provider = Script(calls(("analyze_project", {"path": "code/demo"}), ("find_code_issues", {"path": "code/demo"}),
                            ("documentation_gaps", {"path": "code/demo"})), text("ok"))
    env.app.state.services.providers._override = provider
    analysis, issues, docs = (a["result"] for a in env.b.ok("analyze the project structure of code/demo")["actions"])
    assert analysis["languages"][0]["language"] == "python" and "main.py" in analysis["entry_points"]
    assert analysis["dependencies"]["python"]["dependencies"] == ["requests>=2"] and analysis["test_files"] == 1
    codes = {i["code"] for i in issues["issues"]}
    assert {"bare-except", "silent-except", "mutable-default", "none-comparison", "eval-exec", "hardcoded-secret",
            "unused-import"} <= codes
    assert "sk-live" not in str(issues)  # secret values are never echoed
    assert "No README at the project root" in docs["gaps"]
