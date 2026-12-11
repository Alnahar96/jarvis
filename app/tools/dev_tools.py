"""Developer tools (0.3): read-only Git, log analysis, project comparison, code-change proposals (shown as a
diff, applied only after approval with a backup), test runs and dependency installation (0.5: off by default; only
for folders marked as trusted code - not isolated, see app/dev/sandbox.py)."""

from __future__ import annotations

import difflib
import hashlib
import os
import time
from typing import Any, Literal

from pydantic import ConfigDict, Field

from ..dev import git
from ..dev.logs import analyze_log, parse_errors
from ..files.code import analyze_repository, documentation_gaps, project_issues
from ..files.extract import read_text
from ..files.manage import Op
from ..policy import Permission
from ..tool_errors import ToolError
from ..untrusted import wrap
from .common import WITHHELD, PathArgs, VirtualPath, content_allowed, hub, make
from .registry import ToolArgs, ToolContext, ToolSpec

R, W, X, N = "FILE_READ", "FILE_WRITE", "CODE_EXECUTION", "NETWORK_ACCESS"
_PROPOSALS: dict[str, dict[str, Any]] = {}
PROPOSAL_TTL_S = 3600


def _repo(ctx: ToolContext, path: str) -> Any:
    resolved = hub(ctx).guard.resolve(path, kind="dir")
    return resolved


class GitArgs(PathArgs):
    pass


def git_status(ctx: ToolContext, args: GitArgs) -> dict[str, Any]:
    repo = _repo(ctx, args.path)
    return {"path": repo.virtual, **git.status(repo.path)}


class GitDiffArgs(PathArgs):
    staged: bool = False
    base: str | None = Field(default=None, max_length=80)
    head: str | None = Field(default=None, max_length=80)
    file: str | None = Field(default=None, max_length=300)
    stat_only: bool = False


def git_diff(ctx: ToolContext, args: GitDiffArgs) -> dict[str, Any]:
    repo = _repo(ctx, args.path)
    result = git.diff(repo.path, staged=args.staged, base=args.base, head=args.head, path=args.file,
                      stat_only=args.stat_only)
    if not content_allowed(ctx, repo.folder):
        return {"path": repo.virtual, "files_changed": result["files_changed"], **WITHHELD}
    result["diff"] = wrap("source_code", result["diff"], ref=f"{repo.virtual} git diff")
    return {"path": repo.virtual, **result}


class GitLogArgs(PathArgs):
    limit: int = Field(default=15, ge=1, le=100)


def git_log(ctx: ToolContext, args: GitLogArgs) -> dict[str, Any]:
    repo = _repo(ctx, args.path)
    return {"path": repo.virtual, "commits": git.log(repo.path, limit=args.limit)}


class LogArgs(ToolArgs):
    path: str | None = Field(default=None, max_length=1024)
    text: str | None = Field(default=None, max_length=60_000)


def analyze_errors(ctx: ToolContext, args: LogArgs) -> dict[str, Any]:
    """Analyze a log file or pasted error output (local parsing, known causes)."""
    if args.path:
        resolved = hub(ctx).guard.resolve(args.path, kind="file")
        text, _ = read_text(resolved.path, 2_000_000)
        result = analyze_log(text)
        result["source"] = resolved.virtual
        if not content_allowed(ctx, resolved.folder):
            result["errors"] = [{k: e[k] for k in ("language", "type", "hint")} for e in result["errors"]]
            result.update(WITHHELD)
        return result
    if args.text:
        return {"source": "pasted text", "errors": parse_errors(args.text)}
    raise ToolError("path_or_text_required")


class CompareArgs(ToolArgs):
    path_a: str = VirtualPath
    path_b: str = VirtualPath


def compare_versions(ctx: ToolContext, args: CompareArgs) -> dict[str, Any]:
    h = hub(ctx)
    a = h.guard.resolve(args.path_a, kind="dir")
    b = h.guard.resolve(args.path_b, kind="dir")

    def files(root: Any) -> dict[str, str]:
        out = {}
        for dirpath, dirnames, filenames in os.walk(root.path, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in {".git", "node_modules", ".venv", "venv", "__pycache__"}]
            for name in filenames:
                full = os.path.join(dirpath, name)
                if os.path.islink(full) or not h.guard.is_listable(type("E", (), {"name": name, "path": full})(), root.folder):
                    continue
                rel = os.path.relpath(full, root.path).replace(os.sep, "/")
                with open(full, "rb") as fh:
                    out[rel] = hashlib.sha256(fh.read()).hexdigest()
                if len(out) > 5000:
                    return out
        return out

    fa, fb = files(a), files(b)
    changed = sorted(p for p in fa.keys() & fb.keys() if fa[p] != fb[p])
    stats = []
    for rel in changed[:40]:
        try:
            la = read_text(a.path / rel, 400_000)[0].splitlines()
            lb = read_text(b.path / rel, 400_000)[0].splitlines()
        except OSError:
            continue
        diff = list(difflib.unified_diff(la, lb, lineterm="", n=0))
        stats.append({"file": rel, "added": sum(1 for d in diff if d.startswith("+") and not d.startswith("+++")),
                      "removed": sum(1 for d in diff if d.startswith("-") and not d.startswith("---"))})
    return {"a": a.virtual, "b": b.virtual, "only_in_a": sorted(fa.keys() - fb.keys())[:100],
            "only_in_b": sorted(fb.keys() - fa.keys())[:100], "changed": stats, "changed_count": len(changed),
            "identical": not changed and fa.keys() == fb.keys()}


class ProposeArgs(PathArgs):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)  # keep exact text
    new_content: str = Field(max_length=200_000)
    description: str = Field(min_length=3, max_length=500)


def propose_code_change(ctx: ToolContext, args: ProposeArgs) -> dict[str, Any]:
    """Read-only: computes the diff of a proposed change (or new file, e.g. tests/docs). Nothing is written."""
    h = hub(ctx)
    target = h.guard.resolve(args.path, write=True, must_exist=False)
    exists = target.path.is_file()
    old = read_text(target.path, 400_000)[0] if exists else ""
    old_sha = hashlib.sha256(old.encode()).hexdigest() if exists else None
    diff = "\n".join(difflib.unified_diff(old.splitlines(), args.new_content.splitlines(), fromfile=f"a/{target.virtual}",
                                          tofile=f"b/{target.virtual}", lineterm="", n=3))
    proposal_id = "chg_" + hashlib.sha256(f"{target.virtual}\n{old_sha}\n{args.new_content}".encode()).hexdigest()[:16]
    now = time.time()
    for key in [k for k, v in _PROPOSALS.items() if now - v["created"] > PROPOSAL_TTL_S]:
        _PROPOSALS.pop(key, None)
    _PROPOSALS[proposal_id] = {"path": target.virtual, "old_sha": old_sha, "content": args.new_content,
                               "description": args.description, "created": now, "diff": diff, "new_file": not exists}
    return {"proposal_id": proposal_id, "path": target.virtual, "new_file": not exists,
            "diff": diff[:20_000], "diff_truncated": len(diff) > 20_000,
            "lines_added": sum(1 for d in diff.splitlines() if d.startswith("+") and not d.startswith("+++")),
            "lines_removed": sum(1 for d in diff.splitlines() if d.startswith("-") and not d.startswith("---")),
            "applied": False, "next_step": "apply_code_change(proposal_id) asks the owner before writing"}


class ApplyArgs(ToolArgs):
    proposal_id: str = Field(pattern=r"^chg_[0-9a-f]{16}$")


def _proposal(args: ApplyArgs) -> dict[str, Any]:
    proposal = _PROPOSALS.get(args.proposal_id)
    if proposal is None or time.time() - proposal["created"] > PROPOSAL_TTL_S:
        raise ToolError("proposal_not_found_or_expired")
    return proposal


def preview_apply(ctx: ToolContext, args: ApplyArgs, lang: str) -> dict[str, Any]:
    proposal = _proposal(args)
    return {"path": proposal["path"], "description": proposal["description"], "diff": proposal["diff"][:20_000],
            "new_file": proposal["new_file"], "plan_hash": args.proposal_id}


def apply_code_change(ctx: ToolContext, args: ApplyArgs) -> dict[str, Any]:
    h = hub(ctx)
    proposal = _proposal(args)
    target = h.guard.resolve(proposal["path"], write=True, must_exist=False)
    current = read_text(target.path, 400_000)[0] if target.path.is_file() else None
    current_sha = hashlib.sha256(current.encode()).hexdigest() if current is not None else None
    if current_sha != proposal["old_sha"]:
        raise ToolError("file_changed_since_proposal")
    op = Op("write", None, target.virtual, overwrite=current is not None, content=proposal["content"])
    result = h.files.execute([op], run_id=ctx.run_id, cancel=ctx.cancel)
    if result["failed"]:
        raise ToolError(result["failed"]["error"])
    _PROPOSALS.pop(args.proposal_id, None)
    return {"applied": True, "path": target.virtual, "batch_id": result["batch_id"], "verified": result["verified"],
            "backup_kept": current is not None, "undo": f"undo_file_batch {result['batch_id']}"}


class TestArgs(PathArgs):
    command: Literal["pytest", "unittest", "compileall", "npm_test"] = "pytest"
    target: str | None = Field(default=None, max_length=300)
    keyword: str | None = Field(default=None, max_length=100)


def run_tests(ctx: ToolContext, args: TestArgs) -> dict[str, Any]:
    h = hub(ctx)
    project = h.guard.resolve(args.path, kind="dir")
    result = h.sandbox.run(project.path, args.command, target=args.target, keyword=args.keyword, cancel=ctx.cancel,
                           folder=project.folder)
    result["project"] = project.virtual
    result["output_tail"] = wrap("program_output", result["output_tail"], ref=f"{args.command} in a temporary copy")
    return result


def preview_tests(ctx: ToolContext, args: TestArgs, lang: str) -> dict[str, Any]:
    h = hub(ctx)
    project = h.guard.resolve(args.path, kind="dir")
    cmd = h.sandbox.build_command(args.command, project.path, target=args.target, keyword=args.keyword)
    status = h.sandbox.status()
    h.sandbox.check_trusted(project.folder)
    return {"command": [os.path.basename(cmd[0]), *cmd[1:]], "working_directory": "temporary copy of " + project.virtual,
            "warning": status["warning"], "isolation": status["isolation"], "limits": status["limits"],
            "plan_hash": None}


def install_dependencies(ctx: ToolContext, args: PathArgs) -> dict[str, Any]:
    h = hub(ctx)
    project = h.guard.resolve(args.path, kind="dir")
    return h.sandbox.install_dependencies(project.path, cancel=ctx.cancel, folder=project.folder)


class ReportArgs(PathArgs):
    output: str = VirtualPath
    format: Literal["pdf", "docx", "md"] = "md"


def create_project_report(ctx: ToolContext, args: ReportArgs) -> dict[str, Any]:
    from .file_tools import _write_new
    from ..files import generate

    h = hub(ctx)
    project = h.guard.resolve(args.path, kind="dir")
    listable = lambda p: h.guard.is_listable(p, project.folder)  # noqa: E731
    repo = analyze_repository(project.path, listable=listable)
    issues = project_issues(project.path, listable=listable)
    docs = documentation_gaps(project.path, listable=listable)
    lines = ["## Overview", f"Project: {project.virtual}", f"Files: {repo['files']}",
             "Languages: " + ", ".join(f"{l['language']} ({l['files']} files, {l['lines']} lines)" for l in repo["languages"][:8]),
             f"Entry points: {', '.join(repo['entry_points']) or '-'}", f"Test files: {repo['test_files']}",
             f"Documentation files: {', '.join(repo['documentation_files']) or '-'}", "", "## Structure"]
    lines += [f"- {line}" for line in repo["tree"][:60]]
    lines += ["", "## Dependencies"]
    for key, value in repo["dependencies"].items():
        lines.append(f"- {key}: {str(value)[:300]}")
    lines += ["", "## Potential issues (static analysis)"]
    for issue in issues["issues"][:40]:
        lines.append(f"- [{issue['severity']}] {issue['file']}:{issue['line']} {issue['code']} - {issue['message']}")
    lines += ["", "## Documentation gaps", *[f"- {g}" for g in docs["gaps"]]]
    if repo["git"]:
        try:
            st = git.status(project.path)
            lines += ["", "## Git", f"- Branch: {st['branch']}", f"- HEAD: {st['head']}", f"- Uncommitted changes: {len(st['changed'])}"]
        except ToolError:
            pass
    data = generate.render(args.format, f"Project report: {project.path.name}", "\n".join(lines), None)
    result = _write_new(ctx, args.output, args.format, data)
    result["method"] = "local analysis (no code executed, no AI)"
    return result


def _summary(text: dict[str, str], *fields: str) -> Any:
    def summarize(ctx: ToolContext, args: Any, lang: str) -> str:
        values = {f: str(getattr(args, f, "") or "") for f in fields}
        return text.get(lang, text["en"]).format(**values)
    return summarize


def specs() -> list[ToolSpec]:
    I, C = Permission.ALLOW_WITH_INTENT, Permission.CONFIRM
    read = _summary({"en": "Read {path}", "de": "{path} lesen", "ar": "قراءة {path}"}, "path")
    return [
        make("git_status", "Git branch, HEAD and changed files of an authorized repository (read-only).", GitArgs,
             git_status, scopes=(R,), summarize=read, category="developer"),
        make("git_diff", "Git diff (working tree, staged, or between two revisions) - read-only.", GitDiffArgs,
             git_diff, scopes=(R,), summarize=read, category="developer"),
        make("git_log", "Recent commits of an authorized repository.", GitLogArgs, git_log, scopes=(R,), summarize=read,
             category="developer"),
        make("analyze_errors", "Analyze a log file or pasted error output: exceptions, locations, known causes.",
             LogArgs, analyze_errors, scopes=(R,), summarize=_summary({"en": "Analyze log {path}", "de": "Log {path} analysieren",
                                                                      "ar": "تحليل السجل {path}"}, "path"),
             category="developer"),
        make("compare_versions", "Compare two versions (folders) of a project: added, removed, changed files.",
             CompareArgs, compare_versions, scopes=(R,), summarize=_summary({"en": "Compare {path_a} and {path_b}",
                                                                           "de": "{path_a} und {path_b} vergleichen",
                                                                           "ar": "مقارنة {path_a} و {path_b}"}, "path_a", "path_b"),
             timeout_s=180, category="developer"),
        make("propose_code_change", "Propose a code/test/doc change for one file: returns the diff, writes nothing.",
             ProposeArgs, propose_code_change, scopes=(R,), summarize=read, category="developer"),
        make("apply_code_change", "Apply a proposed change (shows the diff and asks first; keeps a backup).", ApplyArgs,
             apply_code_change, permission=C, mutating=True, scopes=(W,), preview=preview_apply,
             summarize=_summary({"en": "Apply code change {proposal_id}", "de": "Code-Änderung {proposal_id} anwenden",
                                 "ar": "تطبيق تعديل الشيفرة {proposal_id}"}, "proposal_id"), category="developer"),
        make("run_tests", "Run an approved test command (pytest, unittest, compileall, npm test) in a temporary copy "
             "of a folder the owner marked as trusted code, with limits. NOT a security sandbox (asks first).",
             TestArgs, run_tests, permission=C, mutating=False,
             scopes=(X,), preview=preview_tests, automation=True, timeout_s=1900,
             summarize=_summary({"en": "Run {command} for {path} (your trusted code; NOT isolated - runs with your user rights)",
                                 "de": "{command} für {path} ausführen (dein vertrauenswürdiger Code; NICHT isoliert - läuft mit deinen Benutzerrechten)",
                                 "ar": "تشغيل {command} للمشروع {path} (شيفرتك الموثوقة؛ غير معزولة - تعمل بصلاحيات حسابك)"}, "command", "path"),
             category="developer"),
        make("install_dependencies", "Install a trusted project's Python dependencies into a separate virtualenv "
             "(downloads from PyPI and runs their build scripts; asks first).", PathArgs, install_dependencies, permission=C, mutating=True,
             scopes=(X, N), automation=True, timeout_s=960,
             summarize=_summary({"en": "Install dependencies of {path} (internet download)",
                                 "de": "Abhängigkeiten von {path} installieren (Download aus dem Internet)",
                                 "ar": "تثبيت اعتماديات {path} (تنزيل من الإنترنت)"}, "path"), category="developer"),
        make("create_project_report", "Write a project report (structure, dependencies, issues, docs gaps, git).",
             ReportArgs, create_project_report, permission=I, mutating=True, scopes=(R, W),
             summarize=_summary({"en": "Write project report {output}", "de": "Projektbericht {output} schreiben",
                                 "ar": "كتابة تقرير المشروع {output}"}, "output"), timeout_s=180, category="developer"),
    ]
