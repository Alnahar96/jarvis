// 0.6: microphone capture in the audio thread: resample to 16 kHz mono PCM16 and measure loudness (RMS).
// Posts ~20 ms blocks to the page. Nothing is recorded or stored here.
class JarvisCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;   // e.g. 3 at 48 kHz, 2.75625 at 44.1 kHz
    this.pos = 0;                      // fractional read position for linear interpolation
    this.prev = 0;
    this.out = new Int16Array(320);    // 20 ms at 16 kHz
    this.n = 0;
    this.sum = 0; this.count = 0;
  }

  process(inputs) {
    const input = inputs[0] && inputs[0][0];
    if (!input) return true;
    for (let i = 0; i < input.length; i++) { this.sum += input[i] * input[i]; this.count++; }
    // linear-interpolation resampler (the browser's echo cancellation / noise suppression ran before this)
    while (this.pos < input.length) {
      const idx = Math.floor(this.pos);
      const frac = this.pos - idx;
      const a = idx - 1 < 0 ? this.prev : input[idx - 1];
      const b = input[idx];
      const v = a + (b - a) * frac;
      this.out[this.n++] = Math.max(-32768, Math.min(32767, Math.round(v * 32767)));
      if (this.n === this.out.length) {
        const rms = Math.sqrt(this.sum / Math.max(1, this.count));
        this.port.postMessage({ pcm: this.out.slice(0), rms });
        this.n = 0; this.sum = 0; this.count = 0;
      }
      this.pos += this.ratio;
    }
    this.pos -= input.length;
    this.prev = input[input.length - 1];
    return true;
  }
}

registerProcessor("jarvis-capture", JarvisCapture);
