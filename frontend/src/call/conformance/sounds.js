// Sounds for the tests of voice.js, made here from pulses and noise: a short
// "Stop.", a whisper, a deep voice, a knock, keys. Their levels and tones were
// fitted to recordings of twelve synthetic voices and of a real desk. The
// recordings themselves can't stand in a public repository: the licence of the
// computer's own voices doesn't allow it, and a room is somebody's room.
import { RATE } from '../voice';

const ms = (n) => Math.round((n * RATE) / 1000);

// Numbers that are the same on every run.
export function noiseFrom(seed) {
  let s = seed;
  return () => {
    s = (s * 16807) % 2147483647;
    return (s / 2147483647 - 0.5) * 2;
  };
}

// A resonance: what the mouth, or a table top, makes of a sound.
function resonance(frequency, width) {
  const r = Math.exp((-Math.PI * width) / RATE);
  const a = 2 * r * Math.cos((2 * Math.PI * frequency) / RATE);
  let y1 = 0;
  let y2 = 0;
  return (x) => {
    const y = (1 - r) * x + a * y1 - r * r * y2;
    y2 = y1;
    y1 = y;
    return y;
  };
}
const mouth = (formants) => {
  const each = formants.map(([frequency, width]) => resonance(frequency, width));
  return (x) => each.reduce((sum, one) => sum + one(x), 0);
};
const VOWEL = [[620, 90], [1100, 110], [2500, 170]];

// *length* ms as loud as *size* (0 to 1) says for each moment (0 to 1).
function made(length, size, next) {
  const out = new Float32Array(ms(length));
  let most = 0;
  for (let i = 0; i < out.length; i += 1) { out[i] = next(i); most = Math.max(most, Math.abs(out[i])); }
  return out.map((x, i) => (x / (most || 1)) * size(i / out.length));
}

// A voice: a pulse *pitch* times a second. From *rough* ms on the pulses come
// irregularly, as at the end of a short word.
export function voiced(length, pitch, { size = () => 1, rough = Infinity, seed = 5 } = {}) {
  const shape = mouth(VOWEL);
  const random = noiseFrom(seed);
  let left = 0;
  return made(length, size, (i) => {
    left -= 1;
    let pulse = 0;
    if (left <= 0) {
      pulse = 1;
      left = (RATE / pitch) * (i > ms(rough) ? 1 + 0.55 * random() : 1);
    }
    return shape(pulse + 0.004 * random());
  });
}

// Breath: the same mouth without a voice; *hiss*: an "s".
export function breathed(length, { size = () => 1, hiss = false, seed = 9 } = {}) {
  const shape = mouth(hiss ? [[3600, 700], [6500, 1500]] : VOWEL.map(([f, w]) => [f, w * 3]));
  const random = noiseFrom(seed);
  return made(length, size, () => shape(random()));
}

export const silent = (length) => new Float32Array(ms(length));

// One after the other.
export function joined(...pieces) {
  const out = new Float32Array(pieces.reduce((sum, piece) => sum + piece.length, 0));
  let at = 0;
  pieces.forEach((piece) => { out.set(piece, at); at += piece.length; });
  return out;
}

const db = (x) => 10 ** (x / 20);
const quieter = (piece, by) => piece.map((x) => x * db(-by));
const fading = (t) => Math.min(1, 12 * t) * (1 - 0.5 * t);
// Syllables: louder and quieter some four times a second.
const syllables = (count, least = 0.12) => (t) => least
  + (1 - least) * Math.sin(Math.PI * count * t) ** 2;

export const stop = () => joined(
  quieter(breathed(100, { hiss: true }), 14), silent(40),
  voiced(190, 118, { size: fading, rough: 62 }), silent(50), quieter(breathed(30), 26),
);
export const whisper = () => joined(
  breathed(620, { size: syllables(3) }), silent(420), breathed(1500, { size: syllables(6), seed: 21 }),
);
export const deepVoice = () => joined(
  voiced(1700, 66, { size: syllables(7, 0.2) }), silent(260),
  voiced(1100, 60, { size: syllables(4, 0.2), seed: 8 }),
);
// A knock on the desk: the blow, and the table top that rings after it, 15 dB
// lower at first and then 5 dB less every 20 ms.
export const knock = (seed = 3) => {
  const blow = breathed(45, { size: (t) => (1 - t) ** 2, seed });
  const ring = Float32Array.from({ length: ms(200) }, (_, i) => Math.min(1, i / ms(4))
    * db(-15 - (250 * i) / RATE) * Math.sin((2 * Math.PI * 240 * i) / RATE));
  return joined(blow.map((x, i) => x + (i < ring.length ? ring[i] : 0)), ring.slice(blow.length));
};
export const keys = (count = 24) => joined(...Array.from({ length: count }, (_, i) => joined(
  breathed(18, { size: (t) => 1 - t, hiss: i % 2 === 0, seed: i + 2 }), silent(90 + (i * 37) % 80),
)));

// In a room: *peak* dB at its loudest, with the room's own noise at *room* dB
// before, during and after it. 16-bit samples, as the microphone gives them.
export function inRoom(sound, { peak = -20, room = -75, before = 1500, after = 1200 } = {}) {
  const random = noiseFrom(77);
  const all = joined(silent(before), sound, silent(after));
  const most = sound.reduce((a, x) => Math.max(a, Math.abs(x)), 0);
  return Int16Array.from(all, (x) => Math.round(
    32767 * ((x / most) * db(peak) + random() * db(room) * 1.7)));
}
