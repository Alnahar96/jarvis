"""Typed environment settings (prefix JARVIS_), loaded from the environment and an optional .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SUPPORTED_PROVIDERS = ("fake",)
PLANNED_PROVIDERS = ("openai", "anthropic")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="JARVIS_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    provider: str = "fake"
    timezone: str = "Europe/Berlin"
    db_path: Path = Path("data/jarvis.db")
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1024, le=65535)

    # Agent loop (blueprint section 05). Hard caps are enforced by the validators' bounds.
    max_tool_rounds: int = Field(default=4, ge=1, le=4)
    max_calls_per_round: int = Field(default=4, ge=1, le=8)
    provider_timeout_s: float = Field(default=30.0, gt=0, le=30.0)
    request_deadline_s: float = Field(default=60.0, gt=0, le=300.0)

    # Input and context limits (section 07: bounded recent context)
    max_message_chars: int = Field(default=4000, ge=1, le=16000)
    history_messages: int = Field(default=12, ge=1, le=50)
    history_max_chars: int = Field(default=8000, ge=500, le=100_000)
    max_input_tokens: int = Field(default=4000, ge=256, le=200_000)
    max_output_tokens: int = Field(default=800, ge=16, le=32_000)

    # Operational budgets (section 11). The daily budget applies to external providers only.
    rate_limit_per_minute: int = Field(default=30, ge=1, le=1000)
    daily_request_budget: int = Field(default=200, ge=0)
    daily_token_budget: int = Field(default=200_000, ge=0)
    approval_ttl_s: int = Field(default=300, ge=10, le=3600)

    # Optional real provider - reserved, not used in release 0.1.
    api_key: SecretStr | None = None
    model: str | None = None

    @field_validator("provider")
    @classmethod
    def _check_provider(cls, value: str) -> str:
        value = value.strip().lower()
        if value in PLANNED_PROVIDERS:
            raise ValueError(
                f"provider '{value}' is planned but not implemented in release 0.1; use 'fake'"
            )
        if value not in SUPPORTED_PROVIDERS:
            raise ValueError(f"unknown provider '{value}'; supported: {', '.join(SUPPORTED_PROVIDERS)}")
        return value

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(
                "JARVIS_TIMEZONE must be a valid IANA timezone such as Europe/Berlin "
                "(on Windows the 'tzdata' package must be installed)"
            ) from exc
        return value

    @field_validator("host")
    @classmethod
    def _check_host(cls, value: str) -> str:
        if value != "127.0.0.1":
            raise ValueError("NFR-01: JARVIS_HOST must be 127.0.0.1 (loopback only)")
        return value

    @property
    def resolved_db_path(self) -> Path:
        path = self.db_path
        return path if path.is_absolute() else PROJECT_ROOT / path


@lru_cache
def get_settings() -> Settings:
    return Settings()
