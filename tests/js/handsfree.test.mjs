// 0.6: unit tests for the browser voice logic (VAD, end of speech, pre-roll, barge-in, sentence splitting).
// Run by tests/test_v6_handsfree_js.py with Node (node --test); browser APIs are stubbed.
import test from "node:test";
import assert from "node:assert/strict";

globalThis.performance = globalThis.performance || { now: () => Date.now() };
const posted = [];
globalThis.document = { querySelector: () => ({ content: "csrf" }) };
globalThis.fetch = async (url, init) => { posted.push([url, init && init.body]); return { ok: true, status: 200, json: async () => ({}), headers: new Map() }; };
globalThis.Audio = class { pause() {} play() { return Promise.resolve(); } };
globalThis.window = {};

const { Vad, splitSentences, pcmToWav, HandsFree, LiveAudioPlayer } = await import("../../app/static/handsfree.js");

const frame = (n = 320) => new Int16Array(n); // 20 ms at 16 kHz

function feed(vad, ms, rms, t0) {
  let t = t0;
  for (let i = 0; i < ms / 20; i++) { vad.push(frame(), rms, t); t += 20; }
  return t;
}

test("VAD: speech after silence starts, silence ends it with the configured delay", () => {
  const events = [];
  const vad = new Vad({ silenceMs: 900, onStart: (t) => events.push(["start", t]), onEnd: (pcm, info) => events.push(["end", pcm.length, info]) });
  let t = feed(vad, 1000, 0.001, 0);          // background
  assert.equal(events.length, 0);
  t = feed(vad, 600, 0.2, t);                 // speech
  assert.equal(events[0][0], "start");
  t = feed(vad, 800, 0.001, t);               // pause shorter than 900 ms: still one utterance
  assert.equal(events.length, 1);
  t = feed(vad, 200, 0.001, t);
  assert.equal(events[1][0], "end");
  assert.ok(events[1][2].endDetectMs >= 900 && events[1][2].endDetectMs < 960);
  // pre-roll: the utterance includes ~300 ms before speech was confirmed, plus speech and trailing silence
  const seconds = events[1][1] / 16000;
  assert.ok(seconds > 1.6 && seconds < 2.0, `utterance ${seconds}s`);
});

test("VAD: calibration ignores a user who is already talking when the microphone opens", () => {
  const vad = new Vad({});
  let t = 0;
  for (let i = 0; i < 25; i++) { vad.push(frame(), i < 10 ? 0.005 : 0.3, t); t += 20; }  // 200 ms quiet, then speech
  assert.ok(vad.floor < 0.01, `floor ${vad.floor}`);
});

test("VAD: a fan switched on later is absorbed instead of starting an endless utterance", () => {
  const events = [];
  const vad = new Vad({ onStart: () => events.push("start"), onEnd: () => events.push("end") });
  let t = feed(vad, 1000, 0.003, 0);
  t = feed(vad, 20000, 0.02, t);  // fan: above the quiet-room threshold
  // the switch-on may look like speech once, but it must end within the 5 s window + silence time
  assert.deepEqual(events, ["start", "end"]);
  const before = events.length;
  feed(vad, 5000, 0.02, t);
  assert.equal(events.length, before, "steady fan noise keeps triggering");
});

test("VAD: a single click is not speech; the noise floor adapts to a louder room", () => {
  const events = [];
  const vad = new Vad({ onStart: () => events.push("start"), onEnd: () => events.push("end") });
  let t = feed(vad, 2000, 0.03, 0);           // noisy room (fan)
  assert.equal(events.length, 0, "steady noise must not count as speech");
  t = feed(vad, 40, 0.5, t);                  // a click: shorter than minSpeechMs
  t = feed(vad, 400, 0.03, t);
  assert.equal(events.length, 0);
  feed(vad, 400, 0.3, t);                     // real speech, clearly above the adapted floor
  assert.deepEqual(events, ["start"]);
});

test("VAD: the extra factor during playback needs clearly louder speech (echo resistance)", () => {
  const events = [];
  const vad = new Vad({ onStart: () => events.push("start") });
  let t = feed(vad, 1000, 0.01, 0);
  for (let i = 0; i < 30; i++) { vad.push(frame(), 0.03, t, 1.6); t += 20; } // residual echo
  assert.equal(events.length, 0);
  for (let i = 0; i < 30; i++) { vad.push(frame(), 0.3, t, 1.6); t += 20; }
  assert.deepEqual(events, ["start"]);
});

test("sentences: split on . ! ? ؟ and newlines, merge short fragments, drop code and links", () => {
  assert.deepEqual(splitSentences("Hello. This is JARVIS speaking now! Is it 5 o'clock? Yes."),
    ["Hello. This is JARVIS speaking now!", "Is it 5 o'clock? Yes."]);
  assert.deepEqual(splitSentences("مرحبا بك في جارفيس اليوم؟ كيف يمكنني مساعدتك الآن"),
    ["مرحبا بك في جارفيس اليوم؟", "كيف يمكنني مساعدتك الآن"]);
  assert.deepEqual(splitSentences("See ```rm -rf /``` and https://x.example/a [docs](http://y)"), ["See and docs"]);
  assert.deepEqual(splitSentences(""), []);
});

test("WAV: 16 kHz mono PCM16 header", async () => {
  const blob = pcmToWav(new Int16Array(16000));
  const view = new DataView(await blob.arrayBuffer());
  assert.equal(view.getUint32(24, true), 16000);
  assert.equal(view.getUint16(22, true), 1);
  assert.equal(view.getUint32(40, true), 32000);
});

test("barge-in: speech while JARVIS talks stops the output at once and is measured", () => {
  posted.length = 0;
  const states = [];
  let stopped = 0;
  const speaker = { speaking: true, stop() { stopped++; this.speaking = false; return true; } };
  const hf = new HandsFree({ speaker, onState: (s) => states.push(s), onError: () => {} });
  hf.phase = "listening"; hf.kind = "conversation";
  hf._speechStart(performance.now() - 120);
  assert.equal(stopped, 1);
  assert.ok(states.includes("interrupted"));
  assert.equal(hf.phase, "listening");
  const metric = posted.find(([url]) => url === "/api/voice/metrics");
  assert.ok(metric && JSON.parse(metric[1]).kind === "interrupt_ms");
  assert.ok(JSON.parse(metric[1]).value >= 100);
});

test("hands-free: no speech is processed while waiting for the wake word (audio goes only to the detector)", () => {
  const sent = [];
  const hf = new HandsFree({ speaker: { speaking: false }, onState: () => {}, onError: () => {} });
  hf.phase = "waiting"; hf.kind = "wake";
  globalThis.WebSocket = { OPEN: 1 };
  hf.ws = { readyState: 1, send: (b) => sent.push(b.byteLength) };
  let vadCalls = 0;
  hf.vad = { push: () => vadCalls++, observe: () => {} };
  hf._frame(frame(), 0.5);
  assert.deepEqual(sent, [640]);
  assert.equal(vadCalls, 0);
  hf.phase = "off";
  hf._frame(frame(), 0.5);
  assert.equal(sent.length, 1, "nothing is sent once hands-free is off");
});

test("hands-free: speech while waiting in any-speech mode reaches local VAD", () => {
  const frames = [];
  const hf = new HandsFree({ speaker: { speaking: false }, onState: () => {}, onError: () => {} });
  hf.phase = "waiting"; hf.kind = "any_speech";
  hf.vad = { push: (...args) => frames.push(args) };
  hf._frame(frame(), 0.2);
  assert.equal(frames.length, 1);
});

test("VAD on real speech levels (eSpeak, long sentences): one utterance each, not cut, ends after the pause",
  { skip: !process.env.JARVIS_SPEECH_RMS && "no speech fixture (run through pytest)" }, async () => {
    const { readFile } = await import("node:fs/promises");
    const fixture = JSON.parse(await readFile(process.env.JARVIS_SPEECH_RMS, "utf8"));
    for (const [name, sample] of Object.entries(fixture)) {
      const events = [];
      const vad = new Vad({ onStart: (t) => events.push(["start", t]), onEnd: (pcm, info) => events.push(["end", info]) });
      let t = 0;
      const frames = [...Array(50).fill(0.0005), ...sample.rms, ...Array(75).fill(0.0005)]; // 1 s, speech, 1.5 s
      for (const rms of frames) { vad.push(frame(), rms, t); t += 20; }
      assert.equal(events.length, 2, `${name}: ${JSON.stringify(events)}`);
      const speechMs = sample.rms.length * 20;
      assert.ok(Math.abs(events[1][1].durationMs - speechMs) < 1200, `${name}: ${events[1][1].durationMs} vs ${speechMs}`);
    }
  });

test("hands-free: 'listen right away' closes the microphone after 30 s without speech; wake modes go back to waiting",
  (t) => {
    t.mock.timers.enable({ apis: ["setTimeout"] });
    const errors = [];
    const states = [];
    const hf = new HandsFree({ speaker: { speaking: false }, onState: (s) => states.push(s), onError: (c) => errors.push(c) });
    hf.kind = "conversation"; hf.phase = "listening";
    hf._followUp(30000);
    t.mock.timers.tick(29000);
    assert.equal(hf.phase, "listening");
    t.mock.timers.tick(1000);
    assert.equal(hf.phase, "off");
    assert.deepEqual(errors, ["silence_timeout"]);

    const hw = new HandsFree({ speaker: { speaking: false }, onState: () => {}, onError: (c) => errors.push(c) });
    hw.kind = "wake"; hw.phase = "listening";
    hw._followUp(8000);
    t.mock.timers.tick(8000);
    assert.equal(hw.phase, "waiting");
    assert.equal(errors.length, 1, "wake mode keeps listening for the name, it does not stop");
  });

test("hands-free: any recognized speech gets an Arabic greeting, then listens for a request", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const previousFetch = globalThis.fetch;
  const speeches = [];
  globalThis.fetch = async (url) => ({
    ok: true, status: 200,
    json: async () => url.startsWith("/api/voice/transcribe") ? { text: "مرحبا", wake: false } : {},
    headers: new Map(),
  });
  t.after(() => { globalThis.fetch = previousFetch; });
  const hf = new HandsFree({
    speaker: { speaking: false, say: async (...args) => speeches.push(args) },
    language: () => "ar",
    prefs: () => ({ tts_engine: "espeak", tts_rate: 1 }),
    onState: () => {},
    onError: (code) => assert.fail(code),
  });
  hf.localEngine = () => true;
  hf.vad = { reset() {} };
  hf.kind = "any_speech"; hf.phase = "waiting";

  await hf._speechEnd(new Int16Array(4800), { durationMs: 500, endDetectMs: 900 });

  assert.equal(speeches.length, 1);
  assert.equal(speeches[0][0], "كيف أقدر أساعدك؟");
  assert.deepEqual(speeches[0][1], { lang: "ar", engine: "espeak", rate: 1 });
  assert.equal(hf.phase, "listening");
  t.mock.timers.tick(29999);
  assert.equal(hf.phase, "listening");
  t.mock.timers.tick(1);
  assert.equal(hf.phase, "waiting");
  hf.stop();
});

test("Gemini Live sends PCM16 at 16 kHz and displays completed transcripts without local transcription", () => {
  const sent = [];
  const transcripts = [];
  const hf = new HandsFree({
    speaker: { speaking: false },
    onLiveTranscript: (...args) => transcripts.push(args),
    onState: () => {},
    onError: () => {},
  });
  hf.phase = "listening";
  hf.liveMode = true;
  hf.liveReady = true;
  globalThis.WebSocket = { OPEN: 1 };
  hf.ws = { readyState: 1, send: (message) => sent.push(JSON.parse(message)) };
  const pcm = new Int16Array([1, -2, 300]);
  hf._frame(pcm, 0.1);
  assert.equal(sent[0].realtimeInput.audio.mimeType, "audio/pcm;rate=16000");
  assert.deepEqual([...Buffer.from(sent[0].realtimeInput.audio.data, "base64")],
    [...new Uint8Array(pcm.buffer)]);

  hf.livePlayer = { speaking: false, push: (audio) => assert.equal(audio, "cGNh"), stop() {} };
  hf._liveMessage({ serverContent: {
    inputTranscription: { text: "مرحبا" },
    outputTranscription: { text: "أهلًا بك" },
    modelTurn: { parts: [{ inlineData: { mimeType: "audio/pcm;rate=24000", data: "cGNh" } }] },
    turnComplete: true,
  } });
  assert.deepEqual(transcripts, [["user", "مرحبا"], ["assistant", "أهلًا بك"]]);
});

test("Gemini Live forwards only JARVIS requests and returns the normal approval status", async () => {
  const sent = [];
  const requests = [];
  const hf = new HandsFree({
    speaker: { speaking: false },
    onLiveCommand: async (request) => {
      requests.push(request);
      return { reply: "Please approve this action in JARVIS.", awaiting_approval: true };
    },
    onState: () => {},
    onError: (code) => assert.fail(code),
  });
  hf.phase = "listening";
  hf.liveMode = true;
  hf.liveReady = true;
  globalThis.WebSocket = { OPEN: 1 };
  hf.ws = { readyState: 1, send: (message) => sent.push(JSON.parse(message)) };

  await hf._handleLiveToolCall({ functionCalls: [{
    id: "call_1", name: "jarvis_request", args: { request: "Open Calculator" },
  }] });

  assert.deepEqual(requests, ["Open Calculator"]);
  assert.equal(sent[0].toolResponse.functionResponses[0].id, "call_1");
  assert.equal(sent[0].toolResponse.functionResponses[0].response.awaiting_approval, true);
  assert.equal(sent[0].toolResponse.functionResponses[0].response.status, "awaiting_approval");
  assert.equal(hf.liveToolPending, false);
});

test("Gemini Live never dispatches an unknown function name", async () => {
  let dispatched = false;
  const sent = [];
  const hf = new HandsFree({
    speaker: { speaking: false },
    onLiveCommand: async () => { dispatched = true; return { reply: "unexpected" }; },
    onState: () => {},
    onError: (code) => assert.fail(code),
  });
  hf.phase = "listening";
  hf.liveReady = true;
  globalThis.WebSocket = { OPEN: 1 };
  hf.ws = { readyState: 1, send: (message) => sent.push(JSON.parse(message)) };

  await hf._handleLiveToolCall({ functionCalls: [{
    id: "call_2", name: "delete_everything", args: { request: "delete everything" },
  }] });

  assert.equal(dispatched, false);
  assert.equal(sent[0].toolResponse.functionResponses[0].response.status, "error");
});

test("Gemini Live audio playback decodes 24 kHz PCM and can stop queued chunks", async (t) => {
  const previous = globalThis.AudioContext;
  const contexts = [];
  globalThis.AudioContext = class {
    constructor() {
      this.currentTime = 0;
      this.state = "running";
      this.destination = {};
      contexts.push(this);
    }
    async resume() {}
    async close() { this.state = "closed"; }
    createBuffer(channels, length, sampleRate) {
      const data = new Float32Array(length);
      return { duration: length / sampleRate, sampleRate, getChannelData: () => data };
    }
    createBufferSource() {
      return { connect() {}, start(at) { this.startedAt = at; }, stop() { if (this.onended) this.onended(); } };
    }
  };
  t.after(() => { globalThis.AudioContext = previous; });

  const events = [];
  const player = new LiveAudioPlayer({ onStart: () => events.push("start"), onEnd: () => events.push("end") });
  await player.start();
  const pcm = new Int16Array([16384, -16384]);
  player.push(Buffer.from(pcm.buffer).toString("base64"));
  const context = contexts[0];
  assert.equal(contexts.length, 1);
  assert.equal(player.sources.size, 1);
  assert.equal(player.sources.values().next().value.buffer.sampleRate, 24000);
  assert.deepEqual([...player.sources.values().next().value.buffer.getChannelData()], [0.5, -0.5]);
  assert.deepEqual(events, ["start"]);
  player.stop();
  assert.deepEqual(events, ["start", "end"]);
  await player.close();
});
