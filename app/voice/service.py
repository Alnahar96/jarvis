"""Voice configuration and server-side transcription with disclosure, budgets and audit."""

from __future__ import annotations

import time
from typing import Any

from ..audit import AuditLog, register_secret
from ..budget import BudgetExceeded, DailyBudget, UsageTracker
from ..config import Settings
from ..errors import AppError
from ..providers.base import ProviderError
from ..providers.gemini import GEMINI_LIVE_MODEL
from ..providers.manager import ProviderManager
from ..providers.policy import is_billable
from ..privacy import EgressBlocked
from ..settings_store import SettingsStore
from .audio import AudioError, inspect_wav
from .stt import GeminiSTT, LocalWhisperSTT, STTUnavailable, SpeechToText, Transcript

ENGINES = ("browser", "local_whisper", "gemini", "off")
DEFAULT_VOICE = {
    "stt_engine": "browser",
    "language": "auto",  # auto | ar | de | en (manual override)
    "tts_mode": "voice_only",  # off | voice_only | always
    "speech_mode": "standard",  # standard (local STT + configured TTS) | gemini_live
    "tts_rate": 1.0,
    "voices": {"ar": "", "de": "", "en": ""},
    "auto_send": True,
    # Browser engine: prefer on-device recognition (Web Speech API processLocally) when the browser supports it.
    "browser_on_device": True,
    # 0.6
    "tts_engine": "browser",        # browser | espeak | windows_sapi
    "wake_mode": "conversation",    # conversation | wake | phrase | any_speech (greet, then listen)
    "wake_phrases": [],             # empty = defaults (Hey JARVIS, Hallo JARVIS, يا جارفس, ...)
    "vad_silence_ms": 900,          # end of speech after this much silence (hands-free)
    "vad_sensitivity": 2.5,         # voice = this many times louder than the measured background noise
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
        self.policy: dict[str, Any] = {"hands_free": True, "wake_word": False, "private": False,
                                       "model_idle_unload_s": 120.0}
        from .tts import ENGINES as TTS_ENGINES
        from .wakeword import WakeWordService

        self.tts = {name: cls() for name, cls in TTS_ENGINES.items()}
        self.wake = WakeWordService(settings)
        self._metrics: dict[str, list[float]] = {}
        self._privacy: Any = None
        self.engines: dict[str, SpeechToText] = {
            "local_whisper": LocalWhisperSTT(settings.whisper_model, settings.whisper_compute_type,
                                             model_factory=whisper_factory),
            "gemini": GeminiSTT(lambda: providers.gemini_client(settings.gemini_stt_model),
                                settings.voice_allow_external_audio),
        }

    # ------------------------------------------------------------------ 0.6: mode policy, privacy, mute, metrics
    @property
    def privacy(self) -> Any:
        return self._privacy

    @privacy.setter
    def privacy(self, guard: Any) -> None:
        self._privacy = guard
        gemini = self.engines.get("gemini")
        if gemini is not None:
            gemini.privacy = guard

    def configure(self, *, model_idle_unload_s: float, private: bool, hands_free: bool, wake_word: bool) -> None:
        self.policy = {"hands_free": hands_free, "wake_word": wake_word, "private": private,
                       "model_idle_unload_s": model_idle_unload_s}
        whisper = self.engines.get("local_whisper")
        if whisper is not None:
            whisper.local_files_only = private

    def unload_if_idle(self, idle_s: float) -> bool:
        whisper = self.engines.get("local_whisper")
        return bool(whisper is not None and hasattr(whisper, "unload_if_idle") and whisper.unload_if_idle(idle_s))

    @property
    def muted(self) -> bool:
        return bool(self._store.get("voice.muted", False))

    def set_muted(self, muted: bool) -> dict[str, Any]:
        """Global microphone mute (dashboard, quick window, tray). The browser owns the microphone: it closes it
        and refuses to open it while muted; the server refuses transcription and wake-word audio."""
        self._store.set("voice.muted", bool(muted))
        self._audit.record(event_type="voice_mute", status="on" if muted else "off")
        return {"muted": bool(muted)}

    METRIC_KINDS = ("stt_latency_ms", "first_audio_ms", "interrupt_ms", "end_of_speech_ms", "wake_latency_ms")

    def record_metric(self, kind: str, value: float, engine: str | None = None) -> None:
        if kind not in self.METRIC_KINDS or not 0 <= value <= 120_000:
            raise AppError(422, "invalid_input", detail="unknown metric or out of range")
        key = f"{kind}:{engine or 'any'}"
        self._metrics[key] = [*self._metrics.get(key, [])[-199:], float(value)]

    def metrics(self) -> dict[str, Any]:
        out = {}
        for key, values in sorted(self._metrics.items()):
            ordered = sorted(values)
            out[key] = {"n": len(values), "median": round(ordered[len(ordered) // 2], 1),
                        "p95": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))], 1)}
        return {"metrics": out, "source": "measured in this session (browser + server); not stored"}

    # ------------------------------------------------------------------ settings
    def preferences(self) -> dict[str, Any]:
        stored = self._store.get("voice", {}) or {}
        merged = {**DEFAULT_VOICE, **{k: v for k, v in stored.items() if k in DEFAULT_VOICE}}
        merged["voices"] = {**DEFAULT_VOICE["voices"], **(stored.get("voices") or {})}
        if merged["stt_engine"] not in ENGINES:
            merged["stt_engine"] = "browser"
        if merged["speech_mode"] not in ("standard", "gemini_live"):
            merged["speech_mode"] = "standard"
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
            "muted": self.muted,
            "policy": self.policy,   # 0.6: from the operating mode (hands-free / wake word allowed, private)
            "live_speech": self.live_speech_status(),
            "tts_engines": [{"name": "browser", "available": True, "runs": "browser",
                             "note": "voices marked 'online' send text to the browser vendor (hidden in private mode)"}]
            + [{"name": n, "available": e.availability() is None, "reason": e.availability(), "runs": "this computer"}
               for n, e in self.tts.items()],
            "wake_word": self.wake.status(),
        }

    def live_speech_status(self) -> dict[str, Any]:
        reason = None
        reason_code = None
        if not self.settings.feature_voice:
            reason = "Voice is disabled."
            reason_code = "voice_disabled"
        elif not self.settings.api_key("gemini"):
            reason = "A Gemini API key is required."
            reason_code = "key_required"
        elif self._privacy is not None and not self._privacy.allows("cloud_ai"):
            reason = "Blocked by the current privacy mode."
            reason_code = "cloud_blocked"
        elif self._privacy is not None and not self._privacy.allows("external_audio"):
            reason = "External audio is blocked by the current privacy mode."
            reason_code = "external_audio_blocked"
        return {
            "available": reason is None,
            "reason": reason,
            "reason_code": reason_code,
            "model": GEMINI_LIVE_MODEL,
            "external": True,
            "disclosure": (
                "When started, microphone audio is streamed directly to Google's Gemini Live API. "
                "Requests to use JARVIS tools are forwarded to its normal tool runner and use the existing "
                "permissions and approval prompts. Tool requests and replies are saved in JARVIS chat history; "
                "raw audio is not saved."
            ),
        }

    async def create_live_token(self, request_id: str) -> dict[str, Any]:
        if not self.settings.feature_voice:
            raise AppError(409, "feature_disabled")
        if self.muted:
            raise AppError(409, "microphone_muted")
        if self.preferences()["speech_mode"] != "gemini_live":
            raise AppError(409, "gemini_live_not_selected")
        target = "https://generativelanguage.googleapis.com"
        if self._privacy is not None:
            try:
                self._privacy.check("cloud_ai", target, request_id=request_id)
                self._privacy.check("external_audio", target, request_id=request_id)
            except EgressBlocked:
                raise AppError(409, "blocked_by_private_mode") from None
        status = self.live_speech_status()
        if not status["available"]:
            raise AppError(409, "gemini_live_unavailable", detail=status["reason"])
        client = self._providers.gemini_client(GEMINI_LIVE_MODEL)
        if client is None:
            raise AppError(409, "gemini_live_unavailable", detail="Gemini is not available in this privacy mode.")
        setup = self._live_setup()
        try:
            token = await client.create_live_token(setup)
        except ProviderError as exc:
            self._audit.record(event_type="voice_live_token", status="error", request_id=request_id,
                               provider="gemini", external=True, error_code=exc.code)
            raise AppError(429 if exc.code == "provider_rate_limited" else 503, "gemini_live_failed",
                           detail=exc.code) from None
        register_secret(token["name"])
        self._audit.record(event_type="voice_live_token", status="issued", request_id=request_id,
                           provider="gemini", external=True)
        return {
            "token": token["name"],
            "expires_at": token["expireTime"],
            "model": GEMINI_LIVE_MODEL,
            "endpoint": (
                "wss://generativelanguage.googleapis.com/ws/"
                "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContentConstrained"
            ),
            "setup": setup,
        }

    def _live_setup(self) -> dict[str, Any]:
        language = self.preferences()["language"]
        instruction = (
            "You are JARVIS's real-time voice conversation mode. Speak naturally and concisely. "
            "When the user speaks Arabic, answer in clear Arabic; otherwise match the user's language. "
            "For a request that needs JARVIS tools, computer control, files, connected services or plugins, "
            "call jarvis_request with the user's precise request and wait for its result. JARVIS will route the "
            "request through its normal tool permissions and owner approvals. A pending approval is not completion. "
            "Never claim to have performed an action unless JARVIS reports it succeeded. "
            "Do not invent tool results or try to perform actions yourself."
        )
        generation_config: dict[str, Any] = {"responseModalities": ["AUDIO"]}
        if language == "ar":
            generation_config["speechConfig"] = {"languageCode": "ar-XA"}
        return {
            "model": f"models/{GEMINI_LIVE_MODEL}",
            "generationConfig": generation_config,
            "tools": [{
                "functionDeclarations": [{
                    "name": "jarvis_request",
                    "description": (
                        "Ask JARVIS to handle a user request using tools enabled for the current JARVIS mode. "
                        "Use for actions or information requiring JARVIS, including computer actions, files, "
                        "integrations, MCP servers, and plugins. The request will be checked by JARVIS."
                    ),
                    "behavior": "BLOCKING",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "request": {
                                "type": "STRING",
                                "description": "The user's specific request, in the user's language.",
                            },
                        },
                        "required": ["request"],
                    },
                }],
            }],
            "inputAudioTranscription": {},
            "outputAudioTranscription": {},
            "sessionResumption": {},
            "systemInstruction": {"parts": [{"text": instruction}]},
        }

    # ------------------------------------------------------------------ 0.6: server speech output
    def speak(self, text: str, lang: str, engine_name: str | None = None) -> bytes:
        if not self.settings.feature_voice:
            raise AppError(409, "feature_disabled", detail="voice is switched off (JARVIS_FEATURE_VOICE=false)")
        from .tts import TTSUnavailable, clean_for_speech

        name = engine_name or self.preferences()["tts_engine"]
        engine = self.tts.get(name)
        if engine is None:
            raise AppError(422, "voice_engine_not_server_side", detail="'browser' speaks in the browser")
        reason = engine.availability()
        if reason is not None:
            raise AppError(503, "voice_engine_unavailable", detail=reason)
        text = clean_for_speech(text)
        if not text:
            raise AppError(422, "invalid_input", detail="nothing to say")
        try:
            return engine.synth(text, lang if lang in ("ar", "de", "en") else "en",
                                float(self.preferences().get("tts_rate") or 1.0))
        except TTSUnavailable as exc:
            raise AppError(503, "voice_engine_unavailable", detail=exc.reason) from None

    def wake_phrases(self) -> list[str]:
        from .wakeword import DEFAULT_PHRASES

        return [p for p in (self.preferences().get("wake_phrases") or []) if p.strip()] or DEFAULT_PHRASES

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
        if self.muted:
            raise AppError(409, "microphone_muted")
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
        started = time.monotonic()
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
        self.record_metric("stt_latency_ms", (time.monotonic() - started) * 1000, name)  # server-side, measured
        return transcript, info.duration_s
