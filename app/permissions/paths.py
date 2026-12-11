"""Authorized folders and the path guard.

Every filesystem tool resolves its paths here. Tools see *virtual paths* "<label>/<relative/path>" so the
model never needs (or learns) absolute paths of the owner's machine. A path is accepted only if:

- it contains no control characters, ".." components, alternate data streams (":"), Windows device names
  (CON, NUL, COM1, ...), trailing dots/spaces, UNC or device prefixes (\\\\?\\, \\\\.\\, \\\\server);
- after resolving symbolic links and junctions (os.path.realpath) it is still inside the real path of an
  authorized folder (so a link pointing outside is refused);
- no component matches the protected-file list (credentials, keys, browser profiles, password databases,
  registry hives, JARVIS's own data directory and .env) - these are refused even inside authorized folders;
- the folder's access level allows the operation (read / readwrite).

Folders can only be added by the owner through the authenticated UI/API, never by a model tool.
"""

from __future__ import annotations

import fnmatch
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..db import Database
from ..tool_errors import ToolError
from ..util import Clock, iso

IS_WINDOWS = sys.platform == "win32"

_DEVICE_NAMES = {"con", "prn", "aux", "nul", "conin$", "conout$",
                 *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}
_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

# Case-insensitive glob patterns matched against every path component.
PROTECTED_PATTERNS = (
    ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".git-credentials", ".netrc", "_netrc", ".pypirc",
    ".npmrc", ".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "*.kdbx", "*.kdb", "*.keychain*",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "*.ppk", "wallet.dat", "*.ovpn",
    "login data*", "cookies", "cookies-journal", "web data", "local state", "key3.db", "key4.db", "logins.json",
    "cert9.db", "signons.sqlite", "ntuser.dat*", "sam", "system", "security", "credentials", "protect",
    "credential*.xml", "*.rdp", "secrets.json", "*.tfstate",
)


def is_protected_name(name: str) -> bool:
    lowered = name.lower()
    return any(fnmatch.fnmatchcase(lowered, pattern) for pattern in PROTECTED_PATTERNS)


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _inside(child: str, root: str) -> bool:
    child_n, root_n = _norm(child), _norm(root)
    try:
        return os.path.commonpath([child_n, root_n]) == root_n
    except ValueError:  # different drives on Windows
        return False


def system_roots() -> list[str]:
    """Directories that may never be authorized as a folder (or contain one)."""
    roots: list[str] = []
    if IS_WINDOWS:
        for var in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData",
                    "APPDATA", "LOCALAPPDATA"):
            value = os.environ.get(var)
            if value:
                roots.append(value)
    else:
        roots += ["/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/boot", "/proc", "/sys", "/dev", "/var",
                  "/root/.config", str(Path.home() / ".config"), str(Path.home() / ".local")]
    return roots


@dataclass(frozen=True)
class Folder:
    id: int
    label: str
    path: str  # real (resolved) absolute path
    access: str  # read | readwrite
    external_ai: bool
    index_enabled: bool
    managed: bool
    last_indexed_at: str | None = None
    watch: bool = False            # 0.4: background re-indexing of changed files
    last_scan_at: str | None = None
    trusted_code: bool = False     # 0.5: the owner's own code: tests may run here (not isolated)

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "path": self.path, "access": self.access,
                "external_ai": self.external_ai, "index_enabled": self.index_enabled, "managed": self.managed,
                "last_indexed_at": self.last_indexed_at, "watch": self.watch, "last_scan_at": self.last_scan_at,
                "trusted_code": self.trusted_code}


@dataclass(frozen=True)
class Resolved:
    folder: Folder
    rel: str  # forward-slash relative path ("" = folder root)
    path: Path

    @property
    def virtual(self) -> str:
        return f"{self.folder.label}/{self.rel}" if self.rel else self.folder.label


class FolderError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class FolderStore:
    def __init__(self, db: Database, clock: Clock, protected_dirs: list[Path]) -> None:
        self._db = db
        self._clock = clock
        self._protected_dirs = [str(p.resolve()) for p in protected_dirs]

    @staticmethod
    def _row(row: Any) -> Folder:
        return Folder(id=row["id"], label=row["label"], path=row["path"], access=row["access"],
                      external_ai=bool(row["external_ai"]), index_enabled=bool(row["index_enabled"]),
                      managed=bool(row["managed"]), last_indexed_at=row["last_indexed_at"],
                      watch=bool(row["watch"]) if "watch" in row.keys() else False,
                      last_scan_at=row["last_scan_at"] if "last_scan_at" in row.keys() else None,
                      trusted_code=bool(row["trusted_code"]) if "trusted_code" in row.keys() else False)

    def list(self) -> list[Folder]:
        with self._db.read() as conn:
            return [self._row(r) for r in conn.execute("SELECT * FROM authorized_folders ORDER BY label")]

    def get(self, folder_id: int) -> Folder | None:
        with self._db.read() as conn:
            row = conn.execute("SELECT * FROM authorized_folders WHERE id = ?", (folder_id,)).fetchone()
        return self._row(row) if row else None

    def by_label(self, label: str) -> Folder | None:
        with self._db.read() as conn:
            row = conn.execute("SELECT * FROM authorized_folders WHERE label = ?", (label.lower(),)).fetchone()
        return self._row(row) if row else None

    def validate_root(self, raw: str, *, managed: bool = False) -> str:
        if not isinstance(raw, str) or not raw.strip() or "\x00" in raw or len(raw) > 1024:
            raise FolderError("invalid_path")
        raw = raw.strip()
        if raw.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./")):
            raise FolderError("device_path_not_allowed")
        path = Path(os.path.expanduser(raw))
        if not path.is_absolute():
            raise FolderError("path_must_be_absolute")
        real = os.path.realpath(path)
        if not os.path.isdir(real):
            raise FolderError("folder_not_found")
        anchor = Path(real).anchor
        if _norm(real) == _norm(anchor) or _norm(real) == _norm(str(Path.home())):
            raise FolderError("folder_too_broad")
        temp = os.path.realpath(tempfile.gettempdir())
        for root in system_roots():
            if _inside(real, temp) and not _inside(temp, real):
                continue  # %LOCALAPPDATA%\Temp on Windows is not a system folder
            if _inside(real, root) or _inside(root, real):
                raise FolderError("system_folder_not_allowed")
        if not managed:
            for protected in self._protected_dirs:
                if _inside(real, protected) or _inside(protected, real):
                    raise FolderError("jarvis_data_not_allowed")
        if any(is_protected_name(part) for part in Path(real).parts[1:]):
            raise FolderError("protected_folder")
        return real

    def add(self, *, path: str, label: str | None, access: str, external_ai: bool, index_enabled: bool = True,
            managed: bool = False) -> Folder:
        if access not in ("read", "readwrite"):
            raise FolderError("invalid_access")
        real = self.validate_root(path, managed=managed)
        label = (label or Path(real).name).strip().lower().replace(" ", "-")
        label = re.sub(r"[^a-z0-9_-]", "", label)[:32] or "folder"
        if not _LABEL_RE.match(label):
            label = f"f-{label}"[:32]
        now = iso(self._clock())
        with self._db.transaction() as conn:
            existing = {r["label"] for r in conn.execute("SELECT label FROM authorized_folders")}
            if conn.execute("SELECT 1 FROM authorized_folders WHERE path = ?", (real,)).fetchone():
                raise FolderError("folder_already_authorized")
            base, n = label, 2
            while label in existing:
                label = f"{base[:28]}-{n}"
                n += 1
            cur = conn.execute(
                "INSERT INTO authorized_folders (label, path, access, external_ai, index_enabled, managed,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (label, real, access, int(external_ai), int(index_enabled), int(managed), now, now),
            )
            folder_id = cur.lastrowid
        folder = self.get(int(folder_id))  # type: ignore[arg-type]
        assert folder is not None
        return folder

    def update(self, folder_id: int, **changes: Any) -> Folder:
        allowed = {"access", "external_ai", "index_enabled", "watch", "trusted_code"}
        fields = {k: v for k, v in changes.items() if k in allowed and v is not None}
        if "access" in fields and fields["access"] not in ("read", "readwrite"):
            raise FolderError("invalid_access")
        folder = self.get(folder_id)
        if folder is None:
            raise FolderError("folder_not_found")
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            values = [int(v) if isinstance(v, bool) else v for v in fields.values()]
            with self._db.transaction() as conn:
                conn.execute(f"UPDATE authorized_folders SET {sets}, updated_at = ? WHERE id = ?",
                             (*values, iso(self._clock()), folder_id))
        updated = self.get(folder_id)
        assert updated is not None
        return updated

    def remove(self, folder_id: int) -> bool:
        """Revokes access and drops the folder's index. Never touches the files themselves."""
        with self._db.transaction() as conn:
            cur = conn.execute("DELETE FROM authorized_folders WHERE id = ? AND managed = 0", (folder_id,))
        return cur.rowcount == 1

    def mark_scanned(self, folder_id: int) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE authorized_folders SET last_scan_at = ? WHERE id = ?", (iso(self._clock()), folder_id))

    def mark_indexed(self, folder_id: int) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE authorized_folders SET last_indexed_at = ? WHERE id = ?",
                         (iso(self._clock()), folder_id))


class PathGuard:
    def __init__(self, folders: FolderStore) -> None:
        self.folders = folders

    # ------------------------------------------------------------------ resolution
    def resolve(self, raw: str, *, write: bool = False, must_exist: bool = True,
                kind: str | None = None) -> Resolved:
        """kind: None (any) | "file" | "dir". Raises ToolError with a stable code."""
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 1024:
            raise ToolError("invalid_path")
        raw = raw.strip()
        if any(ord(c) < 32 for c in raw):
            raise ToolError("invalid_path")
        if raw.startswith(("\\\\", "//")):
            raise ToolError("unc_or_device_path_not_allowed")
        folders = self.folders.list()
        if not folders:
            raise ToolError("no_authorized_folders")

        folder, rel_parts = self._split(raw, folders)
        for part in rel_parts:
            self._check_component(part)
        target = Path(folder.path, *rel_parts)
        real = os.path.realpath(target)
        if not _inside(real, folder.path):
            raise ToolError("path_outside_authorized_folder")
        # The most specific authorized folder decides (a nested read-only folder wins over its parent).
        best = max((f for f in folders if _inside(real, f.path)), key=lambda f: len(f.path), default=folder)
        rel = Path(os.path.relpath(real, best.path)).as_posix()
        rel = "" if rel == "." else rel
        if rel and any(is_protected_name(p) for p in rel.split("/")):
            raise ToolError("protected_file")
        if write and best.access != "readwrite":
            raise ToolError("folder_read_only")
        exists = os.path.lexists(real)
        if must_exist and not exists:
            raise ToolError("not_found")
        if exists and kind == "file" and not os.path.isfile(real):
            raise ToolError("not_a_file")
        if exists and kind == "dir" and not os.path.isdir(real):
            raise ToolError("not_a_directory")
        return Resolved(folder=best, rel=rel, path=Path(real))

    def _split(self, raw: str, folders: list[Folder]) -> tuple[Folder, list[str]]:
        normalized = raw.replace("\\", "/")
        looks_absolute = normalized.startswith("/") or re.match(r"^[A-Za-z]:/", normalized) is not None
        if looks_absolute:
            candidates = [f for f in folders if _inside(raw, f.path)]
            if not candidates:
                raise ToolError("path_not_authorized")
            folder = max(candidates, key=lambda f: len(f.path))
            rel = os.path.relpath(os.path.normpath(raw), folder.path)
            if rel == ".":
                return folder, []
            parts = Path(rel).parts
            return folder, [p for p in parts]
        label, _, rest = normalized.partition("/")
        folder = next((f for f in folders if f.label == label.lower()), None)
        if folder is None:
            raise ToolError("path_not_authorized")
        return folder, [p for p in rest.split("/") if p not in ("",)]

    @staticmethod
    def _check_component(part: str) -> None:
        if part in (".", ".."):
            raise ToolError("path_traversal")
        if ":" in part:
            raise ToolError("invalid_path")  # drive letters inside, alternate data streams
        if part != part.rstrip(" .") and IS_WINDOWS:
            raise ToolError("invalid_path")
        stem = part.split(".")[0].lower().rstrip(" ")
        if stem in _DEVICE_NAMES:
            raise ToolError("invalid_path")
        if any(c in part for c in '<>"|?*') and IS_WINDOWS:
            raise ToolError("invalid_path")
        if part.startswith("~"):
            raise ToolError("invalid_path")

    # ------------------------------------------------------------------ helpers for writers
    def resolve_new(self, raw: str) -> Resolved:
        """A path that will be created: the parent must exist inside a read-write folder."""
        resolved = self.resolve(raw, write=True, must_exist=False)
        parent = resolved.path.parent
        if not _inside(os.path.realpath(parent), resolved.folder.path):
            raise ToolError("path_outside_authorized_folder")
        return resolved

    def recheck_before_write(self, resolved: Resolved) -> None:
        """Re-validate right before touching the disk (narrows time-of-check/time-of-use races)."""
        real_parent = os.path.realpath(resolved.path.parent)
        if not _inside(real_parent, resolved.folder.path):
            raise ToolError("path_outside_authorized_folder")
        if os.path.islink(resolved.path):
            raise ToolError("symlink_not_allowed")

    def virtual(self, real: str | Path) -> str | None:
        real = os.path.realpath(real)
        candidates = [f for f in self.folders.list() if _inside(real, f.path)]
        if not candidates:
            return None
        folder = max(candidates, key=lambda f: len(f.path))
        rel = Path(os.path.relpath(real, folder.path)).as_posix()
        return folder.label if rel == "." else f"{folder.label}/{rel}"

    def is_listable(self, entry: os.DirEntry[str] | Path, folder: Folder) -> bool:
        """Directory walks skip protected names and links that leave the folder."""
        name = entry.name
        if is_protected_name(name):
            return False
        path = entry.path if isinstance(entry, os.DirEntry) else str(entry)
        if os.path.islink(path) and not _inside(os.path.realpath(path), folder.path):
            return False
        return True


def inside(child: str | Path, root: str | Path) -> bool:
    return _inside(str(child), str(root))
