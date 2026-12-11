"""Local text extraction for every supported format (no AI involved).

Each extractor returns pages (page / slide / sheet numbers are kept for source references), tables and
metadata. Limits protect against oversized or malicious files: page/row/character caps, Pillow's
decompression-bomb guard, no macro evaluation (openpyxl), safe YAML, no external XML entities.
"""

from __future__ import annotations

import ast
import csv
import io
import json
import re
import warnings
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


MAX_CHARS = 2_000_000
MAX_PDF_PAGES = 1000
MAX_OCR_PAGES = 30
MAX_ROWS = 5000
MAX_COLS = 60
MAX_IMAGE_PIXELS = 60_000_000  # larger images raise DecompressionBombError (set when Pillow is loaded)

CODE_LANGS = {
    ".py": "python", ".java": "java", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript", ".sql": "sql", ".c": "c", ".h": "c",
    ".cpp": "cpp", ".hpp": "cpp", ".cs": "csharp", ".go": "go", ".rs": "rust", ".rb": "ruby", ".php": "php",
    ".kt": "kotlin", ".swift": "swift", ".sh": "shell", ".ps1": "powershell", ".css": "css", ".scss": "css",
    ".vue": "vue",
}
KINDS: dict[str, str] = {
    ".pdf": "pdf", ".docx": "docx", ".xlsx": "xlsx", ".xlsm": "xlsx", ".pptx": "pptx",
    ".txt": "text", ".log": "text", ".rst": "text", ".ini": "text", ".cfg": "text", ".toml": "text",
    ".env.example": "text", ".md": "markdown", ".markdown": "markdown", ".csv": "csv", ".tsv": "csv",
    ".json": "json", ".xml": "xml", ".yaml": "yaml", ".yml": "yaml", ".html": "html", ".htm": "html",
    ".png": "image", ".jpg": "image", ".jpeg": "image",
    **{ext: "code" for ext in CODE_LANGS},
}


def kind_for(path: Path | str) -> str | None:
    name = str(path).lower()
    for ext, kind in KINDS.items():
        if name.endswith(ext):
            return kind
    return None


@dataclass
class Page:
    number: int | None
    text: str
    section: str | None = None


@dataclass
class Table:
    page: int | None
    rows: list[list[str]]
    title: str | None = None
    heuristic: bool = False


@dataclass
class Extracted:
    kind: str
    pages: list[Page] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    title: str | None = None
    outline: list[dict[str, Any]] = field(default_factory=list)
    ocr_used: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(p.text for p in self.pages if p.text)

    @property
    def page_unit(self) -> str:
        return {"pdf": "page", "pptx": "slide", "xlsx": "sheet"}.get(self.kind, "part")


class ExtractionError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def decode_bytes(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def read_text(path: Path, max_chars: int = MAX_CHARS) -> tuple[str, bool]:
    with open(path, "rb") as fh:
        data = fh.read(max_chars * 4 + 4)
    text = decode_bytes(data)
    truncated = len(text) > max_chars
    return text[:max_chars], truncated


# ---------------------------------------------------------------------------------------------- entry point
def extract(path: Path, *, ocr: Any = None, ocr_languages: str = "eng+deu+ara") -> Extracted:
    kind = kind_for(path)
    if kind is None:
        raise ExtractionError("unsupported_type")
    handler = {
        "pdf": _pdf, "docx": _docx, "xlsx": _xlsx, "pptx": _pptx, "text": _text, "markdown": _markdown,
        "csv": _csv, "json": _json, "xml": _xml, "yaml": _yaml, "html": _html, "code": _code, "image": _image,
    }[kind]
    try:
        with warnings.catch_warnings():
            if kind in ("image", "pdf"):  # Pillow is loaded only for images and scanned PDFs (0.5: lazy)
                from PIL import Image

                Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
                warnings.simplefilter("error", Image.DecompressionBombWarning)
            result = handler(path, ocr=ocr, langs=ocr_languages)
    except ExtractionError:
        raise
    except Exception as exc:  # noqa: BLE001 - classify without importing Pillow for every document type
        if type(exc).__name__ in ("DecompressionBombError", "DecompressionBombWarning"):
            raise ExtractionError("image_too_large") from None
        if isinstance(exc, (zipfile.BadZipFile, KeyError)):
            raise ExtractionError("corrupt_file") from None
        if isinstance(exc, MemoryError):
            raise ExtractionError("file_too_complex") from None
        raise ExtractionError(f"parse_failed:{type(exc).__name__}") from None
    total = 0
    for page in result.pages:
        if total + len(page.text) > MAX_CHARS:
            page.text = page.text[: max(0, MAX_CHARS - total)]
            result.warnings.append("text_truncated")
        total += len(page.text)
    result.tables.extend(detect_text_tables(result) if kind in ("pdf", "text") else [])
    return result


def extract_in_child(path: str, ocr_cmd: str | None, langs: str) -> dict[str, Any]:
    """Entry point inside the isolated worker process (no other JARVIS state there). Returns plain JSON data."""
    from dataclasses import asdict

    from .ocr import TesseractOcr

    return asdict(extract(Path(path), ocr=TesseractOcr(ocr_cmd) if ocr_cmd else None, ocr_languages=langs))


def _from_json(data: dict[str, Any]) -> Extracted:
    """Rebuild an Extracted from the child's JSON reply, validating the shape (the child is not trusted)."""
    if not isinstance(data, dict) or not isinstance(data.get("pages"), list):
        raise ExtractionError("parse_failed:invalid_worker_reply")
    pages = [Page(number=p.get("number") if isinstance(p.get("number"), int) else None, text=str(p.get("text") or ""),
                  section=p.get("section") if isinstance(p.get("section"), str) else None)
             for p in data["pages"] if isinstance(p, dict)]
    tables = [Table(page=t.get("page") if isinstance(t.get("page"), int) else None,
                    rows=[[str(c) for c in row] for row in t.get("rows") or [] if isinstance(row, list)],
                    title=t.get("title") if isinstance(t.get("title"), str) else None,
                    heuristic=bool(t.get("heuristic"))) for t in data.get("tables") or [] if isinstance(t, dict)]
    return Extracted(kind=str(data.get("kind") or "text"), pages=pages, tables=tables,
                     metadata=data.get("metadata") if isinstance(data.get("metadata"), dict) else {},
                     title=data.get("title") if isinstance(data.get("title"), str) else None,
                     outline=[o for o in data.get("outline") or [] if isinstance(o, dict)],
                     ocr_used=bool(data.get("ocr_used")),
                     warnings=[str(w) for w in data.get("warnings") or []])


def extract_guarded(path: Path, *, settings: Any, ocr: Any, token: Any = None) -> Extracted:
    """0.5: parse an (untrusted) document in a killable child process with a memory cap, so a hanging or
    exploding parser can be stopped for real (cancel/timeout kill the process; termination is verified).
    Falls back to in-process parsing when isolation is off or the OCR engine cannot run in the child."""
    from ..tool_errors import ToolError
    from .ocr import TesseractOcr

    if not getattr(settings, "isolate_parsing", False) or (ocr is not None and not isinstance(ocr, TesseractOcr)):
        return extract(path, ocr=ocr, ocr_languages=settings.ocr_languages)
    from ..execution import shared_runner

    runner = shared_runner(settings.isolated_memory_mb, settings.isolated_idle_s)
    try:
        return _from_json(runner.call("app.files.extract:extract_in_child", str(path), getattr(ocr, "cmd", None),
                                      settings.ocr_languages, timeout_s=float(settings.parse_timeout_s), token=token))
    except ToolError as exc:
        if exc.code == "extraction_error":
            raise ExtractionError(str(exc.detail.get("reason") or "parse_failed")) from None
        if exc.code in ("worker_crashed", "worker_memory_limit"):
            raise ExtractionError("file_too_complex") from None
        if exc.code == "tool_timeout":
            raise ExtractionError("parse_timeout") from None
        raise


# ---------------------------------------------------------------------------------------------- formats
def _pdf(path: Path, *, ocr: Any, langs: str) -> Extracted:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path), strict=False)
    except PdfReadError:
        raise ExtractionError("corrupt_file") from None
    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                raise ExtractionError("encrypted")
        except Exception:  # noqa: BLE001
            raise ExtractionError("encrypted") from None
    out = Extracted(kind="pdf")
    meta = reader.metadata or {}
    out.title = (str(meta.get("/Title") or "").strip() or None) if meta else None
    out.metadata = {"pages": len(reader.pages), "author": str(meta.get("/Author") or "") or None if meta else None}
    if len(reader.pages) > MAX_PDF_PAGES:
        out.warnings.append("pages_truncated")
    empty_pages: list[int] = []
    for number, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
        try:
            text = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - one broken page must not fail the document
            text, _ = "", out.warnings.append(f"page_{number}_unreadable")
        text = _clean(text)
        if len(text) < 25:
            empty_pages.append(number)
        out.pages.append(Page(number, text))
    if empty_pages and len(empty_pages) >= max(1, len(out.pages) // 2):  # looks scanned
        if ocr is None:
            out.warnings.append("scanned_pdf_no_ocr")
        else:
            for number in empty_pages[:MAX_OCR_PAGES]:
                texts = []
                for image_file in reader.pages[number - 1].images[:4]:
                    try:
                        texts.append(ocr.recognize(image_file.image, langs).text)
                    except Exception:  # noqa: BLE001
                        out.warnings.append(f"ocr_failed_page_{number}")
                if texts:
                    out.pages[number - 1].text = _clean("\n".join(texts))
                    out.ocr_used = True
            if len(empty_pages) > MAX_OCR_PAGES:
                out.warnings.append("ocr_pages_truncated")
    out.outline = _outline_from_text(out.pages)
    return out


def _docx(path: Path, **_: Any) -> Extracted:
    import docx  # python-docx

    document = docx.Document(str(path))
    out = Extracted(kind="docx")
    props = document.core_properties
    out.title = (props.title or "").strip() or None
    out.metadata = {"author": props.author or None, "modified": str(props.modified) if props.modified else None}
    section, buf, part = None, [], 1
    pages: list[Page] = []

    def flush() -> None:
        nonlocal buf, part
        if buf:
            pages.append(Page(part, "\n".join(buf), section))
            part += 1
            buf = []

    for para in document.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style = (para.style.name if para.style is not None else "") or ""
        if style.lower().startswith(("heading", "überschrift", "title", "titel")):
            flush()
            section = text[:120]
            level = int(re.sub(r"\D", "", style) or 1)
            out.outline.append({"level": level, "title": section, "page": part})
            if out.title is None and level <= 1:
                out.title = section
        buf.append(text)
        if sum(len(b) for b in buf) > 3000:
            flush()
    flush()
    out.pages = pages
    for index, table in enumerate(document.tables[:50]):
        rows = [[cell.text.strip() for cell in row.cells[:MAX_COLS]] for row in table.rows[:MAX_ROWS]]
        if rows:
            out.tables.append(Table(None, rows, f"Table {index + 1}"))
    return out


def _xlsx(path: Path, **_: Any) -> Extracted:
    import openpyxl

    workbook = openpyxl.load_workbook(str(path), read_only=True, data_only=True, keep_vba=False)
    out = Extracted(kind="xlsx", metadata={"sheets": workbook.sheetnames})
    try:
        for number, sheet in enumerate(workbook.worksheets, start=1):
            rows: list[list[str]] = []
            for row in sheet.iter_rows(max_row=MAX_ROWS, max_col=MAX_COLS, values_only=True):
                cells = ["" if v is None else str(v) for v in row]
                if any(cells):
                    while cells and not cells[-1]:
                        cells.pop()
                    rows.append(cells)
            if (sheet.max_row or 0) > MAX_ROWS:
                out.warnings.append(f"rows_truncated:{sheet.title}")
            out.tables.append(Table(number, rows, sheet.title))
            text = "\n".join("\t".join(r) for r in rows)
            out.pages.append(Page(number, text, sheet.title))
    finally:
        workbook.close()
    return out


def _pptx(path: Path, **_: Any) -> Extracted:
    from pptx import Presentation

    deck = Presentation(str(path))
    out = Extracted(kind="pptx")
    out.title = (deck.core_properties.title or "").strip() or None
    for number, slide in enumerate(deck.slides, start=1):
        texts: list[str] = []
        title = None
        for shape in slide.shapes:
            if shape.has_text_frame:
                text = shape.text_frame.text.strip()
                if text:
                    if title is None and getattr(shape, "is_placeholder", False) and \
                            "title" in str(shape.placeholder_format.type).lower():
                        title = text.splitlines()[0][:120]
                    texts.append(text)
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [[cell.text.strip() for cell in row.cells] for row in shape.table.rows]
                out.tables.append(Table(number, rows, title))
                texts.append("\n".join("\t".join(r) for r in rows))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                texts.append(f"[Notes] {notes}")
        title = title or (texts[0].splitlines()[0][:120] if texts else None)
        out.outline.append({"level": 1, "title": title or f"Slide {number}", "page": number})
        out.pages.append(Page(number, "\n".join(texts), title))
    out.metadata = {"slides": len(out.pages)}
    if out.title is None and out.pages:
        out.title = out.pages[0].section
    return out


def _text(path: Path, **_: Any) -> Extracted:
    text, truncated = read_text(path)
    out = Extracted(kind="text", pages=_split_parts(text))
    if truncated:
        out.warnings.append("text_truncated")
    return out


_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def _markdown(path: Path, **_: Any) -> Extracted:
    text, truncated = read_text(path)
    out = Extracted(kind="markdown")
    section, buf, part, in_code = None, [], 1, False

    def flush() -> None:
        nonlocal buf, part
        if "".join(buf).strip():
            out.pages.append(Page(part, "\n".join(buf).strip(), section))
            part += 1
        buf = []

    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        match = None if in_code else _MD_HEADING.match(line)
        if match:
            flush()
            section = match.group(2)[:120]
            out.outline.append({"level": len(match.group(1)), "title": section, "page": part})
            out.title = out.title or (section if len(match.group(1)) == 1 else None)
        buf.append(line)
        if sum(len(b) for b in buf) > 4000:
            flush()
    flush()
    tables = _markdown_tables(text)
    out.tables.extend(tables)
    if truncated:
        out.warnings.append("text_truncated")
    return out


def _markdown_tables(text: str) -> list[Table]:
    tables, rows = [], []
    for line in text.splitlines() + [""]:
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                rows.append(cells)
        elif rows:
            if len(rows) >= 2:
                tables.append(Table(None, rows))
            rows = []
    return tables


def _csv(path: Path, **_: Any) -> Extracted:
    text, truncated = read_text(path)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if str(path).lower().endswith(".tsv") else csv.excel
    rows = []
    for index, row in enumerate(csv.reader(io.StringIO(text), dialect)):
        if index >= MAX_ROWS:
            truncated = True
            break
        rows.append([c.strip() for c in row[:MAX_COLS]])
    out = Extracted(kind="csv", tables=[Table(1, rows, Path(path).name)], metadata={"rows": len(rows),
                                                                                      "columns": len(rows[0]) if rows else 0})
    out.pages = [Page(1, "\n".join("\t".join(r) for r in rows))]
    if truncated:
        out.warnings.append("rows_truncated")
    return out


def _structure(value: Any, depth: int = 0) -> Any:
    if depth >= 3:
        return type(value).__name__
    if isinstance(value, dict):
        return {str(k)[:40]: _structure(v, depth + 1) for k, v in list(value.items())[:25]}
    if isinstance(value, list):
        return [_structure(value[0], depth + 1), f"... {len(value)} items"] if value else []
    return type(value).__name__


def _json(path: Path, **_: Any) -> Extracted:
    text, truncated = read_text(path)
    out = Extracted(kind="json")
    try:
        data = json.loads(text)
        out.metadata = {"structure": _structure(data)}
        pretty = json.dumps(data, ensure_ascii=False, indent=1)[:MAX_CHARS]
    except json.JSONDecodeError as exc:
        out.warnings.append(f"invalid_json:line {exc.lineno}")
        pretty = text
    out.pages = _split_parts(pretty)
    if truncated:
        out.warnings.append("text_truncated")
    return out


def _yaml(path: Path, **_: Any) -> Extracted:
    import yaml

    text, truncated = read_text(path)
    out = Extracted(kind="yaml", pages=_split_parts(text))
    try:
        docs = list(yaml.safe_load_all(text))  # safe loader: no Python object construction
        out.metadata = {"documents": len(docs), "structure": _structure(docs[0]) if docs else None}
    except yaml.YAMLError:
        out.warnings.append("invalid_yaml")
    if truncated:
        out.warnings.append("text_truncated")
    return out


def _xml(path: Path, **_: Any) -> Extracted:
    import xml.etree.ElementTree as ET

    text, truncated = read_text(path)
    out = Extracted(kind="xml")
    if re.search(r"<!ENTITY", text, re.IGNORECASE):  # no entity expansion of any kind
        out.warnings.append("xml_entities_not_expanded")
        out.pages = _split_parts(text)
        return out
    try:
        root = ET.fromstring(text)
        parts = [f"{el.tag.split('}')[-1]}: {el.text.strip()}" for el in root.iter()
                 if el.text and el.text.strip()][:20000]
        out.metadata = {"root": root.tag.split("}")[-1], "elements": sum(1 for _ in root.iter())}
        out.pages = _split_parts("\n".join(parts))
    except ET.ParseError:
        out.warnings.append("invalid_xml")
        out.pages = _split_parts(text)
    if truncated:
        out.warnings.append("text_truncated")
    return out


class _HtmlText(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg", "head", "iframe", "object"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "pre",
             "blockquote", "table", "ul", "ol", "header", "footer", "main", "nav", "td", "th"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self.headings: list[dict[str, Any]] = []
        self.links: list[tuple[str, str]] = []
        self.tables: list[list[list[str]]] = []
        self._skip = 0
        self._hidden = 0
        self._stack: list[tuple[str, bool]] = []
        self._in_title = False
        self._heading: tuple[int, list[str]] | None = None
        self._link: tuple[str, list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: (v or "") for k, v in attrs}
        style = a.get("style", "").replace(" ", "").lower()
        hidden = "hidden" in a or a.get("aria-hidden") == "true" or "display:none" in style or \
            "visibility:hidden" in style or "font-size:0" in style
        if tag in ("br", "img", "hr", "meta", "link", "input"):
            if tag == "br":
                self.parts.append("\n")
            return
        self._stack.append((tag, hidden))
        if hidden:
            self._hidden += 1
        if tag in self.SKIP:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if re.fullmatch(r"h[1-6]", tag):
            self._heading = (int(tag[1]), [])
        if tag == "a" and a.get("href"):
            self._link = (a["href"], [])
        if tag == "table":
            self.tables.append([])
        if tag == "tr":
            self._row = []
        if tag in ("td", "th"):
            self._cell = []
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        while self._stack:
            open_tag, hidden = self._stack.pop()
            if hidden:
                self._hidden -= 1
            if open_tag in self.SKIP:
                self._skip -= 1
            if open_tag == tag:
                break
        if tag == "title":
            self._in_title = False
        if self._heading and re.fullmatch(r"h[1-6]", tag):
            text = " ".join("".join(self._heading[1]).split())
            if text:
                self.headings.append({"level": self._heading[0], "title": text[:160]})
            self._heading = None
        if tag == "a" and self._link:
            self.links.append((self._link[0], " ".join("".join(self._link[1]).split())[:120]))
            self._link = None
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        if tag == "tr" and self._row is not None and self.tables:
            if self._row:
                self.tables[-1].append(self._row)
            self._row = None
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._skip or self._hidden:
            return
        self.parts.append(data)
        for target in (self._heading[1] if self._heading else None, self._link[1] if self._link else None,
                       self._cell):
            if target is not None:
                target.append(data)


def parse_html(text: str) -> _HtmlText:
    parser = _HtmlText()
    parser.feed(text[:MAX_CHARS])
    parser.close()
    return parser


def html_to_text(parser: _HtmlText) -> str:
    raw = "".join(parser.parts)
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    out, blank = [], False
    for line in lines:
        if line:
            out.append(line)
            blank = False
        elif not blank:
            out.append("")
            blank = True
    return "\n".join(out).strip()


def _html(path: Path, **_: Any) -> Extracted:
    text, truncated = read_text(path)
    parser = parse_html(text)
    out = Extracted(kind="html", title=" ".join(parser.title.split()) or None)
    out.pages = _split_parts(html_to_text(parser))
    out.outline = [{**h, "page": None} for h in parser.headings[:200]]
    out.tables = [Table(None, rows) for rows in parser.tables if len(rows) >= 2][:50]
    out.metadata = {"links": len(parser.links)}
    if truncated:
        out.warnings.append("text_truncated")
    return out


def _code(path: Path, **_: Any) -> Extracted:
    text, truncated = read_text(path, max_chars=500_000)
    language = next((lang for ext, lang in CODE_LANGS.items() if str(path).lower().endswith(ext)), "text")
    out = Extracted(kind="code", metadata={"language": language, "lines": text.count("\n") + 1})
    out.outline = code_outline(text, language)
    # Chunk along top-level definitions so search hits point at the right function.
    lines = text.splitlines()
    starts = sorted({1} | {item["line"] for item in out.outline if item.get("level", 1) == 1})
    starts.append(len(lines) + 1)
    for begin, end in zip(starts, starts[1:]):
        block = "\n".join(lines[begin - 1:end - 1])
        if block.strip():
            for offset in range(0, max(1, end - begin), 120):
                piece = "\n".join(lines[begin - 1 + offset:min(end - 1, begin - 1 + offset + 120)])
                if piece.strip():
                    out.pages.append(Page(begin + offset, piece, _section_for(out.outline, begin + offset)))
    if truncated:
        out.warnings.append("text_truncated")
    return out


def _section_for(outline: list[dict[str, Any]], line: int) -> str | None:
    current = None
    for item in outline:
        if item["line"] <= line:
            current = item["title"]
    return current


_JS_DEF = re.compile(r"^\s*(export\s+)?(default\s+)?(async\s+)?(function\*?\s+(\w+)|class\s+(\w+)|"
                     r"(const|let|var)\s+(\w+)\s*=\s*(async\s*)?(\([^)]*\)|\w+)\s*=>|interface\s+(\w+)|type\s+(\w+)\s*=)")
_JAVA_DEF = re.compile(r"^\s*(public|private|protected|static|final|abstract|\s)*\s*(class|interface|enum|record)\s+(\w+)|"
                       r"^\s*(public|private|protected)\s+[\w<>\[\], ?]+\s+(\w+)\s*\([^;]*$")
_SQL_DEF = re.compile(r"^\s*(create|alter)\s+(or\s+replace\s+)?(table|view|index|function|procedure|trigger)\s+"
                      r"(if\s+not\s+exists\s+)?([\w.\"`\[\]]+)", re.IGNORECASE)


def code_outline(text: str, language: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if language == "python":
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return items
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "class" if isinstance(node, ast.ClassDef) else "function"
                items.append({"level": 1, "kind": kind, "title": node.name, "line": node.lineno,
                              "doc": bool(ast.get_docstring(node))})
                if isinstance(node, ast.ClassDef):
                    for sub in node.body:
                        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            items.append({"level": 2, "kind": "method", "title": f"{node.name}.{sub.name}",
                                          "line": sub.lineno, "doc": bool(ast.get_docstring(sub))})
        return items
    pattern = {"javascript": _JS_DEF, "typescript": _JS_DEF, "java": _JAVA_DEF, "sql": _SQL_DEF}.get(language)
    if pattern is None:
        return items
    for number, line in enumerate(text.splitlines(), start=1):
        match = pattern.match(line)
        if not match:
            continue
        name = next((g for g in reversed(match.groups()) if g and re.fullmatch(r"[\w.\"`\[\]]+", g)
                     and g.lower() not in {"public", "private", "protected", "static", "final", "abstract",
                                           "class", "interface", "enum", "record", "table", "view", "index",
                                           "function", "procedure", "trigger", "const", "let", "var", "async",
                                           "export", "default", "create", "alter"}), None)
        if name:
            kind = "class" if re.search(r"\b(class|interface|enum|record)\b", line) else \
                ("table" if language == "sql" else "function")
            indent = len(line) - len(line.lstrip())
            items.append({"level": 1 if indent == 0 else 2, "kind": kind, "title": name.strip('"`[]'),
                          "line": number, "doc": _has_doc_comment(text.splitlines(), number)})
    return items[:2000]


def _has_doc_comment(lines: list[str], number: int) -> bool:
    for previous in reversed(lines[max(0, number - 4):number - 1]):
        stripped = previous.strip()
        if not stripped or stripped.startswith("@"):
            continue
        return stripped.endswith("*/") or stripped.startswith(("//", "*", "--", "/**"))
    return False


def _image(path: Path, *, ocr: Any, langs: str) -> Extracted:
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    with Image.open(path) as img:
        img.load()
        exif = img.getexif() if hasattr(img, "getexif") else {}
        out = Extracted(kind="image", metadata={
            "width": img.width, "height": img.height, "format": img.format, "mode": img.mode,
            "taken": str(exif.get(36867) or exif.get(306) or "") or None,
            "has_gps": bool(exif.get(34853)) if exif else False,
        })
        if ocr is None:
            out.warnings.append("ocr_unavailable")
            out.pages = [Page(1, "")]
            return out
        result = ocr.recognize(img, langs)
    out.ocr_used = True
    out.metadata["ocr_engine"] = result.engine
    out.metadata["ocr_confidence"] = result.mean_confidence
    out.pages = [Page(1, _clean(result.text))]
    return out


# ---------------------------------------------------------------------------------------------- helpers
def _clean(text: str) -> str:
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _split_parts(text: str, size: int = 4000) -> list[Page]:
    if not text:
        return [Page(1, "")]
    pages, part, buf, length = [], 1, [], 0
    for para in re.split(r"\n\s*\n", text):
        if length + len(para) > size and buf:
            pages.append(Page(part, "\n\n".join(buf)))
            part += 1
            buf, length = [], 0
        buf.append(para)
        length += len(para) + 2
    if buf:
        pages.append(Page(part, "\n\n".join(buf)))
    return pages


def _outline_from_text(pages: list[Page]) -> list[dict[str, Any]]:
    """Heuristic headings in PDFs: short numbered or title-like lines."""
    outline: list[dict[str, Any]] = []
    for page in pages:
        for line in page.text.splitlines():
            line = line.strip()
            if 3 <= len(line) <= 90 and re.match(r"^(\d+(\.\d+){0,3}\.?\s+\S|(chapter|kapitel|abschnitt|section)\s+\d)",
                                                 line, re.IGNORECASE) and not line.endswith((".", ",", ";")):
                level = line.split()[0].count(".") + 1 if line[0].isdigit() else 1
                outline.append({"level": min(level, 4), "title": line, "page": page.number})
        if len(outline) > 300:
            break
    return outline


def detect_text_tables(doc: Extracted) -> list[Table]:
    """Heuristic tables in plain text/PDF text: >= 3 consecutive lines with the same number (>= 2) of columns
    separated by tabs or runs of 2+ spaces. Marked heuristic=True."""
    tables: list[Table] = []
    for page in doc.pages:
        block: list[list[str]] = []
        for line in page.text.splitlines() + [""]:
            cols = [c for c in re.split(r"\t|\s{2,}", line.strip()) if c]
            if len(cols) >= 2 and (not block or len(cols) == len(block[0])):
                block.append(cols)
                continue
            if len(block) >= 3:
                tables.append(Table(page.number, block, heuristic=True))
            block = [cols] if len(cols) >= 2 else []
        if len(tables) >= 20:
            break
    return tables
