"""Provider usage policy: which providers may be activated, and whether they are billable.

Rules (owner requirements for Phase 1.1):
- Paid usage is disabled by default (JARVIS_ALLOW_PAID_USAGE=false).
- OpenAI API usage is always billed, so it requires JARVIS_ALLOW_PAID_USAGE=true.
- Gemini is treated as free tier unless the owner declares JARVIS_GEMINI_TIER=paid.
- JARVIS never switches providers automatically.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Settings

DATA_USE_NOTICES = {
    "fake": "Offline. Nothing leaves this computer.",
    "gemini_free": (
        "Gemini API free tier: Google's pricing page states that free-tier prompts and responses are "
        "'used to improve our products'. Do not send information you would not share with Google."
    ),
    "gemini_paid": "Gemini API paid tier: billed per token; Google states paid-tier content is not used to improve products.",
    "openai": "OpenAI API: billed per token (no free tier). Requests are sent with store=false.",
    "ollama": "Local model via Ollama on this computer: free, nothing leaves the machine (unless JARVIS_OLLAMA_URL "
              "points to another computer).",
}


def is_billable(settings: Settings, provider: str) -> bool:
    if provider == "openai":
        return True
    if provider == "gemini":
        return settings.gemini_tier == "paid"
    return False


def data_use_notice(settings: Settings, provider: str) -> str:
    if provider == "gemini":
        return DATA_USE_NOTICES["gemini_paid" if settings.gemini_tier == "paid" else "gemini_free"]
    return DATA_USE_NOTICES.get(provider, "")


def provider_problem(settings: Settings, provider: str, model: str | None = None) -> str | None:
    """Return a human-readable reason why `provider` must not be activated, or None if it may."""
    if provider == "fake":
        return None
    if provider == "ollama":
        if not settings.ollama_model:
            return "provider 'ollama' needs a local model name in JARVIS_OLLAMA_MODEL (e.g. one listed by 'ollama list')"
        if model is not None and model not in settings.model_choices("ollama"):
            return f"model '{model}' is not in the allowed list for ollama; add it to JARVIS_OLLAMA_MODELS"
        return None
    if provider not in ("gemini", "openai"):
        return f"unknown provider '{provider}'"
    if not settings.api_key(provider):
        env = "JARVIS_GEMINI_API_KEY (or GEMINI_API_KEY)" if provider == "gemini" else "JARVIS_OPENAI_API_KEY (or OPENAI_API_KEY)"
        return f"provider '{provider}' needs an API key in {env}; put it only in your private .env file"
    if is_billable(settings, provider) and not settings.allow_paid_usage:
        return (
            f"provider '{provider}' is billable and paid usage is disabled; "
            "set JARVIS_ALLOW_PAID_USAGE=true and a JARVIS_DAILY_COST_LIMIT_USD to enable it deliberately"
        )
    if model is not None and model not in settings.model_choices(provider):
        return f"model '{model}' is not in the allowed list for {provider}; add it to JARVIS_{provider.upper()}_MODELS"
    return None
