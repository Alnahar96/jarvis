"""0.5 requirement 8: the diagnostic report contains no keys and no private data - proven with planted data."""

from __future__ import annotations

import getpass
import io
import json
import socket
import zipfile
from pathlib import Path

from app.diagnose import Sanitizer, export
from tests.docfixtures import make_pdf
from tests.v3helpers import V3

KEY = "AIzaSyD-planted-test-key-0123456789abcdefgh"
OPENAI = "sk-planted0123456789abcdefghijklmnop"


def test_export_contains_no_secrets_and_no_private_data(tmp_path: Path) -> None:
    env = V3(tmp_path, gemini_api_key=KEY, openai_api_key=OPENAI)
    private = env.folder("geheim-projekt-bahaa")  # folder label and path are private
    make_pdf(private / "Steuererklaerung_Mustermann_2026.pdf", ["Einkommen 54.321 EUR"])
    env.post(f"/api/folders/{env.hub.folders.by_label('geheim-projekt-bahaa').id}/index")
    env.b.ok("remember that my e-mail is bahaa.private@example.org")
    logs = env.settings.resolved_data_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "jarvis-20261211.err.log").write_text(
        f"ERROR request failed key={KEY} token={OPENAI} for bahaa.private@example.org from 203.0.113.77 "
        f"path={private / 'Steuererklaerung_Mustermann_2026.pdf'} home={Path.home()}\nTraceback: ok\n",
        encoding="utf-8")
    path, clean = export(env.settings, out_dir=tmp_path / "out")
    with zipfile.ZipFile(path) as zf:
        names = sorted(zf.namelist())
        blob = "\n".join(zf.read(n).decode("utf-8") for n in names)
    assert names == ["log-tail.txt", "report.json", "summary.txt"]
    planted = [KEY, OPENAI, "bahaa.private@example.org", "203.0.113.77", str(private), "geheim-projekt-bahaa",
               "Steuererklaerung_Mustermann_2026", "54.321", str(Path.home())]
    user = getpass.getuser()
    host = socket.gethostname()
    for value in planted + ([user] if len(user) >= 3 else []) + ([host] if len(host) >= 3 else []):
        assert value.lower() not in blob.lower(), f"leaked: {value!r}"
    report = json.loads(zipfile.ZipFile(path).read("report.json"))
    assert report["settings"]["gemini_api_key"] == "set" and report["settings"]["openai_api_key"] == "set"
    from app.db import SCHEMA_VERSION  # 0.5.1: v7 (was the literal 6)

    assert report["database"]["schema_version"] == SCHEMA_VERSION and report["database"]["quick_check"] == "ok"
    assert report["database"]["documents_count"] >= 1  # counts, not names
    assert "<FOLDER-" in blob or "[REDACTED]" in blob  # the log line is kept, sanitized
    assert "Traceback: ok" in blob


def test_diagnostics_download_from_the_ui(tmp_path: Path) -> None:
    env = V3(tmp_path, gemini_api_key=KEY)
    response = env.b.get("/api/diagnostics")
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        assert KEY not in zf.read("report.json").decode("utf-8")


def test_sanitizer_patterns() -> None:
    s = Sanitizer(secrets=["supersecretvalue"], folders=[r"C:\Users\Bahaa\Documents\Uni"])
    text = s.text(r"open C:\Users\Bahaa\Documents\Uni\thesis.docx with supersecretvalue for a@b.de at 10.1.2.3")
    assert "Uni\\thesis" not in text and "supersecretvalue" not in text and "a@b.de" not in text
    assert "10.1.2.3" not in text and "<FOLDER-1>" in text and "127.0.0.1" in s.text("127.0.0.1")
