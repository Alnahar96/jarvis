"""Typed environment settings (prefix JARVIS_), loaded from the environment and an optional .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SUPPORTED_PROVIDERS = ("fake", "gemini", "openai")

# Defaults verified against official documentation on 2026-12-10 (see docs/PROVIDERS.md).
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash"
DEFAULT_GEMINI_MODELS = "gemini-3.5-flash,gemini-3.1-flash-lite,gemini-2.5-flash,gemini-2.5-flash-lite"
DEFAULT_OPENAI_MODEL = "gpt-5.4-mini"
DEFAULT_OPENAI_MODELS = "gpt-5.4-mini,gpt-5-nano"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="JARVIS_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    provider: str = "fake"
    timezone: str = "Europe/Berlin"
    db_path: Path = Path("data/jarvis.db")
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1024, le=65535)

    # --- Real providers (Phase 1.1). Keys come only from the environment / private .env.
    gemini_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("JARVIS_GEMINI_API_KEY", "GEMINI_API_KEY")
    )
    openai_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("JARVIS_OPENAI_API_KEY", "OPENAI_API_KEY")
    )
    gemini_model: str = DEFAULT_GEMINI_MODEL
    gemini_models: str = DEFAULT_GEMINI_MODELS
    openai_model: str = DEFAULT_OPENAI_MODEL
    openai_models: str = DEFAULT_OPENAI_MODELS
    # The Gemini API cannot tell us whether a key's project has billing enabled; the owner declares it.
    gemini_tier: Literal["free", "paid"] = "free"
    # Paid usage is disabled by default. OpenAI API usage is always billed.
    allow_paid_usage: bool = False
    daily_cost_limit_usd: float = Field(default=0.0, ge=0.0, le=1000.0)
    provider_max_retries: int = Field(default=1, ge=0, le=2)
    temperature: float = Field(default=0.4, ge=0.0, le=1.5)

    # --- Voice (Phase 2). Default STT runs in the browser; server engines are optional.
    stt_engine: Literal["browser", "local_whisper", "gemini", "off"] = "browser"
    whisper_model: str = Field(default="base", pattern=r"^[A-Za-z0-9._\-/]+$")
    whisper_compute_type: str = "int8"
    gemini_stt_model: str = "gemini-3.1-flash-lite"
    # Sending audio to a cloud provider requires this explicit opt-in.
    voice_allow_external_audio: bool = False
    voice_max_seconds: int = Field(default=60, ge=5, le=120)

    # --- Memory (Phase 3)
    # New memories are NOT shared with cloud providers unless the owner allows it (per memory or here).
    memory_share_default: bool = False
    memory_context_k: int = Field(default=5, ge=0, le=10)
    memory_context_max_chars: int = Field(default=1200, ge=200, le=6000)
    # Preferences (e.g. "short answers in Arabic") apply to every request, so the top ones are always included.
    memory_context_preferences: int = Field(default=3, ge=0, le=5)
    memory_record_actions: bool = True
    summarizer: Literal["extractive", "provider"] = "extractive"
    summary_trigger_messages: int = Field(default=30, ge=13, le=500)
    # Retention in days (0 = keep forever). Applied at startup and on demand - no background jobs.
    retention_messages_days: int = Field(default=90, ge=0)
    retention_episodic_days: int = Field(default=180, ge=0)
    retention_conversation_days: int = Field(default=365, ge=0)
    retention_audit_days: int = Field(default=365, ge=0)
    retention_usage_days: int = Field(default=400, ge=0)
    retention_idempotency_days: int = Field(default=7, ge=0)

    # --- Agents (Phase 4). Sequential delegation only; agents cannot call agents.
    router: Literal["rules", "hybrid", "llm"] = "rules"  # rules = no extra model call
    router_confidence_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    agents_max_delegations: int = Field(default=3, ge=1, le=3)
    agents_max_provider_calls: int = Field(default=12, ge=2, le=20)  # per user turn, all agents together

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

    @field_validator("provider")
    @classmethod
    def _check_provider(cls, value: str) -> str:
        value = value.strip().lower()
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

    @model_validator(mode="after")
    def _check_provider_policy(self) -> Settings:
        from .providers.policy import provider_problem  # local import avoids a cycle

        problem = provider_problem(self, self.provider)
        if problem is not None:
            raise ValueError(problem)
        return self

    # ------------------------------------------------------------------ helpers
    @property
    def resolved_db_path(self) -> Path:
        path = self.db_path
        return path if path.is_absolute() else PROJECT_ROOT / path

    def model_choices(self, provider: str) -> list[str]:
        raw = {"gemini": self.gemini_models, "openai": self.openai_models}.get(provider, "")
        default = self.default_model(provider)
        models = [m.strip() for m in raw.split(",") if m.strip()]
        if default and default not in models:
            models.insert(0, default)
        return models

    def default_model(self, provider: str) -> str | None:
        return {"gemini": self.gemini_model, "openai": self.openai_model}.get(provider)

    def api_key(self, provider: str) -> str | None:
        secret = {"gemini": self.gemini_api_key, "openai": self.openai_api_key}.get(provider)
        return secret.get_secret_value() if secret is not None else None


@lru_cache
def get_settings() -> Settings:
    return Settings()
