"""Local, offline text-to-speech with eSpeak NG (0.6.0): Arabic, German, English; Windows and Linux.

The library and its language data come from the `espeakng-loader` wheel (optional extra "tts", ~10 MB; eSpeak NG is
GPL-3.0). Bound with ctypes to the documented speak_lib.h API in synchronous retrieval mode: the audio is returned to
JARVIS, never played by the library, so the dashboard can route it to the selected speaker and stop it at once.
The voice is robotic but works with no network and no download beyond the wheel.
"""

from __future__ import annotations

import ctypes
import io
import threading
import wave
from typing import Any

AUDIO_OUTPUT_SYNCHRONOUS = 2
POS_CHARACTER = 1
ESPEAK_CHARS_UTF8 = 1
VOICES = {"ar": "ar", "de": "de", "en": "en-us"}


class EspeakUnavailable(Exception):
    pass


class _Espeak:
    """The library keeps global state: one instance per process, one synthesis at a time."""

    def __init__(self) -> None:
        try:
            import espeakng_loader  # type: ignore[import-not-found]
        except ImportError as exc:
            raise EspeakUnavailable('espeakng-loader is not installed (pip install -e ".[tts]")') from exc
        self._lib = ctypes.CDLL(espeakng_loader.get_library_path())
        data = espeakng_loader.get_data_path().encode()
        self._lib.espeak_Initialize.restype = ctypes.c_int
        self._lib.espeak_Initialize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        rate = self._lib.espeak_Initialize(AUDIO_OUTPUT_SYNCHRONOUS, 500, data, 0)
        if rate <= 0:
            raise EspeakUnavailable("eSpeak NG did not initialise")
        self.sample_rate = rate
        self._chunks: list[bytes] = []
        callback_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)

        def collect(wav: Any, count: int, _events: Any) -> int:
            if wav and count > 0:
                self._chunks.append(ctypes.string_at(wav, count * 2))
            return 0  # 0 = continue

        self._callback = callback_type(collect)  # keep a reference: the library calls it later
        self._lib.espeak_SetSynthCallback(self._callback)
        self._lib.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
        self._lib.espeak_SetParameter.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        self._lib.espeak_Synth.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_int,
                                           ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        self._lock = threading.Lock()

    def synth(self, text: str, lang: str, rate_wpm: int = 165) -> bytes:
        """16-bit mono PCM WAV of `text`."""
        voice = VOICES.get(lang, "en-us").encode()
        data = text.encode("utf-8") + b"\0"
        with self._lock:
            self._chunks = []
            if self._lib.espeak_SetVoiceByName(voice) != 0:
                raise EspeakUnavailable(f"no eSpeak voice for {lang}")
            self._lib.espeak_SetParameter(1, max(80, min(450, rate_wpm)), 0)  # espeakRATE
            buffer = ctypes.create_string_buffer(data)
            result = self._lib.espeak_Synth(buffer, len(data), 0, POS_CHARACTER, 0, ESPEAK_CHARS_UTF8, None, None)
            self._lib.espeak_Synchronize()
            if result != 0:
                raise EspeakUnavailable(f"eSpeak synthesis failed ({result})")
            pcm = b"".join(self._chunks)
        out = io.BytesIO()
        with wave.open(out, "wb") as wav:  # effect-ok: in-memory WAV buffer
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(self.sample_rate)
            wav.writeframes(pcm)
        return out.getvalue()


_INSTANCE: _Espeak | None = None
_INIT_LOCK = threading.Lock()


def engine() -> _Espeak:
    global _INSTANCE
    with _INIT_LOCK:
        if _INSTANCE is None:
            _INSTANCE = _Espeak()
        return _INSTANCE


def available() -> str | None:
    try:
        import espeakng_loader  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return 'espeakng-loader is not installed (pip install -e ".[tts]")'
    return None
