"""Local wake-word detection ("Hey JARVIS") and activation phrases (0.6.0, spec section 6).

1. Acoustic wake word - the openWakeWord pipeline (melspectrogram -> speech embedding -> "hey_jarvis" classifier),
   run with onnxruntime on the CPU, 80 ms frames of 16 kHz audio. Re-implemented here from the openWakeWord source
   (Apache-2.0) so that only onnxruntime + numpy are needed (the package pulls in scipy, scikit-learn and, on Linux, a
   TensorFlow Lite runtime). The three model files come from the openWakeWord GitHub release v0.5.1, pinned by
   SHA-256 (scripts/wakeword_model.py). The pre-trained models are licensed CC BY-NC-SA 4.0 (non-commercial use).
   Audio is streamed from the dashboard to THIS computer only (WebSocket on 127.0.0.1); nothing goes to the cloud.
2. Activation phrases in Arabic and German (no pre-trained acoustic model exists for them): utterances cut by the
   browser's voice activity detection are transcribed LOCALLY (local Whisper / on-device browser recognition) and
   matched against configurable phrases ("يا جارفس", "Hallo JARVIS"). Never with a cloud speech service.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import unicodedata
from collections import deque
from pathlib import Path
from typing import Any

log = logging.getLogger("jarvis.wakeword")

RELEASE = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"
MODEL_FILES = {  # name -> pinned SHA-256 (verified when downloaded on 2026-12-11)
    "melspectrogram.onnx": "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
    "embedding_model.onnx": "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
    "hey_jarvis_v0.1.onnx": "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb",
}
FRAME = 1280          # 80 ms at 16 kHz
SAMPLE_RATE = 16000


def model_dir(settings: Any) -> Path:
    return Path(settings.data_path("models")) / "wakeword"


def verify_models(folder: Path) -> str | None:
    """None if every model file is present with the pinned hash, otherwise the problem."""
    for name, expected in MODEL_FILES.items():
        path = folder / name
        if not path.is_file():
            return f"{name} missing (python scripts/wakeword_model.py fetch)"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != expected:
            return f"{name} does not match the pinned SHA-256"
    return None


class WakeWordDetector:
    """One stream's state. Not thread-safe: one detector per audio stream."""

    def __init__(self, folder: Path, *, threads: int = 1, warmup_frames: int = 5) -> None:
        import numpy as np
        import onnxruntime as ort

        self._np = np
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = threads
        opts.intra_op_num_threads = threads
        providers = ["CPUExecutionProvider"]
        self._mel = ort.InferenceSession(str(folder / "melspectrogram.onnx"), opts, providers=providers)
        self._emb = ort.InferenceSession(str(folder / "embedding_model.onnx"), opts, providers=providers)
        self._ww = ort.InferenceSession(str(folder / "hey_jarvis_v0.1.onnx"), opts, providers=providers)
        self._ww_input = self._ww.get_inputs()[0].name
        self._warmup = warmup_frames
        self.reset()

    def reset(self) -> None:
        np = self._np
        self._raw: deque[int] = deque(maxlen=SAMPLE_RATE * 10)
        self._mel_buf = np.ones((76, 32), dtype=np.float32)
        # openWakeWord starts the feature buffer from 4 s of low noise; a fixed seed keeps runs reproducible
        noise = np.random.default_rng(0).integers(-1000, 1000, SAMPLE_RATE * 4).astype(np.int16)
        self._feat = self._embeddings(noise)
        self._pending = np.empty(0, dtype=np.int16)
        self.frames = 0

    def _melspec(self, audio: Any) -> Any:
        np = self._np
        out = self._mel.run(None, {"input": audio[None, :].astype(np.float32)})[0]
        return np.squeeze(out) / 10 + 2  # the openWakeWord transform

    def _embeddings(self, audio: Any) -> Any:
        np = self._np
        spec = self._melspec(audio)
        windows = [spec[i:i + 76] for i in range(0, spec.shape[0], 8) if spec[i:i + 76].shape[0] == 76]
        batch = np.expand_dims(np.array(windows), axis=-1).astype(np.float32)
        return self._emb.run(None, {"input_1": batch})[0].squeeze()

    def _step(self, chunk: Any) -> float:
        np = self._np
        self._raw.extend(chunk.tolist())
        audio = np.array(list(self._raw)[-FRAME - 160 * 3:], dtype=np.int16)
        self._mel_buf = np.vstack((self._mel_buf, self._melspec(audio)))[-970:]
        window = self._mel_buf[-76:].astype(np.float32)[None, :, :, None]
        if window.shape[1] == 76:
            emb = self._emb.run(None, {"input_1": window})[0].squeeze()
            self._feat = np.vstack((self._feat, emb))[-120:]
        self.frames += 1
        score = float(self._ww.run(None, {self._ww_input: self._feat[-16:][None, :, :].astype(np.float32)})[0][0][0])
        return 0.0 if self.frames <= self._warmup else score

    def process(self, pcm16: bytes) -> list[float]:
        """Feed little-endian 16-bit mono PCM at 16 kHz; returns one score per completed 80 ms frame."""
        np = self._np
        data = np.concatenate((self._pending, np.frombuffer(pcm16, dtype="<i2").astype(np.int16)))
        scores = []
        while data.shape[0] >= FRAME:
            scores.append(self._step(data[:FRAME]))
            data = data[FRAME:]
        self._pending = data
        return scores


class WakeWordService:
    def __init__(self, settings: Any) -> None:
        self.settings = settings
        self.threshold = float(getattr(settings, "wake_threshold", 0.5))
        self._verified: str | None | bool = False

    def availability(self) -> str | None:
        # find_spec, not import: asking whether the feature exists must not load onnxruntime (~tens of MB) into
        # the server - Light mode never pays for a feature it does not use
        from importlib.util import find_spec

        if find_spec("onnxruntime") is None or find_spec("numpy") is None:
            return 'onnxruntime is not installed (pip install -e ".[wakeword]")'
        if find_spec("websockets") is None:  # uvicorn serves the audio stream with it
            return 'websockets is not installed (pip install -e ".[wakeword]")'
        if self._verified is False:
            self._verified = verify_models(model_dir(self.settings))
        return self._verified if isinstance(self._verified, str) else None

    def detector(self) -> WakeWordDetector:
        return WakeWordDetector(model_dir(self.settings), threads=1)

    def status(self) -> dict[str, Any]:
        reason = self.availability()
        return {"available": reason is None, "reason": reason, "phrase": "Hey JARVIS", "threshold": self.threshold,
                "runs": "on this computer (onnxruntime, CPU)", "model_license": "CC BY-NC-SA 4.0 (openWakeWord)",
                "other_languages": "Arabic / German activation phrases via local speech recognition"}


# ---------------------------------------------------------------------- activation phrases (local STT text)
DEFAULT_PHRASES = ["hey jarvis", "hi jarvis", "hallo jarvis", "jarvis", "يا جارفس", "هاي جارفس", "جارفس"]
_TASHKEEL = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")


def normalize_phrase(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").casefold()
    text = _TASHKEEL.sub("", text)
    text = text.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"}))
    text = re.sub(r"[^\w\s]", " ", text)
    for variant in ("jarvees", "javis", "jarviss", "dschavis", "jervis", "جارفيس", "جرفس", "جارڤس"):
        text = text.replace(variant, "jarvis" if variant.isascii() else "جارفس")
    return " ".join(text.split())


def match_phrase(text: str, phrases: list[str] | None = None) -> tuple[bool, str]:
    """Does the utterance START with an activation phrase? Returns (matched, the rest = the command)."""
    norm = normalize_phrase(text)
    for phrase in sorted((normalize_phrase(p) for p in (phrases or DEFAULT_PHRASES)), key=len, reverse=True):
        if phrase and (norm == phrase or norm.startswith(phrase + " ")):
            return True, norm[len(phrase):].strip()
    return False, ""


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)  # effect-ok: JARVIS model folder under its data directory
    return path


def write_manifest(folder: Path) -> None:
    manifest = {name: {"sha256": digest, "source": RELEASE + name} for name, digest in MODEL_FILES.items()}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")  # effect-ok: model files
    os.utime(folder)
