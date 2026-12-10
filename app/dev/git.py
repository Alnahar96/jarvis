"""Read-only Git inspection. Fixed sub-commands only; repository-controlled code paths (hooks, fsmonitor,
external diff/textconv drivers, pagers, credential helpers, remote protocols) are disabled. JARVIS never
commits, pushes, fetches or changes branches."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from ..tool_errors import ToolError

_REV = re.compile(r"^[\w][\w./~^@{}\-]{0,80}$")


def _null_hooks() -> str:
    return "NUL" if os.name == "nt" else "/dev/null"


def git_available() -> bool:
    return shutil.which("git") is not None


def run_git(repo: Path, args: list[str], *, max_bytes: int = 400_000, timeout: float = 20.0) -> str:
    exe = shutil.which("git")
    if exe is None:
        raise ToolError("git_not_installed")
    if not (repo / ".git").exists():
        raise ToolError("not_a_git_repository")
    safe = ["-c", "core.fsmonitor=", "-c", f"core.hooksPath={_null_hooks()}", "-c", "diff.external=",
            "-c", "core.pager=cat", "-c", "protocol.allow=never", "-c", "credential.helper=",
            "-c", f"safe.directory={repo.as_posix()}", "--no-pager"]
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "HOME", "USERPROFILE", "LANG", "TZ")}
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"})
    try:
        proc = subprocess.run([exe, *safe, *args], cwd=str(repo), capture_output=True, timeout=timeout, env=env,  # noqa: S603
                              check=False)
    except subprocess.TimeoutExpired:
        raise ToolError("git_timeout") from None
    if proc.returncode != 0:
        raise ToolError("git_failed", stderr=proc.stderr.decode("utf-8", "replace")[:300])
    return proc.stdout[:max_bytes].decode("utf-8", "replace")


def _rev(value: str | None) -> str | None:
    if value is None:
        return None
    if not _REV.fullmatch(value) or value.startswith("-"):
        raise ToolError("invalid_revision")
    return value


def status(repo: Path) -> dict[str, Any]:
    out = run_git(repo, ["status", "--porcelain=v1", "-b", "--untracked-files=normal"])
    lines = out.splitlines()
    branch = lines[0][3:] if lines and lines[0].startswith("##") else None
    changes = [{"status": line[:2].strip(), "path": line[3:]} for line in lines[1:] if line.strip()]
    head = run_git(repo, ["log", "-1", "--format=%h %cs %s"]).strip() if (repo / ".git").exists() else None
    return {"branch": branch, "head": head, "changed": changes[:200], "clean": not changes,
            "counts": {s: sum(1 for c in changes if c["status"] == s) for s in {c["status"] for c in changes}}}


def diff(repo: Path, *, staged: bool = False, base: str | None = None, head: str | None = None,
         path: str | None = None, stat_only: bool = False) -> dict[str, Any]:
    args = ["diff", "--no-ext-diff", "--no-textconv", "--no-color"]
    if stat_only:
        args.append("--stat")
    if staged:
        args.append("--cached")
    if base:
        args.append(_rev(base) or "")
    if head:
        args.append(_rev(head) or "")
    if path:
        if path.startswith("-") or ".." in path.split("/"):
            raise ToolError("invalid_path")
        args += ["--", path]
    text = run_git(repo, args)
    return {"diff": text[:60_000], "truncated": len(text) > 60_000, "files_changed": text.count("\ndiff --git") +
            (1 if text.startswith("diff --git") else 0)}


def log(repo: Path, *, limit: int = 20) -> list[dict[str, str]]:
    out = run_git(repo, ["log", f"-{max(1, min(limit, 100))}", "--format=%h%x1f%an%x1f%cs%x1f%s", "--no-color"])
    entries = []
    for line in out.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 4:
            entries.append({"commit": parts[0], "author": parts[1], "date": parts[2], "subject": parts[3][:200]})
    return entries
