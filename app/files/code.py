"""Project intelligence for source-code repositories (local, no execution).

Structure tree, language statistics, dependency manifests, entry points, documentation coverage and
static issue detection (Python AST checks + secret patterns). Nothing here runs project code.
"""

from __future__ import annotations

import ast
import json
import os
import re
import tomllib
from collections import Counter
from pathlib import Path
from typing import Any

from ..memory.sensitivity import classify
from .extract import CODE_LANGS, code_outline, read_text
from .index import SKIP_DIRS

MANIFESTS = ("pyproject.toml", "requirements.txt", "requirements-dev.txt", "setup.py", "setup.cfg", "Pipfile",
             "package.json", "pom.xml", "build.gradle", "build.gradle.kts", "Cargo.toml", "go.mod", "composer.json",
             "Gemfile", "environment.yml")
ENTRYPOINTS = ("main.py", "__main__.py", "app.py", "manage.py", "wsgi.py", "asgi.py", "server.py", "cli.py",
               "index.js", "index.ts", "main.js", "main.ts", "server.js", "app.js", "Main.java", "Program.cs",
               "main.go", "main.rs")
DOC_FILES = ("README", "README.md", "README.rst", "README.txt", "CONTRIBUTING.md", "CHANGELOG.md", "LICENSE",
             "LICENSE.md", "docs")


def _walk(root: Path, max_files: int, listable: Any = None) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")
                             and not os.path.islink(os.path.join(dirpath, d)))
        for name in sorted(filenames):
            path = Path(dirpath, name)
            if os.path.islink(path) or (listable is not None and not listable(path)):
                continue
            files.append(path)
            if len(files) >= max_files:
                return files
    return files


def tree(root: Path, *, depth: int = 3, max_entries: int = 200, listable: Any = None) -> list[str]:
    lines: list[str] = []

    def visit(path: Path, prefix: str, level: int) -> None:
        if len(lines) >= max_entries:
            return
        try:
            entries = sorted(os.scandir(path), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
        except OSError:
            return
        entries = [e for e in entries if not e.name.startswith(".") and e.name.lower() not in SKIP_DIRS
                   and (listable is None or listable(Path(e.path)))]
        for i, entry in enumerate(entries):
            if len(lines) >= max_entries:
                lines.append(prefix + "…")
                return
            last = i == len(entries) - 1
            is_dir = entry.is_dir(follow_symlinks=False)
            lines.append(f"{prefix}{'└── ' if last else '├── '}{entry.name}{'/' if is_dir else ''}")
            if is_dir and level < depth:
                visit(Path(entry.path), prefix + ("    " if last else "│   "), level + 1)

    visit(root, "", 1)
    return lines


def dependencies(root: Path) -> dict[str, Any]:
    deps: dict[str, Any] = {}
    py = root / "pyproject.toml"
    if py.is_file():
        try:
            data = tomllib.loads(read_text(py, 200_000)[0])
            project = data.get("project", {})
            deps["python"] = {"name": project.get("name"), "requires_python": project.get("requires-python"),
                              "dependencies": project.get("dependencies", [])[:80],
                              "optional": {k: v[:30] for k, v in project.get("optional-dependencies", {}).items()},
                              "scripts": project.get("scripts", {})}
            poetry = data.get("tool", {}).get("poetry", {})
            if poetry:
                deps["poetry"] = {"dependencies": list(poetry.get("dependencies", {}))[:80]}
        except (tomllib.TOMLDecodeError, ValueError):
            deps["pyproject_error"] = "invalid_toml"
    for req in sorted(root.glob("requirements*.txt"))[:5]:
        lines = [line.split("#")[0].strip() for line in read_text(req, 100_000)[0].splitlines()]
        deps.setdefault("requirements", {})[req.name] = [line for line in lines if line and not line.startswith("-")][:100]
    pkg = root / "package.json"
    if pkg.is_file():
        try:
            data = json.loads(read_text(pkg, 200_000)[0])
            deps["node"] = {"name": data.get("name"), "dependencies": data.get("dependencies", {}),
                            "devDependencies": data.get("devDependencies", {}), "scripts": data.get("scripts", {})}
        except json.JSONDecodeError:
            deps["package_json_error"] = "invalid_json"
    pom = root / "pom.xml"
    if pom.is_file():
        text = read_text(pom, 400_000)[0]
        deps["maven"] = sorted(set(re.findall(r"<artifactId>([^<]+)</artifactId>", text)))[:80]
    for gradle in ("build.gradle", "build.gradle.kts"):
        if (root / gradle).is_file():
            text = read_text(root / gradle, 200_000)[0]
            deps["gradle"] = sorted(set(re.findall(r"['\"]([\w.\-]+:[\w.\-]+:[\w.\-]+)['\"]", text)))[:80]
    return deps


def analyze_repository(root: Path, *, max_files: int = 3000, listable: Any = None) -> dict[str, Any]:
    files = _walk(root, max_files, listable)
    langs: Counter[str] = Counter()
    lines_by_lang: Counter[str] = Counter()
    tests, entry, manifests = [], [], []
    for path in files:
        rel = path.relative_to(root).as_posix()
        lang = CODE_LANGS.get(path.suffix.lower())
        if lang:
            langs[lang] += 1
            try:
                with open(path, "rb") as fh:
                    lines_by_lang[lang] += sum(1 for _ in fh)
            except OSError:
                pass
        if re.search(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]+\.py$|_test\.(py|go)$|\.(test|spec)\.[jt]sx?$", rel):
            tests.append(rel)
        if path.name in ENTRYPOINTS:
            entry.append(rel)
        if path.name in MANIFESTS and rel.count("/") <= 1:
            manifests.append(rel)
    top = {p.name for p in root.iterdir()} if root.is_dir() else set()
    docs = sorted(name for name in top if name.split(".")[0].upper() in {d.split(".")[0].upper() for d in DOC_FILES})
    ci = [name for name in (".github/workflows", ".gitlab-ci.yml", "azure-pipelines.yml", "Jenkinsfile")
          if (root / name).exists()]
    return {
        "root": root.name, "files": len(files), "truncated": len(files) >= max_files,
        "languages": [{"language": k, "files": v, "lines": lines_by_lang[k]} for k, v in langs.most_common()],
        "tree": tree(root, listable=listable), "manifests": manifests, "dependencies": dependencies(root),
        "entry_points": entry[:20], "test_files": len(tests), "test_examples": tests[:10],
        "documentation_files": docs, "ci": ci, "git": (root / ".git").exists(),
    }


# ---------------------------------------------------------------------------------------------- issues
_BUILTINS = {"list", "dict", "str", "id", "type", "input", "file", "max", "min", "sum", "len", "format", "filter",
             "map", "object", "set", "hash", "open", "range", "iter", "next", "bytes", "all", "any"}


class _Checker(ast.NodeVisitor):
    def __init__(self, rel: str) -> None:
        self.rel = rel
        self.issues: list[dict[str, Any]] = []
        self.imported: dict[str, int] = {}
        self.used: set[str] = set()

    def add(self, node: ast.AST, code: str, message: str, severity: str = "warning") -> None:
        self.issues.append({"file": self.rel, "line": getattr(node, "lineno", 0), "code": code,
                            "severity": severity, "message": message})

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.type is None:
            self.add(node, "bare-except", "bare 'except:' also catches KeyboardInterrupt/SystemExit")
        if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
            self.add(node, "silent-except", "exception swallowed with 'pass' - errors become invisible")
        self.generic_visit(node)

    def _defaults(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for default in [*node.args.defaults, *[d for d in node.args.kw_defaults if d is not None]]:
            if isinstance(default, (ast.List, ast.Dict, ast.Set)) or (
                    isinstance(default, ast.Call) and getattr(default.func, "id", "") in {"list", "dict", "set"}):
                self.add(default, "mutable-default", f"mutable default argument in '{node.name}' is shared between calls")
        for arg in [*node.args.args, *node.args.kwonlyargs]:
            if arg.arg in _BUILTINS:
                self.add(arg, "shadow-builtin", f"parameter '{arg.arg}' shadows a built-in", "info")
        length = (getattr(node, "end_lineno", node.lineno) or node.lineno) - node.lineno
        if length > 120:
            self.add(node, "long-function", f"'{node.name}' is {length} lines long - consider splitting it", "info")

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._defaults(node)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._defaults(node)
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        for op, right in zip(node.ops, node.comparators):
            if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(right, ast.Constant) and right.value is None:
                self.add(node, "none-comparison", "compare with None using 'is' / 'is not'", "info")
            if isinstance(op, (ast.Is, ast.IsNot)) and isinstance(right, ast.Constant) and \
                    isinstance(right.value, (str, int, float)) and not isinstance(right.value, bool):
                self.add(node, "is-literal", "'is' with a literal compares identity, not value")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name in {"eval", "exec"}:
            self.add(node, "eval-exec", f"'{name}' executes arbitrary code - avoid with untrusted input", "error")
        for kw in node.keywords:
            if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                self.add(node, "shell-true", "subprocess with shell=True is open to command injection", "error")
            if kw.arg == "verify" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                self.add(node, "tls-verify-off", "TLS certificate verification disabled", "error")
        if name == "open" and not isinstance(getattr(node, "_parent", None), ast.withitem):
            pass  # too noisy without data-flow analysis
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imported[(alias.asname or alias.name).split(".")[0]] = node.lineno

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name == "*":
                self.add(node, "wildcard-import", f"'from {node.module} import *' hides where names come from")
            else:
                self.imported[alias.asname or alias.name] = node.lineno

    def visit_Name(self, node: ast.Name) -> None:
        self.used.add(node.id)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        root = node
        while isinstance(root, ast.Attribute):
            root = root.value  # type: ignore[assignment]
        if isinstance(root, ast.Name):
            self.used.add(root.id)
        self.generic_visit(node)


def python_issues(source: str, rel: str) -> list[dict[str, Any]]:
    try:
        tree_ = ast.parse(source)
    except SyntaxError as exc:
        return [{"file": rel, "line": exc.lineno or 0, "code": "syntax-error", "severity": "error",
                 "message": f"syntax error: {exc.msg}"}]
    checker = _Checker(rel)
    checker.visit(tree_)
    exported = set()
    for node in tree_.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "__all__" for t in node.targets):
            exported |= {getattr(e, "value", "") for e in getattr(node.value, "elts", [])}
    if not rel.endswith("__init__.py"):
        for name, line in checker.imported.items():
            if name not in checker.used and name not in exported and not name.startswith("_") and \
                    f"{name}" not in source.split("import", 1)[-1][:0]:
                checker.issues.append({"file": rel, "line": line, "code": "unused-import", "severity": "info",
                                       "message": f"'{name}' is imported but never used"})
    return checker.issues


def text_issues(source: str, rel: str) -> list[dict[str, Any]]:
    issues = []
    for number, line in enumerate(source.splitlines(), start=1):
        if re.search(r"\b(TODO|FIXME|XXX|HACK)\b", line):
            issues.append({"file": rel, "line": number, "code": "todo", "severity": "info",
                           "message": line.strip()[:120]})
        if classify(line).level == "secret":
            issues.append({"file": rel, "line": number, "code": "hardcoded-secret", "severity": "error",
                           "message": "looks like a hard-coded credential (value hidden)"})
    return issues[:200]


def project_issues(root: Path, *, max_files: int = 400, listable: Any = None) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    scanned = 0
    for path in _walk(root, 5000, listable):
        if path.suffix.lower() not in CODE_LANGS:
            continue
        if scanned >= max_files:
            break
        scanned += 1
        rel = path.relative_to(root).as_posix()
        try:
            source, _ = read_text(path, 400_000)
        except OSError:
            continue
        if path.suffix == ".py":
            issues += python_issues(source, rel)
        issues += text_issues(source, rel)
    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: (order[i["severity"]], i["file"], i["line"]))
    counts = Counter(i["severity"] for i in issues)
    return {"scanned_files": scanned, "counts": dict(counts), "issues": issues[:150],
            "truncated": len(issues) > 150, "method": "static analysis (Python AST + patterns); no code executed"}


def documentation_gaps(root: Path, *, max_files: int = 600, listable: Any = None) -> dict[str, Any]:
    top = {p.name.lower() for p in root.iterdir()} if root.is_dir() else set()
    gaps: list[str] = []
    if not any(name.startswith("readme") for name in top):
        gaps.append("No README at the project root")
    if not any(name.startswith("license") for name in top):
        gaps.append("No LICENSE file")
    undocumented: list[dict[str, Any]] = []
    total = documented = 0
    modules_without_doc: list[str] = []
    for path in _walk(root, 5000, listable)[:max_files]:
        lang = CODE_LANGS.get(path.suffix.lower())
        if lang not in {"python", "javascript", "typescript", "java"}:
            continue
        rel = path.relative_to(root).as_posix()
        source, _ = read_text(path, 400_000)
        if lang == "python":
            try:
                module = ast.parse(source)
                if not ast.get_docstring(module) and source.strip() and not path.name == "__init__.py":
                    modules_without_doc.append(rel)
            except SyntaxError:
                continue
        for item in code_outline(source, lang):
            if item["title"].split(".")[-1].startswith("_"):
                continue
            total += 1
            if item.get("doc"):
                documented += 1
            elif len(undocumented) < 80:
                undocumented.append({"file": rel, "line": item["line"], "name": item["title"], "kind": item["kind"]})
    coverage = round(100 * documented / total, 1) if total else None
    if coverage is not None and coverage < 50:
        gaps.append(f"Only {coverage}% of public functions/classes have docstrings or doc comments")
    if modules_without_doc:
        gaps.append(f"{len(modules_without_doc)} Python modules have no module docstring")
    return {"gaps": gaps, "doc_coverage_percent": coverage, "public_items": total,
            "undocumented": undocumented, "modules_without_docstring": modules_without_doc[:40]}


def explain_file(path: Path, rel: str) -> dict[str, Any]:
    source, truncated = read_text(path, 400_000)
    lang = CODE_LANGS.get(path.suffix.lower(), "text")
    info: dict[str, Any] = {"file": rel, "language": lang, "lines": source.count("\n") + 1, "truncated": truncated,
                            "outline": code_outline(source, lang)[:120]}
    if lang == "python":
        try:
            module = ast.parse(source)
            info["module_doc"] = (ast.get_docstring(module) or "")[:600] or None
            info["imports"] = sorted({(n.module or "") if isinstance(n, ast.ImportFrom) else a.name
                                      for n in ast.walk(module) if isinstance(n, (ast.Import, ast.ImportFrom))
                                      for a in n.names})[:60]
            docs = {}
            for node in module.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    doc = ast.get_docstring(node)
                    if doc:
                        docs[node.name] = doc.splitlines()[0][:200]
            info["docstrings"] = docs
            info["issues"] = python_issues(source, rel)[:30]
        except SyntaxError as exc:
            info["syntax_error"] = {"line": exc.lineno, "message": exc.msg}
    return info
