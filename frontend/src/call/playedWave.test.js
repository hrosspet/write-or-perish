import { POINT_MS } from './wave';
import { createPlayedWave, lookAt, pointsOf } from './playedWave';

const RATE = 8000;
const EACH = (RATE * POINT_MS) / 1000;
// A made-up file: [[seconds, loudness], ...], swinging up and down.
const file = (...plan) => pointsOf(Float32Array.from(plan.flatMap(([seconds, loudness]) => (
  Array.from({ length: seconds * RATE }, (_, i) => (i % 2 ? loudness : -loudness))))), RATE);

test('a point has the highest and the lowest sample of its 20 ms', () => {
  const samples = new Float32Array(2.5 * EACH);
  samples[3] = 0.5;
  samples[4] = -0.25;
  samples[EACH] = -1;
  const { high, low } = pointsOf(samples, RATE);
  expect([...high]).toEqual([0.5, 0, 0]);
  expect([...low]).toEqual([-0.25, -1, 0]);
});

describe('the line of what a player plays', () => {
  let time;
  let player;
  let files;
  let wave;
  const now = () => Math.floor(time / POINT_MS);
  // Time passes, sixty looks a second; the player's own time goes on with it.
  const pass = (ms, { stands = false } = {}) => {
    const until = time + ms;
    while (time < until) {
      time += 16;
      if (player.isSounding && !stands) player.time += (16 / 1000) * player.rate;
      wave.look();
    }
  };
  // How loud the line is at the dot, and so many ms to the left of it.
  const loudAt = (ago) => {
    const all = [0, 1, 2].map((i) => wave.at(now() - Math.round(ago / POINT_MS) - i));
    return Math.max(...all.map(({ value }) => Math.abs(value)));
  };

  beforeEach(() => {
    time = 100000;
    files = { a: file([1, 0.8], [1, 0], [1, 0.1], [7, 0], [1, 0.4]), b: file([2, 0.6]) };
    player = {
      url: 'a', time: 0, rate: 1, isSounding: true,
    };
    wave = createPlayedWave({
      whatPlays: () => ({ ...player }), pointsFor: (url) => files[url], clock: () => time,
    });
    wave.look();
  });

  test('loud and quiet places of the file stand where they were heard', () => {
    pass(2500);
    expect(loudAt(0)).toBeCloseTo(0.1); // now, at 2.5 s
    expect(loudAt(1000)).toBe(0); // 1.5 s
    expect(loudAt(2000)).toBeCloseTo(0.8); // 0.5 s
    expect(wave.at(now())).toMatchObject({ who: 'loore' });
    expect(wave.at(now() - 50)).toEqual({ who: null, value: 0 });
  });

  test('up and down by turns, as in a call', () => {
    pass(900);
    const signs = Array.from({ length: 30 }, (_, i) => Math.sign(wave.at(now() - i).value));
    expect(signs.every((sign, i) => sign === (i % 2 ? -signs[0] : signs[0]))).toBe(true);
  });

  test('paused it runs on to rest, and goes on with the sound', () => {
    pass(500);
    player.isSounding = false;
    pass(400);
    expect(loudAt(0)).toBe(0);
    expect(loudAt(600)).toBeCloseTo(0.8);
    pass(3000);
    expect(Array.from({ length: 150 }, (_, i) => wave.at(now() - i).who)).toEqual(Array(150).fill(null));
    player.isSounding = true;
    pass(200);
    expect(loudAt(0)).toBeCloseTo(0.8);
  });

  test('moved, it goes on with what is there; what was heard before stays', () => {
    pass(500);
    player.time = 10.1;
    pass(300);
    expect(loudAt(0)).toBeCloseTo(0.4);
    expect(loudAt(500)).toBeCloseTo(0.8);
    player.time = 1.2;
    pass(200);
    expect(loudAt(0)).toBe(0);
  });

  test('the next piece, and a faster player', () => {
    pass(300);
    Object.assign(player, { url: 'b', time: 0, rate: 1.5 });
    pass(300);
    expect(loudAt(0)).toBeCloseTo(0.6);
    pass(1200); // its two seconds are over after 1.33
    expect(loudAt(0)).toBe(0);
  });

  test('a player that says it plays while its time stands still loads: nothing sounds', () => {
    pass(300);
    pass(600, { stands: true });
    expect(loudAt(0)).toBe(0);
  });

  test('a time that is told only now and then draws no gaps', () => {
    let told = 0;
    wave = createPlayedWave({
      whatPlays: () => {
        told = Math.floor(player.time * 10) / 10; // ten times a second
        return { ...player, time: told };
      },
      pointsFor: () => file([5, 0.5]),
      clock: () => time,
    });
    pass(1500);
    expect(Array.from({ length: 60 }, (_, i) => wave.at(now() - i).who)).toEqual(Array(60).fill('loore'));
  });

  test('without points it is silent', () => {
    files = {};
    pass(300);
    expect(wave.at(now())).toEqual({ who: null, value: 0 });
  });
});

describe('the second look at a file', () => {
  afterEach(() => { delete window.OfflineAudioContext; delete global.fetch; });

  test('is asked of the cache first, and nothing sounds', async () => {
    global.fetch = jest.fn(async () => ({ ok: true, arrayBuffer: async () => 'file' }));
    const decode = jest.fn((data, done) => done({
      getChannelData: () => Float32Array.of(0.5, -0.5), sampleRate: 100,
    }));
    window.OfflineAudioContext = function OfflineAudioContext() { this.decodeAudioData = decode; };
    expect([...(await lookAt('/a.mp3')).high]).toEqual([0.5]);
    expect(global.fetch).toHaveBeenCalledWith('/a.mp3', {
      credentials: 'include', cache: 'force-cache', priority: 'low',
    });
    expect(decode.mock.calls[0][0]).toBe('file');
  });

  test('an older Safari decodes at its own rate', async () => {
    global.fetch = jest.fn(async () => ({ ok: true, arrayBuffer: async () => 'file' }));
    const rates = [];
    window.OfflineAudioContext = function OfflineAudioContext(channels, length, rate) {
      rates.push(rate);
      if (rate < 44100) throw new DOMException('no', 'NotSupportedError');
      this.decodeAudioData = (data, done) => done({
        getChannelData: () => Float32Array.of(0.5), sampleRate: rate,
      });
    };
    expect([...(await lookAt('/a.mp3')).high]).toEqual([0.5]);
    expect(rates).toEqual([16000, 44100]);
  });

  test('a file that is not there, or can not be read', async () => {
    global.fetch = jest.fn(async () => ({ ok: false, status: 404 }));
    await expect(lookAt('/a.mp3')).rejects.toThrow('404');
    global.fetch = jest.fn(async () => ({ ok: true, arrayBuffer: async () => 'file' }));
    window.OfflineAudioContext = function OfflineAudioContext() {
      this.decodeAudioData = () => Promise.reject(new Error('unreadable'));
    };
    await expect(lookAt('/a.mp3')).rejects.toThrow('unreadable');
  });
});
