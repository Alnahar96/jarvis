"""0.5 requirement 7 (database operations, also run in the Windows CI): scripts/db_check.py as a test."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_database_operations_check() -> None:
    out = subprocess.run([sys.executable, "scripts/db_check.py"], cwd=ROOT, capture_output=True, text=True,
                         timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "4/4 database checks passed" in out.stdout
