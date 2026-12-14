// 0.6: hands-free voice: capture with device selection + noise suppression, voice activity detection (VAD),
// end-of-speech, barge-in, wake word ("Hey JARVIS", local) or activation phrases (AR/DE/EN, local recognition),
// and sentence-by-sentence speech output. The microphone is open only while hands-free is on; a visible
// indicator shows it, the global mute closes it.
import { api } from "./api.js";

export async function listDevices() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return { inputs: [], outputs: [] };
  const devices = await navigator.mediaDevices.enumerateDevices();
  return {
    inputs: devices.filter((d) => d.kind === "audioinput"),
    outputs: devices.filter((d) => d.kind === "audiooutput"),
  };
}

function metric(kind, value, engine) {
  api("POST", "/api/voice/metrics", { kind, value: Math.max(0, Math.round(value)), engine }).catch(() => {});
}

// ------------------------------------------------------------------ capture
export class Capture {
  constructor({ deviceId, onFrame, onLost }) {
    Object.assign(this, { deviceId, onFrame, onLost });
  }

  async start() {
    const audio = { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 };
    if (this.deviceId) audio.deviceId = { exact: this.deviceId };
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio });
    } catch (err) {
      if (this.deviceId && (err.name === "OverconstrainedError" || err.name === "NotFoundError")) {
        this.deviceId = null; // the chosen microphone is gone: fall back to the default one
        this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
        this.fellBack = true;
      } else { throw err; }
    }
    this.ctx = new AudioContext();
    await this.ctx.audioWorklet.addModule("/static/audio-worklet.js");
    this.source = this.ctx.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.ctx, "jarvis-capture");
    this.mute = this.ctx.createGain();
    this.mute.gain.value = 0; // keeps the graph running without playing the microphone back
    this.node.port.onmessage = (event) => this.onFrame(event.data.pcm, event.data.rms);
    this.source.connect(this.node).connect(this.mute).connect(this.ctx.destination);
    for (const track of this.stream.getAudioTracks()) track.onended = () => this.onLost && this.onLost();
    this.label = this.stream.getAudioTracks()[0]?.label || "";
  }

  stop() {
    try { this.source && this.source.disconnect(); } catch (_) { /* gone */ }
    if (this.stream) this.stream.getTracks().forEach((track) => track.stop());
    if (this.ctx && this.ctx.state !== "closed") this.ctx.close();
    this.stream = null; this.ctx = null;
  }
}

// ------------------------------------------------------------------ voice activity detection
export class Vad {
  // Energy VAD with a minimum-statistics noise floor: the background level is the quietest 100 ms block of the
  // last `windowMs`, updated continuously (also during speech), so a fan switched on mid-way stops counting as
  // speech after at most `windowMs`. The first `calibrationMs` after the microphone opens only measure.
  constructor({ sensitivity = 2.5, silenceMs = 900, minSpeechMs = 150, preRollMs = 300, maxMs = 30000,
    calibrationMs = 500, windowMs = 5000, onStart, onEnd }) {
    Object.assign(this, { sensitivity, silenceMs, minSpeechMs, preRollMs, maxMs, calibrationMs, windowMs, onStart, onEnd });
    this.floor = 0.01; this.speaking = false; this.voicedMs = 0;
    this.blocks = []; this.acc = 0; this.accMs = 0; this.elapsed = 0;
    this.preRoll = []; this.buffer = []; this.lastVoice = 0; this.startedAt = 0;
  }

  threshold(extra = 1) { return Math.max(this.floor * this.sensitivity * extra, 0.012); }

  observe(rms, ms = 20) { // returns true while still calibrating
    this.acc += rms * ms; this.accMs += ms; this.elapsed += ms;
    if (this.accMs >= 100) {
      this.blocks.push(this.acc / this.accMs);
      this.acc = 0; this.accMs = 0;
      while (this.blocks.length * 100 > this.windowMs) this.blocks.shift();
      this.floor = Math.max(0.002, Math.min(...this.blocks));
    }
    return this.elapsed < this.calibrationMs;
  }

  push(pcm, rms, now = performance.now(), extra = 1) {
    const ms = (pcm.length / 16000) * 1000;
    if (this.observe(rms, ms) && !this.speaking) return;
    const voiced = rms > this.threshold(extra);
    if (!this.speaking) {
      this.preRoll.push(pcm);
      while (this.preRoll.length * ms > this.preRollMs) this.preRoll.shift();
      this.voicedMs = voiced ? this.voicedMs + ms : Math.max(0, this.voicedMs - ms);
      if (this.voicedMs >= this.minSpeechMs) {
        this.speaking = true; this.startedAt = now; this.lastVoice = now;
        this.buffer = this.preRoll.slice(); this.preRoll = [];
        this.onStart && this.onStart(now);
      }
      return;
    }
    this.buffer.push(pcm);
    if (voiced) this.lastVoice = now;
    const silent = now - this.lastVoice;
    if (silent >= this.silenceMs || now - this.startedAt >= this.maxMs) {
      this.speaking = false; this.voicedMs = 0;
      const total = this.buffer.reduce((n, b) => n + b.length, 0);
      const out = new Int16Array(total);
      let offset = 0;
      for (const b of this.buffer) { out.set(b, offset); offset += b.length; }
      this.buffer = [];
      this.onEnd && this.onEnd(out, { endDetectMs: silent, durationMs: now - this.startedAt });
    }
  }

  reset() { this.speaking = false; this.voicedMs = 0; this.buffer = []; this.preRoll = []; }
}

export function pcmToWav(pcm, rate = 16000) {
  const buffer = new ArrayBuffer(44 + pcm.length * 2);
  const view = new DataView(buffer);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) view.setUint8(o + i, s.charCodeAt(i)); };
  str(0, "RIFF"); view.setUint32(4, 36 + pcm.length * 2, true); str(8, "WAVE"); str(12, "fmt ");
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  str(36, "data"); view.setUint32(40, pcm.length * 2, true);
  new Int16Array(buffer, 44).set(pcm);
  return new Blob([buffer], { type: "audio/wav" });
}

// ------------------------------------------------------------------ speech output (sentence by sentence)
export function splitSentences(text) {
  const clean = (text || "").replace(/```[\s\S]*?```/g, " ").replace(/`([^`]*)`/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/https?:\/\/\S+/g, " ").replace(/[*_#>|⁦-⁩]+/g, " ");
  const parts = clean.split(/(?<=[.!?؟۔])\s+|\n+/).map((p) => p.replace(/[ \t]+/g, " ").trim()).filter(Boolean);
  const out = [];
  for (const part of parts) {
    if (out.length && out[out.length - 1].length < 25) out[out.length - 1] += ` ${part}`; else out.push(part);
  }
  return out;
}

export class Speaker {
  constructor({ onStart, onEnd }) {
    Object.assign(this, { onStart, onEnd });
    this.queue = []; this.speaking = false; this.generation = 0;
    this.audio = new Audio();
  }

  async setSink(sinkId) {
    if (sinkId && typeof this.audio.setSinkId === "function") {
      try { await this.audio.setSinkId(sinkId); return true; } catch (_) { return false; }
    }
    return false;
  }

  // engine: "browser" (speechSynthesis) or a server engine ("espeak", "windows_sapi")
  async say(text, { lang, engine = "browser", voice = null, rate = 1 }) {
    this.stop();
    const generation = ++this.generation;
    const sentences = splitSentences(text);
    if (!sentences.length) return { ok: false, reason: "empty" };
    const asked = performance.now();
    let first = true;
    const started = () => {
      if (first) { first = false; metric("first_audio_ms", performance.now() - asked, engine); }
      if (!this.speaking) { this.speaking = true; this.onStart && this.onStart(); }
    };
    const finished = () => { if (generation === this.generation) { this.speaking = false; this.onEnd && this.onEnd(); } };
    if (engine === "browser") {
      if (!window.speechSynthesis || !voice) return { ok: false, reason: voice ? "unsupported" : "no_voice" };
      sentences.forEach((sentence, i) => {
        const u = new SpeechSynthesisUtterance(sentence);
        u.voice = voice; u.lang = voice.lang; u.rate = rate;
        u.onstart = started;
        if (i === sentences.length - 1) { u.onend = finished; u.onerror = finished; }
        window.speechSynthesis.speak(u);
      });
      return { ok: true, online: !voice.localService, voice: voice.name };
    }
    // server engine: synthesize sentence n+1 while sentence n plays
    let next = this._fetch(sentences[0], lang, engine);
    for (let i = 0; i < sentences.length; i++) {
      const blob = await next;
      if (generation !== this.generation) return { ok: true };
      if (i + 1 < sentences.length) next = this._fetch(sentences[i + 1], lang, engine);
      if (!blob) { finished(); return { ok: false, reason: "synthesis_failed" }; }
      await this._play(blob, started, generation);
      if (generation !== this.generation) return { ok: true };
    }
    finished();
    return { ok: true, online: false, voice: engine };
  }

  async _fetch(text, lang, engine) {
    try {
      const res = await fetch("/api/voice/speak", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]').content },
        body: JSON.stringify({ text, lang, engine }),
      });
      return res.ok ? await res.blob() : null;
    } catch (_) { return null; }
  }

  _play(blob, started, generation) {
    return new Promise((resolve) => {
      const url = URL.createObjectURL(blob);
      const done = () => { URL.revokeObjectURL(url); resolve(); };
      this.audio.onplaying = started;
      this.audio.onended = done; this.audio.onerror = done; this.audio.onpause = () => { if (generation !== this.generation) done(); };
      this.audio.src = url;
      this.audio.play().catch(done);
    });
  }

  stop() {
    this.generation++;
    if (window.speechSynthesis) window.speechSynthesis.cancel();
    try { this.audio.pause(); } catch (_) { /* nothing playing */ }
    const was = this.speaking;
    this.speaking = false;
    if (was && this.onEnd) this.onEnd();
    return was;
  }
}

export class LiveAudioPlayer {
  constructor({ onStart, onEnd }) {
    Object.assign(this, { onStart, onEnd });
    this.sources = new Set();
    this.speaking = false;
    this.generation = 0;
  }

  async start() {
    if (!this.ctx) this.ctx = new AudioContext();
    await this.ctx.resume();
    this.nextTime = this.ctx.currentTime;
  }

  push(base64) {
    if (!this.ctx || !base64) return;
    const binary = atob(base64);
    if (binary.length % 2 !== 0) throw new Error("Gemini returned malformed PCM audio.");
    const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
    const pcm = new Int16Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 2);
    if (!pcm.length) return;
    const buffer = this.ctx.createBuffer(1, pcm.length, 24000);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) channel[i] = pcm[i] / 32768;
    const source = this.ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(this.ctx.destination);
    const generation = this.generation;
    const startAt = Math.max(this.ctx.currentTime + 0.02, this.nextTime);
    this.nextTime = startAt + buffer.duration;
    this.sources.add(source);
    source.onended = () => {
      this.sources.delete(source);
      if (generation === this.generation && this.speaking && this.sources.size === 0) {
        this.speaking = false;
        this.onEnd && this.onEnd();
      }
    };
    if (!this.speaking) {
      this.speaking = true;
      this.onStart && this.onStart();
    }
    source.start(startAt);
  }

  stop(notify = true) {
    this.generation++;
    for (const source of this.sources) source.stop();
    this.sources.clear();
    this.nextTime = this.ctx ? this.ctx.currentTime : 0;
    const wasSpeaking = this.speaking;
    this.speaking = false;
    if (notify && wasSpeaking && this.onEnd) this.onEnd();
  }

  async close() {
    this.stop(false);
    if (this.ctx && this.ctx.state !== "closed") await this.ctx.close();
    this.ctx = null;
  }
}

// ------------------------------------------------------------------ hands-free controller
// kinds: "conversation" (listen now), "wake" (Hey JARVIS), "phrase" (activation phrase), "any_speech" (greet on speech)
export class HandsFree {
  constructor(opts) {
    // opts: speaker, language(), deviceId(), prefs(), onCommand/onLiveCommand, onState(state, detail), onError(code, detail)
    Object.assign(this, opts);
    this.kind = null; this.phase = "off"; this.ws = null; this.followUpTimer = null;
    this.liveMode = false; this.liveReady = false; this.liveToolPending = false;
  }

  get active() { return this.phase !== "off"; }

  async start(kind) {
    this.stop();
    const config = await api("GET", "/api/voice/config");
    if (config.muted) { this.onError("microphone_muted"); return false; }
    if (!config.policy.hands_free) { this.onError("hands_free_not_allowed"); return false; }
    const prefs = this.prefs();
    if (prefs.speech_mode === "gemini_live") {
      const live = config.live_speech;
      if (!live || !live.available) {
        this.onError("gemini_live_unavailable", live && live.reason);
        return false;
      }
      return this._startLive();
    }
    if (kind === "wake" && !config.policy.wake_word) { this.onError("wake_word_not_allowed"); return false; }
    if (kind === "wake" && !config.wake_word.available) { this.onError("wake_word_unavailable", config.wake_word.reason); return false; }
    const whisper = (config.engines || []).find((e) => e.name === "local_whisper");
    this.localEngine = () => Boolean(whisper && whisper.available);
    if (!this.localEngine()) { this.onError("hands_free_needs_local_engine", whisper && whisper.reason); return false; }
    this.kind = kind;
    this.vad = new Vad({
      sensitivity: prefs.vad_sensitivity || 2.5, silenceMs: prefs.vad_silence_ms || 900,
      onStart: (at) => this._speechStart(at), onEnd: (pcm, info) => this._speechEnd(pcm, info),
    });
    this.capture = new Capture({ deviceId: this.deviceId(), onFrame: (pcm, rms) => this._frame(pcm, rms), onLost: () => this._lost() });
    try { await this.capture.start(); } catch (err) { this.onError(err.name === "NotAllowedError" ? "denied" : "capture_failed", err.message); return false; }
    if (this.capture.fellBack) this.onState("device_fallback", this.capture.label);
    if (kind === "wake") await this._openWake();
    this._setPhase(kind === "conversation" ? "listening" : "waiting");
    if (kind === "conversation") this._followUp(30000);
    this.muteTimer = setInterval(async () => {
      try { if ((await api("GET", "/api/voice/config")).muted) { this.stop(); this.onError("microphone_muted"); } } catch (_) { /* offline */ }
    }, 5000);
    return true;
  }

  async _startLive() {
    this.kind = "conversation";
    this.liveMode = true;
    this.liveReady = false;
    this.liveToolPending = false;
    this.liveInput = "";
    this.liveOutput = "";
    this.livePlayer = new LiveAudioPlayer({
      onStart: () => { if (this.active) this._setPhase("speaking"); },
      onEnd: () => { if (this.active) this._setPhase("listening"); },
    });
    this.capture = new Capture({
      deviceId: this.deviceId(),
      onFrame: (pcm) => this._sendLiveAudio(pcm),
      onLost: () => this._lost(),
    });
    try {
      await this.livePlayer.start();
      await this.capture.start();
      if (this.capture.fellBack) this.onState("device_fallback", this.capture.label);
      this._setPhase("live_connecting");
      await this._openLive();
    } catch (err) {
      const code = err.code || "gemini_live_failed";
      const detail = err.detail || err.message;
      this.stop();
      this.onError(code, detail);
      return false;
    }
    this.liveDeadline = setTimeout(() => {
      if (this.active) { this.stop(); this.onError("gemini_live_timeout"); }
    }, 9 * 60 * 1000);
    this.muteTimer = setInterval(async () => {
      try { if ((await api("GET", "/api/voice/config")).muted) { this.stop(); this.onError("microphone_muted"); } }
      catch (_) { /* offline */ }
    }, 5000);
    return true;
  }

  async _openLive() {
    const issued = await api("POST", "/api/voice/live-token", {});
    const ws = new WebSocket(`${issued.endpoint}?access_token=${encodeURIComponent(issued.token)}`);
    this.ws = ws;
    return new Promise((resolve, reject) => {
      let settled = false;
      const timeout = setTimeout(() => fail(new Error("Timed out connecting to Gemini Live.")), 15000);
      const fail = (error) => {
        if (settled) return;
        settled = true;
        clearTimeout(timeout);
        reject(error);
      };
      ws.onopen = () => ws.send(JSON.stringify({ setup: issued.setup }));
      ws.onmessage = async (event) => {
        try {
          const raw = typeof event.data === "string" ? event.data : await event.data.text();
          const message = JSON.parse(raw);
          if (message.error) {
            const error = new Error(message.error.message || "Gemini Live rejected the session.");
            error.code = "gemini_live_failed";
            fail(error);
            return;
          }
          if (message.setupComplete) {
            settled = true;
            clearTimeout(timeout);
            this.liveReady = true;
            this._setPhase("listening");
            resolve();
            return;
          }
          await this._liveMessage(message);
        } catch (error) {
          if (!settled) fail(error);
          else {
            this.stop();
            this.onError("gemini_live_failed", error.message);
          }
        }
      };
      ws.onerror = () => {
        const error = new Error("The Gemini Live WebSocket could not connect.");
        if (!settled) fail(error);
        else { this.stop(); this.onError("gemini_live_disconnected"); }
      };
      ws.onclose = (event) => {
        if (this.ws !== ws) return;
        this.ws = null;
        this.liveReady = false;
        if (!settled) fail(new Error(event.reason || "Gemini Live closed before setup completed."));
        else if (this.active) {
          this.stop();
          this.onError("gemini_live_disconnected", event.reason);
        }
      };
    });
  }

  _sendLiveAudio(pcm) {
    if (this.liveToolPending || !this.liveReady || !this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    const bytes = new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength);
    const binary = String.fromCharCode(...bytes);
    this.ws.send(JSON.stringify({
      realtimeInput: { audio: { data: btoa(binary), mimeType: "audio/pcm;rate=16000" } },
    }));
  }

  async _liveMessage(message) {
    if (message.goAway) {
      this.stop();
      this.onError("gemini_live_timeout");
      return;
    }
    const server = message.serverContent;
    if (server) {
      if (server.interrupted) this.livePlayer.stop();
      if (server.inputTranscription && server.inputTranscription.text) {
        this.liveInput += server.inputTranscription.text;
        if (server.inputTranscription.finished) this._publishLive("user");
      }
      if (server.outputTranscription && server.outputTranscription.text) {
        this.liveOutput += server.outputTranscription.text;
      }
      for (const part of (server.modelTurn && server.modelTurn.parts) || []) {
        const audio = part.inlineData;
        if (audio && audio.data && (!audio.mimeType || audio.mimeType.startsWith("audio/pcm"))) {
          this.livePlayer.push(audio.data);
        }
      }
      if (server.turnComplete) {
        this._publishLive("user");
        this._publishLive("assistant");
        if (!this.livePlayer.speaking && this.active) this._setPhase("listening");
      }
    }
    if (message.toolCall) await this._handleLiveToolCall(message.toolCall);
  }

  async _handleLiveToolCall(toolCall) {
    const calls = Array.isArray(toolCall.functionCalls) ? toolCall.functionCalls : [];
    if (!calls.length) {
      this.onError("gemini_live_tool_failed", "Gemini Live returned an empty tool call.");
      this.stop();
      return;
    }
    this._publishLive("user");
    this.liveToolPending = true;
    if (this.active) this._setPhase("thinking");
    const functionResponses = [];
    for (const call of calls) {
      let result;
      const request = call && call.args && call.args.request;
      if (!call || call.name !== "jarvis_request" || typeof request !== "string" || !request.trim()) {
        result = { status: "error", result: "JARVIS rejected an invalid or unsupported tool request." };
      } else if (typeof this.onLiveCommand !== "function") {
        result = { status: "error", result: "JARVIS tool execution is not available in this page." };
      } else {
        try {
          const outcome = await this.onLiveCommand(request.trim());
          if (!outcome || typeof outcome.reply !== "string") {
            throw new Error("JARVIS did not return a tool result.");
          }
          const awaiting = Boolean(outcome.awaiting_approval);
          result = {
            status: awaiting ? "awaiting_approval" : (outcome.error ? "error" : "ok"),
            awaiting_approval: awaiting,
            result: outcome.error
              ? `JARVIS request failed (${outcome.error.code || "error"}).`
              : outcome.reply.slice(0, 4000),
          };
        } catch (error) {
          const detail = error && error.message ? error.message : "unknown error";
          this.onError("gemini_live_tool_failed", detail);
          result = { status: "error", result: `JARVIS could not complete the request: ${detail}` };
        }
      }
      functionResponses.push({
        id: call && call.id,
        name: call && call.name,
        response: result,
      });
    }
    const ws = this.ws;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ toolResponse: { functionResponses } }));
      this.liveToolPending = false;
      if (this.active && this.liveReady) this._setPhase("listening");
    }
  }

  _publishLive(role) {
    const key = role === "user" ? "liveInput" : "liveOutput";
    const text = this[key].trim();
    this[key] = "";
    if (text && this.onLiveTranscript) this.onLiveTranscript(role, text);
  }

  stop() {
    clearInterval(this.muteTimer); clearTimeout(this.followUpTimer); clearTimeout(this.liveDeadline);
    if (this.ws) { try { this.ws.close(); } catch (_) { /* closed */ } this.ws = null; }
    if (this.capture) this.capture.stop();
    this.capture = null;
    this.liveReady = false;
    this.liveMode = false;
    this.liveToolPending = false;
    if (this.livePlayer) {
      const player = this.livePlayer;
      this.livePlayer = null;
      player.close().catch((err) => this.onError("gemini_live_audio_failed", err.message));
    }
    if (this.phase !== "off") this._setPhase("off");
  }

  _setPhase(phase, detail) { this.phase = phase; this.onState(phase, detail); }

  async _openWake() {
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/voice/wake`);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onopen = () => ws.send(JSON.stringify({ csrf: document.querySelector('meta[name="csrf-token"]').content }));
    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.error) { this.onError(msg.error, msg.detail); this.stop(); return; }
      if (msg.wake && this.phase === "waiting") { this.wakeAt = performance.now(); this._activate(); }
    };
    ws.onclose = () => { if (this.ws === ws && this.active && this.kind === "wake") setTimeout(() => this.active && this._openWake(), 2000); };
  }

  _activate() {
    this.vad.reset();
    this._setPhase("listening");
    this._followUp(8000);
  }

  _followUp(ms) {
    clearTimeout(this.followUpTimer);
    this.followUpTimer = setTimeout(() => {
      if (this.phase !== "listening") return;
      if (this.kind === "conversation") {
        // nobody spoke for a while: close the microphone instead of listening forever
        this.stop();
        this.onError("silence_timeout");
      } else {
        this._setPhase("waiting");   // back to waiting for speech or an activation phrase
      }
    }, ms);
  }

  _frame(pcm, rms) {
    if (this.phase === "off") return;
    if (this.liveMode) { this._sendLiveAudio(pcm); return; }
    if (this.phase === "waiting" && this.kind === "wake") {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send(pcm.buffer);
      this.vad.observe(rms);   // keep the background level current for the command after "Hey JARVIS"
      return;
    }
    // while JARVIS speaks, voice must be clearly louder than the echo-cancelled playback before it counts (barge-in)
    this.vad.push(pcm, rms, performance.now(), this.speaker.speaking ? 1.6 : 1);
  }

  _speechStart(at) {
    if (this.speaker.speaking) {           // barge-in: the user talks over JARVIS
      this.speaker.stop();
      metric("interrupt_ms", performance.now() - at, "barge_in");
      this.onState("interrupted");
      this._setPhase("listening");
    }
    if (this.phase === "listening") clearTimeout(this.followUpTimer);
  }

  async _speechEnd(pcm, info) {
    if (this.phase !== "listening" && !(this.phase === "waiting" && ["phrase", "any_speech"].includes(this.kind))) return;
    if (info.durationMs < 300) return; // a click or a cough
    metric("end_of_speech_ms", info.endDetectMs, "vad");
    const purpose = this.phase === "waiting" ? "wake" : "command";
    // hands-free hears everything near the microphone: recognition stays on this computer (never a cloud engine)
    const engine = "local_whisper";
    if (!this.localEngine()) { this.onError("hands_free_needs_local_engine"); return; }
    const previous = this.phase;
    this._setPhase("transcribing");
    try {
      const lang = this.language();
      const res = await api("POST", `/api/voice/transcribe?engine=${engine}&language=${lang}&purpose=${purpose}&handsfree=true`,
        undefined, { raw: pcmToWav(pcm), contentType: "audio/wav" });
      if (purpose === "wake") {
        if (this.kind === "any_speech") {
          if (!res.text || !res.text.trim()) { this._setPhase("waiting"); return; }
          this._activate();
          clearTimeout(this.followUpTimer);
          const prefs = this.prefs();
          await this.speaker.say("كيف أقدر أساعدك؟", {
            lang: "ar", engine: prefs.tts_engine || "espeak", rate: prefs.tts_rate || 1,
          });
          if (this.active && this.phase === "listening") this._followUp(30000);
          return;
        }
        if (!res.wake) { this._setPhase("waiting"); return; }
        if (!res.command) { this._activate(); return; }
        res.text = res.command;
      }
      if (!res.text || !res.text.trim()) { this._setPhase(previous); this._followUp(8000); return; }
      this._setPhase("thinking");
      await this.onCommand(res.text.trim(), { engine, language: res.language });
      if (this.active) this._setPhase("listening");
      this._followUp(this.kind === "conversation" ? 30000 : 8000);
    } catch (err) {
      this.onError(err.code || "transcription_failed", err.detail);
      if (this.active) this._setPhase(previous);
    }
  }

  async _lost() {
    // the microphone was unplugged or disabled: reconnect (falls back to the default device)
    if (this.liveMode) {
      this.stop();
      this.onState("device_lost");
      this.onError("gemini_live_disconnected");
      return;
    }
    const kind = this.kind;
    this.stop();
    this.onState("device_lost");
    setTimeout(() => this.start(kind), 1000);
  }
}
