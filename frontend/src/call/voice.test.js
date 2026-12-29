import {
  FRAME, FRAME_MS, RATE, VOICE, createGate, createLevelMeter, createToneMeter,
  createVoiceDetector,
} from './voice';
import {
  deepVoice, inRoom, keys, knock, stop, whisper,
} from './conformance/sounds';

// A source of numbers that is the same on every run.
function random(seed = 1) {
  let s = seed;
  return () => {
    s = (s * 16807) % 2147483647;
    return s / 2147483647;
  };
}

// Levels of a room with a noise of *level* dB, with speech *speech* dB loud
// in the stretches [from, until] (ms): syllables, four in a second, with
// small gaps between words.
function levels(ms, { level = -65, wobble = 1.5, speech = -30, talks = [], noise } = {}) {
  const next = random(7);
  const out = [];
  for (let t = 0; t < ms; t += FRAME_MS) {
    const room = (noise ? noise(t) : level) + (next() - 0.5) * 2 * wobble;
    const talking = talks.some(([from, until]) => t >= from && t < until);
    const syllable = Math.sin((t / 1000) * Math.PI * 4) ** 2;
    const voice = talking ? speech - 22 * (1 - syllable) + (next() - 0.5) * 4 : -90;
    out.push(10 * Math.log10(10 ** (room / 10) + 10 ** (voice / 10)));
  }
  return out;
}

function run(list, { loore = () => false, detector = createVoiceDetector() } = {}) {
  const events = [];
  let heard = 0;
  list.forEach((level, i) => {
    detector.loore(loore(i * FRAME_MS));
    const event = detector.push(level);
    if (event) events.push({ ...event, at: i * FRAME_MS });
    if (detector.voice) heard += FRAME_MS;
  });
  return { events, heard, detector };
}

describe('the voice', () => {
  test('begins within a tenth of a second and ends after its last word', () => {
    const { events } = run(levels(5000, { talks: [[1000, 3000]] }));
    expect(events).toHaveLength(2);
    expect(events[0].voice).toBe(true);
    expect(events[0].at).toBeGreaterThan(1000);
    expect(events[0].at).toBeLessThanOrEqual(1200);
    expect(events[1].voice).toBe(false);
    expect(events[1].at - events[1].since).toBeGreaterThan(2800);
    expect(events[1].at - events[1].since).toBeLessThan(3150);
  });

  test('says how long it has been quiet before the voice counts as ended', () => {
    const detector = createVoiceDetector();
    for (let i = 0; i < 50; i += 1) detector.push(-70);
    expect(detector.dip).toBe(0);
    for (let i = 0; i < 20; i += 1) detector.push(-30 + 5 * Math.sin(i));
    expect(detector.dip).toBe(0);
    for (let i = 0; i < 8; i += 1) detector.push(-70);
    expect(detector.voice).toBe(true);
    expect(detector.dip).toBeGreaterThan(80);
  });

  test('quiet speech in a quiet room counts', () => {
    const { events } = run(levels(5000, { level: -72, speech: -50, talks: [[1500, 3500]] }));
    expect(events.filter((e) => e.voice).length).toBeGreaterThan(0);
    expect(events[0].at).toBeLessThan(1800);
  });

  test('speech right from the start counts', () => {
    const { events } = run([-70, -70, -70, ...levels(3000, { talks: [[0, 2000]] })]);
    expect(events[0]).toMatchObject({ voice: true });
    expect(events[0].at).toBeLessThan(400);
  });

  test('a long talk stays a voice, also when the room is learned meanwhile', () => {
    const { heard } = run(levels(31000, { talks: [[1000, 31000]] }));
    expect(heard).toBeGreaterThan(26000);
  });

  test('a steady fan is no voice, and speech over it is', () => {
    const { events } = run(levels(8000, { level: -42, speech: -22, talks: [[5000, 7000]] }));
    expect(events[0].at).toBeGreaterThan(5000);
    expect(events[0].at).toBeLessThan(5300);
  });

  test('a fan switched on is taken for a voice for about a second at most', () => {
    const { events, heard } = run(levels(12000, { noise: (t) => (t < 3000 ? -70 : -42) }));
    expect(heard).toBeLessThan(1600);
    expect(events[events.length - 1]).toMatchObject({ voice: false });
  });

  test('a street, louder and quieter over seconds, is no voice', () => {
    const { heard } = run(levels(30000, {
      wobble: 2, noise: (t) => -52 + 8 * Math.sin(t / 1000),
    }));
    expect(heard).toBe(0);
  });

  test('a click is no voice', () => {
    const list = levels(2000);
    list[60] = -20;
    expect(run(list).heard).toBe(0);
  });

  test('while Loore speaks its rest in the microphone is no voice, the person is', () => {
    const rest = levels(4000, { speech: -52, talks: [[1000, 4000]] });
    expect(run(rest).heard).toBeGreaterThan(0);
    expect(run(rest, { loore: () => true }).heard).toBe(0);
    const over = levels(4000, { speech: -30, talks: [[2000, 4000]] });
    const { events } = run(over, { loore: () => true });
    expect(events[0].at).toBeLessThan(2300);
  });

});

// Levels measured in two conversations on an iPhone 11 with its loudspeaker (29
// December 2026), one number a second, nobody but Loore speaking: in a quiet
// room, and with a noise. While Loore speaks the microphone is turned down, and
// its voice comes through in bursts. Loore got quieter again and again.
describe('Loore\'s own voice from an iPhone\'s loudspeaker', () => {
  const QUIET = -75.5;
  const ANSWERS = [
    [-42.1, -39.8, -41.1, -41.9, -97.7, -53.7],
    [-43.5, -76.8, -46.6, -48.3, -52.4],
    [-44.0, -63.7, -46.8, -81.8, -79.6, -48.6, -49.5, -44.5, -61.4],
    [-78.4, -99.6, -94.6, -45.6, -96.6, -96.4, -55.8, -56.5, -66.0, -51.4],
    [-65.7, -48.1, -46.3, -53.0, -90.2, -44.6, -68.0, -94.9, -95.4, -96.1, -49.8],
    [-52.4, -96.4, -48.7, -97.2, -96.9, -94.1, -47.3, -59.3, -48.0, -45.5, -47.8, -57.0, -53.9],
    [-44.8, -42.5, -57.8, -47.7, -49.7, -51.8, -44.5, -58.7, -46.3, -48.9, -46.7, -74.5, -55.3,
      -44.4, -45.8, -49.6, -96.8, -96.4, -48.3, -98.3, -48.1],
  ];
  const NOISE = -42.3;
  const NOISY_ANSWERS = [
    [-38.8, -39.8, -40.3, -42.7, -40.1, -40.4, -41.3, -39.4, -42.7, -42.9, -42.2, -42.4, -38.3, -41.4],
    [-38.7, -36.1, -36.2, -42.2, -37.1, -36.5, -42.2],
  ];
  const TURNED_DOWN = -99;

  const conversation = (room, { leaks = true, seed = 11 } = {}) => {
    const detector = createVoiceDetector();
    detector.leaks(leaks);
    const next = random(seed);
    let at = 0;
    let isLoore = false;
    const c = {
      detector,
      sure: 0, // how often Loore got quieter
      // As loud as that on the whole: speech of four syllables a second, whose
      // middle is 4 dB louder, or a sound without a tone. *least*: the room.
      hear(level, { speech = true, least = TURNED_DOWN, ms = 1000 } = {}) {
        const changes = [];
        for (let t = 0; t < ms; t += FRAME_MS) {
          at += 1;
          const syllable = level + 4 - 22 * Math.cos((Math.PI * at * 4) / 50) ** 2;
          const sound = Math.max(speech ? syllable : level, least) + 2 * next() - 1;
          const hasTone = speech && syllable > level - 8 && syllable > least;
          const change = detector.push(sound, hasTone ? 0.9 : 0.2);
          if (change) changes.push({ ...change, at: t + FRAME_MS });
        }
        if (isLoore) c.sure += changes.filter(({ sure }) => sure).length;
        return changes;
      },
      silent(ms) { return c.hear(room, { speech: false, least: room, ms }); },
      loore(on) { isLoore = on; detector.loore(on); },
      answer(levelsOfIt) {
        c.loore(true);
        // The noise comes through; the quiet room is turned down with the rest.
        const least = room > -60 ? room : TURNED_DOWN;
        levelsOfIt.forEach((level) => c.hear(level, {
          speech: Math.abs(level - room) > 1 && level > -90, least,
        }));
        c.loore(false);
        c.silent(1000);
      },
    };
    c.silent(1000);
    return c;
  };
  const soundOf = (changes) => changes.find(({ voice }) => voice);
  const sureOf = (changes) => changes.find(({ voice, sure }) => voice && sure);

  test('it does not make Loore quieter, and the room stays the room', () => {
    const c = conversation(QUIET);
    ANSWERS.forEach((answer) => {
      c.answer(answer);
      expect(Math.abs(c.detector.room - QUIET)).toBeLessThan(4);
    });
    expect(c.sure).toBe(0);
    expect(c.detector.leak).toBeGreaterThan(-46);
    expect(c.detector.leak).toBeLessThan(-34);
    const noisy = conversation(NOISE);
    NOISY_ANSWERS.forEach(noisy.answer);
    expect(noisy.sure).toBe(0);
  });

  test('these are the levels that went wrong: where no leak is known it does', () => {
    const c = conversation(QUIET, { leaks: false });
    ANSWERS.slice(0, 3).forEach(c.answer);
    expect(c.sure).toBeGreaterThan(3);
  });

  test('the room is learned again half a second after Loore\'s voice', () => {
    const c = conversation(QUIET);
    const before = c.detector.room;
    c.loore(true);
    c.hear(-97, { speech: false, ms: 4000 });
    expect(c.detector.room).toBe(before);
    c.loore(false);
    c.hear(-85, { speech: false, ms: VOICE.RECOVER_MS });
    expect(c.detector.room).toBe(before);
    c.hear(-60, { speech: false, ms: 4000 });
    expect(c.detector.room).toBeGreaterThan(-63);
  });

  // The person's own level there was -22 to -33.
  test.each([[0], [ANSWERS.length]])('a person over it makes Loore quieter at once (after %s answers)', (count) => {
    const c = conversation(QUIET);
    ANSWERS.slice(0, count).forEach(c.answer);
    c.loore(true);
    [-44, -46].forEach((level) => c.hear(level));
    expect(c.detector.sure).toBe(false);
    expect(sureOf(c.hear(-27, { ms: 500 })).at).toBeLessThanOrEqual(400);
    // And when they are done, Loore's own voice doesn't keep it on.
    c.hear(-46);
    expect(c.detector.sure).toBe(false);
  });

  test('a soft word over it is still sent for what it says, and does not make Loore quieter', () => {
    const c = conversation(QUIET);
    c.answer(ANSWERS[0]);
    c.loore(true);
    c.hear(-97, { speech: false });
    expect(soundOf(c.hear(-50, { ms: 500 }))).toMatchObject({ voice: true, sure: false });
  });

  test('a phone that leaks more: after two mistakes it knows', () => {
    const c = conversation(QUIET);
    c.loore(true);
    let mistakes = 0;
    for (let i = 0; i < 8; i += 1) {
      if (sureOf(c.hear(-27))) {
        mistakes += 1;
        c.hear(-97, { speech: false });
        c.detector.lessSensitive();
      }
    }
    expect(mistakes).toBeGreaterThan(0);
    expect(mistakes).toBeLessThan(4);
    // More than that is not believed: somebody louder is still heard.
    expect(c.detector.leak).toBeLessThanOrEqual(VOICE.LEAK_MOST);
    expect(sureOf(c.hear(-18, { ms: 500 }))).toBeTruthy();
  });

  test('what counts after a mistake is the sound that made it, not what leaked since', () => {
    const c = conversation(QUIET);
    c.loore(true);
    c.hear(-46, { ms: 3000 });
    expect(sureOf(c.hear(-27, { ms: 500 }))).toBeTruthy();
    c.hear(-97, { speech: false, ms: 200 });
    c.hear(-46);
    const before = c.detector.leak;
    c.detector.lessSensitive();
    expect(c.detector.leak).toBeCloseTo(before + VOICE.OVER_LOORE_STEP, 6);
    // Said twice of the same sound, it counts once.
    c.detector.lessSensitive();
    expect(c.detector.leak).toBeCloseTo(before + VOICE.OVER_LOORE_STEP, 6);
  });

  test('from another place the sound leaks as if nothing were known', () => {
    const c = conversation(QUIET);
    c.answer(ANSWERS[0]);
    c.detector.leaks(false);
    c.loore(true);
    c.hear(-76, { speech: false, ms: 3000 });
    expect(sureOf(c.hear(-47, { ms: 500 }))).toBeTruthy();
    c.detector.leaks(true);
    expect(c.detector.leak).toBe(VOICE.LEAK_AT_FIRST);
  });

  test('muted while Loore speaks: the room stays as it was', () => {
    const c = conversation(QUIET);
    const before = c.detector.room;
    c.loore(true);
    c.hear(-46);
    c.detector.reset();
    c.hear(-97, { speech: false });
    c.loore(false);
    c.silent(400);
    expect(c.detector.room).toBe(before);
    c.silent(3000);
    expect(Math.abs(c.detector.room - QUIET)).toBeLessThan(4);
  });
});

// What is learned of the room can't come down while Loore speaks. A word over
// its voice has to be sent all the same, or it can't stop Loore.
describe('the room gets quieter while Loore speaks', () => {
  // How long a voice is heard, in ms; *level*: a number or a function of i.
  const heardIn = (detector, frames, level, tone = 0.2) => {
    let ms = 0;
    for (let i = 0; i < frames; i += 1) {
      detector.push(typeof level === 'function' ? level(i) : level, tone);
      if (detector.voice) ms += FRAME_MS;
    }
    return ms;
  };
  const words = (most) => (i) => most - 22 * Math.cos((Math.PI * i * 4) / 50) ** 2;

  test.each([[-30, -20], [-30, -30], [-40, -30]])('a noise of %s dB comes and goes: words of %s dB after it are heard', (noise, most) => {
    const detector = createVoiceDetector();
    heardIn(detector, 50, -70);
    detector.loore(true);
    heardIn(detector, 50, -70);
    heardIn(detector, 100, noise);
    heardIn(detector, 150, -70);
    expect(heardIn(detector, 100, words(most), 0.9)).toBeGreaterThan(1700);
    expect(detector.sure).toBe(true);
  });

  test('a fan that was on stops: words over Loore are heard, and right after its voice', () => {
    [true, false].forEach((isOver) => {
      const detector = createVoiceDetector();
      heardIn(detector, 200, (i) => -45 + (i % 3) - 1);
      expect(detector.room).toBeGreaterThan(-47);
      detector.loore(true);
      heardIn(detector, 50, (i) => -45 + (i % 3) - 1);
      heardIn(detector, 200, -70);
      detector.loore(isOver);
      heardIn(detector, 5, -70);
      expect(heardIn(detector, 50, words(-35), 0.9)).toBeGreaterThan(800);
      // It is the fan's room that was learned, until Loore is silent.
      if (isOver) expect(detector.room).toBeGreaterThan(-47);
    });
  });

  test('the microphone is turned down with the room: a soft word is sent, and does not make Loore quieter', () => {
    const detector = createVoiceDetector();
    detector.leaks(true);
    heardIn(detector, 150, (i) => -55 + (i % 3) - 1);
    detector.loore(true);
    heardIn(detector, 100, (i) => -75 + (i % 3) - 1);
    expect(heardIn(detector, 50, words(-40), 0.9)).toBeGreaterThan(800);
    expect(detector.sure).toBe(false);
  });

  test('a noise that stays is still no voice', () => {
    const detector = createVoiceDetector();
    heardIn(detector, 50, -70);
    detector.loore(true);
    heardIn(detector, 50, -70);
    // As long as it takes to know that it is steady, and not again.
    expect(heardIn(detector, 500, (i) => -40 + (i % 3) - 1, 0.9)).toBeLessThan(1400);
  });
});

// A computer's loudspeaker did not come back through its microphone (23
// December 2026): there a quiet voice over Loore is noticed as ever.
describe('over Loore where nothing leaks', () => {
  // ms from the first sound until it is sent and until Loore gets quieter
  const over = (detector, speech, seed) => {
    const next = random(seed);
    const push = (ms, level, tone = 0.2) => {
      const changes = [];
      for (let t = 0; t < ms; t += FRAME_MS) {
        const change = detector.push(level(t) + 2 * next() - 1, tone);
        if (change) changes.push({ ...change, at: t + FRAME_MS });
      }
      return changes;
    };
    detector.loore(false);
    push(1500, () => -72);
    detector.loore(true);
    push(1500, () => -72);
    const changes = push(500, (t) => speech - 22 * Math.cos((Math.PI * t * 4) / 1000) ** 2, 0.9);
    push(300, () => -72);
    return changes.filter(({ voice }) => voice);
  };
  test.each([[-50, 240], [-40, 160], [-30, 160]])('a voice of %s dB in a quiet room: sure within %s ms, the sixth time too', (speech, ms) => {
    const detector = createVoiceDetector();
    for (let i = 0; i < 6; i += 1) {
      const sure = over(detector, speech, i + 1).find((change) => change.sure);
      expect(sure).toBeTruthy();
      expect(sure.at).toBeLessThanOrEqual(ms);
    }
    expect(detector.leak).toBeLessThan(-55);
  });
});

describe('keys, knocks and whispers', () => {
  const push = (detector, count, level, tone) => {
    const events = [];
    for (let i = 0; i < count; i += 1) {
      const event = detector.push(typeof level === 'function' ? level(i) : level, tone);
      if (event) events.push(event);
    }
    return events;
  };
  // Seven keys in a second, each loud for 60 ms.
  const typing = (i) => (i % 7 < 3 ? -30 : -60);

  test('typing is no voice, as loud as it may be', () => {
    const detector = createVoiceDetector();
    push(detector, 50, -70, 0.2);
    expect(push(detector, 500, typing, 0.4)).toEqual([]);
  });

  test('the same sound with a tone is one', () => {
    const detector = createVoiceDetector();
    push(detector, 50, -70, 0.2);
    expect(push(detector, 100, typing, 0.9)[0]).toMatchObject({ voice: true });
  });

  test('a word that begins without a tone is a voice from its tone on, and sent from its first sound', () => {
    const detector = createVoiceDetector();
    push(detector, 50, -70, 0.2);
    push(detector, 8, -40, 0.1); // "sh"
    const [event] = push(detector, 20, -30, 0.95);
    expect(event.from).toBeGreaterThanOrEqual(11 * FRAME_MS);
    expect(event.since).toBe(VOICE.BEGIN_FRAMES * FRAME_MS + FRAME_MS);
  });

  test('what rings after a knock is no tone, the tone of a voice is its loudest part', () => {
    // It fades by 4 dB in each frame, as in the room it was recorded in.
    const knock = (i) => (i % 40 < 12 ? -14 - 4 * (i % 40) : -70);
    const detector = createVoiceDetector();
    push(detector, 50, -70, 0.2);
    for (let i = 0; i < 200; i += 1) {
      expect(detector.push(knock(i), i % 40 >= 5 && i % 40 < 12 ? 0.9 : 0.2)).toBe(null);
    }
  });

  test('typing after the last word does not make the voice last', () => {
    const detector = createVoiceDetector();
    push(detector, 50, -70, 0.2);
    push(detector, 50, (i) => -30 + 5 * Math.sin(i), 0.95);
    expect(detector.voice).toBe(true);
    const [event] = push(detector, 100, (i) => -32 + 6 * Math.sin(i), 0.3);
    expect(event).toEqual({ voice: false, since: VOICE.TONELESS_MS });
  });

  const whisper = (i) => -45 + 6 * Math.sin(i / 3);
  test('a whisper counts after less than a second, and is sent from its first sound', () => {
    const detector = createVoiceDetector();
    push(detector, 50, -70, 0.2);
    push(detector, 10, whisper, 0.2); // a word too short to be known
    push(detector, 60, -70, 0.2);
    expect(push(detector, 100, whisper, 0.2)).toEqual([
      { voice: true, since: 840, from: (10 + 60 + 42) * FRAME_MS, sure: true }]);
  });

  test('over Loore everything that may be a word is sent, and only a voice is sure', () => {
    const over = () => {
      const detector = createVoiceDetector();
      push(detector, 50, -70, 0.2);
      detector.loore(true);
      return detector;
    };
    expect(push(over(), 100, whisper, 0.2)).toMatchObject([{ voice: true, sure: false }]);
    // "Stop.": two tones, and a third in its last breath.
    const stop = [[-52, 0.1], [-50, 0.1], [-45, 0.2], [-30, 0.9], [-30, 0.8], [-31, 0.4], [-34, 0.4], [-52, 0.8]];
    const detector = over();
    const events = stop.map(([level, tone]) => detector.push(level, tone)).filter(Boolean);
    expect(events).toMatchObject([{ voice: true, sure: false }]);
    expect(detector.sure).toBe(false);
    // One that is only known to be a voice a moment later is said again.
    const slow = over();
    const later = [...push(slow, 2, -30, 0.2), ...push(slow, 20, -30, 0.9)];
    expect(later).toMatchObject([{ voice: true, sure: false }, { voice: true, sure: true, from: 0 }]);
    expect(later[1].since).toBe(VOICE.SURE_FRAMES * FRAME_MS);
  });
});

describe('the tone', () => {
  const next = random(3);
  const toneOf = (sample) => {
    const meter = createToneMeter();
    let tone;
    for (let frame = 0; frame < 4; frame += 1) {
      tone = meter(Int16Array.from({ length: FRAME }, (_, i) => sample(frame * FRAME + i)));
    }
    return tone;
  };
  // The pulses of a voice, *frequency* of them in a second.
  const voice = (frequency) => (i) => {
    const at = i % Math.round(RATE / frequency);
    return 9000 * Math.exp(-at / 40) * Math.sin(at / 6);
  };
  test('a voice has one, high or low', () => {
    [60, 90, 140, 220, 330].forEach((frequency) => {
      expect(toneOf(voice(frequency))).toBeGreaterThan(VOICE.TONE);
    });
  });
  test('noise, a key and a rumble have none, nor has silence', () => {
    expect(toneOf(() => (next() - 0.5) * 8000)).toBeLessThan(VOICE.TONE);
    expect(toneOf((i) => (i % 900 < 60 ? (next() - 0.5) * 20000 : 0))).toBeLessThan(VOICE.TONE);
    expect(toneOf((i) => 9000 * Math.sin((2 * Math.PI * 20 * i) / RATE))).toBeLessThan(VOICE.TONE);
    expect(toneOf(() => 0)).toBe(0);
  });
});

describe('the level', () => {
  const tone = (frequency, size, n = FRAME) => Int16Array.from(
    { length: n }, (_, i) => Math.round(size * Math.sin((2 * Math.PI * frequency * i) / RATE)));
  const levelOf = (samples) => {
    const meter = createLevelMeter();
    meter(samples);
    return meter(samples);
  };
  test('silence is far down, a voice’s tone counts, a hum hardly', () => {
    expect(levelOf(new Int16Array(FRAME))).toBeLessThan(-85);
    const voice = levelOf(tone(500, 8000));
    expect(voice).toBeGreaterThan(-18);
    expect(voice).toBeLessThan(-12);
    expect(levelOf(tone(50, 8000))).toBeLessThan(voice - 18);
  });
});

describe('what is sent', () => {
  const push = (gate, from, until, voice) => {
    const out = [];
    for (let i = from; i < until; i += 1) out.push(...gate.push(i, voice));
    return out;
  };
  test('0.4 s before the voice, the voice, and a little after it', () => {
    const gate = createGate();
    expect(push(gate, 0, 100, false)).toEqual([]);
    expect(push(gate, 100, 110, true)).toEqual(
      Array.from({ length: 30 }, (_, i) => 80 + i));
    const after = push(gate, 110, 200, false);
    expect(after).toHaveLength(15);
    expect(after[0]).toBe(110);
  });
  test('a voice that is known late is sent from its beginning', () => {
    const gate = createGate();
    push(gate, 0, 100, false);
    // It began 24 frames ago, with a word that has no tone at first.
    expect(gate.push(100, true, 480)).toEqual(Array.from({ length: 45 }, (_, i) => 56 + i));
    expect(gate.push(101, true)).toEqual([101]);
  });
  test('closed with the segment, and nothing twice or left out', () => {
    const gate = createGate();
    push(gate, 0, 10, true);
    expect(push(gate, 10, 13, false)).toEqual([10, 11, 12]);
    gate.close();
    expect(push(gate, 13, 20, false)).toEqual([]);
    expect(push(gate, 20, 22, true)).toEqual([13, 14, 15, 16, 17, 18, 19, 20, 21]);
  });
  test('after muting nothing from before is sent', () => {
    const gate = createGate();
    push(gate, 0, 10, false);
    gate.reset();
    expect(push(gate, 10, 11, true)).toEqual([10]);
  });
});

describe('from the microphone to what is sent', () => {
  // The way of the sound in a call (session.js): which frames of it are loud,
  // and which of these are never sent.
  const hear = (sound, { loore = false, leaks = false } = {}) => {
    const level = createLevelMeter();
    const tone = createToneMeter();
    const detector = createVoiceDetector();
    const gate = createGate();
    detector.leaks(leaks);
    detector.loore(loore);
    const sent = [];
    const loud = [];
    const voices = [];
    let ended = null;
    for (let i = 0; (i + 1) * FRAME <= sound.length; i += 1) {
      const samples = sound.slice(i * FRAME, (i + 1) * FRAME);
      const dB = level(samples);
      if (dB > -65) loud.push(i);
      const change = detector.push(dB, tone(samples));
      if (change && change.voice && change.sure) voices.push('sure');
      else if (change && change.voice) voices.push('not sure');
      if (change) ended = change.voice ? null : i - change.since / FRAME_MS;
      if (ended !== null && (i - ended) * FRAME_MS >= 300) { gate.close(); ended = null; }
      sent.push(...gate.push(i, detector.voice, change?.from || 0));
    }
    expect(new Set(sent).size).toBe(sent.length); // nothing twice
    return { loud: loud.length, lost: loud.filter((i) => !sent.includes(i)).length, voices };
  };

  describe.each([[-15], [-30]])('%s dB at its loudest', (peak) => {
    test.each([
      ['"Stop."', stop, false], ['a whisper', whisper, false], ['a deep voice', deepVoice, true],
    ])('%s: all of it is sent, also over Loore', (name, make, isSure) => {
      const sound = inRoom(make(), { peak });
      const alone = hear(sound);
      expect(alone.loud).toBeGreaterThan(12);
      expect(alone.lost).toBe(0);
      const together = hear(sound, { loore: true });
      expect(together.lost).toBe(0);
      expect(together.voices.length).toBeGreaterThan(0);
      expect(together.voices.includes('sure')).toBe(isSure);
      // Also where Loore's voice leaks: how loud it has to be there is only
      // asked before Loore gets quieter.
      expect(hear(sound, { loore: true, leaks: true }).lost).toBe(0);
    });
    test('a knock on the desk and keys: not sent, and over Loore no voice that is sure', () => {
      [knock(), keys()].forEach((made) => {
        const sound = inRoom(made, { peak });
        expect(hear(sound).voices).toEqual([]);
        expect(hear(sound, { loore: true }).voices).not.toContain('sure');
      });
    });
  });
});

test('the numbers stay in relation', () => {
  expect(VOICE.STILL_ABOVE).toBeLessThan(VOICE.ABOVE_ROOM);
  expect(VOICE.STILL_OVER_LEAK).toBeLessThan(VOICE.OVER_LEAK);
  expect(VOICE.OVER_LEAK_FRAMES).toBeLessThanOrEqual(VOICE.SURE_FRAMES);
  expect(VOICE.LEAK_AT_FIRST).toBeLessThan(VOICE.LEAK_MOST);
});
