"""Server-side speech-to-text engines. The `browser` engine runs entirely in the browser."""

from __future__ import annotations

import asyncio
import io
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Protocol

from ..i18n import detect_language
from ..providers.base import ProviderError

log = logging.getLogger("jarvis.voice")

LANGUAGES = ("ar", "de", "en")


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None
    confidence: float | None
    engine: str
    external: bool
    input_tokens: int = 0
    output_tokens: int = 0
    model: str | None = None


class STTUnavailable(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class SpeechToText(Protocol):
    name: str
    external: bool

    def availability(self) -> str | None: ...  # None = available, otherwise the reason

    async def transcribe(self, wav: bytes, language: str | None) -> Transcript: ...


class LocalWhisperSTT:
    """faster-whisper on the CPU (optional dependency: pip install -e ".[voice]").

    The model is loaded lazily on first use and kept in memory. Audio never leaves the computer
    (the model files are downloaded once from Hugging Face on first use unless already cached).
    """

    name = "local_whisper"
    external = False

    def __init__(self, model_size: str, compute_type: str = "int8", device: str = "cpu",
                 model_factory: Any | None = None) -> None:
        self.model_size = model_size
        self.compute_type = compute_type
        self.device = device
        self._factory = model_factory
        self._model: Any = None
        self._lock = threading.Lock()
        self.last_used = 0.0
        self.local_files_only = False  # 0.6: private mode - never download a model

    def _load_factory(self) -> Any:
        if self._factory is not None:
            return self._factory
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]
        except ImportError as exc:
            raise STTUnavailable('faster-whisper is not installed (pip install -e ".[voice]")') from exc
        return WhisperModel

    def availability(self) -> str | None:
        try:
            self._load_factory()
        except STTUnavailable as exc:
            return exc.reason
        return None

    def _transcribe_blocking(self, wav: bytes, language: str | None) -> Transcript:
        factory = self._load_factory()
        with self._lock:
            if self._model is None:
                extra = {"local_files_only": True} if self.local_files_only else {}
                self._model = factory(self.model_size, device=self.device, compute_type=self.compute_type, **extra)
            segments, info = self._model.transcribe(io.BytesIO(wav), language=language, beam_size=1,
                                                    vad_filter=True)
            text = " ".join(segment.text.strip() for segment in segments).strip()
            self.last_used = time.monotonic()
        detected = getattr(info, "language", None)
        probability = getattr(info, "language_probability", None)
        return Transcript(text=text, language=detected if detected in LANGUAGES else (language or detected),
                          confidence=round(float(probability), 3) if probability is not None else None,
                          engine=self.name, external=False, model=self.model_size)

    async def transcribe(self, wav: bytes, language: str | None) -> Transcript:
        return await asyncio.to_thread(self._transcribe_blocking, wav, language)

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def unload_if_idle(self, idle_s: float) -> bool:
        """0.6: free the model's memory after `idle_s` without use (it reloads on the next request)."""
        with self._lock:
            if self._model is None or time.monotonic() - self.last_used < idle_s:
                return False
            self._model = None
        import gc

        gc.collect()
        return True


class GeminiSTT:
    """Cloud speech-to-text via the Gemini API. Audio LEAVES the computer: requires explicit opt-in
    (JARVIS_VOICE_ALLOW_EXTERNAL_AUDIO=true) and a configured Gemini key."""

    name = "gemini"
    external = True

    def __init__(self, client_factory: Any, consent: bool) -> None:
        self._client_factory = client_factory
        self._consent = consent
        self.privacy: Any = None  # 0.6

    def availability(self) -> str | None:
        if self.privacy is not None and not self.privacy.allows("external_audio"):
            return "blocked in private mode (audio may not leave this computer)"
        if not self._consent:
            return "external audio is not authorized (set JARVIS_VOICE_ALLOW_EXTERNAL_AUDIO=true)"
        if self._client_factory() is None:
            return "no Gemini API key configured"
        return None

    async def transcribe(self, wav: bytes, language: str | None) -> Transcript:
        reason = self.availability()
        if reason:
            raise STTUnavailable(reason)
        client = self._client_factory()
        try:
            response = await client.transcribe(wav, "audio/wav", language)
        except ProviderError:
            raise
        text = (response.text or "").strip()
        detected = language or (detect_language(text) if text else None)
        return Transcript(text=text, language=detected, confidence=None, engine=self.name, external=True,
                          input_tokens=response.input_tokens, output_tokens=response.output_tokens,
                          model=response.model or getattr(client, "model", None))
