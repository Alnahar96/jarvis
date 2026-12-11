"""Voice configuration and server-side transcription with disclosure, budgets and audit."""

from __future__ import annotations

from typing import Any

from ..audit import AuditLog
from ..budget import BudgetExceeded, DailyBudget, UsageTracker
from ..config import Settings
from ..errors import AppError
from ..providers.base import ProviderError
from ..providers.manager import ProviderManager
from ..providers.policy import is_billable
from ..settings_store import SettingsStore
from .audio import AudioError, inspect_wav
from .stt import GeminiSTT, LocalWhisperSTT, STTUnavailable, SpeechToText, Transcript

ENGINES = ("browser", "local_whisper", "gemini", "off")
DEFAULT_VOICE = {
    "stt_engine": "browser",
    "language": "auto",  # auto | ar | de | en (manual override)
    "tts_mode": "voice_only",  # off | voice_only | always
    "tts_rate": 1.0,
    "voices": {"ar": "", "de": "", "en": ""},
    "auto_send": True,
    # Browser engine: prefer on-device recognition (Web Speech API processLocally) when the browser supports it.
    "browser_on_device": True,
}

BROWSER_DISCLOSURE = (
    "Browser speech recognition is provided by your browser. With 'on-device' enabled and a supported browser "
    "(Chrome/Edge 139+, per caniuse) audio stays on this computer after a one-time language-pack download. "
    "Otherwise Chrome sends audio to Google and Edge to Microsoft; JARVIS cannot see or control that."
)


class VoiceService:
    def __init__(self, settings: Settings, store: SettingsStore, providers: ProviderManager, budget: DailyBudget,
                 usage: UsageTracker, audit: AuditLog, *, whisper_factory: Any | None = None) -> None:
        self.settings = settings
        self._store = store
        self._providers = providers
        self._budget = budget
        self._usage = usage
        self._audit = audit
        self.engines: dict[str, SpeechToText] = {
            "local_whisper": LocalWhisperSTT(settings.whisper_model, settings.whisper_compute_type,
                                             model_factory=whisper_factory),
            "gemini": GeminiSTT(lambda: providers.gemini_client(settings.gemini_stt_model),
                                settings.voice_allow_external_audio),
        }

    # ------------------------------------------------------------------ settings
    def preferences(self) -> dict[str, Any]:
        stored = self._store.get("voice", {}) or {}
        merged = {**DEFAULT_VOICE, **{k: v for k, v in stored.items() if k in DEFAULT_VOICE}}
        merged["voices"] = {**DEFAULT_VOICE["voices"], **(stored.get("voices") or {})}
        if merged["stt_engine"] not in ENGINES:
            merged["stt_engine"] = "browser"
        return merged

    def engine_status(self) -> list[dict[str, Any]]:
        result = [{"name": "browser", "available": True, "external": "browser_vendor", "runs": "browser",
                   "reason": None, "disclosure": BROWSER_DISCLOSURE}]
        for name, engine in self.engines.items():
            reason = engine.availability()
            entry: dict[str, Any] = {"name": name, "available": reason is None, "external": engine.external,
                                     "runs": "server", "reason": reason}
            if name == "local_whisper":
                entry["model"] = self.settings.whisper_model
                entry["disclosure"] = "Runs on this computer; audio does not leave it."
            else:
                entry["model"] = self.settings.gemini_stt_model
                entry["disclosure"] = ("Audio is sent to Google's Gemini API for transcription. "
                                       + ("Free tier: Google may use it to improve its products."
                                          if self.settings.gemini_tier == "free" else "Paid tier."))
            result.append(entry)
        result.append({"name": "off", "available": True, "external": False, "runs": "none", "reason": None})
        return result

    def config(self) -> dict[str, Any]:
        return {
            "preferences": self.preferences(),
            "engines": self.engine_status(),
            "max_seconds": self.settings.voice_max_seconds,
            "upload_format": "audio/wav (16 kHz mono, converted in the browser)",
            "raw_audio_stored": False,
            "continuous_listening": False,
            "enabled": self.settings.feature_voice,  # 0.5: JARVIS_FEATURE_VOICE=false switches voice off
        }

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        prefs = self.preferences()
        engine = patch.get("stt_engine")
        if engine in self.engines:
            reason = self.engines[engine].availability()
            if reason is not None:
                raise AppError(409, "voice_engine_unavailable", detail=reason)
        for key, value in patch.items():
            if key == "voices":
                prefs["voices"].update(value)
            else:
                prefs[key] = value
        self._store.set("voice", prefs)
        return self.config()

    # ------------------------------------------------------------------ transcription
    async def transcribe(self, wav: bytes, *, language: str | None, engine_name: str | None,
                         request_id: str) -> tuple[Transcript, float]:
        if not self.settings.feature_voice:
            raise AppError(409, "feature_disabled", detail="voice is switched off (JARVIS_FEATURE_VOICE=false)")
        name = engine_name or self.preferences()["stt_engine"]
        engine = self.engines.get(name)
        if engine is None:
            raise AppError(422, "voice_engine_not_server_side",
                           detail="'browser' and 'off' do not transcribe on the server")
        try:
            info = inspect_wav(wav, max_seconds=self.settings.voice_max_seconds)
        except AudioError as exc:
            raise AppError(exc.status, exc.code) from None
        reason = engine.availability()
        if reason is not None:
            self._audit.record(event_type="voice_transcribe", status="refused", request_id=request_id,
                               tool=name, external=engine.external, error_code="voice_engine_unavailable")
            raise AppError(409 if "authorized" in reason else 503, "voice_engine_unavailable", detail=reason)

        billable = is_billable(self.settings, "gemini") if engine.external else False
        if engine.external:
            try:
                self._budget.reserve(billable=billable)
            except BudgetExceeded as exc:
                raise AppError(429, exc.code) from None
        try:
            transcript = await engine.transcribe(wav, language)
        except STTUnavailable as exc:
            raise AppError(503, "voice_engine_unavailable", detail=exc.reason) from None
        except ProviderError as exc:
            self._audit.record(event_type="voice_transcribe", status="error", request_id=request_id, tool=name,
                               provider="gemini", external=True, error_code=exc.code)
            raise AppError(503 if exc.code != "provider_rate_limited" else 429, exc.code) from None
        except Exception:
            self._audit.record(event_type="voice_transcribe", status="error", request_id=request_id, tool=name,
                               external=engine.external, error_code="transcription_failed")
            raise AppError(503, "transcription_failed") from None

        if engine.external:
            self._usage.record(provider="gemini", model=transcript.model, purpose="stt",
                               input_tokens=transcript.input_tokens, output_tokens=transcript.output_tokens,
                               billable=billable, request_id=request_id,
                               audio_input_tokens=int(info.duration_s * 25))  # 25 tokens/s per Gemini docs
        self._audit.record(event_type="voice_transcribe", status="ok", request_id=request_id, tool=name,
                           provider="gemini" if engine.external else None, external=engine.external)
        return transcript, info.duration_s
