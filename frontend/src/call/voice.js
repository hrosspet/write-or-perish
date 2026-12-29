// Whether the person is speaking, from the microphone's sound alone:
// numbers in, answers out, no browser. The level of each 20 ms frame (in
// the band of a voice) is compared with the room's own level, which is
// learned while Loore is silent: a fan or a street raises it, quiet speech
// in a quiet room still stands out from it. While Loore speaks it can only
// be lower than that.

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
  // While Loore speaks the person has to be louder than usual.
  OVER_LOORE: 6,
  // Loore's own voice reaches the microphone in spite of the echo
  // cancellation (measured on an iPhone 11, 29 December 2026): the microphone
  // is turned far below the quiet room meanwhile (from -75 to -96 dB), and
  // what leaks of the voice comes in bursts between (-40 to -55 over a
  // second; the person's voice -22 to -33). So what is learned of the room
  // stays as it is then, and until the microphone is itself again,
  RECOVER_MS: 500,
  // and the leak is: its loudest part, at first where the loudspeaker is
  // known to leak. More than LEAK_MOST is not believed: a person must still
  // be able to be louder.
  LEAK_AT_FIRST: -35,
  LEAK_MOST: -30,
  LEARN_LEAK: 5, // dB per second of Loore's voice, up
  FORGET_LEAK: 0.3, // and down
  OVER_LOORE_STEP: 5, // up, each time its voice was taken for theirs
  // A voice that is sure is this far above the leak for this many of the
  // frames with its tone, and lasts while it is STILL_OVER_LEAK above it.
  OVER_LEAK: 7,
  OVER_LEAK_FRAMES: 3,
  STILL_OVER_LEAK: 3,
  // A level that stays the same is a machine, not a voice.
  STEADY_MS: 1200,
  STEADY: 4,
  WINDOW_MS: 3000,
  LEARN_UP: 12, // per second
  // A voice has a tone, a key, a knock or a step has none: of the last
  // TONE_WITHIN frames this many must have had one before a voice begins.
  // Three are enough for the short vowel of "Stop.".
  TONE: 0.7,
  TONE_FRAMES: 3,
  TONE_WITHIN: 12,
  // What rings after a knock fades away, a voice's tone is its loudest part:
  // a tone counts while it is at most this far below the loudest of them.
  TONE_BELOW: 15,
  // Over Loore's voice any tone and any whisper is sent, because a word that
  // is missed there can't stop it, and an "okay" that the transcription makes
  // of a knock lets it go on. Only a voice that is sure, with this many tones
  // that count, makes it quieter, or wait.
  SURE_FRAMES: 5,
  // Without a tone for this long it has ended, however loud it is.
  TONELESS_MS: 600,
  // Somebody who whispers has no tone either: loud for this many of the last
  // WHISPER_WITHIN frames, they count all the same (over Loore's voice as one
  // that is not sure).
  WHISPER_FRAMES: 42,
  WHISPER_WITHIN: 60,
  // A whisper that is known is sent from its first sound, a few words that
  // were too short to be known included, but at most from so long ago.
  WHISPER_KEPT_MS: 4000,
};

// The lowest of a noise lies a little below its middle.
const LOWEST = 2;
// As quiet as nothing.
const NOTHING = -100;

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

// How much of a tone the sound has, from 0 to 1: how like itself it is one
// period later, for the periods of voices. Speech has 0.9 and more in its
// vowels; keys, knocks, breath and water stay below 0.6 but for moments. A
// rumble is like itself a moment later, too: only what became unlike itself
// in between has a period. Voices from 75 to 400 Hz are looked for in the last
// 40 ms, so that a short vowel is enough, deeper ones down to 45 Hz in 60 ms.
const TONE_STEP = 3; // compared at 8 kHz
const TONES = [
  { within: (2 * FRAME) / TONE_STEP, from: 20, to: 107 },
  { within: (3 * FRAME) / TONE_STEP, from: 107, to: 178 },
];
const UNLIKE = 0.3;

function toneIn(sound, from, to) {
  const middle = sound.reduce((a, b) => a + b, 0) / sound.length;
  const n = sound.length - to;
  let own = 0;
  for (let i = 0; i < n; i += 1) own += (sound[i] - middle) ** 2;
  let best = 0;
  let unlike = false;
  for (let later = 2; later < to; later += 1) {
    let both = 0;
    let other = 0;
    for (let i = 0; i < n; i += 1) {
      const a = sound[i] - middle;
      const b = sound[i + later] - middle;
      both += a * b;
      other += b * b;
    }
    const like = both / Math.sqrt(own * other + 1);
    unlike = unlike || like < UNLIKE;
    if (unlike && later >= from) best = Math.max(best, like);
  }
  return best;
}

export function createToneMeter() {
  const kept = new Float32Array(Math.max(...TONES.map(({ within }) => within)));
  return (samples) => {
    const added = Math.floor(samples.length / TONE_STEP);
    kept.copyWithin(0, added);
    for (let i = 0; i < added; i += 1) {
      const at = i * TONE_STEP;
      kept[kept.length - added + i] = (samples[at] + samples[at + 1] + samples[at + 2]) / 3;
    }
    return Math.max(...TONES.map(({ within, from, to }) => (
      toneIn(kept.subarray(kept.length - within), from, to))));
  };
}

export function createVoiceDetector() {
  let room = null;
  let recent = []; // the levels of the last WINDOW_MS, smoothed
  let alone = []; // the same, but none from while Loore spoke
  let sinceLoore = Infinity; // frames
  let raw = [];
  let above = [];
  let voice = false;
  let quiet = 0;
  let louds = []; // whether each frame since the last voice was loud
  let levels = []; // the level of each of the last TONE_WITHIN frames
  let tones = []; // 0: no tone, 1: what may ring after a knock, 2: a clear one
  let strong = []; // whether each of them was above the leak
  let toneless = 0; // frames since the last tone
  let whispers = false;
  let sure = false;
  let loore = false;
  let leak = NOTHING;
  let loudest = NOTHING; // of the last voice that was sure over Loore's

  const last = (ms) => recent.slice(-frames(ms));

  const learn = (level) => {
    if (room === null) {
      room = Math.min(-45, Math.max(-75, level));
      alone = [level];
      return;
    }
    sinceLoore = loore ? 0 : sinceLoore + 1;
    if (sinceLoore <= frames(VOICE.RECOVER_MS)) return;
    alone = [...alone, level].slice(-frames(VOICE.WINDOW_MS));
    const goal = Math.min(...alone) + LOWEST;
    if (goal < room) room += (goal - room) * 0.2;
    else room += Math.min(goal - room, (VOICE.LEARN_UP * FRAME_MS) / 1000);
  };

  // What a voice has to stand out from now. While Loore speaks the learned
  // room can't come down, though a fan may have stopped or the microphone may
  // be turned down: the quietest of the last seconds counts then, or words
  // would not be sent before Loore has finished. (That a leak stands out from
  // it, too, is what the leak is learned for.)
  const floor = () => (sinceLoore > frames(VOICE.RECOVER_MS) ? room
    : Math.min(room, Math.min(...recent) + LOWEST));

  // Over Loore's voice, a voice that is sure is this loud.
  const needed = () => (loore ? Math.max(
    floor() + VOICE.ABOVE_ROOM + VOICE.OVER_LOORE, leak + VOICE.OVER_LEAK) : NOTHING);

  const learnLeak = (level) => {
    if (!loore) return;
    if (level <= leak) {
      leak = Math.max(NOTHING, leak - (VOICE.FORGET_LEAK * FRAME_MS) / 1000);
    } else if (level < needed()) {
      // Louder than that is somebody else, or lessSensitive says so. Slowly:
      // a person's syllables pass here, too, on their way up.
      leak = Math.min(VOICE.LEAK_MOST, level, leak + (VOICE.LEARN_LEAK * FRAME_MS) / 1000);
    }
  };

  // The same level for more than a second, well above the room.
  const isSteady = () => {
    const long = last(VOICE.STEADY_MS);
    return long.length === frames(VOICE.STEADY_MS)
      && Math.max(...long) - Math.min(...long) < VOICE.STEADY;
  };

  const takeTone = (level, isTone, isStrong) => {
    strong = [...strong, isStrong].slice(-VOICE.TONE_WITHIN);
    levels = [...levels, level].slice(-VOICE.TONE_WITHIN);
    const isClear = level >= Math.max(...levels) - VOICE.TONE_BELOW;
    tones = [...tones, isTone ? 1 + isClear : 0].slice(-VOICE.TONE_WITHIN);
  };
  const countTones = (least) => tones.filter((t) => t >= least).length;
  const isLouderThanLeak = () => (
    tones.filter((t, i) => t === 2 && strong[i]).length >= VOICE.OVER_LEAK_FRAMES);
  const sinceTone = () => tones.length - tones.findIndex(Boolean);

  const end = () => { voice = false; above = []; levels = []; tones = []; strong = []; };

  return {
    // One frame's level and tone. Answers null, or that the voice began or
    // ended and how long ago ({voice, since}). When it began, also *from*: how
    // long ago the sound did that it began with, for what is sent (an "s", or
    // the keys before it); and whether it is *sure*. A voice that becomes sure
    // later is said once more.
    push(level, tone = 1) {
      raw = [...raw, level].slice(-3);
      const smooth = raw.reduce((a, b) => a + b, 0) / raw.length;
      recent.push(smooth);
      if (recent.length > frames(VOICE.WINDOW_MS)) recent.shift();
      learn(smooth);
      const least = floor();
      // What is sent for its words does not depend on the leak: a soft word
      // over Loore's voice still counts by what it says.
      const more = loore ? VOICE.OVER_LOORE : 0;
      takeTone(level, tone >= VOICE.TONE && smooth > least + VOICE.STILL_ABOVE + more,
        smooth >= needed());
      const isSure = countTones(2) >= VOICE.SURE_FRAMES && isLouderThanLeak();
      learnLeak(smooth);
      if (voice && sure && loore) loudest = Math.max(loudest, smooth);

      if (!voice) {
        const risen = smooth - Math.min(...last(VOICE.RISE_MS)) >= VOICE.RISE;
        const isOver = (x) => x > least + VOICE.ABOVE_ROOM + more && x > VOICE.FAINTEST;
        const loud = isOver(smooth);
        above = [...above, loud && (risen || above.some(Boolean))].slice(-5);
        const isLoud = above.filter(Boolean).length >= VOICE.BEGIN_FRAMES;
        louds.push(isOver(level)); // not smoothed: that would make a key longer
        if (louds.length > frames(VOICE.WHISPER_KEPT_MS)) louds.shift();
        const hasTone = countTones(loore ? 1 : 2) >= VOICE.TONE_FRAMES;
        const lately = louds.slice(-VOICE.WHISPER_WITHIN);
        const isWhisper = !hasTone && lately.filter(Boolean).length >= VOICE.WHISPER_FRAMES;
        if (!isLoud || !(hasTone || isWhisper)) return null;
        voice = true;
        whispers = isWhisper;
        sure = !loore || isSure;
        if (sure && loore) loudest = smooth;
        quiet = 0;
        toneless = 0;
        const long = (count) => Math.max(VOICE.BEGIN_FRAMES + 1, count) * FRAME_MS;
        // Since the first loud frame before which nothing was for 0.1 s; a
        // whisper has longer gaps.
        let from = 0;
        for (let gap = 0; from + gap < louds.length && (gap < 5 || isWhisper);) {
          if (louds[louds.length - 1 - from - gap]) { from += gap + 1; gap = 0; } else gap += 1;
        }
        louds = [];
        const since = isWhisper ? lately.length - lately.indexOf(true) : sinceTone();
        return { voice, since: long(since), from: long(from), sure };
      }

      if (!sure && isSure) {
        sure = true;
        if (loore) loudest = smooth;
        return { voice, since: sinceTone() * FRAME_MS, from: 0, sure };
      }

      if (isSteady()) {
        room = smooth;
        end();
        return { voice, since: VOICE.STEADY_MS };
      }
      // One that is sure ends with what is above the leak, or the leak would
      // keep it on.
      const lasts = Math.max(least + VOICE.STILL_ABOVE + more,
        sure && loore ? leak + VOICE.STILL_OVER_LEAK : NOTHING);
      quiet = smooth < lasts ? quiet + 1 : 0;
      toneless = tone >= VOICE.TONE || whispers ? 0 : toneless + 1;
      const isOver = quiet >= frames(VOICE.END_MS);
      if (!isOver && toneless < frames(VOICE.TONELESS_MS)) return null;
      end();
      return { voice, since: isOver ? VOICE.END_MS : VOICE.TONELESS_MS };
    },
    // Loore's voice is heard in the room now.
    loore(on) { loore = !!on; },
    // Whether that is from a loudspeaker that is known to leak. To be said
    // when the call begins and when the place changes, not in between: what
    // was learned of the leak is forgotten each time.
    leaks(on) { leak = on ? VOICE.LEAK_AT_FIRST : NOTHING; loudest = NOTHING; },
    // Its own voice, or a noise, was taken for the person's.
    lessSensitive() {
      if (loudest > leak) leak = Math.min(VOICE.LEAK_MOST, loudest, leak + VOICE.OVER_LOORE_STEP);
      loudest = NOTHING;
    },
    // Muted: what comes after has nothing to do with what was before. The
    // room stays as it was learned, and it counts as quiet until now: a voice
    // that is there at once has risen from it, not from the words before.
    reset() {
      voice = false; above = []; raw = []; quiet = 0;
      louds = []; levels = []; tones = [];
      strong = [];
      recent = room === null ? [] : [room - LOWEST];
      alone = [...recent];
    },
    get voice() { return voice; },
    get sure() { return voice && sure; },
    // For how long it has been quiet though the voice has not ended yet.
    get dip() { return voice ? quiet * FRAME_MS : 0; },
    get room() { return room; },
    get leak() { return leak; },
  };
}

// Which frames are sent: from 0.4 s before the voice began until 0.5 s after
// it, or until the segment is closed. No silence is sent, and no frame twice.
// A voice is known only a while after it began (*since*, in ms, the detector's
// *from*; a whisper more than a second), so that much more is kept.
export function createGate({ before = 400, after = 300 } = {}) {
  let kept = [];
  let left = 0;
  const longest = frames(before + VOICE.WHISPER_KEPT_MS);
  return {
    // *after* counts from the detector's "ended", 200 ms after the voice.
    push(frame, voice, since = 0) {
      if (voice) {
        const from = Math.max(0, kept.length - frames(before) - frames(since));
        const all = [...kept.slice(from), frame];
        kept = [];
        left = frames(after);
        return all;
      }
      if (left > 0) {
        left -= 1;
        return [frame];
      }
      kept.push(frame);
      if (kept.length > longest) kept.shift();
      return [];
    },
    close() { left = 0; },
    reset() { left = 0; kept = []; },
  };
}
