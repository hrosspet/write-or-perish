/* The microphone of a live call (src/call/microphone.js), in the browser's
 * audio thread: the device's sound (48 kHz, 44.1 kHz, 16 kHz on some
 * headsets) as 24 kHz, 16 bit, mono, in frames of 20 ms. Nothing is decided
 * here; src/call/voice.js decides what is speech. Plain JavaScript: this
 * file is loaded as it is and not built. */
/* global AudioWorkletProcessor, registerProcessor, sampleRate */

const OUT_RATE = 24000;
const FRAME = 480;
const HALF = 16; // the filter's reach, in samples of the slower rate
const STEPS = 64; // places between two samples

class CallMicrophone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / OUT_RATE;
    // Below the slower rate's limit, so that nothing folds back.
    const slower = Math.max(1, this.step);
    this.reach = Math.ceil(HALF * slower);
    this.table = [];
    for (let s = 0; s <= STEPS; s += 1) {
      const taps = new Float32Array(2 * this.reach);
      let sum = 0;
      for (let i = 0; i < taps.length; i += 1) {
        const x = (i - this.reach + 1 - s / STEPS) / slower;
        const window = Math.abs(x) >= HALF ? 0 : 0.5 + 0.5 * Math.cos((Math.PI * x) / HALF);
        const cut = 0.94;
        taps[i] = window * (Math.abs(x) < 1e-6 ? cut : Math.sin(Math.PI * cut * x) / (Math.PI * x));
        sum += taps[i];
      }
      for (let i = 0; i < taps.length; i += 1) taps[i] /= sum;
      this.table.push(taps);
    }
    this.sound = new Float32Array(2 * this.reach);
    this.at = this.reach - 1; // the next sample's place in this.sound
    this.frame = new Int16Array(FRAME);
    this.filled = 0;
  }

  process(inputs) {
    const channels = inputs[0];
    const length = channels && channels.length ? channels[0].length : 128;
    const next = new Float32Array(this.sound.length + length);
    next.set(this.sound);
    if (channels && channels.length) {
      for (let c = 0; c < channels.length; c += 1) {
        const from = this.sound.length;
        for (let i = 0; i < length; i += 1) next[from + i] += channels[c][i] / channels.length;
      }
    }
    while (Math.floor(this.at) + this.reach < next.length) {
      const whole = Math.floor(this.at);
      const taps = this.table[Math.round((this.at - whole) * STEPS)];
      const from = whole - this.reach + 1;
      let sum = 0;
      for (let i = 0; i < taps.length; i += 1) sum += next[from + i] * taps[i];
      this.frame[this.filled] = Math.max(-32768, Math.min(32767, Math.round(sum * 32767)));
      this.filled += 1;
      if (this.filled === FRAME) {
        this.port.postMessage(this.frame, [this.frame.buffer]);
        this.frame = new Int16Array(FRAME);
        this.filled = 0;
      }
      this.at += this.step;
    }
    const drop = Math.max(0, Math.floor(this.at) - this.reach + 1);
    this.sound = next.slice(drop);
    this.at -= drop;
    return true;
  }
}

registerProcessor('call-microphone', CallMicrophone);
