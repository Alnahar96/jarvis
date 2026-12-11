"""0.5: the shipped .env.example must load and must not override the light profile or enable code execution."""

from __future__ import annotations

import re
from pathlib import Path

from app.config import PROFILES, Settings

ROOT = Path(__file__).resolve().parent.parent


def test_env_example_keeps_profile_defaults_and_safe_defaults() -> None:
    text = (ROOT / ".env.example").read_text("utf-8")
    active = {m.group(1).lower() for m in re.finditer(r"^JARVIS_([A-Z0-9_]+)=", text, re.MULTILINE)}
    assert not active & set(PROFILES["light"]), active & set(PROFILES["light"])
    settings = Settings(_env_file=str(ROOT / ".env.example"))
    assert settings.profile == "light" and settings.code_execution == "off" and settings.embeddings == "none"
    assert settings.watch_interval_s == PROFILES["light"]["watch_interval_s"]
