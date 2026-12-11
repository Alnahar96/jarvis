"""Optional local OCR.

Engines (chosen by JARVIS_OCR_ENGINE, default auto):
- tesseract: the Tesseract command line (Windows installer: UB Mannheim build; add "deu" and "ara" language
  data). Called with an argument list (never a shell), image bytes on stdin, a timeout, TSV output.
- windows: Windows.Media.Ocr through the optional "winrt" Python packages (uses the OCR languages installed in
  Windows Settings). Implemented but untested in the build workspace.
If neither is available, OCR is reported as unavailable - JARVIS never pretends to have read an image.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # Pillow is imported only when an image is really processed (0.5)
    from PIL import Image

WINDOWS_TESSERACT = (r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                     r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe")


@dataclass
class Word:
    text: str
    conf: float
    box: tuple[int, int, int, int]  # x, y, w, h in the original image's pixels


@dataclass
class OcrResult:
    text: str
    words: list[Word] = field(default_factory=list)
    engine: str = ""
    languages: str = ""

    @property
    def mean_confidence(self) -> float | None:
        confs = [w.conf for w in self.words if w.conf >= 0]
        return round(sum(confs) / len(confs), 1) if confs else None


class OcrUnavailable(Exception):
    pass


def _prepare(image: Image.Image) -> tuple[Image.Image, float]:
    from PIL import Image, ImageOps

    img = ImageOps.exif_transpose(image)
    if img.mode not in ("L", "RGB"):
        img = img.convert("RGB")
    scale = 1.0
    if img.width < 1200:  # small UI text is recognized much better at 2x
        scale = 2.0
        img = img.resize((img.width * 2, img.height * 2), Image.Resampling.LANCZOS)
    return img.convert("L"), scale


class TesseractOcr:
    name = "tesseract"

    def __init__(self, cmd: str, timeout_s: float = 90.0) -> None:
        self.cmd = cmd
        self.timeout_s = timeout_s

    @staticmethod
    def find(configured: str | None) -> str | None:
        if configured:
            return configured if os.path.isfile(configured) else None
        found = shutil.which("tesseract")
        if found:
            return found
        if sys.platform == "win32":
            return next((p for p in WINDOWS_TESSERACT if os.path.isfile(p)), None)
        return None

    def installed_languages(self) -> set[str]:
        return _tesseract_langs(self.cmd)

    def recognize(self, image: Image.Image, languages: str) -> OcrResult:
        wanted = [lang for lang in languages.split("+") if lang]
        have = self.installed_languages()
        usable = [lang for lang in wanted if lang in have] or (["eng"] if "eng" in have else sorted(have)[:1])
        if not usable:
            raise OcrUnavailable("no_tesseract_languages")
        prepared, scale = _prepare(image)
        buf = io.BytesIO()
        prepared.save(buf, format="PNG")
        try:
            proc = subprocess.run(  # noqa: S603 - fixed executable, argument list, no shell
                [self.cmd, "stdin", "stdout", "-l", "+".join(usable), "--psm", "3", "tsv"],
                input=buf.getvalue(), capture_output=True, timeout=self.timeout_s, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise OcrUnavailable(type(exc).__name__) from None
        if proc.returncode != 0:
            raise OcrUnavailable("tesseract_failed")
        return _parse_tsv(proc.stdout.decode("utf-8", "replace"), scale, "+".join(usable))


def _parse_tsv(tsv: str, scale: float, langs: str) -> OcrResult:
    words: list[Word] = []
    lines: dict[tuple[int, int, int], list[str]] = {}
    order: list[tuple[int, int, int]] = []
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5":
            continue
        text = cols[11].strip()
        if not text:
            continue
        try:
            left, top, width, height = (int(int(c) / scale) for c in cols[6:10])
            conf = float(cols[10])
        except ValueError:
            continue
        words.append(Word(text, conf, (left, top, width, height)))
        key = (int(cols[2]), int(cols[3]), int(cols[4]))  # block, paragraph, line
        if key not in lines:
            lines[key] = []
            order.append(key)
        lines[key].append(text)
    text_lines, previous_block = [], None
    for key in order:
        if previous_block is not None and key[0] != previous_block:
            text_lines.append("")
        text_lines.append(" ".join(lines[key]))
        previous_block = key[0]
    return OcrResult("\n".join(text_lines).strip(), words, "tesseract", langs)


@lru_cache(maxsize=4)
def _tesseract_langs(cmd: str) -> set[str]:
    try:
        proc = subprocess.run([cmd, "--list-langs"], capture_output=True, timeout=15, check=False)  # noqa: S603
    except (OSError, subprocess.TimeoutExpired):
        return set()
    out = proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")
    return {line.strip() for line in out.splitlines()[1:] if line.strip() and " " not in line.strip()}


class WindowsOcr:  # pragma: no cover - requires Windows and the optional winrt packages
    """Windows.Media.Ocr via the winrt projection. Untested in the Linux build workspace."""

    name = "windows"

    def __init__(self) -> None:
        from winrt.windows.media.ocr import OcrEngine  # type: ignore[import-not-found]

        self._engine_cls = OcrEngine

    def recognize(self, image: Image.Image, languages: str) -> OcrResult:
        import asyncio

        from winrt.windows.globalization import Language  # type: ignore[import-not-found]
        from winrt.windows.graphics.imaging import (  # type: ignore[import-not-found]
            BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap)
        from winrt.windows.storage.streams import DataWriter  # type: ignore[import-not-found]

        rgba = image.convert("RGBA")
        writer = DataWriter()
        writer.write_bytes(list(rgba.tobytes()))
        bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.RGBA8,
                                                        rgba.width, rgba.height, BitmapAlphaMode.PREMULTIPLIED)
        tags = {"eng": "en-US", "deu": "de-DE", "ara": "ar"}
        engine = None
        for code in languages.split("+"):
            tag = tags.get(code)
            if tag and self._engine_cls.is_language_supported(Language(tag)):
                engine = self._engine_cls.try_create_from_language(Language(tag))
                break
        engine = engine or self._engine_cls.try_create_from_user_profile_languages()
        if engine is None:
            raise OcrUnavailable("no_windows_ocr_language")
        result = asyncio.run(_await(engine.recognize_async(bitmap)))
        words: list[Word] = []
        lines: list[str] = []
        for line in result.lines:
            lines.append(line.text)
            for word in line.words:
                r = word.bounding_rect
                words.append(Word(word.text, -1.0, (int(r.x), int(r.y), int(r.width), int(r.height))))
        return OcrResult("\n".join(lines), words, "windows", languages)


async def _await(operation: Any) -> Any:  # pragma: no cover
    return await operation


def get_ocr(settings: Any) -> TesseractOcr | WindowsOcr | None:
    mode = settings.ocr_engine
    if mode == "off":
        return None
    if mode in ("auto", "tesseract"):
        cmd = TesseractOcr.find(settings.tesseract_cmd)
        if cmd and _tesseract_langs(cmd):
            return TesseractOcr(cmd)
        if mode == "tesseract":
            return None
    if mode in ("auto", "windows") and sys.platform == "win32":
        try:
            return WindowsOcr()
        except Exception:  # noqa: BLE001 - optional dependency missing
            return None
    return None


def ocr_status(settings: Any) -> dict[str, Any]:
    engine = get_ocr(settings)
    if engine is None:
        return {"available": False, "engine": None, "languages": []}
    langs = sorted(engine.installed_languages()) if isinstance(engine, TesseractOcr) else []
    return {"available": True, "engine": engine.name, "languages": langs}
