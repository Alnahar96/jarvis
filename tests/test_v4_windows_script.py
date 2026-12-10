"""The Windows acceptance script itself, dry-run with the SIMULATED backend (this is not a Windows test)."""

from __future__ import annotations

import importlib.util
import socket
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("windows_acceptance", ROOT / "scripts" / "windows_acceptance.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_windows_acceptance_script_runs_in_simulation_and_writes_a_report(tmp_path: Path,
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "data" / "jarvis.db"))
    module = _load()
    out = tmp_path / "report.md"
    code = module.main(["--simulate", "--out", str(out)], ask=lambda prompt: True)
    text = out.read_text(encoding="utf-8")
    assert "SIMULATED (not a Windows verification)" in text
    for cid in ("W-03", "W-04", "W-06", "W-07", "W-08", "W-09", "W-10", "W-11", "W-14"):
        assert f"| {cid} |" in text and f"| {cid} | " in text
    rows = {line.split("|")[1].strip(): line.split("|")[3].strip() for line in text.splitlines()
            if line.startswith("| W-")}
    assert rows["W-06"] == "PASS" and rows["W-07"] == "PASS" and rows["W-10"] == "PASS"
    assert rows["W-12"] == "SKIP" and rows["W-15"] == "SKIP"
    assert rows["W-14"] == "PASS"  # real sandbox run on this machine
    assert code in (0, 1)
    _ = socket


def test_readonly_mode_never_acts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "data" / "jarvis.db"))
    module = _load()
    out = tmp_path / "r.md"
    module.main(["--simulate", "--readonly", "--out", str(out)], ask=lambda prompt: pytest.fail("asked"))
    rows = {line.split("|")[1].strip(): line.split("|")[3].strip() for line in out.read_text().splitlines()
            if line.startswith("| W-")}
    assert all(rows[c] == "SKIP" for c in ("W-06", "W-08", "W-10", "W-13", "W-14"))
