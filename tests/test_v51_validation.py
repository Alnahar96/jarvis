"""0.5.1 finding 2: deliverable validation with real parsers and Office Open XML structure checks.

0.5.0 accepted any file whose first bytes were right ("PK\\x03\\x04" was a valid DOCX). Format validity is still not
content correctness: reports keep the two apart, and a criterion that cannot be checked is never counted as met.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from app.files.generate import render
from app.files.validate import validate, validate_guarded
from app.outcome import Assessor
from tests.docfixtures import make_docx, make_pdf, make_pptx, make_scanned_pdf, make_xlsx, make_zip
from tests.v3helpers import V3, Script, call, text


def rewrite_package(src: Path, dst: Path, *, drop: str | None = None, replace: dict[str, bytes] | None = None) -> Path:
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename == drop:
                continue
            data = (replace or {}).get(item.filename, zin.read(item.filename))
            zout.writestr(item, data)
    return dst


@pytest.fixture
def docs(tmp_path: Path) -> dict[str, Path]:
    out = {
        "pdf": make_pdf(tmp_path / "ok.pdf", ["Seite eins", "Seite zwei"]),
        "docx": make_docx(tmp_path / "ok.docx", "Titel", ["Absatz"], table=[["a", "b"], ["1", "2"]]),
        "xlsx": make_xlsx(tmp_path / "ok.xlsx", [["Name", "Note"], ["A", 1.3]]),
        "pptx": make_pptx(tmp_path / "ok.pptx", [("Folie", "Text")]),
        "zip": make_zip(tmp_path / "ok.zip", {"a.txt": b"hello"}),
    }
    (tmp_path / "ok.json").write_text('{"a": [1, 2]}', encoding="utf-8")
    (tmp_path / "ok.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (tmp_path / "ok.md").write_text("# Title\n\nمرحبا - Grüße\n", encoding="utf-8")
    out.update(json=tmp_path / "ok.json", csv=tmp_path / "ok.csv", md=tmp_path / "ok.md")
    return out


# ---------------------------------------------------------------------- well-formed files pass
@pytest.mark.parametrize("fmt", ["pdf", "docx", "xlsx", "pptx", "zip", "json", "csv", "md"])
def test_well_formed_files_validate(docs: dict[str, Path], fmt: str) -> None:
    result = validate(str(docs[fmt]), fmt)
    assert result["valid"] is True, result


@pytest.mark.parametrize("fmt", ["pdf", "docx", "csv", "md"])
def test_documents_generated_by_jarvis_validate(tmp_path: Path, fmt: str) -> None:
    data = render(fmt, "Zusammenfassung", "# Datenbanken\n\nملخص - summary\n\n- Punkt eins", [["a", "b"], [1, 2]])
    path = tmp_path / f"out.{fmt}"
    path.write_bytes(data)
    assert validate(str(path), fmt)["valid"] is True


# ---------------------------------------------------------------------- broken files fail, with a reason
def test_broken_files_are_rejected_with_a_reason(docs: dict[str, Path], tmp_path: Path) -> None:
    cases: dict[str, tuple[Path, str, str]] = {}
    pdf = docs["pdf"].read_bytes()
    (tmp_path / "truncated.pdf").write_bytes(pdf[: len(pdf) * 2 // 3])
    cases["truncated pdf"] = (tmp_path / "truncated.pdf", "pdf", "%%EOF")
    (tmp_path / "hollow.pdf").write_bytes(b"%PDF-1.4\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n")
    cases["pdf without pages"] = (tmp_path / "hollow.pdf", "pdf", "")
    (tmp_path / "magic.docx").write_bytes(b"PK\x03\x04" + b"not really a package" * 20)
    cases["PK magic only (0.5.0 accepted this)"] = (tmp_path / "magic.docx", "docx", "not a ZIP package")
    renamed = tmp_path / "renamed.docx"
    renamed.write_bytes(docs["xlsx"].read_bytes())
    cases["xlsx renamed to docx"] = (renamed, "docx", "not a docx document")
    cases["docx without its main part"] = (rewrite_package(docs["docx"], tmp_path / "nomain.docx",
                                                           drop="word/document.xml"), "docx", "missing")
    cases["docx with malformed XML"] = (rewrite_package(docs["docx"], tmp_path / "badxml.docx",
                                                        replace={"word/document.xml": b"<w:document><unclosed>"}),
                                        "docx", "not well-formed XML")
    cases["docx with a DTD"] = (rewrite_package(docs["docx"], tmp_path / "dtd.docx", replace={
        "word/document.xml": b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'}), "docx", "DTD")
    cases["xlsx sheet pointing nowhere"] = (rewrite_package(docs["xlsx"], tmp_path / "nosheet.xlsx",
                                                            drop="xl/worksheets/sheet1.xml"), "xlsx", "missing")
    with zipfile.ZipFile(docs["pptx"]) as z:
        pres = z.read("ppt/presentation.xml").decode("utf-8")
    start, end = pres.index("<p:sldIdLst>"), pres.index("</p:sldIdLst>") + len("</p:sldIdLst>")
    cases["pptx without slides"] = (rewrite_package(docs["pptx"], tmp_path / "empty.pptx",
                                                    replace={"ppt/presentation.xml": (pres[:start] + pres[end:]).encode()}),
                                    "pptx", "no slides")
    crc = bytearray(make_zip(tmp_path / "crc.zip", {"a.txt": b"hello " * 50}).read_bytes())
    crc[40] ^= 0xFF  # inside the compressed data of the only entry
    (tmp_path / "crc.zip").write_bytes(bytes(crc))
    cases["zip with a corrupt entry"] = (tmp_path / "crc.zip", "zip", "")
    with zipfile.ZipFile(tmp_path / "empty.zip", "w"):
        pass
    cases["empty zip"] = (tmp_path / "empty.zip", "zip", "no files")
    with zipfile.ZipFile(tmp_path / "slip.zip", "w") as z:
        z.writestr("../evil.txt", b"x")
    cases["zip slip entry"] = (tmp_path / "slip.zip", "zip", "unsafe entry")
    (tmp_path / "bad.json").write_text('{"a": [1, 2}', encoding="utf-8")
    cases["invalid json"] = (tmp_path / "bad.json", "json", "not valid JSON")
    (tmp_path / "bin.csv").write_bytes(b"\xff\xfe\x00\x01binary")
    cases["binary csv"] = (tmp_path / "bin.csv", "csv", "")
    (tmp_path / "blank.md").write_text("   \n\n", encoding="utf-8")
    cases["whitespace-only markdown"] = (tmp_path / "blank.md", "md", "whitespace")
    for name, (path, fmt, reason) in cases.items():
        result = validate(str(path), fmt)
        assert result["valid"] is False, (name, result)
        assert reason in result["detail"], (name, result["detail"])


def test_declared_sizes_are_checked_before_decompressing(tmp_path: Path) -> None:
    bomb = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("zeros.bin", b"\0" * (65 * 1024 * 1024))  # compresses to ~65 KB
    assert bomb.stat().st_size < 200_000
    result = validate(str(bomb), "zip")
    assert result["valid"] is False and "larger than" in result["detail"]


def test_a_parser_that_cannot_finish_means_not_checked_never_valid(tmp_path: Path, monkeypatch) -> None:
    import app.execution
    from app.tool_errors import ToolError

    class Hung:
        def call(self, *a, **k):  # noqa: ANN002, ANN003
            raise ToolError("tool_timeout", confirmed=True, hard_kill=True)

    monkeypatch.setattr(app.execution, "shared_runner", lambda *a, **k: Hung())
    env = V3(tmp_path)
    env.settings.isolate_parsing = True
    path = make_pdf(tmp_path / "x.pdf", ["x"])
    result = validate_guarded(path, "pdf", settings=env.settings)
    assert result["valid"] is None and "tool_timeout" in result["detail"]


def test_validation_runs_in_the_isolated_worker(tmp_path: Path) -> None:
    env = V3(tmp_path)
    env.settings.isolate_parsing = True
    path = make_docx(tmp_path / "x.docx", "T", ["p"])
    assert validate_guarded(path, "docx", settings=env.settings)["valid"] is True


# ---------------------------------------------------------------------- outcome: format vs content vs unverifiable
def _assessor(env: V3, written: list[Path]) -> Assessor:
    env.hub.extras.setdefault("registry", env.app.state.services.registry)
    assessor = Assessor(env.hub)
    assessor._written = {str(p) for p in written}
    return assessor


def test_a_deliverable_with_only_the_right_first_bytes_is_not_met(tmp_path: Path) -> None:
    env = V3(tmp_path)
    out = env.settings.data_path("output")
    out.mkdir(parents=True, exist_ok=True)
    junk = out / "report.docx"
    junk.write_bytes(b"PK\x03\x04" + b"junk" * 100)
    check = _assessor(env, [junk]).check_file("jarvis-output/report.docx", fmt="docx", since=None, artifacts=[])
    assert check["met"] is False and "not a valid docx" in check["evidence"]  # 0.5.0: met (magic bytes)


def test_format_and_content_are_reported_separately(tmp_path: Path) -> None:
    env = V3(tmp_path)
    out = env.settings.data_path("output")
    out.mkdir(parents=True, exist_ok=True)
    pdf = make_pdf(out / "s.pdf", ["Datenbanken speichern Daten dauerhaft."])
    assessor = _assessor(env, [pdf])
    missing = assessor.check_file("jarvis-output/s.pdf", fmt="pdf", since=None, artifacts=[], contains="Statistik")
    assert missing["met"] is False and missing["format"]["valid"] is True, missing
    assert missing["content"] == "expected text not found"
    found = assessor.check_file("jarvis-output/s.pdf", fmt="pdf", since=None, artifacts=[], contains="dauerhaft")
    assert found["met"] is True and found["content"] == "contains the expected text"
    plain = assessor.check_file("jarvis-output/s.pdf", fmt="pdf", since=None, artifacts=[])
    assert plain["met"] is True and plain["content"].startswith("not checked")  # well-formed is not "correct"


def test_unreadable_text_makes_a_contains_criterion_unverifiable_not_unmet(tmp_path: Path) -> None:
    env = V3(tmp_path)
    out = env.settings.data_path("output")
    out.mkdir(parents=True, exist_ok=True)
    scan = make_scanned_pdf(out / "scan.pdf", "Klausur am 12. Februar")
    env.settings.ocr_engine = "none"
    check = _assessor(env, [scan]).check_file("jarvis-output/scan.pdf", fmt="pdf", since=None, artifacts=[],
                                              contains="Februar")
    assert check["met"] is None and check["format"]["valid"] is True


def test_an_unverifiable_criterion_is_not_counted_as_met_because_another_passed(tmp_path: Path) -> None:
    provider = Script(
        call("update_plan", steps=[{"title": "create the document", "status": "done"}],
             deliverables=[{"path": "jarvis-output/brief.docx", "format": "docx"}],
             acceptance=[{"type": "file_exists", "path": "jarvis-output/brief.docx"},
                         {"type": "file_absent", "path": "elsewhere/old-brief.docx"}]),  # outside the folders
        call("generate_document", path="jarvis-output/brief.docx", format="docx", title="Brief", content="Hallo"),
        text("Done: the document is written and the old one is gone."))
    env = V3(tmp_path, provider)
    env.scope("FILE_WRITE", "allow")
    reply = env.b.ok("create the document jarvis-output/brief.docx and make sure the old version is gone")
    run = env.run(reply["run_id"])
    detail = run["outcome_detail"]
    met = [c for c in detail["checks"] if c.get("met") is True]
    assert met, detail  # the note itself was checked and is fine
    # 0.5.0 rule: "unverifiable and not met -> unknown, else completed" -> COMPLETED here
    assert run["outcome"] == "UNKNOWN_OUTCOME", detail
    assert any("old-brief.docx" in u for u in detail["unverified"])
    assert any(u.startswith("check yourself:") for u in detail["unfinished"])


def test_the_verdict_rule_itself(tmp_path: Path, monkeypatch) -> None:
    """Independent of how a criterion becomes unverifiable: one met + one unverifiable is never COMPLETED."""
    provider = Script(
        call("update_plan", steps=[{"title": "write", "status": "done"}],
             acceptance=[{"type": "file_exists", "path": "jarvis-output/n.md"},
                         {"type": "folder_file_count", "path": "jarvis-output", "pattern": "*.md", "min_count": 1}]),
        call("generate_document", path="jarvis-output/n.md", format="md", title="N", content="x"),
        text("Done."))
    env = V3(tmp_path, provider)
    env.scope("FILE_WRITE", "allow")
    original = Assessor.check_criterion

    def partly_unverifiable(self, c, **kw):  # noqa: ANN001, ANN003
        out = original(self, c, **kw)
        if c.get("type") == "folder_file_count":
            out.update(met=None, evidence="cannot be checked")
        return out

    monkeypatch.setattr(Assessor, "check_criterion", partly_unverifiable)
    reply = env.b.ok("write jarvis-output/n.md")
    assert env.run(reply["run_id"])["outcome"] == "UNKNOWN_OUTCOME"


def test_report_json_is_serializable_with_format_details(tmp_path: Path) -> None:
    provider = Script(call("generate_document", path="jarvis-output/r.docx", format="docx", title="R", content="x"),
                      text("Saved as r.docx."))
    env = V3(tmp_path, provider)
    env.scope("FILE_WRITE", "allow")
    reply = env.b.ok("write a report and save it as r.docx")
    detail = env.run(reply["run_id"])["outcome_detail"]
    check = next(c for c in detail["checks"] if c.get("source") == "request")
    assert check["met"] is True and check["format"]["valid"] is True and "Word document" in check["format"]["detail"]
    json.dumps(detail)
    assert io  # noqa: B018 - keep import used for readers extending these tests


def test_content_criteria_read_word_documents_through_the_extractor(tmp_path: Path) -> None:
    """0.5.0 searched the raw (compressed) bytes of a .docx/.pdf: file_contains could never be met for them."""
    env = V3(tmp_path)
    out = env.settings.data_path("output")
    out.mkdir(parents=True, exist_ok=True)
    doc = make_docx(out / "w.docx", "Abgabe", ["Die Hausarbeit ist am 15. März fällig."])
    check = _assessor(env, [doc]).check_file("jarvis-output/w.docx", fmt="docx", since=None, artifacts=[],
                                             contains="15. März")
    assert check["met"] is True and check["content"] == "contains the expected text"
