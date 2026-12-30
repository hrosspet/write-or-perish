import { BITS_A_SECOND, opusOf, webmOf } from './webm';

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
  beforeEach(() => {
    given = [];
    fails = false;
    window.AudioData = class {
      constructor(init) { Object.assign(this, init); }

      close() { this.closed = true; }
    };
    window.AudioEncoder = class {
      static isConfigSupported = jest.fn(async (config) => ({ supported: config.codec === 'opus' }));

      constructor(told) { Object.assign(this, { told, state: 'unconfigured' }); }

      configure(config) { this.config = config; this.state = 'configured'; }

      encode(piece) { given.push(piece); }

      async flush() {
        if (fails) throw new DOMException('no', 'EncodingError');
        const data = Uint8Array.of(1, 2, 3);
        this.told.output({
          timestamp: 0, byteLength: 3, copyTo: (to) => to.set(data),
        }, { decoderConfig: { description: HEAD.buffer } });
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

  test('without it, or when it fails, there is none', async () => {
    const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});
    fails = true;
    expect(await opusOf(new Int16Array(10), 24000)).toBe(null);
    window.AudioEncoder.isConfigSupported.mockResolvedValue({ supported: false });
    expect(await opusOf(new Int16Array(10), 24000)).toBe(null);
    delete window.AudioEncoder;
    expect(await opusOf(new Int16Array(10), 24000)).toBe(null);
    warn.mockRestore();
  });
});
