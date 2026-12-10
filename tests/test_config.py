from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import PROJECT_ROOT, Settings


def test_defaults_are_safe() -> None:
    s = Settings(_env_file=None)
    assert s.provider == "fake"
    assert s.timezone == "Europe/Berlin"
    assert s.host == "127.0.0.1"
    assert s.max_tool_rounds == 10  # 0.4: per request segment; the run pauses and can be resumed (cap 25)
    assert s.provider_timeout_s == 30
    assert s.allow_paid_usage is False
    assert s.gemini_tier == "free"
    assert s.resolved_db_path == PROJECT_ROOT / "data" / "jarvis.db"


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "localhost", "::"])
def test_only_loopback_bind_is_allowed(host: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, host=host)


def test_gemini_requires_an_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("JARVIS_GEMINI_API_KEY", raising=False)
    with pytest.raises(ValidationError, match="needs an API key"):
        Settings(_env_file=None, provider="gemini")


def test_gemini_free_tier_is_allowed_without_paid_usage() -> None:
    s = Settings(_env_file=None, provider="gemini", gemini_api_key="AIza-test-key-123456")
    assert s.provider == "gemini" and s.allow_paid_usage is False


def test_openai_is_billable_and_blocked_by_default() -> None:
    with pytest.raises(ValidationError, match="billable"):
        Settings(_env_file=None, provider="openai", openai_api_key="sk-test-1234567890")
    s = Settings(_env_file=None, provider="openai", openai_api_key="sk-test-1234567890", allow_paid_usage=True)
    assert s.provider == "openai"


def test_gemini_paid_tier_needs_paid_usage_flag() -> None:
    with pytest.raises(ValidationError, match="billable"):
        Settings(_env_file=None, provider="gemini", gemini_api_key="AIza-test-key-123456", gemini_tier="paid")


def test_standard_env_variable_names_are_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-from-standard-env-1234")
    assert Settings(_env_file=None).api_key("gemini") == "AIza-from-standard-env-1234"


@pytest.mark.parametrize("provider", ["something", "anthropic"])
def test_unknown_provider_rejected(provider: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, provider=provider)


@pytest.mark.parametrize("tz", ["Mars/Olympus", "../etc/passwd", ""])
def test_invalid_timezone_rejected(tz: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, timezone=tz)


def test_hard_caps_cannot_be_raised() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_tool_rounds=26)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, provider_timeout_s=61)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_actions_per_run=101)


def test_env_variables_are_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("JARVIS_TIMEZONE", "Asia/Riyadh")
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "x.db"))
    s = Settings(_env_file=None)
    assert s.timezone == "Asia/Riyadh"
    assert s.resolved_db_path == tmp_path / "x.db"


def test_api_keys_are_never_rendered() -> None:
    s = Settings(_env_file=None, gemini_api_key="AIza-secret-1234567890", openai_api_key="sk-test-1234567890abcdef")
    assert "sk-test" not in repr(s) and "AIza-secret" not in repr(s)
    assert "sk-test" not in str(s.model_dump()) and "AIza-secret" not in str(s.model_dump())
