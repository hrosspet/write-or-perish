import { base64Of, halved, joined, wavOf } from './pcm';

const bytesOf = (blob) => new Promise((resolve) => {
  const reader = new FileReader();
  reader.onload = () => resolve(new Uint8Array(reader.result));
  reader.readAsArrayBuffer(blob);
});

test('pieces are joined in their order', () => {
  expect([...joined([Int16Array.of(1, 2), new Int16Array(0), Int16Array.of(3)])]).toEqual([1, 2, 3]);
});

test('base64 holds the samples as little endian 16 bit, also of a part of a buffer', () => {
  const all = Int16Array.of(9, 1, -2, 9);
  expect(base64Of(all.subarray(1, 3))).toBe(window.btoa('\x01\x00\xfe\xff'));
  // Longer than one call of fromCharCode takes.
  expect(window.atob(base64Of(new Int16Array(40000)))).toHaveLength(80000);
});

test('half the rate is the mean of each pair', () => {
  expect([...halved(Int16Array.of(0, 10, -4, -6, 7))]).toEqual([5, -5]);
});

test('a WAV file says what it holds', async () => {
  const bytes = await bytesOf(wavOf(Int16Array.of(1, -1), 24000));
  const view = new DataView(bytes.buffer);
  const text = (from, to) => String.fromCharCode(...bytes.slice(from, to));
  expect(text(0, 4) + text(8, 16)).toBe('RIFFWAVEfmt ');
  expect(view.getUint32(4, true)).toBe(40);
  expect(view.getUint32(24, true)).toBe(24000);
  expect(view.getUint32(28, true)).toBe(48000);
  expect(text(36, 40)).toBe('data');
  expect(view.getUint32(40, true)).toBe(4);
  expect([view.getInt16(44, true), view.getInt16(46, true)]).toEqual([1, -1]);
});
