"""0.5 requirements 10/11: light profile and optional features that are loaded only when needed."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from app.config import Settings
from tests.v3helpers import V3, Script, call, text

ROOT = Path(__file__).resolve().parent.parent
HEAVY = ["numpy", "PIL", "pypdf", "docx", "openpyxl", "pptx", "fpdf", "playwright", "fastembed", "onnxruntime",
         "pywinauto", "comtypes", "pytesseract", "faster_whisper", "sounddevice", "lxml"]


def test_light_is_the_default_profile_and_explicit_settings_win(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    light = Settings(_env_file=None)
    assert light.profile == "light" and light.watch_interval_s == 900 and light.ollama_num_ctx == 4096
    assert light.ollama_keep_alive == "2m" and light.isolated_memory_mb == 768 and light.embeddings == "none"
    standard = Settings(_env_file=None, profile="standard")
    assert standard.watch_interval_s == 300 and standard.ollama_num_ctx == 8192
    assert Settings(_env_file=None, watch_interval_s=0).watch_interval_s == 0
    monkeypatch.setenv("JARVIS_OLLAMA_NUM_CTX", "2048")
    assert Settings(_env_file=None).ollama_num_ctx == 2048


def test_startup_loads_no_heavy_library() -> None:
    """A fresh interpreter: create the app and serve the UI page and the capabilities, then list heavy modules."""
    code = f"""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient
tmp = Path(tempfile.mkdtemp())
app = create_app(Settings(_env_file=None, db_path=tmp / 'd' / 'j.db', watch_interval_s=0))
client = TestClient(app)
client.get('/')
print(json.dumps([m for m in {HEAVY!r} if m in sys.modules]))
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=str(ROOT))
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == []


def test_ollama_receives_the_light_options() -> None:
    from app.providers.base import ChatMessage, ProviderRequest
    from app.providers.ollama import OllamaProvider

    provider = OllamaProvider("http://127.0.0.1:11434", "qwen2.5:3b", num_ctx=4096, keep_alive="2m", num_thread=4)
    body = provider.build_body(ProviderRequest(messages=(ChatMessage("user", "hi"),), tools=(),
                                               max_output_tokens=200))
    assert body["options"]["num_ctx"] == 4096 and body["options"]["num_thread"] == 4 and body["keep_alive"] == "2m"


def test_switched_off_features_are_not_offered_and_refused(tmp_path: Path) -> None:
    provider = Script(call("launch_app", app="notepad"), text("ok"))
    env = V3(tmp_path, provider, feature_desktop=False, feature_browser=False, feature_web=False,
             feature_screen=False, feature_voice=False)
    reply = env.b.ok("open notepad")
    offered = {t["name"] for t in provider.requests[0].tools}
    assert not offered & {"launch_app", "type_text", "browser_open", "web_search", "capture_screen"}
    assert reply["actions"][0]["error_code"] in ("tool_disabled", "agent_not_permitted")
    assert env.hub.desktop.available is False
    caps = env.b.get("/api/capabilities").json()
    assert caps["browser"]["available"] is False and "switched off" in caps["browser"]["reason"]
    assert env.b.get("/api/voice/config").json()["enabled"] is False
