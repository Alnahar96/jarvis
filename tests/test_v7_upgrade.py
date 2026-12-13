"""0.7.0: upgrading a data folder created by the released v0.6.0 code (from the git tag, run as is)."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

OLD_SCRIPT = r"""
import json, re, sys
from pathlib import Path
from fastapi.testclient import TestClient
from app import __version__
from app.config import Settings
from app.main import create_app
db = Path(sys.argv[1])
app = create_app(Settings(_env_file=None, db_path=db, desktop_backend="mock", desktop_overlay=False))
c = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
csrf = re.search(r'name="csrf-token" content="([^"]+)"', c.get("/").text).group(1)
h = {"Origin": "http://127.0.0.1:8000", "X-CSRF-Token": csrf}
r = c.post("/api/chat", json={"message": "add task: thesis draft"}, headers=h)
assert r.status_code == 200, r.text
c.put("/api/modes/current", json={"mode": "light"}, headers=h)
print(json.dumps({"version": __version__, "session": r.json()["session_id"]}))
"""


def _tag_available() -> bool:
    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--verify", "v0.6.0^{commit}"],
                              capture_output=True, check=False, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@pytest.mark.skipif(not _tag_available(), reason="needs the git history with tag v0.6.0")
def test_data_from_060_upgrades_without_loss(tmp_path: Path) -> None:
    old = tmp_path / "jarvis-0.6.0"
    old.mkdir()
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", "--format=tar", "v0.6.0"], capture_output=True,
                             check=True, timeout=120).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(old, filter="data")
    db = tmp_path / "data" / "jarvis.db"
    env = {k: v for k, v in os.environ.items() if not k.startswith("JARVIS_")}
    env["PYTHONPATH"] = str(old)
    done = subprocess.run([sys.executable, "-c", OLD_SCRIPT, str(db)], cwd=str(old), env=env, capture_output=True,
                          text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    made = json.loads(done.stdout.strip().splitlines()[-1])
    assert made["version"] == "0.6.0"
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 7
        tasks_before = conn.execute("SELECT title FROM tasks").fetchall()
        messages_before = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    assert tasks_before == [("thesis draft",)]

    from app import db as dbm
    from app.main import create_app
    from tests.conftest import Browser
    from app.config import Settings

    app = create_app(Settings(_env_file=None, db_path=db, desktop_backend="mock", desktop_overlay=False))
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == dbm.SCHEMA_VERSION == 8
        assert conn.execute("SELECT title FROM tasks").fetchall() == tasks_before
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == messages_before
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    b = Browser(app)
    assert b.get("/api/modes").json()["current"] == "light"  # owner's choice survived the upgrade
    assert [t["title"] for t in b.get("/api/tasks").json()["tasks"]] == ["thesis draft"]
    assert b.get("/api/integrations").status_code == 200 and b.get("/api/workflows").json()["workflows"] == []
    assert b.get("/api/external").json()["servers"] == []  # nothing third-party appears by itself
    hist = b.get(f"/api/sessions/{made['session']}/messages")
    assert hist.status_code == 200 and len(hist.json()["messages"]) == messages_before
