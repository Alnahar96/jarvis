"""HTTP request models. Unknown fields are rejected (extra='forbid')."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .util import SESSION_ID_PATTERN


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=16000)
    session_id: str | None = Field(default=None, pattern=SESSION_ID_PATTERN)
    input_mode: Literal["text", "voice"] = "text"
    stt_engine: Literal["browser", "local_whisper", "gemini"] | None = None
    language: Literal["auto", "ar", "de", "en"] | None = None  # manual reply-language override
    untrusted_input: bool = False

    @field_validator("message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        if "\x00" in value:
            raise ValueError("message must not contain NUL characters")
        return value


class ApprovalDecisionRequest(BaseModel):
    """Only the decision is accepted - the action and its arguments are fixed server-side."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    decision: Literal["approve", "reject"]


class VoiceVoices(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ar: str | None = Field(default=None, max_length=120)
    de: str | None = Field(default=None, max_length=120)
    en: str | None = Field(default=None, max_length=120)


class VoiceSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stt_engine: Literal["browser", "local_whisper", "gemini", "off"] | None = None
    language: Literal["auto", "ar", "de", "en"] | None = None
    tts_mode: Literal["off", "voice_only", "always"] | None = None
    speech_mode: Literal["standard", "gemini_live"] | None = None
    tts_rate: float | None = Field(default=None, ge=0.5, le=2.0)
    voices: VoiceVoices | None = None
    auto_send: bool | None = None
    browser_on_device: bool | None = None
    # 0.6
    tts_engine: Literal["browser", "espeak", "windows_sapi"] | None = None
    wake_mode: Literal["conversation", "wake", "phrase", "any_speech"] | None = None
    wake_phrases: list[str] | None = Field(default=None, max_length=12)
    vad_silence_ms: int | None = Field(default=None, ge=300, le=4000)
    vad_sensitivity: float | None = Field(default=None, ge=0.5, le=8.0)
