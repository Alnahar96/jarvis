"""Structural format validation of deliverables (0.5.1).

Answers one question: "is this a well-formed <format> file?" - it parses the file with a real parser and, for
Office Open XML, checks the package structure the format requires. It does NOT judge whether the content is
correct or complete (that is what acceptance criteria such as file_contains are for); reports keep the two apart.

Runs in the isolated worker (killable, memory-capped): deliverables can be downloads from the internet, and
parsers of hostile files may hang or exhaust memory. Every result is JSON: {"valid": true|false|null,
"format": ..., "detail": ..., "facts": {...}}; valid=null means "could not be checked".
"""

from __future__ import annotations

import csv
import io
import json
import posixpath
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

MAX_TEXT_BYTES = 50 * 1024 * 1024
MAX_PART_BYTES = 64 * 1024 * 1024          # one decompressed package part
MAX_PACKAGE_BYTES = 512 * 1024 * 1024      # all parts together (zip-bomb guard)
MAX_ENTRIES = 20_000

NS_CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
NS_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
NS_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
OFFICE_DOCUMENT = ("http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
                   "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument")
OOXML = {
    "docx": {"content_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
             "root": "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}document"},
    "xlsx": {"content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
             "root": "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}workbook"},
    "pptx": {"content_type": "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
             "root": "{http://schemas.openxmlformats.org/presentationml/2006/main}presentation"},
}
TEXT_FORMATS = ("md", "txt", "csv", "html")
FORMATS = ("pdf", "docx", "xlsx", "pptx", "json", "zip", *TEXT_FORMATS)


class Invalid(Exception):
    pass


def _result(valid: bool | None, fmt: str, detail: str, **facts: Any) -> dict[str, Any]:
    return {"valid": valid, "format": fmt, "detail": detail, "facts": facts}


def validate(path: str, fmt: str) -> dict[str, Any]:
    fmt = (fmt or "").lower().lstrip(".")
    if fmt not in FORMATS:
        return _result(None, fmt, f"no validator for .{fmt}")
    try:
        if fmt == "pdf":
            return _pdf(Path(path))
        if fmt in OOXML:
            return _ooxml(Path(path), fmt)
        if fmt == "json":
            return _json(Path(path))
        if fmt == "zip":
            return _zip(Path(path))
        return _text(Path(path), fmt)
    except Invalid as exc:
        return _result(False, fmt, str(exc)[:300])
    except MemoryError:
        raise  # the worker reports it as worker_memory_limit -> "could not be checked"
    except Exception as exc:  # noqa: BLE001 - a parser rejecting the file is evidence that it is not well-formed
        return _result(False, fmt, f"{type(exc).__name__}: {exc}"[:300])


# ---------------------------------------------------------------------- PDF
def _pdf(path: Path) -> dict[str, Any]:
    from pypdf import PdfReader

    with open(path, "rb") as fh:
        head = fh.read(1024)
        fh.seek(0, io.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - 2048))
        tail = fh.read()
    if not head.startswith(b"%PDF-"):
        raise Invalid("no %PDF- header at the start of the file")
    if b"%%EOF" not in tail:
        raise Invalid("no %%EOF marker at the end (file truncated?)")
    reader = PdfReader(str(path), strict=False)
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:  # noqa: BLE001
            return _result(True, "pdf", "well-formed, but encrypted: pages and text cannot be read",
                           encrypted=True)
    pages = len(reader.pages)
    if pages < 1:
        raise Invalid("the document has no pages")
    box = reader.pages[0].mediabox
    if float(box.width) <= 0 or float(box.height) <= 0:
        raise Invalid("the first page has no usable size")
    return _result(True, "pdf", f"well-formed PDF, {pages} page(s)", pages=pages,
                   version=head[5:8].decode("ascii", "replace"))


# ---------------------------------------------------------------------- packages (zip / OOXML)
def _open_package(path: Path) -> zipfile.ZipFile:
    try:
        package = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise Invalid(f"not a ZIP package ({exc})") from None
    infos = package.infolist()
    if len(infos) > MAX_ENTRIES:
        raise Invalid(f"too many entries ({len(infos)})")
    total = 0
    for info in infos:
        name = info.filename
        if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/") or ":" in name.split("/")[0]:
            raise Invalid(f"unsafe entry name {name[:80]!r}")
        if info.file_size > MAX_PART_BYTES:
            raise Invalid(f"entry {name[:80]!r} is larger than {MAX_PART_BYTES // 2**20} MB uncompressed")
        total += info.file_size
    if total > MAX_PACKAGE_BYTES:
        raise Invalid("uncompressed size too large")
    bad = package.testzip()  # reads every entry and checks its CRC
    if bad is not None:
        raise Invalid(f"corrupt entry {bad[:80]!r} (CRC mismatch)")
    return package


def _xml(package: zipfile.ZipFile, name: str) -> ET.Element:
    try:
        data = package.read(name)
    except KeyError:
        raise Invalid(f"required part {name} is missing") from None
    if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data[:4096]:
        raise Invalid(f"{name}: DTDs are not allowed in Office Open XML")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise Invalid(f"{name} is not well-formed XML ({exc})") from None


def _rels(package: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """Relationships of a part: id -> (type, target part name)."""
    folder, base = posixpath.split(part)
    rels_name = posixpath.join(folder, "_rels", base + ".rels")
    if rels_name not in package.namelist():
        return {}
    out: dict[str, tuple[str, str]] = {}
    for rel in _xml(package, rels_name).iter(f"{NS_REL}Relationship"):
        if rel.get("TargetMode") == "External":
            continue
        target = rel.get("Target") or ""
        resolved = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
        out[rel.get("Id") or ""] = (rel.get("Type") or "", resolved)
    return out


def _ooxml(path: Path, fmt: str) -> dict[str, Any]:
    spec = OOXML[fmt]
    with _open_package(path) as package:
        names = set(package.namelist())
        types = _xml(package, "[Content_Types].xml")
        if types.tag != f"{NS_CT}Types":
            raise Invalid("[Content_Types].xml has the wrong root element")
        overrides = {(o.get("PartName") or "").lstrip("/"): o.get("ContentType")
                     for o in types.iter(f"{NS_CT}Override")}
        main = None
        for rel in _xml(package, "_rels/.rels").iter(f"{NS_REL}Relationship"):
            if rel.get("Type") in OFFICE_DOCUMENT:
                main = (rel.get("Target") or "").lstrip("/")
        if not main:
            raise Invalid("_rels/.rels has no officeDocument relationship (no main document part)")
        if main not in names:
            raise Invalid(f"the main document part {main} is missing")
        if overrides.get(main) != spec["content_type"]:
            raise Invalid(f"the main part is not a {fmt} document (content type {overrides.get(main)!r})")
        root = _xml(package, main)
        if root.tag != spec["root"]:
            raise Invalid(f"{main} has the wrong root element")
        rels = _rels(package, main)
        if fmt == "docx":
            body = root.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}body")
            if body is None:
                raise Invalid(f"{main} has no body")
            paragraphs = len(body.findall(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"))
            tables = len(body.findall(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tbl"))
            return _result(True, fmt, f"well-formed Word document ({main}; {paragraphs} paragraph(s), "
                                      f"{tables} table(s))", paragraphs=paragraphs, tables=tables)
        if fmt == "xlsx":
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            sheets = root.findall(f"{ns}sheets/{ns}sheet")
            if not sheets:
                raise Invalid("the workbook has no worksheets")
            for sheet in sheets:
                rid = sheet.get(f"{NS_R}id") or ""
                if rid not in rels:
                    raise Invalid(f"worksheet {sheet.get('name')!r} points to a missing relationship")
                part = rels[rid][1]
                if part not in names:
                    raise Invalid(f"worksheet part {part} is missing")
                if _xml(package, part).tag not in (f"{ns}worksheet", f"{ns}chartsheet"):
                    raise Invalid(f"{part} is not a worksheet")
            return _result(True, fmt, f"well-formed Excel workbook ({len(sheets)} sheet(s))", sheets=len(sheets))
        ns = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
        slides = root.findall(f"{ns}sldIdLst/{ns}sldId")
        if not slides:
            raise Invalid("the presentation has no slides")
        for slide in slides:
            rid = slide.get(f"{NS_R}id") or ""
            if rid not in rels or rels[rid][1] not in names:
                raise Invalid("a slide points to a missing part")
            if _xml(package, rels[rid][1]).tag != f"{ns}sld":
                raise Invalid(f"{rels[rid][1]} is not a slide")
        return _result(True, fmt, f"well-formed PowerPoint presentation ({len(slides)} slide(s))",
                       slides=len(slides))


def _zip(path: Path) -> dict[str, Any]:
    with _open_package(path) as package:
        files = [i for i in package.infolist() if not i.is_dir()]
        if not files:
            raise Invalid("the archive contains no files")
        return _result(True, "zip", f"well-formed ZIP archive ({len(files)} file(s), CRC checked)", files=len(files))


# ---------------------------------------------------------------------- text
def _read_text(path: Path) -> tuple[str, bool]:
    with open(path, "rb") as fh:
        data = fh.read(MAX_TEXT_BYTES + 1)
    partial = len(data) > MAX_TEXT_BYTES
    data = data[:MAX_TEXT_BYTES]
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        if partial and exc.start >= len(data) - 4:  # a character cut at the read limit
            text = data[:exc.start].decode("utf-8-sig")
        else:
            raise Invalid(f"not valid UTF-8 text (byte {exc.start})") from None
    if "\x00" in text:
        raise Invalid("contains NUL bytes: binary data, not text")
    return text, partial


def _json(path: Path) -> dict[str, Any]:
    text, partial = _read_text(path)
    if partial:
        return _result(None, "json", f"larger than {MAX_TEXT_BYTES // 2**20} MB: not parsed")
    try:
        value = json.loads(text)
    except ValueError as exc:
        raise Invalid(f"not valid JSON ({exc})") from None
    return _result(True, "json", f"valid JSON ({type(value).__name__})", top_level=type(value).__name__)


def _text(path: Path, fmt: str) -> dict[str, Any]:
    text, partial = _read_text(path)
    if not text.strip():
        raise Invalid("contains only whitespace")
    note = f" (first {MAX_TEXT_BYTES // 2**20} MB checked)" if partial else ""
    if fmt == "csv":
        rows = list(csv.reader(io.StringIO(text)))
        if not rows:
            raise Invalid("no CSV rows")
        widths = {len(r) for r in rows if r}
        return _result(True, "csv", f"UTF-8 CSV, {len(rows)} row(s){note}", rows=len(rows),
                       columns=sorted(widths)[:5])
    if fmt == "html" and "<" not in text:
        raise Invalid("no HTML markup")
    return _result(True, fmt, f"UTF-8 text, {len(text)} characters{note}", characters=len(text))


def validate_guarded(path: Path, fmt: str, *, settings: Any = None, timeout_s: float = 60.0) -> dict[str, Any]:
    """Validate in the isolated worker (killable, memory-capped). A crash, memory limit or timeout of the parser
    means "could not be checked" (valid=None) - never "valid"."""
    from ..tool_errors import ToolError

    if settings is None or not getattr(settings, "isolate_parsing", False):
        return validate(str(path), fmt)
    from ..execution import shared_runner

    runner = shared_runner(settings.isolated_memory_mb, settings.isolated_idle_s)
    try:
        result = runner.call("app.files.validate:validate", str(path), fmt,
                             timeout_s=min(timeout_s, float(settings.parse_timeout_s)))
    except ToolError as exc:
        return _result(None, fmt, f"the format could not be checked ({exc.code})")
    if not isinstance(result, dict) or result.get("valid") not in (True, False, None):
        return _result(None, fmt, "the format check returned no usable result")
    return {"valid": result["valid"], "format": fmt, "detail": str(result.get("detail") or "")[:300],
            "facts": result.get("facts") if isinstance(result.get("facts"), dict) else {}}
