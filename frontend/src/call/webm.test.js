import { BITS_A_SECOND, ENCODED_WITHIN_MS, webmOf } from './webm';

const bytesOf = (blob) => new Promise((resolve) => {
  const reader = new FileReader();
  reader.onload = () => resolve(new Uint8Array(reader.result));
  reader.readAsArrayBuffer(blob);
});

// What stands in the file: [[id, bytes or elements], ...]. The ids that hold others:
const HOLDS = new Set(['1a45dfa3', '18538067', '1549a966', '1654ae6b', 'ae', 'e1', '1f43b675']);
const read = (bytes) => {
  const all = [];
  let at = 0;
  while (at < bytes.length) {
    const length = Math.clz32(bytes[at]) - 23; // the id's
    const id = [...bytes.slice(at, at + length)].map((b) => b.toString(16).padStart(2, '0')).join('');
    at += length;
    expect(bytes[at]).toBe(1); // a size in eight bytes
    const size = bytes.slice(at + 1, at + 8).reduce((n, b) => n * 256 + b, 0);
    at += 8;
    const content = bytes.slice(at, at + size);
    expect(content).toHaveLength(size);
    all.push([id, HOLDS.has(id) ? read(content) : [...content]]);
    at += size;
  }
  return all;
};
const inside = (all, ...ids) => ids.reduce((list, id) => list.filter(([one]) => one === id)
  .flatMap(([, content]) => content), all);
const HEAD = Uint8Array.from([...'OpusHead'].map((c) => c.charCodeAt(0)).concat(1, 1, 0x38, 1, 0, 0, 0, 0, 0, 0, 0));

test('a WebM file: how long it is, the codec, and every packet at its time', async () => {
  const packets = Array.from({ length: 600 }, (_, i) => ({ at: i * 20, data: Uint8Array.of(i % 256, 7) }));
  const blob = webmOf(packets, { ms: 12000, head: HEAD });
  expect(blob.type).toBe('audio/webm');
  const file = read(await bytesOf(blob));
  expect(file.map(([id]) => id)).toEqual(['1a45dfa3', '18538067']);
  const duration = Uint8Array.from(inside(file, '18538067', '1549a966', '4489'));
  expect(new DataView(duration.buffer).getFloat64(0)).toBe(12000);
  expect(String.fromCharCode(...inside(file, '18538067', '1654ae6b', 'ae', '86'))).toBe('A_OPUS');
  expect(inside(file, '18538067', '1654ae6b', 'ae', '63a2')).toEqual([...HEAD]);
  const clusters = inside(file, '18538067').filter(([id]) => id === '1f43b675').map(([, content]) => content);
  expect(clusters).toHaveLength(2); // a time in a cluster has two bytes
  const found = clusters.flatMap((cluster) => {
    const [[, begins]] = cluster.filter(([id]) => id === 'e7');
    const from = begins.reduce((n, b) => n * 256 + b, 0);
    return cluster.filter(([id]) => id === 'a3').map(([, block]) => {
      expect([block[0], block[3]]).toEqual([0x81, 0x80]);
      return [from + block[1] * 256 + block[2], ...block.slice(4)];
    });
  });
  expect(found).toEqual(packets.map(({ at, data }) => [at, ...data]));
});

describe('with the browser\'s encoder', () => {
  let given;
  let fails;
  let description;
  let encoders;
  let opusOf;
  beforeEach(() => {
    // Each page starts anew.
    jest.isolateModules(() => { ({ opusOf } = require('./webm')); });
    given = [];
    fails = false;
    description = HEAD.buffer;
    encoders = [];
    window.AudioData = class {
      constructor(init) { Object.assign(this, init); }

      close() { this.closed = true; }
    };
    window.AudioEncoder = class {
      static isConfigSupported = jest.fn(async (config) => ({ supported: config.codec === 'opus' }));

      constructor(told) {
        Object.assign(this, { told, state: 'unconfigured' });
        encoders.push(this);
      }

      configure(config) { this.config = config; this.state = 'configured'; }

      encode(piece) { given.push(piece); }

      async flush() {
        if (fails === 'never') await new Promise(() => {});
        if (fails) throw new DOMException('no', 'EncodingError');
        const data = Uint8Array.of(1, 2, 3);
        this.told.output({
          timestamp: 0, byteLength: 3, copyTo: (to) => to.set(data),
        }, { decoderConfig: { description } });
      }

      close() { this.state = 'closed'; }
    };
  });
  afterEach(() => { delete window.AudioEncoder; delete window.AudioData; });

  test('all of the sound is encoded, a second at a time', async () => {
    const samples = Int16Array.from({ length: 60000 }, (_, i) => i % 1000);
    const blob = await opusOf(samples, 24000);
    expect(window.AudioEncoder.isConfigSupported).toHaveBeenCalledWith({
      codec: 'opus', sampleRate: 24000, numberOfChannels: 1, bitrate: BITS_A_SECOND,
    });
    expect(given.map((piece) => [piece.timestamp, piece.numberOfFrames, piece.closed]))
      .toEqual([[0, 24000, true], [1000000, 24000, true], [2000000, 12000, true]]);
    expect(given.flatMap((piece) => [...piece.data])).toEqual([...samples]);
    const file = read(await bytesOf(blob));
    expect(inside(file, '18538067', '1f43b675', 'a3').slice(4)).toEqual([1, 2, 3]);
  });

  test('the header is the codec\'s own, or made here when that is something else', async () => {
    const headOf = async () => inside(read(await bytesOf(await opusOf(new Int16Array(10), 24000))),
      '18538067', '1654ae6b', 'ae', '63a2');
    expect(await headOf()).toEqual([...HEAD]);
    description = new Uint8Array(19).buffer;
    const own = await headOf();
    expect(own).toHaveLength(19);
    expect(String.fromCharCode(...own.slice(0, 8))).toBe('OpusHead');
    expect(own.slice(8, 16)).toEqual([1, 1, 0x38, 1, 0xC0, 0x5D, 0, 0]); // 1 channel, skip 312, 24000 Hz
    expect(encoders.map((one) => one.state)).toEqual(['closed', 'closed']);
  });

  test('an encoder that never answers is given up: a recording must not wait for it', async () => {
    jest.useFakeTimers();
    const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});
    try {
      fails = 'never';
      let file;
      opusOf(new Int16Array(24000), 24000).then((one) => { file = one; });
      const settled = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); }; // eslint-disable-line no-await-in-loop
      await settled();
      jest.advanceTimersByTime(ENCODED_WITHIN_MS);
      await settled();
      expect(file).toBe(undefined);
      jest.advanceTimersByTime(101);
      await settled();
      expect(file).toBe(null);
      expect(encoders[0].state).toBe('closed');
      expect(await opusOf(new Int16Array(24000), 24000)).toBe(null); // at once
      expect(encoders).toHaveLength(1);
    } finally {
      jest.useRealTimers();
      warn.mockRestore();
    }
  });

  test('one that failed is not asked again on this page', async () => {
    const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});
    expect(await opusOf(new Int16Array(10), 24000)).not.toBe(null);
    expect(await opusOf(new Int16Array(0), 24000)).toBe(null); // no sound is no failure
    expect(await opusOf(new Int16Array(10), 24000)).not.toBe(null);
    fails = true;
    expect(await opusOf(new Int16Array(10), 24000)).toBe(null);
    fails = false;
    expect(await opusOf(new Int16Array(10), 24000)).toBe(null);
    expect(encoders).toHaveLength(3);
    warn.mockRestore();
  });

  test.each([
    ['none', () => { delete window.AudioEncoder; }],
    ['none for Opus', () => { window.AudioEncoder.isConfigSupported.mockResolvedValue({ supported: false }); }],
  ])('a browser that has %s: there is no small file', async (_, prepare) => {
    prepare();
    expect(await opusOf(new Int16Array(10), 24000)).toBe(null);
  });
});
