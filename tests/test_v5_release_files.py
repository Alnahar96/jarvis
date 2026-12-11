"""Release hygiene: no source, test fixture, script or document may be hidden by .gitignore.

Found by the 0.5 clean-clone check: `data/` in .gitignore also matched `tests/data/`, so the retrieval benchmark
existed in the build workspace but was missing from every clone and zip (one test failed only there)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIRS = ["app", "tests", "scripts", "docs", ".github"]
IGNORED_OK = ("__pycache__", ".pyc", ".pytest_cache")


def test_no_source_file_is_ignored_by_git() -> None:
    if not (ROOT / ".git").exists() or shutil.which("git") is None:
        pytest.skip("not a git checkout (e.g. running from the release zip)")
    out = subprocess.run(
        ["git", "ls-files", "--others", "--ignored", "--exclude-standard", "--", *SOURCE_DIRS],
        cwd=ROOT, capture_output=True, text=True, timeout=60, check=True,
    ).stdout.splitlines()
    hidden = [p for p in out if not any(mark in p for mark in IGNORED_OK)]
    assert hidden == [], f"files ignored by .gitignore would be missing from clones and the release zip: {hidden}"
