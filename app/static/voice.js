// Voice: push-to-talk speech-to-text (browser Web Speech API or server engines) and browser text-to-speech.
// No continuous listening: the microphone is only open between start() and stop()/cancel().
import { api } from "./api.js";

export const LANG_TAGS = { ar: "ar-SA", de: "de-DE", en: "en-US" };

// On-device recognition status for a language: "available" | "downloadable" | "downloading" | "unavailable" | "unsupported".
export async function onDeviceStatus(lang) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR || typeof SR.available !== "function" || !("processLocally" in SR.prototype)) return "unsupported";
  try { return await SR.available({ langs: [LANG_TAGS[lang] || lang], processLocally: true }); }
  catch (_) { return "unsupported"; }
}

export async function installOnDevice(lang) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  try { return Boolean(await SR.install({ langs: [LANG_TAGS[lang] || lang], processLocally: true })); }
  catch (_) { return false; }
}

export function browserRecognitionAvailable() {
  return Boolean(window.SpeechRecognition || window.webkitSpeechRecognition);
}

export function recordingAvailable() {
  return Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
}

// ------------------------------------------------------------------ WAV encoding (16 kHz mono PCM16)
async function toWav16k(blob) {
  const arrayBuffer = await blob.arrayBuffer();
  const Ctx = window.AudioContext || window.webkitAudioContext;
  const ctx = new Ctx();
  let decoded;
  try { decoded = await ctx.decodeAudioData(arrayBuffer); } finally { ctx.close(); }
  const rate = 16000;
  const frames = Math.max(1, Math.ceil(decoded.duration * rate));
  const offline = new OfflineAudioContext(1, frames, rate);
  const source = offline.createBufferSource();
  source.buffer = decoded;
  source.connect(offline.destination);
  source.start();
  const rendered = await offline.startRendering();
  const samples = rendered.getChannelData(0);
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const writeStr = (offset, str) => { for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i)); };
  writeStr(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); writeStr(8, "WAVE");
  writeStr(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  writeStr(36, "data"); view.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([buffer], { type: "audio/wav" });
}

// ------------------------------------------------------------------ speech-to-text session
export class VoiceInput {
  constructor({ onInterim, onFinal, onError, onState, maxSeconds = 60 }) {
    Object.assign(this, { onInterim, onFinal, onError, onState, maxSeconds });
    this.active = false;
  }

  async start({ engine, language, onDevice = false }) {
    if (this.active) return;
    this.engine = engine; this.language = language; this.cancelled = false; this.onDevice = onDevice;
    if (engine === "browser") return this._startBrowser();
    return this._startRecorder();
  }

  _startBrowser() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { this.onError("unsupported"); return; }
    const rec = new SR();
    rec.lang = LANG_TAGS[this.language] || this.language || "en-US";
    if (this.onDevice && "processLocally" in rec) rec.processLocally = true;  // audio stays on this device
    rec.interimResults = true; rec.continuous = false; rec.maxAlternatives = 1;
    let finalText = "";
    rec.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const text = event.results[i][0].transcript;
        if (event.results[i].isFinal) finalText += text; else interim += text;
      }
      this.onInterim(finalText + interim);
    };
    rec.onerror = (event) => {
      if (event.error === "aborted" && this.cancelled) return;
      this.onError(event.error === "not-allowed" || event.error === "service-not-allowed" ? "denied" : event.error);
    };
    rec.onend = () => {
      this._finish();
      if (!this.cancelled && finalText.trim()) this.onFinal({ text: finalText.trim(), engine: "browser", language: this.language });
    };
    this.recognition = rec;
    this.active = true; this.onState("listening");
    rec.start();
    this.timer = setTimeout(() => this.stop(), this.maxSeconds * 1000);
  }

  async _startRecorder() {
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch (_) { this.onError("denied"); return; }
    this.stream = stream; this.chunks = [];
    const recorder = new MediaRecorder(stream);
    recorder.ondataavailable = (e) => { if (e.data && e.data.size) this.chunks.push(e.data); };
    recorder.onstop = async () => {
      stream.getTracks().forEach((track) => track.stop());
      const chunks = this.chunks; this.chunks = [];
      this._finish();
      if (this.cancelled || !chunks.length) return;
      this.onState("thinking");
      try {
        const wav = await toWav16k(new Blob(chunks, { type: recorder.mimeType }));
        const language = this.language && this.language !== "auto" ? this.language : "auto";
        const result = await api("POST", `/api/voice/transcribe?engine=${encodeURIComponent(this.engine)}&language=${language}`,
          undefined, { raw: wav, contentType: "audio/wav" });
        if (result.text) this.onFinal({ text: result.text, engine: this.engine, language: result.language });
        else this.onError("no-speech");
      } catch (err) { this.onError(err.code || "transcription_failed", err); }
    };
    this.recorder = recorder;
    this.active = true; this.onState("listening");
    recorder.start();
    this.timer = setTimeout(() => this.stop(), this.maxSeconds * 1000);
  }

  stop() {
    if (!this.active) return;
    if (this.recognition) this.recognition.stop();
    if (this.recorder && this.recorder.state !== "inactive") this.recorder.stop();
  }

  cancel() {
    if (!this.active) return;
    this.cancelled = true;
    if (this.recognition) this.recognition.abort();
    if (this.recorder && this.recorder.state !== "inactive") this.recorder.stop();
    if (this.stream) this.stream.getTracks().forEach((track) => track.stop());
  }

  _finish() {
    clearTimeout(this.timer);
    this.active = false; this.recognition = null; this.recorder = null;
    this.onState("idle");
  }
}

// ------------------------------------------------------------------ text-to-speech
export function listVoices() {
  return window.speechSynthesis ? window.speechSynthesis.getVoices() : [];
}

export function voicesFor(lang) {
  return listVoices().filter((v) => (v.lang || "").toLowerCase().startsWith(lang));
}

export function speak(text, { lang, voiceName, rate = 1, onStart, onEnd }) {
  if (!window.speechSynthesis) return { ok: false, reason: "unsupported" };
  const candidates = voicesFor(lang);
  const voice = candidates.find((v) => v.name === voiceName) || candidates[0];
  if (!voice) return { ok: false, reason: "no_voice" };
  const clean = text.replace(/[⁦-⁩]/g, "").replace(/[*_`#>]/g, "").slice(0, 3000);
  const utterance = new SpeechSynthesisUtterance(clean);
  utterance.voice = voice; utterance.lang = voice.lang; utterance.rate = rate;
  utterance.onstart = () => onStart && onStart();
  utterance.onend = () => onEnd && onEnd();
  utterance.onerror = () => onEnd && onEnd();
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(utterance);
  return { ok: true, online: !voice.localService, voice: voice.name };
}

export function stopSpeaking() {
  if (window.speechSynthesis) window.speechSynthesis.cancel();
}
