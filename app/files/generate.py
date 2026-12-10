"""Document generation: PDF (fpdf2, Unicode font, Arabic shaping with uharfbuzz), DOCX (right-to-left
paragraphs for Arabic), CSV (UTF-8 with BOM so Excel shows umlauts and Arabic) and Markdown.

Content arrives as a small Markdown subset: "# / ## / ###" headings, "- " bullets, "| a | b |" tables,
blank-line separated paragraphs. Nothing is executed or fetched while rendering.
"""

from __future__ import annotations

import csv
import io
import os
import re
import sys
from pathlib import Path
from typing import Any

_ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")

FONT_CANDIDATES = [
    (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
    (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", None),
]


def is_arabic(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(1 for c in letters if _ARABIC.match(c)) / len(letters) > 0.3


def parse_blocks(content: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    para: list[str] = []
    table: list[list[str]] = []

    def flush() -> None:
        nonlocal para, table
        if para:
            blocks.append({"type": "paragraph", "text": " ".join(para).strip()})
            para = []
        if table:
            blocks.append({"type": "table", "rows": table})
            table = []

    for raw in content.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        stripped = line.strip()
        heading = re.match(r"^(#{1,3})\s+(.*)$", stripped)
        if heading:
            flush()
            blocks.append({"type": "heading", "level": len(heading.group(1)), "text": heading.group(2).strip()})
        elif stripped.startswith(("- ", "* ", "• ")):
            flush()
            blocks.append({"type": "bullet", "text": stripped[2:].strip()})
        elif stripped.startswith("|") and stripped.endswith("|"):
            if para:
                blocks.append({"type": "paragraph", "text": " ".join(para).strip()})
                para = []
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                table.append(cells)
        elif not stripped:
            flush()
        else:
            if table:
                flush()
            para.append(stripped)
    flush()
    return blocks


def find_fonts() -> tuple[str | None, str | None]:
    for regular, bold in FONT_CANDIDATES:
        if os.path.isfile(regular):
            return regular, bold if bold and os.path.isfile(bold) else None
    return None, None


def render_pdf(title: str, blocks: list[dict[str, Any]]) -> bytes:
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    regular, bold = find_fonts()
    pdf = FPDF()
    pdf.set_auto_page_break(True, margin=15)
    pdf.set_title(title[:200])
    pdf.set_creator("JARVIS")
    if regular is None:
        if any(ord(c) > 255 for b in blocks for c in str(b.get("text", ""))) or any(ord(c) > 255 for c in title):
            raise ValueError("no_unicode_font")
        family = "helvetica"
    else:
        family = "jarvis"
        pdf.add_font(family, fname=regular)
        pdf.add_font(family, style="B", fname=bold or regular)
    shaping = False
    if regular is not None:
        try:
            import uharfbuzz  # noqa: F401

            shaping = True
        except ImportError:
            shaping = False
    pdf.add_page()
    width = pdf.w - pdf.l_margin - pdf.r_margin

    def write(text: str, size: float, style: str = "", gap: float = 2.0) -> None:
        rtl = is_arabic(text)
        if rtl and not shaping:
            raise ValueError("arabic_needs_uharfbuzz")
        if shaping:
            pdf.set_text_shaping(use_shaping_engine=True, direction="rtl" if rtl else "ltr")
        pdf.set_font(family, style=style, size=size)
        pdf.multi_cell(width, size * 0.55, text, align="R" if rtl else "L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(gap)

    write(title, 18, "B", 4)
    for block in blocks:
        kind = block["type"]
        if kind == "heading":
            write(block["text"], {1: 15, 2: 13, 3: 12}.get(block.get("level", 2), 12), "B", 2)
        elif kind == "bullet":
            write(("• " if not is_arabic(block["text"]) else "") + block["text"] + (" •" if is_arabic(block["text"]) else ""), 11)
        elif kind == "paragraph":
            write(block["text"], 11, "", 3)
        elif kind == "table":
            rows = block["rows"][:200]
            cols = max(len(r) for r in rows) if rows else 0
            if not cols:
                continue
            pdf.set_font(family, size=9)
            if shaping:
                pdf.set_text_shaping(use_shaping_engine=True, direction="ltr")
            with pdf.table(col_widths=[width / cols] * cols, text_align="LEFT", first_row_as_headings=True) as table:
                for r in rows:
                    row = table.row()
                    for c in range(cols):
                        row.cell(str(r[c]) if c < len(r) else "")
            pdf.ln(3)
    return bytes(pdf.output())


def render_docx(title: str, blocks: list[dict[str, Any]]) -> bytes:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    document = docx.Document()
    document.core_properties.title = title[:200]
    document.core_properties.author = "JARVIS"

    def rtl(paragraph: Any) -> None:
        ppr = paragraph._p.get_or_add_pPr()
        bidi = OxmlElement("w:bidi")
        bidi.set(qn("w:val"), "1")
        ppr.append(bidi)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        for run in paragraph.runs:
            rpr = run._r.get_or_add_rPr()
            el = OxmlElement("w:rtl")
            el.set(qn("w:val"), "1")
            rpr.append(el)

    def add(paragraph: Any, text: str) -> None:
        if is_arabic(text):
            rtl(paragraph)

    add(document.add_heading(title, level=0), title)
    for block in blocks:
        if block["type"] == "heading":
            add(document.add_heading(block["text"], level=min(3, block.get("level", 1))), block["text"])
        elif block["type"] == "bullet":
            add(document.add_paragraph(block["text"], style="List Bullet"), block["text"])
        elif block["type"] == "paragraph":
            add(document.add_paragraph(block["text"]), block["text"])
        elif block["type"] == "table":
            rows = block["rows"][:500]
            cols = max(len(r) for r in rows) if rows else 0
            if not cols:
                continue
            table = document.add_table(rows=len(rows), cols=cols)
            table.style = "Table Grid"
            for r, row in enumerate(rows):
                for c in range(cols):
                    table.cell(r, c).text = str(row[c]) if c < len(row) else ""
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def render_csv(rows: list[list[Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n" if sys.platform == "win32" else "\n")
    for row in rows[:100_000]:
        writer.writerow(["" if v is None else _csv_safe(str(v)) for v in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _csv_safe(value: str) -> str:
    """Neutralize spreadsheet formula injection (cells starting with = + - @)."""
    return "'" + value if value[:1] in ("=", "+", "-", "@") and not re.fullmatch(r"-?\d+([.,]\d+)?", value) else value


def render_markdown(title: str, blocks: list[dict[str, Any]]) -> bytes:
    lines = [f"# {title}", ""]
    for block in blocks:
        if block["type"] == "heading":
            lines += ["#" * (block.get("level", 1) + 1) + " " + block["text"], ""]
        elif block["type"] == "bullet":
            lines.append(f"- {block['text']}")
        elif block["type"] == "paragraph":
            lines += [block["text"], ""]
        elif block["type"] == "table":
            rows = block["rows"]
            if rows:
                cols = max(len(r) for r in rows)
                norm = [list(r) + [""] * (cols - len(r)) for r in rows]
                lines.append("| " + " | ".join(norm[0]) + " |")
                lines.append("|" + "---|" * cols)
                lines += ["| " + " | ".join(r) + " |" for r in norm[1:]]
                lines.append("")
    return ("\n".join(lines).rstrip() + "\n").encode("utf-8")


def render(fmt: str, title: str, content: str | None, rows: list[list[Any]] | None) -> bytes:
    blocks = parse_blocks(content or "")
    if rows:
        blocks.append({"type": "table", "rows": [[str(c) for c in r] for r in rows]})
    if fmt == "pdf":
        return render_pdf(title, blocks)
    if fmt == "docx":
        return render_docx(title, blocks)
    if fmt == "csv":
        if rows:
            return render_csv(rows)
        table = next((b["rows"] for b in blocks if b["type"] == "table"), None)
        if table is None:
            raise ValueError("csv_needs_rows")
        return render_csv(table)
    if fmt == "md":
        return render_markdown(title, blocks)
    raise ValueError("unsupported_format")


def verify_rendered(path: Path, fmt: str) -> bool:
    """Re-open the written file with the matching reader to prove it is a valid document."""
    try:
        if fmt == "pdf":
            from pypdf import PdfReader

            return len(PdfReader(str(path)).pages) >= 1
        if fmt == "docx":
            import docx

            return bool(docx.Document(str(path)).paragraphs)
        return path.stat().st_size > 0
    except Exception:  # noqa: BLE001
        return False
