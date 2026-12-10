"""Voice input/output (Phase 2).

- Speech-to-text engines: `browser` (Web Speech API, runs in the browser), `local_whisper`
  (optional faster-whisper on this computer), `gemini` (cloud, opt-in: audio leaves the computer).
- Text-to-speech uses the browser's speechSynthesis (client-side).
- Raw audio is processed in memory and never stored.
"""
