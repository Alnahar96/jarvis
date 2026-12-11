"""Install and verify the local "Hey JARVIS" wake-word models (openWakeWord v0.5.1, ONNX, ~3.7 MB in total).

  python scripts/wakeword_model.py fetch               # download from GitHub, check the pinned SHA-256
  python scripts/wakeword_model.py install <folder>    # offline: copy the three files from a USB stick etc.
  python scripts/wakeword_model.py verify              # hashes + load + run 3 s of silence / noise

Files: melspectrogram.onnx, embedding_model.onnx, hey_jarvis_v0.1.onnx from
https://github.com/dscripka/openWakeWord/releases/tag/v0.5.1 (models: CC BY-NC-SA 4.0 - personal use).
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.voice.wakeword import MODEL_FILES, RELEASE, ensure_dir, model_dir, verify_models, write_manifest  # noqa: E402


def fetch(target: Path) -> int:
    ensure_dir(target)
    for name, expected in MODEL_FILES.items():
        print(f"downloading {name} ...", flush=True)
        with urllib.request.urlopen(RELEASE + name, timeout=60) as resp:  # noqa: S310 - fixed GitHub release URL
            data = resp.read(20 * 1024 * 1024)
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected:
            print(f"  REFUSED: SHA-256 {digest} != pinned {expected}")
            return 2
        (target / name).write_bytes(data)
        print(f"  ok ({len(data)} bytes, SHA-256 verified)")
    write_manifest(target)
    return verify(target)


def install(source: Path, target: Path) -> int:
    ensure_dir(target)
    for name, expected in MODEL_FILES.items():
        src = source / name
        if not src.is_file():
            print(f"missing {src}")
            return 2
        if hashlib.sha256(src.read_bytes()).hexdigest() != expected:
            print(f"REFUSED: {name} does not match the pinned SHA-256")
            return 2
        shutil.copyfile(src, target / name)
    write_manifest(target)
    return verify(target)


def verify(target: Path) -> int:
    problem = verify_models(target)
    if problem:
        print(f"NOT OK: {problem}")
        return 1
    from app.voice.wakeword import WakeWordDetector

    import numpy as np

    detector = WakeWordDetector(target)
    rng = np.random.default_rng(1)
    audio = np.concatenate([np.zeros(16000, dtype=np.int16),
                            (rng.standard_normal(32000) * 800).astype(np.int16)])
    started = time.perf_counter()
    scores = detector.process(audio.tobytes())
    elapsed = time.perf_counter() - started
    print(f"OK: hashes match, models load; 3 s of silence/noise -> {len(scores)} frames, max score "
          f"{max(scores):.3f} (threshold 0.5), {elapsed * 1000 / 3:.1f} ms CPU per second of audio")
    print("A real 'Hey JARVIS' must be checked with a microphone (MAN-21).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("fetch", "install", "verify"))
    parser.add_argument("source", nargs="?")
    args = parser.parse_args()
    target = model_dir(get_settings())
    if args.command == "fetch":
        return fetch(target)
    if args.command == "install":
        if not args.source:
            parser.error("install needs the folder with the three .onnx files")
        return install(Path(args.source), target)
    return verify(target)


if __name__ == "__main__":
    raise SystemExit(main())
