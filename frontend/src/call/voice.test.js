import {
  FRAME, FRAME_MS, RATE, VOICE, createGate, createLevelMeter, createToneMeter,
  createVoiceDetector,
} from './voice';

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

  test('told that Loore was taken for the person it wants more, up to a limit', () => {
    const list = levels(4000, { speech: -42, talks: [[1000, 4000]] });
    expect(run(list, { loore: () => true }).heard).toBeGreaterThan(0);
    const detector = createVoiceDetector();
    for (let i = 0; i < 20; i += 1) detector.lessSensitive();
    expect(run(list, { loore: () => true, detector }).heard).toBe(0);
    // A person at the microphone is still heard, also over Loore.
    const detector2 = createVoiceDetector();
    for (let i = 0; i < 20; i += 1) detector2.lessSensitive();
    expect(run(levels(4000, { speech: -20, talks: [[1000, 4000]] }), {
      loore: () => true, detector: detector2,
    }).heard).toBeGreaterThan(500);
    // And after a while without a false alarm as much as at first.
    detector.asSensitive();
    expect(run(list, { loore: () => true, detector }).heard).toBeGreaterThan(0);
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

  test('a word that begins without a tone counts from its first sound', () => {
    const detector = createVoiceDetector();
    push(detector, 50, -70, 0.2);
    push(detector, 8, -40, 0.1); // "sh"
    const [event] = push(detector, 20, -30, 0.95);
    expect(event.since).toBeGreaterThanOrEqual(12 * FRAME_MS);
  });

  test('typing after the last word does not make the voice last', () => {
    const detector = createVoiceDetector();
    push(detector, 50, -70, 0.2);
    push(detector, 50, (i) => -30 + 5 * Math.sin(i), 0.95);
    expect(detector.voice).toBe(true);
    const [event] = push(detector, 100, (i) => -32 + 6 * Math.sin(i), 0.3);
    expect(event).toEqual({ voice: false, since: VOICE.TONELESS_MS });
  });

  test('a whisper counts after a second, but not over Loore', () => {
    const whisper = (i) => -45 + 6 * Math.sin(i / 3);
    const detector = createVoiceDetector();
    push(detector, 50, -70, 0.2);
    const events = push(detector, 100, whisper, 0.2);
    expect(events).toHaveLength(1);
    expect(events[0].since).toBeGreaterThan(1000);
    const other = createVoiceDetector();
    push(other, 50, -70, 0.2);
    other.loore(true);
    expect(push(other, 200, whisper, 0.2)).toEqual([]);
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
    [90, 140, 220, 330].forEach((frequency) => {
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

test('the numbers stay in relation', () => {
  expect(VOICE.STILL_ABOVE).toBeLessThan(VOICE.ABOVE_ROOM);
});
