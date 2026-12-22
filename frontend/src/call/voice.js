// Whether the person is speaking, from the microphone's sound alone:
// numbers in, answers out, no browser. The level of each 20 ms frame (in
// the band of a voice) is compared with the room's own level, which is
// learned all the time: a fan or a street raises it, quiet speech in a
// quiet room still stands out from it.

export const RATE = 24000;
export const FRAME_MS = 20;
export const FRAME = (RATE * FRAME_MS) / 1000;

// INTRODUCED HEURISTICS (tried on recorded and made sounds, not yet with
// people in their rooms). Levels in dB.
export const VOICE = {
  ABOVE_ROOM: 9, // a voice begins this far above the room
  STILL_ABOVE: 5, // and lasts while it is this far above it
  RISE: 6, // it rises this much within RISE_MS; a car coming near doesn't
  RISE_MS: 300,
  FAINTEST: -62, // below this nothing counts
  BEGIN_FRAMES: 4, // of the last five
  END_MS: 200, // quiet this long: it has ended
  // Loore's own voice reaches the microphone in spite of the echo
  // cancellation: while it speaks the person has to be louder.
  OVER_LOORE: 6,
  OVER_LOORE_STEP: 5, // more, each time its voice was taken for theirs
  OVER_LOORE_MOST: 21,
  // A level that stays the same is a machine, not a voice.
  STEADY_MS: 1200,
  STEADY: 4,
  WINDOW_MS: 3000,
  LEARN_UP: 12, // per second
};

// The lowest of a noise lies a little below its middle.
const LOWEST = 2;

const frames = (ms) => Math.round(ms / FRAME_MS);

// A second-order filter (RBJ's formulas), Q 0.707.
function filter(kind, frequency) {
  const w = (2 * Math.PI * frequency) / RATE;
  const alpha = Math.sin(w) / (2 * Math.SQRT1_2);
  const cos = Math.cos(w);
  const a0 = 1 + alpha;
  const edge = kind === 'above' ? (1 + cos) / 2 : (1 - cos) / 2;
  const middle = kind === 'above' ? -(1 + cos) : 1 - cos;
  let x1 = 0; let x2 = 0; let y1 = 0; let y2 = 0;
  return (x) => {
    const y = (edge * x + middle * x1 + edge * x2 + 2 * cos * y1 - (1 - alpha) * y2) / a0;
    x2 = x1; x1 = x; y2 = y1; y1 = y;
    return y;
  };
}

// The level of a frame of 16-bit samples between 200 and 3800 Hz, in dB
// of full scale (0 = as loud as it gets, silence about -90).
export function createLevelMeter() {
  const above = filter('above', 200);
  const below = filter('below', 3800);
  return (samples) => {
    let sum = 0;
    for (let i = 0; i < samples.length; i += 1) {
      const y = below(above(samples[i] / 32768));
      sum += y * y;
    }
    return 10 * Math.log10(sum / Math.max(1, samples.length) + 1e-9);
  };
}

export function createVoiceDetector() {
  let room = null;
  let recent = []; // the levels of the last WINDOW_MS, smoothed
  let raw = [];
  let above = [];
  let voice = false;
  let quiet = 0;
  let loore = false;
  let extra = 0;

  const last = (ms) => recent.slice(-frames(ms));

  const learn = (level) => {
    if (room === null) {
      room = Math.min(-45, Math.max(-75, level));
      return;
    }
    const lowest = Math.min(...recent);
    const goal = lowest + LOWEST;
    if (goal < room) room += (goal - room) * 0.2;
    else room += Math.min(goal - room, (VOICE.LEARN_UP * FRAME_MS) / 1000);
  };

  // The same level for more than a second, well above the room.
  const isSteady = () => {
    const levels = last(VOICE.STEADY_MS);
    return levels.length === frames(VOICE.STEADY_MS)
      && Math.max(...levels) - Math.min(...levels) < VOICE.STEADY;
  };

  return {
    // One frame's level. Answers null, or that the voice began or ended
    // and how long ago ({voice, since}).
    push(level) {
      raw = [...raw, level].slice(-3);
      const smooth = raw.reduce((a, b) => a + b, 0) / raw.length;
      recent.push(smooth);
      if (recent.length > frames(VOICE.WINDOW_MS)) recent.shift();
      learn(smooth);
      const more = loore ? VOICE.OVER_LOORE + extra : 0;

      if (!voice) {
        const risen = smooth - Math.min(...last(VOICE.RISE_MS)) >= VOICE.RISE;
        const loud = smooth > room + VOICE.ABOVE_ROOM + more && smooth > VOICE.FAINTEST;
        above = [...above, loud && (risen || above.some(Boolean))].slice(-5);
        if (above.filter(Boolean).length < VOICE.BEGIN_FRAMES) return null;
        voice = true;
        quiet = 0;
        return { voice, since: (VOICE.BEGIN_FRAMES + 1) * FRAME_MS };
      }

      if (isSteady()) {
        room = smooth;
        voice = false;
        above = [];
        return { voice, since: VOICE.STEADY_MS };
      }
      quiet = smooth < room + VOICE.STILL_ABOVE + more ? quiet + 1 : 0;
      if (quiet < frames(VOICE.END_MS)) return null;
      voice = false;
      above = [];
      return { voice, since: VOICE.END_MS };
    },
    // Loore's voice is heard in the room now.
    loore(on) { loore = !!on; },
    lessSensitive() {
      extra = Math.min(VOICE.OVER_LOORE_MOST, extra + VOICE.OVER_LOORE_STEP);
    },
    asSensitive() { extra = 0; },
    // Muted: what comes after has nothing to do with what was before. The
    // room stays as it was learned, and it counts as quiet until now: a voice
    // that is there at once has risen from it, not from the words before.
    reset() {
      voice = false; above = []; raw = []; quiet = 0;
      recent = room === null ? [] : [room - LOWEST];
    },
    get voice() { return voice; },
    // For how long it has been quiet though the voice has not ended yet.
    get dip() { return voice ? quiet * FRAME_MS : 0; },
    get room() { return room; },
  };
}

// Which frames are sent: from 0.4 s before the voice until 0.5 s after it,
// or until the segment is closed. No silence is sent, and no frame twice.
export function createGate({ before = 400, after = 300 } = {}) {
  let kept = [];
  let left = 0;
  return {
    // *after* counts from the detector's "ended", 200 ms after the voice.
    push(frame, voice) {
      if (voice) {
        const all = [...kept, frame];
        kept = [];
        left = frames(after);
        return all;
      }
      if (left > 0) {
        left -= 1;
        return [frame];
      }
      kept.push(frame);
      if (kept.length > frames(before)) kept.shift();
      return [];
    },
    close() { left = 0; },
    reset() { left = 0; kept = []; },
  };
}
