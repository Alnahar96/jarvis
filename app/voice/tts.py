"""Text-to-speech adapters (0.6.0, spec section 8).

- browser: the browser's speechSynthesis (default; Windows voices are local, Edge "Online (Natural)" voices are
  cloud - the dashboard marks them and hides them in private mode).
- espeak: eSpeak NG on this computer (optional extra "tts"); offline, AR/DE/EN, robotic.
- windows_sapi: Windows voices through PowerShell. Uses OneCore for installed Arabic voices and System.Speech
  for German and English.
Server engines return WAV, so the dashboard can play it on the selected speaker and stop it instantly (barge-in).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from typing import Any

MAX_TEXT = 1200


class TTSUnavailable(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class EspeakTTS:
    name = "espeak"
    local = True

    def availability(self) -> str | None:
        from .espeak import available

        return available()

    def synth(self, text: str, lang: str, rate: float = 1.0) -> bytes:
        from .espeak import EspeakUnavailable, engine

        try:
            return engine().synth(text, lang, int(165 * rate))
        except EspeakUnavailable as exc:
            raise TTSUnavailable(str(exc)) from None


_WINDOWS_SPEECH_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$lang = $env:JARVIS_TTS_LANG
$rate = [double]$env:JARVIS_TTS_RATE

function Get-WinRTResult {
    param([object]$Operation, [type]$ResultType)
    $method = [System.WindowsRuntimeSystemExtensions].GetMethods() |
        Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
            $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } |
        Select-Object -First 1
    if (-not $method) { throw 'Windows speech async bridge is unavailable' }
    $task = $method.MakeGenericMethod($ResultType).Invoke($null, [object[]]@($Operation))
    return $task.GetAwaiter().GetResult()
}

if ($lang -eq 'ar') {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows, ContentType=WindowsRuntime] | Out-Null
    [Windows.Storage.Streams.DataReader, Windows, ContentType=WindowsRuntime] | Out-Null
    $voice = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices |
        Where-Object { $_.Language -like "$lang-*" } | Select-Object -First 1
    if ($voice) {
        $synth = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::new()
        try {
            $synth.Voice = $voice
            $synth.Options.SpeakingRate = $rate
            $stream = Get-WinRTResult ($synth.SynthesizeTextToStreamAsync($env:JARVIS_TTS_TEXT)) `
                ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
            try {
                $reader = [Windows.Storage.Streams.DataReader]::new($stream.GetInputStreamAt(0))
                try {
                    $null = Get-WinRTResult ($reader.LoadAsync([uint32]$stream.Size)) ([uint32])
                    $bytes = New-Object byte[] ([int]$stream.Size)
                    $reader.ReadBytes($bytes)
                    [System.IO.File]::WriteAllBytes($env:JARVIS_TTS_OUT, $bytes)
                }
                finally { $reader.Dispose() }
            }
            finally { $stream.Dispose() }
        }
        finally { $synth.Dispose() }
        exit 0
    }
}

Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $voice = $synth.GetInstalledVoices() |
        Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq $lang } |
        Select-Object -First 1
    if (-not $voice) { throw "No installed Windows speech voice for language '$lang'." }
    $synth.SelectVoice($voice.VoiceInfo.Name)
    $synth.Rate = [int][Math]::Round(($rate - 1.0) * 10)
    $synth.SetOutputToWaveFile($env:JARVIS_TTS_OUT)
    $synth.Speak($env:JARVIS_TTS_TEXT)
}
finally { $synth.Dispose() }
"""


class WindowsSapiTTS:
    """System.Speech via PowerShell. The text travels in an environment variable, never in the command line."""

    name = "windows_sapi"
    local = True

    def __init__(self, runner: Any = None) -> None:
        self._run = runner or subprocess.run

    def availability(self) -> str | None:
        if os.name != "nt":
            return "Windows only"
        if shutil.which("powershell.exe") is None and shutil.which("powershell") is None:
            return "PowerShell not found"
        return None

    def synth(self, text: str, lang: str, rate: float = 1.0) -> bytes:
        reason = self.availability()
        if reason:
            raise TTSUnavailable(reason)
        with tempfile.TemporaryDirectory(prefix="jarvis-tts-") as folder:
            out = os.path.join(folder, "speech.wav")
            env = {**os.environ, "JARVIS_TTS_TEXT": text, "JARVIS_TTS_LANG": lang if lang in ("ar", "de", "en") else "en",
                   "JARVIS_TTS_RATE": str(rate), "JARVIS_TTS_OUT": out}
            exe = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
            done = self._run([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                              _WINDOWS_SPEECH_SCRIPT], env=env, capture_output=True, timeout=30, check=False,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if done.returncode != 0 or not os.path.exists(out):
                raise TTSUnavailable("Windows speech synthesis failed")
            with open(out, "rb") as fh:
                return fh.read()


def clean_for_speech(text: str) -> str:
    """Markdown, links and code are not read aloud."""
    text = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[*_#>|]+", " ", text)
    return " ".join(text.split())[:MAX_TEXT]


def split_sentences(text: str) -> list[str]:
    """For streamed speech: the first sentence starts while the rest is still being synthesized."""
    parts = re.split(r"(?<=[.!?؟۔])\s+|\n+", clean_for_speech(text))
    out: list[str] = []
    for part in (p.strip() for p in parts):
        if not part:
            continue
        if out and len(out[-1]) < 25:
            out[-1] = f"{out[-1]} {part}"
        else:
            out.append(part)
    return out


ENGINES = {"espeak": EspeakTTS, "windows_sapi": WindowsSapiTTS}
