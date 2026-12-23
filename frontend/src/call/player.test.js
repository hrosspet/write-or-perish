import {
  BACK_S, FADE_S, QUIET, createPlayer, goOnFrom, silenceBefore,
} from './player';

const AHEAD = 0.02;

// An audio clock the test moves.
function fakeContext() {
  const context = {
    currentTime: 0,
    sources: [],
    gains: [],
    destination: {},
    createAnalyser: () => ({ connect() {}, disconnect() {} }),
    createGain() {
      const gain = {
        connect() {},
        disconnect() { gain.apart = true; },
        gain: {
          value: 1,
          cancelScheduledValues() {},
          setValueAtTime() {},
          linearRampToValueAtTime(value, at) {
            gain.ramp = { value, within: at - context.currentTime };
            gain.gain.value = value;
          },
        },
      };
      context.gains.push(gain);
      return gain;
    },
    createBufferSource() {
      const source = {
        connect() {},
        start(at, skip) { source.at = at; source.skip = skip; },
        stop(at) { source.stoppedAt = at; },
      };
      context.sources.push(source);
      return source;
    },
    decodeAudioData(file, resolve, reject) {
      if (file.broken) reject(new Error('broken'));
      else resolve(file.buffer);
    },
  };
  return context;
}

const sound = (seconds, silent = 0) => {
  const samples = new Float32Array(Math.round(seconds * 1000)).fill(0.5);
  samples.fill(0, 0, silent * 1000);
  return { buffer: { duration: seconds, sampleRate: 1000, getChannelData: () => samples } };
};

const flush = async () => { for (let i = 0; i < 12; i += 1) await Promise.resolve(); }; // eslint-disable-line no-await-in-loop

let context;
let player;
let heard;
let sounding;
let files;
let waiting;

beforeEach(() => {
  jest.useFakeTimers('modern');
  context = fakeContext();
  heard = [];
  sounding = [];
  files = {};
  waiting = {};
  player = createPlayer({
    context,
    fetchSound: (url) => new Promise((resolve, reject) => {
      if (files[url] === 'fails') reject(new Error('gone'));
      else if (files[url]) resolve(files[url]);
      else waiting[url] = resolve;
    }),
    onSounding: (id) => sounding.push(id),
    onHeard: (id, index) => heard.push([id, index]),
  });
});
afterEach(() => jest.useRealTimers());

test('the first part plays the moment it is there, the next without a gap', async () => {
  files = { a: sound(2), b: sound(3) };
  player.load({ replyId: 7, index: 0, url: 'a' });
  await flush();
  expect(context.sources).toHaveLength(0);
  player.begin(7);
  expect(context.sources[0].at).toBeLessThan(0.03);
  player.load({ replyId: 7, index: 1, url: 'b' });
  await flush();
  expect(context.sources[1].at).toBeCloseTo(context.sources[0].at + 2, 5);
  jest.advanceTimersByTime(30);
  expect(sounding).toEqual([7]);
  context.sources[0].onended();
  context.sources[1].onended();
  expect(heard).toEqual([[7, 0], [7, 1]]);
});

test('begun before the first part is loaded: it plays as soon as it is', async () => {
  player.load({ replyId: 7, index: 0, url: 'a' });
  player.begin(7);
  await flush();
  expect(context.sources).toHaveLength(0);
  context.currentTime = 1;
  waiting.a(sound(2));
  await flush();
  expect(context.sources[0].at).toBeCloseTo(1.02, 5);
});

test('the parts keep their order when a later one is loaded first', async () => {
  files = { b: sound(1) };
  player.load({ replyId: 7, index: 0, url: 'a' });
  player.load({ replyId: 7, index: 1, url: 'b' });
  player.begin(7);
  await flush();
  expect(context.sources).toHaveLength(0);
  waiting.a(sound(2));
  await flush();
  expect(context.sources.map((s) => s.at)).toEqual([0.02, 2.02]);
});

test('a part that comes late plays at once, not in the past', async () => {
  files = { a: sound(1), b: sound(1) };
  player.load({ replyId: 7, index: 0, url: 'a' });
  await flush();
  player.begin(7);
  context.currentTime = 5;
  player.load({ replyId: 7, index: 1, url: 'b' });
  await flush();
  expect(context.sources[1].at).toBe(5);
});

test('the silence at the start of the first part is left out', async () => {
  expect(silenceBefore(sound(2, 0.3).buffer)).toBeCloseTo(0.27, 3);
  expect(silenceBefore(sound(2).buffer)).toBe(0);
  files = { a: sound(2, 0.3), b: sound(1, 0.3) };
  player.load({ replyId: 7, index: 0, url: 'a' });
  player.load({ replyId: 7, index: 1, url: 'b' });
  player.begin(7);
  await flush();
  expect(context.sources[0].skip).toBeCloseTo(0.27, 3);
  expect(context.sources[1].skip).toBe(0);
  expect(context.sources[1].at).toBeCloseTo(0.02 + 1.73, 3);
});

test('quieter and stopped within 50 ms', async () => {
  files = { a: sound(4) };
  player.load({ replyId: 7, index: 0, url: 'a' });
  player.begin(7);
  await flush();
  expect(FADE_S).toBeLessThanOrEqual(0.05);
  player.quieter();
  expect(context.gains[0].ramp).toEqual({ value: QUIET, within: FADE_S });
  player.louder();
  expect(context.gains[0].ramp.value).toBe(1);
  context.currentTime = 1;
  player.silence();
  expect(context.gains[0].ramp.value).toBe(0);
  expect(context.sources[0].stoppedAt).toBeCloseTo(1 + FADE_S, 5);
  expect(context.sources[0].onended).toBeNull();
  expect(player.position()).toBeNull();
});

test('held: it waits, and goes on from the last pause between two words', async () => {
  files = { a: sound(2), b: sound(4), c: sound(3) };
  files.b.buffer.getChannelData().fill(0, 1200, 1300); // a pause at 1.2 s
  player.load({ replyId: 7, index: 0, url: 'a' });
  player.load({ replyId: 7, index: 1, url: 'b' });
  player.begin(7);
  await flush();
  context.currentTime = AHEAD + 2 + 2; // 2 s into the second part
  context.sources[0].onended();
  player.hold();
  expect(context.gains[0].ramp.value).toBe(0);
  context.sources.forEach((s) => expect(s.stoppedAt).toBeCloseTo(4 + AHEAD + FADE_S, 5));
  const held = player.position();
  expect(held.part).toBe(1);
  expect(held.share).toBeCloseTo(0.5, 5);
  // What comes meanwhile waits too.
  player.load({ replyId: 7, index: 2, url: 'c' });
  await flush();
  expect(context.sources).toHaveLength(2);
  context.currentTime = 6;
  expect(player.position()).toEqual(held);
  expect(player.isSounding()).toBe(false);
  player.louder();
  expect(context.sources).toHaveLength(4);
  const [, , again, next] = context.sources;
  expect(again.skip).toBeGreaterThan(1.2);
  expect(again.skip).toBeLessThan(1.3);
  expect(again.at).toBeCloseTo(6 + AHEAD, 5);
  expect(next.at).toBeCloseTo(6 + AHEAD + 4 - again.skip, 5);
  context.currentTime = again.at + 1;
  expect(player.position().part).toBe(1);
  expect(player.position().share).toBeCloseTo((again.skip + 1) / 4, 5);
  again.onended();
  next.onended();
  expect(heard).toEqual([[7, 0], [7, 1], [7, 2]]);
});

test('held at the very end of a part: the part counts as heard, the next one follows', async () => {
  files = { a: sound(2) };
  player.load({ replyId: 7, index: 0, url: 'a' });
  player.begin(7);
  await flush();
  context.currentTime = 2.1;
  player.hold();
  expect(heard).toEqual([]);
  player.louder();
  expect(heard).toEqual([[7, 0]]);
  files.b = sound(1);
  player.load({ replyId: 7, index: 1, url: 'b' });
  await flush();
  expect(context.sources).toHaveLength(2);
  player.hold();
  player.silence();
  expect(player.position()).toBeNull();
});

test('it goes back 1.2 s at most, and to the beginning when it has just begun', () => {
  const { buffer } = sound(5);
  buffer.getChannelData().fill(0, 500, 700);
  expect(goOnFrom(buffer, 3)).toBeGreaterThanOrEqual(3 - BACK_S);
  expect(goOnFrom(buffer, 0.1)).toBe(0);
});

test('what is still loading when it is silenced is never heard', async () => {
  player.load({ replyId: 7, index: 0, url: 'a' });
  player.begin(7);
  player.silence();
  waiting.a(sound(2));
  await flush();
  expect(context.sources).toHaveLength(0);
  jest.advanceTimersByTime(1000);
  expect(sounding).toEqual([]);
  // The next reply is, at full volume.
  files = { b: sound(1) };
  player.load({ replyId: 9, index: 0, url: 'b' });
  player.begin(9);
  await flush();
  expect(context.sources).toHaveLength(1);
  expect(context.gains[1].gain.value).toBe(1);
});

test('a part that cannot be loaded is left out after three tries', async () => {
  files = { a: 'fails', b: sound(1) };
  player.load({ replyId: 7, index: 0, url: 'a' });
  player.load({ replyId: 7, index: 1, url: 'b' });
  player.begin(7);
  await flush();
  jest.advanceTimersByTime(300);
  await flush();
  expect(context.sources).toHaveLength(0);
  jest.advanceTimersByTime(600);
  await flush();
  expect(heard).toEqual([[7, 0]]);
  expect(context.sources).toHaveLength(1);
});

test('a file that never comes does not hold the voice up for ever', async () => {
  player.load({ replyId: 1, index: 0, url: '/never' });
  player.begin(1);
  for (let i = 0; i < 50; i += 1) {
    jest.advanceTimersByTime(1000);
    await flush(); // eslint-disable-line no-await-in-loop
  }
  expect(heard).toEqual([[1, 0]]);
});

test('how far the voice has come, with the way to the ear', async () => {
  files = { a: sound(2), b: sound(4) };
  player.load({ replyId: 7, index: 0, url: 'a' });
  player.load({ replyId: 7, index: 1, url: 'b' });
  expect(player.position()).toBeNull();
  player.begin(7);
  await flush();
  expect(player.position()).toBeNull();
  context.currentTime = 1.02;
  expect(player.position()).toEqual({ part: 0, share: 0.5 });
  context.outputLatency = 0.2;
  expect(player.position().share).toBeCloseTo(0.4, 5);
  context.outputLatency = 0;
  context.currentTime = 3.02;
  expect(player.position()).toEqual({ part: 1, share: 0.25 });
  expect(player.isSounding()).toBe(true);
  context.currentTime = 30;
  expect(player.position()).toEqual({ part: 1, share: 1 });
  expect(player.isSounding()).toBe(false);
});
