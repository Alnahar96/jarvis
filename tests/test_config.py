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
    assert s.max_tool_rounds == 4
    assert s.provider_timeout_s == 30
    assert s.api_key is None
    assert s.resolved_db_path == PROJECT_ROOT / "data" / "jarvis.db"


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "localhost", "::"])
def test_only_loopback_bind_is_allowed(host: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, host=host)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_real_providers_are_not_enabled_in_0_1(provider: str) -> None:
    with pytest.raises(ValidationError, match="not implemented in release 0.1"):
        Settings(_env_file=None, provider=provider)


def test_unknown_provider_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, provider="something")


@pytest.mark.parametrize("tz", ["Mars/Olympus", "../etc/passwd", ""])
def test_invalid_timezone_rejected(tz: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, timezone=tz)


def test_hard_caps_cannot_be_raised() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_tool_rounds=5)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, provider_timeout_s=31)


def test_env_variables_are_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("JARVIS_TIMEZONE", "Asia/Riyadh")
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "x.db"))
    s = Settings(_env_file=None)
    assert s.timezone == "Asia/Riyadh"
    assert s.resolved_db_path == tmp_path / "x.db"


def test_api_key_is_never_rendered() -> None:
    s = Settings(_env_file=None, api_key="sk-test-1234567890abcdef")
    assert "sk-test" not in repr(s)
    assert "sk-test" not in str(s.model_dump())
