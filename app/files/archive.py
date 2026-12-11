"""ZIP creation and safe extraction of ZIP/TAR archives into authorized read-write folders.

Extraction refuses: absolute paths, drive letters, "..", Windows device names/alternate streams (via the
path guard), symbolic and hard links, device files, protected file names, more than MAX_MEMBERS entries,
more than MAX_TOTAL bytes in total, and suspicious compression ratios (zip bombs). Sizes are counted while
streaming, so forged headers do not help. Nothing is overwritten: the target folder must be new or empty.
Nested archives are not unpacked.
"""

from __future__ import annotations

import os
import stat
import tarfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from ..permissions.paths import PathGuard, is_protected_name
from ..execution import check_cancelled, commit_temp_file, file_intent, perform
from ..permissions.cancel import Cancelled
from ..tool_errors import ToolError

MAX_MEMBERS = 10_000
MAX_TOTAL = 1024 * 1024 * 1024  # 1 GiB uncompressed
MAX_RATIO = 200
CHUNK = 1 << 20


def _safe_member_name(name: str) -> str:
    name = name.replace("\\", "/")
    if not name or name.startswith("/") or (len(name) > 1 and name[1] == ":") or "\x00" in name:
        raise ToolError("archive_unsafe_path")
    parts = [p for p in PurePosixPath(name).parts if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ToolError("archive_path_traversal")
    return "/".join(parts)


def create_zip(guard: PathGuard, sources: list[str], dest: str, *, cancel: Any = None) -> dict[str, Any]:
    if not dest.lower().endswith(".zip"):
        raise ToolError("archive_must_be_zip")
    target = guard.resolve(dest, write=True, must_exist=False)
    if os.path.lexists(target.path):
        raise ToolError("target_exists")
    guard.recheck_before_write(target)
    resolved = [guard.resolve(s) for s in sources]
    count, total = 0, 0
    tmp = target.path.with_name(f".{target.path.name}.jarvis-tmp")
    try:
        with zipfile.ZipFile(tmp, "x", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in resolved:
                if item.path.is_file():
                    entries = [(item.path, item.path.name)]
                else:
                    entries = []
                    for dirpath, dirnames, filenames in os.walk(item.path, followlinks=False):
                        dirnames[:] = [d for d in dirnames if not is_protected_name(d)
                                       and not os.path.islink(os.path.join(dirpath, d))]
                        for name in filenames:
                            path = Path(dirpath, name)
                            if os.path.islink(path) or is_protected_name(name):
                                continue
                            entries.append((path, f"{item.path.name}/{path.relative_to(item.path).as_posix()}"))
                for path, arcname in entries:
                    if cancel is not None:
                        cancel.raise_if_cancelled()
                    if path.resolve() == target.path.resolve():
                        continue
                    total += path.stat().st_size
                    if total > MAX_TOTAL * 2:
                        raise ToolError("archive_too_large")
                    zf.write(path, arcname)
                    count += 1
        commit_temp_file(tmp, target.path, target.virtual)
    finally:
        if tmp.exists():
            tmp.unlink()  # effect-ok: our own temporary file
    with zipfile.ZipFile(target.path) as zf:
        ok = zf.testzip() is None and len(zf.namelist()) == count
    return {"archive": target.virtual, "files": count, "bytes_in": total, "size": target.path.stat().st_size,
            "verified": ok}


def inspect_archive(guard: PathGuard, archive: str) -> dict[str, Any]:
    source = guard.resolve(archive, kind="file")
    members = _members(source.path)
    total = sum(m["size"] for m in members)
    problems = sorted({m["problem"] for m in members if m.get("problem")})
    return {"archive": source.virtual, "entries": len(members), "uncompressed_bytes": total,
            "problems": problems, "sample": [m["name"] for m in members[:30]]}


def _members(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist()[: MAX_MEMBERS + 1]:
                mode = info.external_attr >> 16
                problem = None
                if stat.S_ISLNK(mode):
                    problem = "symlink"
                elif info.compress_size and info.file_size / max(1, info.compress_size) > MAX_RATIO:
                    problem = "suspicious_ratio"
                try:
                    _safe_member_name(info.filename)
                except ToolError as exc:
                    problem = exc.code
                out.append({"name": info.filename, "size": info.file_size, "dir": info.is_dir(), "problem": problem})
        return out
    try:
        with tarfile.open(path) as tf:
            for member in tf.getmembers()[: MAX_MEMBERS + 1]:
                problem = None
                if member.issym() or member.islnk():
                    problem = "link"
                elif not (member.isfile() or member.isdir()):
                    problem = "special_file"
                try:
                    _safe_member_name(member.name)
                except ToolError as exc:
                    problem = exc.code
                out.append({"name": member.name, "size": member.size, "dir": member.isdir(), "problem": problem})
    except tarfile.TarError:
        raise ToolError("unsupported_archive") from None
    return out


def extract_archive(guard: PathGuard, archive: str, dest: str | None, *, cancel: Any = None) -> dict[str, Any]:
    source = guard.resolve(archive, kind="file")
    if dest is None:
        stem = source.path.name.split(".")[0] or "extracted"
        dest = f"{source.virtual.rsplit('/', 1)[0]}/{stem}"
    target = guard.resolve(dest, write=True, must_exist=False)
    if target.path.exists() and (not target.path.is_dir() or any(target.path.iterdir())):
        raise ToolError("target_not_empty")
    members = _members(source.path)
    if len(members) > MAX_MEMBERS:
        raise ToolError("archive_too_many_entries")
    if sum(m["size"] for m in members) > MAX_TOTAL:
        raise ToolError("archive_too_large")
    blocking = [m for m in members if m.get("problem") in ("archive_path_traversal", "archive_unsafe_path",
                                                          "suspicious_ratio")]
    if blocking:
        raise ToolError(blocking[0]["problem"])
    perform("file_mkdir", file_intent("file_mkdir", path=target.path, virtual=target.virtual),
            lambda: target.path.mkdir(parents=True, exist_ok=True))
    written, skipped, total = 0, [], 0

    def destination(name: str) -> Path | None:
        clean = _safe_member_name(name)
        if any(is_protected_name(p) for p in clean.split("/")):
            skipped.append({"name": name, "reason": "protected_name"})
            return None
        resolved = guard.resolve(f"{target.virtual}/{clean}", write=True, must_exist=False)
        if os.path.lexists(resolved.path):
            raise ToolError("archive_duplicate_entry")
        return resolved.path

    def copy_stream(src: Any, out_path: Path, declared: int) -> int:
        nonlocal total
        check_cancelled()
        out_path.parent.mkdir(parents=True, exist_ok=True)  # effect-ok: folder inside the new extraction folder
        size = 0
        tmp = out_path.with_name(f".{out_path.name}.jarvis-tmp")
        with open(tmp, "xb") as fh:  # effect-ok: temporary name, committed through the effect gate below
            while True:
                block = src.read(CHUNK)
                if not block:
                    break
                size += len(block)
                total += len(block)
                if size > max(declared, 1) * 1.01 + CHUNK or total > MAX_TOTAL:
                    raise ToolError("archive_too_large")
                if cancel is not None:
                    cancel.raise_if_cancelled()
                fh.write(block)
        commit_temp_file(tmp, out_path, None)
        return size

    try:
        if zipfile.is_zipfile(source.path):
            with zipfile.ZipFile(source.path) as zf:
                for info in zf.infolist():
                    if stat.S_ISLNK(info.external_attr >> 16):
                        skipped.append({"name": info.filename, "reason": "symlink"})
                        continue
                    out = destination(info.filename)
                    if out is None:
                        continue
                    if info.is_dir():
                        out.mkdir(parents=True, exist_ok=True)  # effect-ok: folder inside the new extraction folder
                        continue
                    with zf.open(info) as src:
                        copy_stream(src, out, info.file_size)
                    written += 1
        else:
            with tarfile.open(source.path) as tf:
                for member in tf.getmembers():
                    if not (member.isfile() or member.isdir()):
                        skipped.append({"name": member.name, "reason": "link_or_special"})
                        continue
                    out = destination(member.name)
                    if out is None:
                        continue
                    if member.isdir():
                        out.mkdir(parents=True, exist_ok=True)  # effect-ok: folder inside the new extraction folder
                        continue
                    src = tf.extractfile(member)
                    if src is None:
                        continue
                    with src:
                        copy_stream(src, out, member.size)
                    written += 1
    except (ToolError, Cancelled):
        _cleanup(target.path)
        raise
    return {"archive": source.virtual, "extracted_to": target.virtual, "files": written, "bytes": total,
            "skipped": skipped[:50], "verified": written == sum(1 for m in members if not m["dir"]) - len(skipped)}


def _cleanup(folder: Path) -> None:
    """Remove a partially extracted folder that JARVIS created (only regular files and dirs inside it)."""
    for dirpath, dirnames, filenames in os.walk(folder, topdown=False, followlinks=False):
        for name in filenames:
            try:
                os.unlink(os.path.join(dirpath, name))  # effect-ok: rollback of our own partial extraction
            except OSError:
                pass
        for name in dirnames:
            try:
                os.rmdir(os.path.join(dirpath, name))  # effect-ok: rollback of our own partial extraction
            except OSError:
                pass
    try:
        folder.rmdir()  # effect-ok: rollback of our own partial extraction
    except OSError:
        pass
