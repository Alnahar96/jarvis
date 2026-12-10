"""Validation of uploaded audio. The browser converts recordings to 16-bit PCM WAV before upload
(WAV is accepted by both faster-whisper and the Gemini API; WebM is not on Gemini's documented list)."""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass


class AudioError(Exception):
    def __init__(self, code: str, status: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class AudioInfo:
    duration_s: float
    sample_rate: int
    channels: int


def inspect_wav(data: bytes, *, max_seconds: float) -> AudioInfo:
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise AudioError("unsupported_audio_format", 415)
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            frames = wav.getnframes()
            rate = wav.getframerate()
            channels = wav.getnchannels()
            width = wav.getsampwidth()
    except (wave.Error, EOFError) as exc:
        raise AudioError("invalid_audio") from exc
    if rate < 8000 or rate > 48000 or channels not in (1, 2) or width not in (1, 2, 4):
        raise AudioError("invalid_audio")
    duration = frames / float(rate)
    if duration < 0.2:
        raise AudioError("audio_too_short")
    if duration > max_seconds:
        raise AudioError("audio_too_long", 413)
    return AudioInfo(duration_s=round(duration, 2), sample_rate=rate, channels=channels)
