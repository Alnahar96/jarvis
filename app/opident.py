"""Operation identity (0.5.1): what a call is about, what it changes, and whether two calls are the same operation.

Used for two decisions that 0.5.0 made by tool name or by exact argument hash:

1. Outcome (app/outcome.py): does a later successful call settle an earlier failed one? Only if it is the same
   tool AND the same intended operation - the same affected resources (files, folders, records, URLs, windows) or,
   for calls without such resources, the same normalized arguments. write_text_file on B never settles a failed
   write_text_file on A.
2. Crash recovery (app/orchestrator.py): may a new call run although an earlier effect is uncertain? Not if it
   changes a resource the uncertain effect may have changed - whatever tool or argument spelling it uses - until
   the uncertainty is reconciled or the owner gives a fresh approval.

Resource keys are normalized: virtual paths are resolved through the PathGuard to the real file (case-folded where
the file system is case-insensitive), URLs lose fragments and default ports, window and app names are case-folded.
Keys stay in JARVIS's local database; timeline events only carry short digests of them.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import unicodedata
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

# Parameters a retry may legitimately correct without becoming a different operation (paging, sizes, overwrite).
CORRECTABLE = frozenset({
    "overwrite", "max_chars", "limit", "depth", "pages", "max_tables", "max_rows", "sentences", "min_size_kb",
    "max_sources", "include_pdfs", "force", "stat_only",
})

# Lookups: what they are about is the query, not a resource. Identity = normalized arguments.
QUERY_TOOLS = frozenset({
    "search_files", "ask_documents", "web_search", "research_topic", "search_memory", "list_memories",
    "analyze_screenshot", "locate_on_screen", "list_monitors", "compare_screenshots", "analyze_errors", "get_time", "list_tasks", "list_notes",
    "list_authorized_folders", "list_windows", "list_apps", "list_dialogs", "running_apps", "system_status",
    "capture_screen", "read_clipboard", "browser_read", "git_diff", "git_log",
    "list_integrations", "integration_read", "list_external_tools", "list_workflows", "workflow_status",
})

# Argument roles per tool: "w" = changed by the call, "r" = only read. Unlisted path-like arguments are read.
WRITES: dict[str, dict[str, str]] = {
    "write_text_file": {"path": "w"},
    "generate_document": {"path": "w"},
    "create_report": {"path": "w", "sources": "r"},
    "create_research_report": {"path": "w"},
    "create_project_report": {"path": "r", "output": "w"},
    "copy_file": {"source": "r", "target": "w"},
    "move_file": {"source": "w", "target": "w"},
    "rename_file": {"path": "w"},                    # + the new name, added below
    "create_folder": {"path": "w"},
    "create_zip": {"sources": "r", "target": "w"},
    "extract_archive": {"path": "r", "target": "w"},  # no target: next to the archive, added below
    "trash_files": {"paths": "w"},
    "organize_folder": {"path": "w"},
    "download_file": {"url": "r", "target": "w"},
    "install_dependencies": {"path": "w"},
    "open_path": {"path": "r"},                      # desktop: opens/shows a file, does not change it
    "reveal_in_explorer": {"path": "r"},
    "launch_app": {"path": "r"},
    "edit_document": {"path": "w"},                  # 0.7.0 (+ save_as, added below)
}
PATH_ARGS = ("path", "paths", "folder", "path_a", "path_b", "source", "target", "sources", "output")
RECORD_ARGS = {"task_id": "task", "note_id": "note", "memory_id": "memory", "batch_id": "batch",
               "proposal_id": "proposal"}
CHANNELS = {"desktop": "chan:desktop", "browser": "chan:browser"}


@dataclass(frozen=True)
class CallIdentity:
    tool: str
    key: str                                   # tool + normalized arguments (correctable parameters removed)
    targets: tuple[str, ...] = ()              # resources the call is about (empty for lookups)
    writes: tuple[str, ...] = ()               # resources it may change, incl. channels (desktop, browser)
    extra: dict[str, Any] = field(default_factory=dict, compare=False)

    def event_detail(self) -> dict[str, Any]:
        """Compact form for timeline events: digests only, never paths."""
        return {"ik": self.key, "rk": sorted(digest(t) for t in self.targets)}


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def fs_key(path: str) -> str:
    """Key of a real file-system path: normalized, case-folded where the platform is case-insensitive."""
    return "file:" + os.path.normcase(os.path.normpath(str(path))).replace("\\", "/")


def _virtual(value: str) -> str:
    text = unicodedata.normalize("NFC", str(value)).strip().replace("\\", "/")
    text = posixpath.normpath(text) if text else text
    return "" if text == "." else text.rstrip("/")


def file_key(virtual: str, guard: Any = None) -> str | None:
    text = _virtual(virtual)
    if not text:
        return None
    if guard is not None:
        try:
            return fs_key(str(guard.resolve(text, must_exist=False).path))
        except Exception:  # noqa: BLE001 - not an authorized path: keep a normalized virtual key
            pass
    return "vfile:" + (text.casefold() if os.name == "nt" else text)


def url_key(url: str) -> str | None:
    text = unicodedata.normalize("NFC", str(url)).strip()
    if not text:
        return None
    try:
        parts = urlsplit(text)
    except ValueError:
        return "url:" + text
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port if parts.port not in (None, {"http": 80, "https": 443}.get(scheme)) else None
    netloc = host + (f":{port}" if port else "")
    path = parts.path or "/"
    return "url:" + urlunsplit((scheme, netloc, path, parts.query, ""))


def _name_key(kind: str, value: Any) -> str | None:
    text = " ".join(unicodedata.normalize("NFC", str(value or "")).split()).casefold()
    return f"{kind}:{text}" if text else None


def _norm(value: Any) -> Any:
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value).strip()
    if isinstance(value, list):
        return [_norm(v) for v in value]
    if isinstance(value, dict):
        return {k: _norm(v) for k, v in sorted(value.items())}
    return value


def identify(tool: Any, arguments: Any, *, spec: Any = None, guard: Any = None) -> CallIdentity:
    name = tool if isinstance(tool, str) else "invalid"
    raw = arguments if isinstance(arguments, dict) else {}
    args: dict[str, Any] = dict(raw)
    if spec is not None:
        try:  # defaults filled in: {"overwrite": false} and {} are the same call
            args = spec.args_model.model_validate(raw).model_dump(mode="json")
        except Exception:  # noqa: BLE001 - invalid arguments: identify them as given
            args = dict(raw)
    roles = WRITES.get(name, {})
    mutating = bool(spec is not None and spec.mutating)
    targets: list[str] = []
    writes: list[str] = []
    keyed: dict[str, Any] = {}
    for arg, value in args.items():
        if arg in PATH_ARGS and value is not None:
            values = value if isinstance(value, list) else [value]
            keys = sorted({k for k in (file_key(v, guard) for v in values if isinstance(v, str)) if k})
            keyed[arg] = keys
            targets += keys
            if roles.get(arg) == "w":  # unlisted arguments are read (every changing file tool is listed above)
                writes += keys
        elif arg == "url" and isinstance(value, str):
            k = url_key(value)
            keyed[arg] = k
            if k:
                targets.append(k)
        elif arg in ("window", "app") and value:
            k = _name_key(arg, value)
            keyed[arg] = k
            if k:
                targets.append(k)
                if mutating:
                    writes.append(k)
        elif arg in RECORD_ARGS and value is not None:
            k = f"{RECORD_ARGS[arg]}:{value}"
            keyed[arg] = k
            targets.append(k)
            if mutating:
                writes.append(k)
        elif arg not in CORRECTABLE:
            keyed[arg] = _norm(value)
    if name == "rename_file" and isinstance(args.get("path"), str) and isinstance(args.get("new_name"), str):
        parent = posixpath.dirname(_virtual(args["path"]))
        k = file_key(posixpath.join(parent, args["new_name"]), guard)
        if k:
            targets.append(k)
            writes.append(k)
    if name == "extract_archive" and not args.get("target") and isinstance(args.get("path"), str):
        k = file_key(posixpath.dirname(_virtual(args["path"])) or ".", guard)
        if k:
            writes.append(k)
    if name == "edit_document" and isinstance(args.get("save_as"), str):
        k = file_key(args["save_as"], guard)
        if k:
            targets.append(k)
            writes.append(k)
    if name == "integration_write" and isinstance(args.get("service"), str):  # 0.7.0: the service is the resource
        k = f"svc:{args['service']}"
        targets.append(k)
        writes.append(k)
    if name == "external_tool" and isinstance(args.get("server"), str):  # effects unknown: the server is the target
        k = f"ext:{args['server']}"
        targets.append(k)
        writes.append(k)
    if name == "clear_history":
        targets.append("history:")
        writes.append("history:")
    category = getattr(spec, "category", None)
    if mutating and category in CHANNELS:
        writes.append(CHANNELS[category])
    body = json.dumps(keyed, sort_keys=True, ensure_ascii=False, default=str)
    key = hashlib.sha256(f"{name}\x00{body}".encode()).hexdigest()[:24]
    if name in QUERY_TOOLS:
        targets = []
    return CallIdentity(tool=name, key=key, targets=tuple(sorted(set(targets))), writes=tuple(sorted(set(writes))))


def settles(failed: dict[str, Any], success: dict[str, Any]) -> bool:
    """Does a later successful call settle an earlier failed one? Same tool, and the same normalized arguments or
    (for calls about resources) at least the same resources. Works on event details ("ik", "rk")."""
    if failed.get("tool") != success.get("tool"):
        return False
    if not failed.get("ik") or not success.get("ik"):
        return False  # no identity recorded (older events): never settled by guesswork
    if failed["ik"] == success["ik"]:
        return True
    need = set(failed.get("rk") or [])
    return bool(need) and need <= set(success.get("rk") or [])


def overlaps(a: str, b: str) -> bool:
    """Do two resource keys touch the same thing? A folder overlaps everything inside it."""
    if a == b:
        return True
    if a.startswith(("file:", "vfile:")) and b.split(":", 1)[0] == a.split(":", 1)[0]:
        return b.startswith(a.rstrip("/") + "/") or a.startswith(b.rstrip("/") + "/")
    return False


def any_overlap(left: list[str] | tuple[str, ...], right: list[str] | tuple[str, ...]) -> bool:
    return any(overlaps(a, b) for a in left for b in right)


def effect_keys(kind: str, intent: dict[str, Any]) -> list[str]:
    """Resources a logged side effect touched (from the effect log's real paths)."""
    out = [fs_key(intent[k]) for k in ("path", "src", "dst") if isinstance(intent.get(k), str) and intent[k]]
    if kind == "desktop_input":
        out.append(CHANNELS["desktop"])
    elif kind == "browser_action":
        out.append(CHANNELS["browser"])
    return out


def channel_for(spec: Any) -> str | None:
    """The shared channel a changing tool acts through (desktop input, the browser session), if any."""
    if spec is None or not getattr(spec, "mutating", False):
        return None
    return CHANNELS.get(getattr(spec, "category", ""))
