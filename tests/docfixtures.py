"""Builds real sample documents (PDF, DOCX, XLSX, PPTX, images, archives) for the tests."""

from __future__ import annotations

import io
import os
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf",
                   "/System/Library/Fonts/Supplemental/Arial.ttf"]


def font_path() -> str | None:
    return next((p for p in FONT_CANDIDATES if os.path.isfile(p)), None)


def make_pdf(path: Path, pages: list[str], title: str = "Lecture Notes") -> Path:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_title(title)
    font = font_path()
    if font:
        pdf.add_font("dejavu", fname=font)
        pdf.set_font("dejavu", size=11)
    else:  # pragma: no cover
        pdf.set_font("helvetica", size=11)
    for text in pages:
        pdf.add_page()
        pdf.multi_cell(0, 6, text)
    pdf.output(str(path))
    return path


def text_image(text: str, size: tuple[int, int] = (1400, 400), font_size: int = 40) -> Image.Image:
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(font_path(), font_size) if font_path() else ImageFont.load_default()
    y = 30
    for line in text.splitlines():
        draw.text((30, y), line, fill="black", font=font)
        y += int(font_size * 1.4)
    return img


def make_scanned_pdf(path: Path, text: str) -> Path:
    from fpdf import FPDF

    img = text_image(text, (1600, 600), 48)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    pdf = FPDF()
    pdf.add_page()
    pdf.image(buf, x=10, y=10, w=190)
    pdf.output(str(path))
    return path


def make_docx(path: Path, heading: str, paragraphs: list[str], table: list[list[str]] | None = None) -> Path:
    import docx

    document = docx.Document()
    document.core_properties.title = heading
    document.add_heading(heading, level=1)
    for para in paragraphs:
        document.add_paragraph(para)
    if table:
        t = document.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, value in enumerate(row):
                t.cell(r, c).text = value
    document.save(str(path))
    return path


def make_xlsx(path: Path, rows: list[list[object]], sheet: str = "Grades") -> Path:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    for row in rows:
        ws.append(row)
    wb.save(str(path))
    return path


def make_pptx(path: Path, slides: list[tuple[str, str]]) -> Path:
    from pptx import Presentation

    deck = Presentation()
    for title, body in slides:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    deck.save(str(path))
    return path


def make_zip(path: Path, entries: dict[str, bytes], *, symlink: tuple[str, str] | None = None) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink[0])
            info.external_attr = (0o120777 << 16)
            zf.writestr(info, symlink[1])
    return path
