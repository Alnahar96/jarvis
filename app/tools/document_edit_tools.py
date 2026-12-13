"""edit_document (0.7.0): change an existing document inside an authorized folder, with a preview first.

- Text formats (txt, md, csv, json, yaml, xml, html, source code): exact find/replace edits. The approval shows a
  unified diff. Saving over the file first copies the original into JARVIS's backups (undo_file_batch restores
  it); with save_as the original is not touched at all.
- Word (.docx): find/replace inside paragraphs and table cells (formatting of a changed paragraph's first run is
  kept). Always written to a NEW file (default "<name> (edited).docx"): the original stays as it was.
- Before writing, the file is read again: if it changed since the preview was approved, nothing is written.
Only authorized folders with write access are reachable (the path guard), as for every file tool.
"""

from __future__ import annotations

import difflib
import hashlib
import io
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..policy import Permission
from ..tool_errors import ToolError
from .common import VirtualPath, check_cancel, hub, make
from .registry import ToolArgs, ToolContext, ToolSpec

TEXT_EXTS = (".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".yaml", ".yml", ".xml", ".html", ".htm", ".py",
             ".js", ".ts", ".java", ".sql", ".css", ".ini", ".toml", ".log", ".rst", ".c", ".h", ".cpp", ".cs",
             ".go", ".rs", ".php", ".rb", ".sh", ".kt", ".swift", ".vue", ".jsx", ".tsx")
MAX_TEXT = 2_000_000


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)
    find: str = Field(min_length=1, max_length=5000)
    replace: str = Field(max_length=20000)
    count: int | None = Field(default=None, ge=1, le=1000, description="how many occurrences; default all")


class EditArgs(ToolArgs):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)
    path: str = VirtualPath
    edits: list[Edit] = Field(min_length=1, max_length=50)
    save_as: str | None = Field(default=None, max_length=1024, description="write the result to a new file instead")


def _read(ctx: ToolContext, path: str) -> tuple[Any, bytes]:
    resolved = hub(ctx).guard.resolve(path, kind="file")
    data = resolved.path.read_bytes()
    if len(data) > (20_000_000 if resolved.path.suffix.lower() == ".docx" else MAX_TEXT):
        raise ToolError("file_too_large")
    return resolved, data


def _apply_text(text: str, edits: list[Edit]) -> tuple[str, list[int]]:
    counts = []
    for edit in edits:
        found = text.count(edit.find)
        if found == 0:
            raise ToolError("edit_text_not_found", find=edit.find[:80])
        n = min(found, edit.count) if edit.count else found
        text = text.replace(edit.find, edit.replace, n)
        counts.append(n)
    return text, counts


def _docx_paragraphs(document: Any) -> list[Any]:
    paragraphs = list(document.paragraphs)
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                paragraphs.extend(cell.paragraphs)
    return paragraphs


def _apply_docx(data: bytes, edits: list[Edit]) -> tuple[bytes, list[int], list[tuple[str, str]]]:
    try:
        import docx
    except ImportError:
        raise ToolError("docx_support_missing") from None
    document = docx.Document(io.BytesIO(data))
    counts = [0] * len(edits)
    changes: list[tuple[str, str]] = []
    for paragraph in _docx_paragraphs(document):
        original = paragraph.text
        if not original:
            continue
        text = original
        for i, edit in enumerate(edits):
            left = (edit.count - counts[i]) if edit.count else None
            if left is not None and left <= 0:
                continue
            found = text.count(edit.find)
            if found:
                n = min(found, left) if left is not None else found
                text = text.replace(edit.find, edit.replace, n)
                counts[i] += n
        if text != original:
            changes.append((original, text))
            runs = paragraph.runs
            if runs:  # keep the first run's formatting; the paragraph's text becomes one run
                runs[0].text = text
                for run in runs[1:]:
                    run.text = ""
            else:
                paragraph.add_run(text)
    for i, n in enumerate(counts):
        if n == 0:
            raise ToolError("edit_text_not_found", find=edits[i].find[:80])
    out = io.BytesIO()
    document.save(out)
    return out.getvalue(), counts, changes


def _plan(ctx: ToolContext, args: EditArgs) -> dict[str, Any]:
    resolved, data = _read(ctx, args.path)
    ext = resolved.path.suffix.lower()
    digest = hashlib.sha256(data).hexdigest()
    if ext == ".docx":
        _new, counts, changes = _apply_docx(data, list(args.edits))
        target = args.save_as or str(Path(resolved.virtual).with_name(f"{resolved.path.stem} (edited).docx")
                                     ).replace("\\", "/")
        diff = []
        for before, after in changes[:30]:
            diff += [f"- {before[:300]}", f"+ {after[:300]}"]
        return {"kind": "docx", "source": resolved.virtual, "target": target, "sha256": digest, "counts": counts,
                "diff": diff, "original_kept": True}
    if ext not in TEXT_EXTS:
        raise ToolError("unsupported_document_type", ext=ext)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError("not_utf8_text") from None
    new_text, counts = _apply_text(text, list(args.edits))
    diff = list(difflib.unified_diff(text.splitlines(), new_text.splitlines(), fromfile=resolved.virtual,
                                     tofile=args.save_as or resolved.virtual, lineterm="", n=2))
    return {"kind": "text", "source": resolved.virtual, "target": args.save_as or resolved.virtual,
            "sha256": digest, "counts": counts, "diff": diff[:400], "diff_truncated": len(diff) > 400,
            "original_kept": bool(args.save_as), "backup": None if args.save_as else "copied to backups (undo)"}


def _preview(ctx: ToolContext, args: EditArgs, lang: str) -> dict[str, Any]:
    return _plan(ctx, args)


def edit_document(ctx: ToolContext, args: EditArgs) -> dict[str, Any]:
    check_cancel(ctx)
    h = hub(ctx)
    plan = _plan(ctx, args)
    approved = ctx.preview if isinstance(ctx.preview, dict) else None
    if approved is not None and approved.get("sha256") not in (None, plan["sha256"]):
        raise ToolError("document_changed_since_preview")
    resolved, data = _read(ctx, args.path)
    if plan["kind"] == "docx":
        from ..execution import write_new_file

        new, counts, _ = _apply_docx(data, list(args.edits))
        target = h.guard.resolve(plan["target"], write=True, must_exist=False)
        if target.path.suffix.lower() != ".docx":
            raise ToolError("save_as_must_be_docx")
        if target.path.exists():
            raise ToolError("target_exists")
        write_new_file(target.path, target.virtual, new)
        return {"saved_as": target.virtual, "original": resolved.virtual, "replacements": counts,
                "original_kept": True}
    new_text, counts = _apply_text(data.decode("utf-8"), list(args.edits))
    if args.save_as:
        op = h.files.plan_write(args.save_as, new_text, overwrite=False)
    else:
        op = h.files.plan_write(resolved.virtual, new_text, overwrite=True)  # original copied to backups first
    result = h.files.execute([op], run_id=ctx.run_id, cancel=ctx.cancel)
    if result.get("failed"):
        raise ToolError(result["failed"]["error"])
    return {"saved": plan["target"], "replacements": counts, "original_kept": True,
            "undo": None if args.save_as else result.get("batch_id")}


def specs() -> list[ToolSpec]:
    return [make(
        "edit_document", "Change an existing document in an authorized folder by exact find/replace edits (text, "
        "Markdown, CSV, code, Word .docx). Shows a diff and waits for approval; keeps the original (backup with "
        "undo, or a new file for Word / save_as).", EditArgs, edit_document, permission=Permission.CONFIRM,
        mutating=True, scopes=("FILE_WRITE",), preview=_preview, timeout_s=120, category="files",
        summarize=lambda ctx, a, lang: {"de": "Dokument bearbeiten: {p}", "ar": "تعديل المستند: {p}"}.get(
            lang, "Edit document: {p}").format(p=a.path))]
