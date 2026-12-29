import { FRAME, FRAME_MS } from './voice';
import { POINT_MS, createWave, peakOf } from './wave';

test('a point is the highest or the lowest sample of its time', () => {
  const samples = Int16Array.of(3, -9, 8, -2, 100);
  expect(peakOf(samples, 0, 4, true)).toBe(8);
  expect(peakOf(samples, 0, 4, false)).toBe(-9);
  expect(peakOf(samples, 3, 99, true, 1 / 100)).toBe(1);
  expect(peakOf(samples, 9, 12, true)).toBe(0);
});

describe('the line', () => {
  let time;
  let wave;
  const loud = () => Int16Array.from({ length: FRAME }, (_, i) => (i % 2 ? 16384 : -16384));
  const now = () => Math.floor(time / POINT_MS);
  const frame = () => { time += FRAME_MS; wave.frame(loud(), FRAME_MS); };
  beforeEach(() => {
    time = 100000;
    wave = createWave({ clock: () => time });
  });

  test('shows the person while it is a voice, not their room, up and down by turns', () => {
    for (let i = 0; i < 5; i += 1) frame();
    expect(wave.at(now())).toEqual({ who: null, value: 0 });
    // The voice began 40 ms ago.
    wave.voice(true, 40);
    for (let i = 0; i < 4; i += 1) frame();
    expect(wave.at(now() - 6).who).toBe(null);
    const points = [5, 4, 3, 2, 1, 0].map((ago) => wave.at(now() - ago));
    expect(points.every((p) => p.who === 'you')).toBe(true);
    expect(points.map((p) => Math.sign(p.value))).toEqual(
      now() % 2 ? [1, -1, 1, -1, 1, -1] : [-1, 1, -1, 1, -1, 1]);
    wave.voice(false, 20);
    expect(wave.at(now()).who).toBe(null);
    expect(wave.at(now() - 1).who).toBe('you');
    expect(wave.at(now() - 5000).who).toBe(null);
  });

  test('a quiet microphone: the person comes slowly to the height of Loore\'s voice, not their room', () => {
    const at = (height) => {
      time += FRAME_MS;
      wave.frame(Int16Array.from({ length: FRAME }, (_, i) => (i % 2 ? 1 : -1) * height * 32768), FRAME_MS);
      return Math.abs(wave.at(now()).value);
    };
    wave.voice(true);
    let height;
    for (let i = 0; i < 100; i += 1) height = at(0.1);
    expect(height).toBeCloseTo(0.19, 2);
    // Not more than four times, and not at once.
    expect(at(0.01)).toBeLessThan(0.03);
    for (let i = 0; i < 500; i += 1) height = at(0.01);
    expect(height).toBeCloseTo(0.04, 2);
    // A loud one stays as it is.
    for (let i = 0; i < 500; i += 1) height = at(0.6);
    expect(height).toBeCloseTo(0.6, 2);
    wave.voice(false);
    expect(at(0.01)).toBe(0);
  });

  test('shows Loore from what the loudspeaker gets, with nothing left out between two looks', () => {
    let volume = 0.5;
    wave.listenTo({
      fftSize: 4096,
      context: { sampleRate: 48000 },
      getFloatTimeDomainData: (into) => into.forEach((_, i) => { into[i] = i % 2 ? volume : -volume; }),
    });
    wave.look();
    time += 3 * POINT_MS;
    wave.look();
    expect([3, 2, 1, 0].map((ago) => wave.at(now() - ago).who))
      .toEqual(['loore', 'loore', 'loore', 'loore']);
    volume = 0;
    time += POINT_MS;
    wave.look();
    expect(wave.at(now())).toEqual({ who: null, value: 0 });
  });
});
