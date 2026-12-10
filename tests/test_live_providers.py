"""OPT-IN live tests against real provider APIs. Never run by default.

Run (PowerShell), with your key only in the environment or your private .env:
    $env:JARVIS_LIVE_TESTS = "1"
    .venv\\Scripts\\python -m pytest -q -m live tests\\test_live_providers.py
OpenAI tests additionally need JARVIS_LIVE_TESTS_ALLOW_PAID=1 because every OpenAI call is billed.
They use the smallest possible requests and a temporary database.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from app.config import Settings

pytestmark = pytest.mark.live

LIVE = os.environ.get("JARVIS_LIVE_TESTS") == "1"
PAID = os.environ.get("JARVIS_LIVE_TESTS_ALLOW_PAID") == "1"


def _key(name: str) -> str | None:
    return os.environ.get(f"JARVIS_{name}_API_KEY") or os.environ.get(f"{name}_API_KEY")


@pytest.mark.skipif(not (LIVE and _key("GEMINI")), reason="set JARVIS_LIVE_TESTS=1 and a Gemini key")
def test_live_gemini_model_listing_and_tool_call(tmp_path: Path) -> None:
    from app.providers.gemini import GeminiProvider

    from .conftest import Browser, make_settings
    from app.main import create_app

    model = os.environ.get("JARVIS_GEMINI_MODEL", "gemini-3.5-flash")
    check = asyncio.run(GeminiProvider(_key("GEMINI") or "", model).check())
    assert check["reachable"] and check["model_available"], check

    settings = make_settings(tmp_path, provider="gemini", gemini_api_key=_key("GEMINI"), gemini_model=model,
                             daily_request_budget=10)
    browser = Browser(create_app(settings))
    reply = browser.ok("أضف مهمة: اختبار جارفيس")
    assert any(a["tool"] == "create_task" and a["status"] == "ok" for a in reply["actions"]), reply
    assert browser.get("/api/tasks").json()["count"] == 1


@pytest.mark.skipif(not (LIVE and PAID and _key("OPENAI")), reason="paid: needs JARVIS_LIVE_TESTS_ALLOW_PAID=1")
def test_live_openai_tool_call(tmp_path: Path) -> None:
    from .conftest import Browser, make_settings
    from app.main import create_app

    settings = make_settings(tmp_path, provider="openai", openai_api_key=_key("OPENAI"), allow_paid_usage=True,
                             daily_cost_limit_usd=0.05, daily_request_budget=10)
    browser = Browser(create_app(settings))
    reply = browser.ok("Add a task: JARVIS live test")
    assert any(a["tool"] == "create_task" and a["status"] == "ok" for a in reply["actions"]), reply


def test_live_settings_object_is_importable() -> None:
    assert Settings  # keeps the module collectable when everything else is skipped
