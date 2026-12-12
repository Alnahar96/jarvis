"""Typed environment settings (prefix JARVIS_), loaded from the environment and an optional .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SUPPORTED_PROVIDERS = ("fake", "gemini", "openai", "ollama")

# Defaults verified against official documentation on 2026-12-10 (see docs/PROVIDERS.md).
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash"
DEFAULT_GEMINI_MODELS = "gemini-3.5-flash,gemini-3.1-flash-lite,gemini-2.5-flash,gemini-2.5-flash-lite"
DEFAULT_OPENAI_MODEL = "gpt-5.4-mini"
DEFAULT_OPENAI_MODELS = "gpt-5.4-mini,gpt-5-nano"


# 0.5 operating profiles, 0.6 operating modes. The values of each mode live in app/modes.py (one source of truth);
# here they only fill settings the owner did not set, at load time. "standard" (0.5) = Hybrid.
def _mode_defaults() -> dict[str, dict[str, object]]:
    from .modes import BUILTIN_MODES, SETTINGS_KEYS

    table = {name: {key: getattr(mode.resources, key) for key in SETTINGS_KEYS}
             for name, mode in BUILTIN_MODES.items()}
    table["standard"] = table["hybrid"]
    table["auto"] = table["light"]  # auto chooses at runtime
    return table


PROFILES: dict[str, dict[str, object]] = _mode_defaults()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="JARVIS_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    provider: str = "fake"
    # 0.5: "light" (default) is tuned for a 16 GB laptop with an older 4-core CPU and no GPU: fewer background
    # passes, smaller limits, short local-model context and unloading. Explicit settings always win.
    profile: Literal["eco", "light", "hybrid", "power", "private", "auto", "standard"] = "light"
    # 0.6: settings the owner set explicitly (filled by the validator; modes never override them)
    mode_explicit_keys: frozenset[str] = Field(default=frozenset(), exclude=True)
    # 0.6: hosts besides loopback that count as "this computer" in private mode (e.g. an Ollama box on the LAN)
    private_allowed_hosts: str = ""
    # 0.6: how long a new task waits for a free slot before it is refused as busy
    queue_wait_s: float = Field(default=30.0, ge=1.0, le=600.0)
    # Optional features: off = their tools are not offered and nothing of them is loaded.
    feature_desktop: bool = True
    feature_browser: bool = True
    feature_web: bool = True
    feature_voice: bool = True
    feature_screen: bool = True
    # 0.7.0
    feature_integrations: bool = True
    feature_external_tools: bool = True   # MCP servers and plugins (each still has to be installed and switched on)
    feature_workflows: bool = True
    # where connector secrets live: Windows Credential Manager ("windows"), the keyring library ("keyring") or
    # nowhere persistent ("memory": lost on restart). "auto" picks the first that works. Never a plain file.
    credential_store: Literal["auto", "windows", "keyring", "memory"] = "auto"
    timezone: str = "Europe/Berlin"
    db_path: Path = Path("data/jarvis.db")
    env_path: Path | None = None  # where the setup page saves settings (default: the project's .env)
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
    # 0.4: optional local models through Ollama (free; nothing leaves the computer when the URL is local)
    ollama_url: str = Field(default="http://127.0.0.1:11434", max_length=200, pattern=r"^https?://")
    ollama_model: str = Field(default="", max_length=100)
    ollama_models: str = Field(default="", max_length=1000)
    ollama_timeout_s: float = Field(default=120.0, gt=0, le=600.0)
    ollama_num_ctx: int | None = Field(default=None, ge=512, le=131_072)   # light profile: 4096
    ollama_keep_alive: str | None = Field(default=None, pattern=r"^(-1|0|\d{1,4}[smh]?)$")  # light: "2m"
    ollama_num_thread: int | None = Field(default=None, ge=1, le=64)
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
    # 0.3: multi-step tasks need a few more rounds; every round still passes the policy and the call budget.
    max_tool_rounds: int = Field(default=10, ge=1, le=25)  # per request segment; the run pauses, then resumes
    # 0.4 execution engine: limits for a whole run (across approvals, pauses and restarts)
    run_max_rounds: int = Field(default=40, ge=1, le=200)
    run_max_provider_calls: int = Field(default=60, ge=1, le=500)
    run_max_tokens: int = Field(default=400_000, ge=1_000, le=10_000_000)
    run_max_active_s: float = Field(default=1800.0, gt=0, le=14_400.0)
    engine_max_failed_rounds: int = Field(default=3, ge=1, le=10)  # consecutive rounds without any success
    engine_max_replans: int = Field(default=3, ge=0, le=10)
    engine_repeat_limit: int = Field(default=2, ge=1, le=5)  # identical successful read-only calls per run step
    engine_provider_retries: int = Field(default=1, ge=0, le=3)
    max_calls_per_round: int = Field(default=4, ge=1, le=8)
    # 0.5 execution lifecycle: how long a cancel/timeout waits for a worker to really end before reporting
    # "stop requested, still running"; memory cap of the child process used for hard-cancellable work.
    # 0.5.1: the cap is a budget ON TOP of what the bare interpreter maps at startup (Linux), so it means the same
    # on every machine; Windows: no cap for this worker (documented limitation).
    cancel_grace_s: float = Field(default=3.0, ge=0.1, le=60.0)
    isolated_memory_mb: int = Field(default=1024, ge=128, le=8192)
    isolated_idle_s: float = Field(default=600.0, ge=5.0, le=86_400.0)  # light profile: 60 s
    isolate_parsing: bool = True  # parse documents in a killable child process (hard cancellation, memory cap)
    parse_timeout_s: float = Field(default=120.0, ge=5.0, le=900.0)
    max_actions_per_run: int = Field(default=25, ge=1, le=100)
    provider_timeout_s: float = Field(default=30.0, gt=0, le=60.0)
    request_deadline_s: float = Field(default=120.0, gt=0, le=600.0)

    # --- 0.3: local data folders (relative paths are below the project root)
    data_dir: Path = Path("data")

    # --- 0.3: file intelligence
    file_max_mb: int = Field(default=50, ge=1, le=500)          # larger files are listed but not parsed
    index_max_files: int = Field(default=5000, ge=10, le=200_000)  # per folder and indexing run
    index_time_budget_s: float = Field(default=120.0, ge=1.0, le=3600.0)
    upload_max_mb: int = Field(default=25, ge=1, le=200)
    doc_context_max_chars: int = Field(default=6000, ge=500, le=40_000)  # document text per model request
    # 0.4: knowledge system
    embeddings: Literal["none", "local"] = "none"  # local = multilingual ONNX model via fastembed (optional extra)
    embedding_model: str = Field(default="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", max_length=200)
    embedding_threads: int = Field(default=2, ge=1, le=16)
    watch_interval_s: int = Field(default=300, ge=0, le=86_400)  # background re-indexing of watched folders; 0 = off
    watch_pass_budget_s: float = Field(default=30.0, gt=0, le=600.0)
    ocr_engine: Literal["auto", "tesseract", "windows", "off"] = "auto"
    ocr_languages: str = Field(default="eng+deu+ara", pattern=r"^[a-z_]{3,8}(\+[a-z_]{3,8})*$")
    tesseract_cmd: str | None = None  # full path if tesseract.exe is not on PATH

    # --- 0.3: computer control (Windows-first). Desktop control is OFF until the owner enables its scope.
    desktop_backend: Literal["auto", "windows", "mock", "off"] = "auto"
    desktop_max_actions_per_task: int = Field(default=25, ge=1, le=200)
    desktop_action_timeout_s: float = Field(default=10.0, ge=0.5, le=120.0)
    desktop_overlay: bool = True  # always-on-top "JARVIS is in control" window with a STOP button
    # --- 0.6: wake word ("Hey JARVIS", local); higher = fewer false activations, more misses
    wake_threshold: float = Field(default=0.5, ge=0.05, le=0.99)
    # --- 0.6: desktop experience (app/desktop/shell.py)
    tray: Literal["auto", "on", "off"] = "auto"   # auto = on Windows when pystray is installed
    hotkeys: str = Field(default="ctrl+alt+j=quick, ctrl+alt+m=mute, ctrl+alt+end=stop", max_length=300)

    # --- 0.3: screen vision. Screenshots are never captured continuously and expire automatically.
    screenshot_retention_hours: int = Field(default=24, ge=0, le=24 * 30)  # 0 = delete right after analysis
    screenshot_max_px: int = Field(default=1600, ge=320, le=4096)  # long side, for external analysis

    # --- 0.3: web research and browser automation
    search_provider: Literal["none", "gemini", "wikipedia", "brave", "searxng"] = "wikipedia"
    # Gemini 3.x grounding is not available on the free tier (pricing page, checked 2026-12-10);
    # Gemini 2.5 Flash grounding is free up to 500 requests/day.
    search_gemini_model: str = "gemini-2.5-flash"
    brave_api_key: SecretStr | None = Field(default=None, validation_alias=AliasChoices("JARVIS_BRAVE_API_KEY",
                                                                                         "BRAVE_API_KEY"))
    searxng_url: str | None = None  # a self-hosted SearXNG instance, e.g. http://127.0.0.1:8888
    web_allow_private_hosts: bool = False  # never fetch LAN/loopback addresses unless explicitly enabled
    web_blocked_domains: str | None = Field(default=None, max_length=4000)  # comma list, always refused
    web_allowed_domains: str | None = Field(default=None, max_length=4000)  # comma list; if set, only these
    web_contact: str | None = Field(default=None, max_length=200)  # e-mail or URL for the User-Agent (Wikimedia policy)
    web_max_pdf_mb: int = Field(default=15, ge=1, le=100)  # 0.4: public PDFs read during research
    web_max_page_kb: int = Field(default=2048, ge=16, le=20_480)
    web_timeout_s: float = Field(default=15.0, ge=1.0, le=60.0)
    web_max_sources: int = Field(default=5, ge=1, le=10)
    browser_channel: str | None = None  # None: "msedge" on Windows, bundled Chromium elsewhere
    browser_executable: str | None = None
    browser_headless: bool = False  # a visible browser keeps the owner in the loop

    # --- 0.3: controlled code execution (developer agent). Each run needs an explicit approval.
    # 0.5 (AUDIT-003): no OS-level sandbox is available for untrusted code, so running code is OFF by default.
    # "trusted_only": tests/dependency installs run only for folders the owner marked "trusted code" (own code),
    # in a temporary copy with limits - NOT a security boundary (the code runs with the owner's user rights).
    code_execution: Literal["off", "trusted_only"] = "off"
    code_timeout_s: int = Field(default=120, ge=5, le=1800)
    code_memory_mb: int = Field(default=1024, ge=128, le=16_384)
    code_max_output_kb: int = Field(default=256, ge=8, le=10_240)
    code_require_network_isolation: bool = False  # True: refuse to run where the OS cannot block network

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

    @model_validator(mode="before")
    @classmethod
    def _profile_defaults(cls, data: object) -> object:
        """Profile defaults only fill settings the owner did not set (environment, .env or arguments)."""
        if not isinstance(data, dict):
            return data
        profile = str(data.get("profile") or "light").lower()
        defaults = PROFILES.get(profile, {})
        data["mode_explicit_keys"] = frozenset(k for k in defaults if data.get(k) is not None)
        for key, value in defaults.items():
            if data.get(key) is None:
                data[key] = value
        return data

    @field_validator("code_execution", mode="before")
    @classmethod
    def _legacy_code_execution(cls, value: object) -> object:
        # 0.4 used "approval" (the default). It meant unisolated execution after approval; 0.5 never enables that
        # silently: the old value maps to "off" (set JARVIS_CODE_EXECUTION=trusted_only deliberately).
        return "off" if value == "approval" else value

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

    @property
    def resolved_data_dir(self) -> Path:
        path = self.data_dir
        if not path.is_absolute():
            # Tests point db_path at a temp dir; keep generated data next to the database then.
            path = self.resolved_db_path.parent if self.data_dir == Path("data") else PROJECT_ROOT / path
        return path

    def data_path(self, *parts: str) -> Path:
        path = self.resolved_data_dir.joinpath(*parts)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def model_choices(self, provider: str) -> list[str]:
        raw = {"gemini": self.gemini_models, "openai": self.openai_models, "ollama": self.ollama_models}.get(provider, "")
        default = self.default_model(provider)
        models = [m.strip() for m in raw.split(",") if m.strip()]
        if default and default not in models:
            models.insert(0, default)
        return models

    def default_model(self, provider: str) -> str | None:
        return {"gemini": self.gemini_model, "openai": self.openai_model,
                "ollama": self.ollama_model or None}.get(provider)

    def api_key(self, provider: str) -> str | None:
        secret = {"gemini": self.gemini_api_key, "openai": self.openai_api_key}.get(provider)
        return secret.get_secret_value() if secret is not None else None


@lru_cache
def get_settings() -> Settings:
    return Settings()
