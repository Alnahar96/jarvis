"""0.6: the browser voice logic (app/static/handsfree.js) under Node's test runner: VAD with noise tracking,
end of speech, pre-roll, barge-in, sentence splitting - plus the VAD on real speech levels (eSpeak NG)."""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")

SENTENCES = {
    "en_long": ("en", "Please open the quarterly report in my documents folder, summarise the three most important "
                      "numbers and tell me whether anything changed compared to the last quarter."),
    "de_long": ("de", "Bitte öffne den Bericht im Ordner Dokumente und fasse die wichtigsten Punkte kurz zusammen."),
    "ar_long": ("ar", "من فضلك افتح التقرير في مجلد المستندات ولخص أهم النقاط باختصار."),
}


def speech_levels(tmp_path: Path) -> Path | None:
    np = pytest.importorskip("numpy")
    from app.voice import espeak

    if espeak.available() is not None:
        return None
    out = {}
    for name, (lang, text) in SENTENCES.items():
        with wave.open(io.BytesIO(espeak.engine().synth(text, lang, 160))) as w:
            rate = w.getframerate()
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        pcm16k = np.interp(np.arange(0, len(pcm), rate / 16000), np.arange(len(pcm)), pcm)
        frames = pcm16k[: len(pcm16k) // 320 * 320].reshape(-1, 320)
        rms = np.sqrt((frames ** 2).mean(axis=1))
        # trim eSpeak's own leading/trailing silence so 'speech length' is what was said
        voiced = np.nonzero(rms > 0.01)[0]
        out[name] = {"rms": [round(float(x), 5) for x in rms[voiced[0]: voiced[-1] + 1]]}
    path = tmp_path / "speech_rms.json"
    path.write_text(json.dumps(out), encoding="utf-8")
    return path


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_browser_voice_logic_under_node(tmp_path: Path) -> None:
    env = {"PATH": str(Path(NODE).parent), "HOME": str(tmp_path)}
    fixture = speech_levels(tmp_path)
    if fixture is not None:
        env["JARVIS_SPEECH_RMS"] = str(fixture)
    proc = subprocess.run([NODE, "--test", *sorted(str(p) for p in (ROOT / "tests" / "js").glob("*.test.mjs"))], cwd=ROOT, env=env, capture_output=True, text=True,
                          timeout=120)
    failed = int(re.search(r"# fail (\d+)", proc.stdout).group(1))
    passed = int(re.search(r"# pass (\d+)", proc.stdout).group(1))
    assert proc.returncode == 0 and failed == 0, proc.stdout[-3000:] + proc.stderr[-2000:]
    assert passed >= 11
    if fixture is not None:
        assert "# skipped 0" in proc.stdout, "the real-speech VAD test did not run"
