"""Controlled file management inside authorized read-write folders.

Every operation is planned first (virtual source/target paths, overwrite flags, sizes), shown to the owner
when approval is needed, re-validated immediately before it touches the disk, verified afterwards (exists,
size, SHA-256) and journaled with undo information. Deleting means moving to the OS recycle bin
(send2trash); overwriting first copies the original into data/backups so the change can be rolled back.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..db import Database
from ..permissions.paths import PathGuard, Resolved
from ..tool_errors import ToolError
from ..execution import fault, file_intent, perform, refuse_if_cancelled
from ..permissions.cancel import Cancelled
from ..util import Clock, canonical_json, iso, sha256_hex
from .extract import kind_for
from .index import sha256_file

CATEGORY_BY_KIND = {
    "pdf": "PDF", "docx": "Documents", "text": "Documents", "markdown": "Documents", "pptx": "Presentations",
    "xlsx": "Spreadsheets", "csv": "Spreadsheets", "image": "Images", "code": "Code", "json": "Data",
    "xml": "Data", "yaml": "Data", "html": "Web",
}
ARCHIVE_EXTS = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".7z", ".rar")
MEDIA_EXTS = {".mp3": "Audio", ".wav": "Audio", ".m4a": "Audio", ".mp4": "Videos", ".mkv": "Videos",
              ".mov": "Videos", ".avi": "Videos", ".gif": "Images", ".webp": "Images", ".bmp": "Images",
              ".heic": "Images", ".doc": "Documents", ".odt": "Documents", ".rtf": "Documents", ".xls": "Spreadsheets",
              ".ods": "Spreadsheets", ".ppt": "Presentations", ".odp": "Presentations"}


@dataclass
class Op:
    op: str  # mkdir | copy | move | rename | trash | write
    src: str | None = None  # virtual paths
    dst: str | None = None
    overwrite: bool = False
    size: int | None = None
    note: str | None = None
    content: str | None = field(default=None, repr=False)  # for "write"

    def public(self) -> dict[str, Any]:
        data = {k: v for k, v in asdict(self).items() if v not in (None, False) and k != "content"}
        if self.content is not None:
            data["chars"] = len(self.content)
        return data


def plan_hash(ops: list[Op]) -> str:
    return sha256_hex(canonical_json([o.public() for o in ops]))


class FileManager:
    def __init__(self, db: Database, clock: Clock, guard: PathGuard, backup_dir: Path) -> None:
        self.db = db
        self.clock = clock
        self.guard = guard
        self.backup_dir = backup_dir

    # ------------------------------------------------------------------ planning
    def plan_copy_move(self, op: str, src: str, dst: str, *, overwrite: bool = False) -> Op:
        source = self.guard.resolve(src, write=(op == "move"))
        if source.rel == "":
            raise ToolError("cannot_move_folder_root")
        target = self._target(dst, source)
        exists = os.path.lexists(target.path)
        if exists and not overwrite:
            raise ToolError("target_exists")
        if exists and target.path.is_dir():
            raise ToolError("target_is_directory")
        if source.path.is_dir() and (target.path == source.path or str(target.path).startswith(str(source.path) + os.sep)):
            raise ToolError("cannot_copy_into_itself")
        size = source.path.stat().st_size if source.path.is_file() else None
        return Op(op, source.virtual, target.virtual, overwrite=exists, size=size)

    def _target(self, dst: str, source: Resolved | None = None) -> Resolved:
        target = self.guard.resolve(dst, write=True, must_exist=False)
        if target.path.is_dir() and source is not None:  # copy/move INTO an existing folder
            target = self.guard.resolve(f"{target.virtual}/{source.path.name}", write=True, must_exist=False)
        if not target.path.parent.is_dir():
            raise ToolError("parent_folder_missing")
        return target

    def plan_rename(self, path: str, new_name: str) -> Op:
        if not new_name or "/" in new_name or "\\" in new_name or new_name in (".", ".."):
            raise ToolError("invalid_name")
        source = self.guard.resolve(path, write=True)
        if source.rel == "":
            raise ToolError("cannot_rename_folder_root")
        parent_virtual = source.virtual.rsplit("/", 1)[0]
        target = self.guard.resolve(f"{parent_virtual}/{new_name}", write=True, must_exist=False)
        if os.path.lexists(target.path) and os.path.normcase(str(target.path)) != os.path.normcase(str(source.path)):
            raise ToolError("target_exists")
        return Op("rename", source.virtual, target.virtual)

    def plan_trash(self, paths: list[str]) -> list[Op]:
        ops = []
        for raw in paths:
            source = self.guard.resolve(raw, write=True)
            if source.rel == "":
                raise ToolError("cannot_delete_folder_root")
            size = source.path.stat().st_size if source.path.is_file() else None
            ops.append(Op("trash", source.virtual, size=size, note="recycle bin"))
        return ops

    def plan_write(self, path: str, content: str, *, overwrite: bool) -> Op:
        target = self.guard.resolve(path, write=True, must_exist=False)
        exists = os.path.lexists(target.path)
        if exists and not overwrite:
            raise ToolError("target_exists")
        if exists and not target.path.is_file():
            raise ToolError("not_a_file")
        if not target.path.parent.is_dir():
            raise ToolError("parent_folder_missing")
        return Op("write", None, target.virtual, overwrite=exists, size=len(content.encode()), content=content)

    def plan_mkdir(self, path: str) -> Op:
        target = self.guard.resolve(path, write=True, must_exist=False)
        if os.path.lexists(target.path):
            raise ToolError("target_exists")
        if not target.path.parent.is_dir():
            raise ToolError("parent_folder_missing")
        return Op("mkdir", None, target.virtual)

    # ------------------------------------------------------------------ duplicates and organization
    def duplicates(self, folder_path: str, *, min_size: int = 1, cancel: Any = None, max_files: int = 20000
                   ) -> dict[str, Any]:
        base = self.guard.resolve(folder_path, kind="dir")
        by_size: dict[int, list[Path]] = defaultdict(list)
        scanned = 0
        for dirpath, dirnames, filenames in os.walk(base.path, followlinks=False):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d))
                           and d.lower() not in {"node_modules", ".git", "__pycache__", ".venv"}]
            for name in filenames:
                path = Path(dirpath, name)
                if os.path.islink(path) or not self.guard.is_listable(path, base.folder):
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                if size >= min_size:
                    by_size[size].append(path)
                scanned += 1
                if cancel is not None:
                    cancel.raise_if_cancelled()
                if scanned >= max_files:
                    break
        groups: dict[str, list[Path]] = defaultdict(list)
        for size, paths in by_size.items():
            if len(paths) < 2:
                continue
            for path in paths:
                groups[sha256_file(path, cancel)].append(path)
        result = []
        wasted = 0
        for digest, paths in groups.items():
            if len(paths) < 2:
                continue
            paths.sort(key=lambda p: (p.stat().st_mtime, len(str(p))))
            size = paths[0].stat().st_size
            wasted += size * (len(paths) - 1)
            result.append({"sha256": digest[:16], "size": size, "keep_suggestion": self.guard.virtual(paths[0]),
                           "files": [self.guard.virtual(p) for p in paths]})
        result.sort(key=lambda g: g["size"] * (len(g["files"]) - 1), reverse=True)
        return {"folder": base.virtual, "scanned_files": scanned, "duplicate_groups": len(result),
                "wasted_bytes": wasted, "groups": result[:100], "method": "size + SHA-256 (byte-identical files)"}

    def plan_organization(self, folder_path: str, *, strategy: str = "by_type", recursive: bool = False,
                          duplicates_to_trash: bool = False, cancel: Any = None) -> list[Op]:
        base = self.guard.resolve(folder_path, write=True, kind="dir")
        files: list[Path] = []
        walker = os.walk(base.path, followlinks=False) if recursive else [(str(base.path), [], os.listdir(base.path))]
        for dirpath, dirnames, filenames in walker:
            if recursive:
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for name in sorted(filenames):
                path = Path(dirpath, name)
                if path.is_file() and not os.path.islink(path) and not name.startswith(".") and \
                        self.guard.is_listable(path, base.folder):
                    files.append(path)
        ops: list[Op] = []
        trash: set[Path] = set()
        if duplicates_to_trash:
            dups = self.duplicates(base.virtual, cancel=cancel)
            for group in dups["groups"]:
                for virtual in group["files"][1:]:
                    resolved = self.guard.resolve(virtual, write=True)
                    trash.add(resolved.path)
                    ops.append(Op("trash", virtual, size=group["size"], note=f"duplicate of {group['files'][0]}"))
        planned_targets: set[str] = set()
        made_dirs: set[str] = set()
        for path in files[:2000]:
            if path in trash:
                continue
            category = self._category(path, strategy)
            rel_parent = Path(os.path.relpath(path.parent, base.path)).as_posix()
            if rel_parent.split("/")[0] == category:
                continue  # already organized
            target_dir = f"{base.virtual}/{category}"
            if target_dir not in made_dirs and not (base.path / category).exists():
                ops.append(Op("mkdir", None, target_dir))
            made_dirs.add(target_dir)
            target = f"{target_dir}/{path.name}"
            stem, suffix, n = path.stem, path.suffix, 2
            while target in planned_targets or (base.path / category / Path(target).name).exists():
                target = f"{target_dir}/{stem} ({n}){suffix}"
                n += 1
            planned_targets.add(target)
            ops.append(Op("move", self.guard.virtual(path), target, size=path.stat().st_size))
        return ops

    @staticmethod
    def _category(path: Path, strategy: str) -> str:
        if strategy == "by_year":
            return str(datetime.fromtimestamp(path.stat().st_mtime).year)
        if strategy == "by_extension":
            return (path.suffix.lower().lstrip(".") or "no-extension").upper()
        name = path.name.lower()
        if name.endswith(ARCHIVE_EXTS):
            return "Archives"
        kind = kind_for(path)
        if kind:
            return CATEGORY_BY_KIND.get(kind, "Other")
        return MEDIA_EXTS.get(path.suffix.lower(), "Other")

    # ------------------------------------------------------------------ execution
    def execute(self, ops: list[Op], *, run_id: str | None = None, cancel: Any = None) -> dict[str, Any]:
        batch_id = "b_" + uuid.uuid4().hex[:12]
        done, failed = [], None
        for index, op in enumerate(ops):
            if cancel is not None and cancel.cancelled:
                failed = {"index": index, "op": op.public(), "error": "cancelled"}
                break
            try:
                undo, digest = self._apply(op, batch_id)
                fault("batch_op_done")
                verified = self._verify(op, digest)
                if not verified:
                    raise ToolError("verification_failed")
                self._journal(batch_id, run_id, op, "done", undo=undo, digest=digest)
                done.append({**op.public(), "verified": True})
            except ToolError as exc:
                self._journal(batch_id, run_id, op, "failed", error=exc.code)
                failed = {"index": index, "op": op.public(), "error": exc.code}
                break
            except Cancelled:
                self._journal(batch_id, run_id, op, "failed", error="cancelled")
                failed = {"index": index, "op": op.public(), "error": "cancelled"}
                break
            except OSError as exc:
                self._journal(batch_id, run_id, op, "failed", error=type(exc).__name__)
                failed = {"index": index, "op": op.public(), "error": f"os_error:{type(exc).__name__}"}
                break
        return {"batch_id": batch_id, "completed": len(done), "planned": len(ops), "done": done[:200],
                "failed": failed, "verified": failed is None and len(done) == len(ops),
                "undo_available": bool(done) and any(d["op"] != "trash" for d in done)}

    def _apply(self, op: Op, batch_id: str) -> tuple[dict[str, Any] | None, str | None]:
        """One operation. The visible change is a single atomic step (mkdir, os.replace, send2trash) that runs
        through execution.perform: refused after cancellation, intent logged before (with expected hashes) and
        marked done after, so an interrupted change can be reconciled against the disk (0.5)."""
        if op.op == "mkdir":
            target = self.guard.resolve(op.dst or "", write=True, must_exist=False)
            self.guard.recheck_before_write(target)
            perform("file_mkdir", file_intent("file_mkdir", path=target.path, virtual=target.virtual),
                    target.path.mkdir)
            return {"rmdir": target.virtual}, None
        if op.op in ("copy", "move", "rename"):
            source = self.guard.resolve(op.src or "", write=op.op != "copy")
            target = self.guard.resolve(op.dst or "", write=True, must_exist=False)
            self.guard.recheck_before_write(target)
            if os.path.lexists(target.path) and not op.overwrite:
                raise ToolError("target_exists")
            refuse_if_cancelled(f"file_{op.op}", {"virtual": target.virtual})
            backup = self._backup(target, batch_id) if os.path.lexists(target.path) else None
            digest = sha256_file(source.path) if source.path.is_file() else None
            if op.op == "copy":
                # Copy into a temporary name next to the target, then one atomic rename: the target either does
                # not exist yet or is complete (a crash can never leave a half-copied file under its name).
                tmp = target.path.with_name(f".{target.path.name}.jarvis-tmp-{uuid.uuid4().hex[:6]}")
                try:
                    if source.path.is_dir():
                        shutil.copytree(source.path, tmp, symlinks=True)  # effect-ok: temporary name, renamed below
                    else:
                        shutil.copy2(source.path, tmp)  # effect-ok: temporary name, renamed below
                    perform("file_copy", file_intent("file_copy", path=target.path, virtual=target.virtual,
                                                     content_sha256=digest, tmp=tmp),
                            lambda: os.replace(tmp, target.path))
                finally:
                    if os.path.lexists(tmp):
                        _remove_tmp(tmp)
                return {"trash_copy": target.virtual, "sha256": digest, "restore": backup}, digest

            def move() -> None:  # runs inside perform() below
                if source.path.is_dir():
                    shutil.move(source.path, target.path)  # effect-ok: called by perform("file_move")
                else:
                    os.replace(source.path, target.path)  # effect-ok: called by perform("file_move")

            perform("file_move", file_intent("file_move", src=source.path, dst=target.path, virtual=target.virtual),
                    move)
            return {"move_back": [target.virtual, source.virtual], "restore": backup}, digest
        if op.op == "trash":
            from send2trash import send2trash

            source = self.guard.resolve(op.src or "", write=True)
            perform("file_trash", {"path": str(source.path), "virtual": source.virtual},
                    lambda: send2trash(str(source.path)))
            return None, None
        if op.op == "write":
            target = self.guard.resolve(op.dst or "", write=True, must_exist=False)
            self.guard.recheck_before_write(target)
            if os.path.lexists(target.path) and not op.overwrite:
                raise ToolError("target_exists")
            refuse_if_cancelled("file_write", {"virtual": target.virtual})
            backup = self._backup(target, batch_id) if os.path.lexists(target.path) else None
            data = (op.content or "").encode("utf-8")
            digest = hashlib.sha256(data).hexdigest()
            tmp = target.path.with_name(f".{target.path.name}.jarvis-tmp")
            try:
                with open(tmp, "xb") as fh:  # effect-ok: temporary name; exclusive create never follows a planted link
                    fh.write(data)
                perform("file_write", file_intent("file_write", path=target.path, virtual=target.virtual,
                                                  content_sha256=digest, tmp=tmp),
                        lambda: os.replace(tmp, target.path))
            finally:
                if os.path.lexists(tmp):
                    _remove_tmp(tmp)
            return {"trash_copy": target.virtual, "sha256": digest, "restore": backup}, digest
        raise ToolError("unknown_operation")

    def _backup(self, target: Resolved, batch_id: str) -> str | None:
        if not target.path.is_file():
            raise ToolError("cannot_overwrite_directory")
        folder = self.backup_dir / batch_id
        folder.mkdir(parents=True, exist_ok=True)  # effect-ok: JARVIS's own backup folder (data/backups)
        dest = folder / f"{uuid.uuid4().hex[:8]}_{target.path.name}"
        shutil.copy2(target.path, dest)  # effect-ok: backup copy into data/backups (never the owner's folders)
        return json.dumps({"backup": str(dest), "original": target.virtual})

    def _verify(self, op: Op, digest: str | None) -> bool:
        if op.op == "mkdir":
            return self.guard.resolve(op.dst or "", kind="dir").path.is_dir()
        if op.op == "trash":
            source = self.guard.resolve(op.src or "", must_exist=False)
            return not os.path.lexists(source.path)
        target = self.guard.resolve(op.dst or "")
        if op.op in ("move", "rename"):
            source = self.guard.resolve(op.src or "", must_exist=False)
            gone = not os.path.lexists(source.path) or os.path.normcase(str(source.path)) == os.path.normcase(str(target.path))
            return gone and (digest is None or sha256_file(target.path) == digest)
        if target.path.is_file() and digest:
            return sha256_file(target.path) == digest
        return target.path.exists()

    def _journal(self, batch_id: str, run_id: str | None, op: Op, status: str, *, undo: Any = None,
                 digest: str | None = None, error: str | None = None) -> None:
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO file_operations (batch_id, run_id, op, src, dst, status, undo_json, error, sha256,"
                         " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (batch_id, run_id, op.op, op.src, op.dst, status, json.dumps(undo) if undo else None, error,
                          digest, iso(self.clock())))

    # ------------------------------------------------------------------ history and undo
    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM file_operations ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"id": r["id"], "batch_id": r["batch_id"], "op": r["op"], "src": r["src"], "dst": r["dst"],
                 "status": r["status"], "error": r["error"], "at": r["created_at"],
                 "undoable": r["status"] == "done" and r["op"] != "trash"} for r in rows]

    def plan_undo(self, batch_id: str) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM file_operations WHERE batch_id = ? AND status = 'done' ORDER BY id DESC",
                                (batch_id,)).fetchall()
        if not rows:
            raise ToolError("nothing_to_undo")
        steps = []
        for r in rows:
            if r["op"] == "trash":
                steps.append({"op": "manual", "note": f"restore {r['src']} from the recycle bin"})
            elif r["op"] in ("move", "rename"):
                steps.append({"op": "move_back", "src": r["dst"], "dst": r["src"]})
            elif r["op"] in ("copy", "write"):
                steps.append({"op": "trash_created", "src": r["dst"]})
            elif r["op"] == "mkdir":
                steps.append({"op": "rmdir_if_empty", "src": r["dst"]})
        return steps

    def undo(self, batch_id: str) -> dict[str, Any]:
        from send2trash import send2trash

        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM file_operations WHERE batch_id = ? AND status = 'done' ORDER BY id DESC",
                                (batch_id,)).fetchall()
        if not rows:
            raise ToolError("nothing_to_undo")
        results = []
        for r in rows:
            undo = json.loads(r["undo_json"]) if r["undo_json"] else {}
            try:
                if r["op"] in ("move", "rename"):
                    current = self.guard.resolve(r["dst"], write=True)
                    original = self.guard.resolve(r["src"], write=True, must_exist=False)
                    if os.path.lexists(original.path):
                        raise ToolError("original_location_occupied")
                    perform("file_move", file_intent("file_move", src=current.path, dst=original.path,
                                                     virtual=original.virtual),
                            lambda: os.replace(current.path, original.path) if current.path.is_file()
                            else shutil.move(current.path, original.path))
                elif r["op"] in ("copy", "write"):
                    created = self.guard.resolve(r["dst"], write=True)
                    if created.path.is_file() and undo.get("sha256") and sha256_file(created.path) != undo["sha256"]:
                        raise ToolError("file_changed_since")
                    perform("file_trash", {"path": str(created.path), "virtual": created.virtual},
                            lambda: send2trash(str(created.path)))
                elif r["op"] == "mkdir":
                    folder = self.guard.resolve(r["dst"], write=True)
                    if any(folder.path.iterdir()):
                        raise ToolError("folder_not_empty")
                    perform("file_trash", {"path": str(folder.path), "virtual": folder.virtual}, folder.path.rmdir)
                else:
                    results.append({"op": r["op"], "src": r["src"], "status": "manual",
                                    "note": "restore from the recycle bin"})
                    continue
                restore = json.loads(undo["restore"]) if undo.get("restore") else None
                if restore:
                    target = self.guard.resolve(restore["original"], write=True, must_exist=False)
                    if not os.path.lexists(target.path):
                        perform("file_copy", file_intent("file_copy", path=target.path, virtual=target.virtual,
                                                         content_sha256=sha256_file(Path(restore["backup"]))),
                                lambda: shutil.copy2(restore["backup"], target.path))
                with self.db.transaction() as conn:
                    conn.execute("UPDATE file_operations SET status = 'undone' WHERE id = ?", (r["id"],))
                results.append({"op": r["op"], "src": r["src"], "dst": r["dst"], "status": "undone"})
            except ToolError as exc:
                results.append({"op": r["op"], "src": r["src"], "dst": r["dst"], "status": "failed", "error": exc.code})
        return {"batch_id": batch_id, "results": results,
                "verified": all(x["status"] in ("undone", "manual") for x in results)}


def _remove_tmp(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)  # effect-ok: our own temporary copy
        else:
            path.unlink()  # effect-ok: our own temporary file
    except OSError:
        pass


def ops_from_json(data: list[dict[str, Any]]) -> list[Op]:
    return [Op(**{k: v for k, v in item.items() if k in Op.__dataclass_fields__}) for item in data]


def file_info(resolved: Resolved) -> dict[str, Any]:
    st = resolved.path.stat()
    info = {"path": resolved.virtual, "name": resolved.path.name, "type": "folder" if resolved.path.is_dir() else "file",
            "size": st.st_size, "modified": iso(datetime.fromtimestamp(st.st_mtime).astimezone()),
            "created": iso(datetime.fromtimestamp(getattr(st, "st_birthtime", st.st_ctime)).astimezone()),
            "kind": kind_for(resolved.path), "extension": resolved.path.suffix.lower() or None,
            "folder_access": resolved.folder.access, "read_only_attribute": not os.access(resolved.path, os.W_OK)}
    if resolved.path.is_file() and st.st_size <= 512 * 1024 * 1024:
        info["sha256"] = sha256_file(resolved.path)
    if resolved.path.is_dir():
        entries = list(os.scandir(resolved.path))
        info["entries"] = len(entries)
    return info
