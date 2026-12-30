// An entry's own recording as a small file: Opus in WebM, what a browser's
// recorder makes too, but from sound that is there already, and at once. A
// tenth of a WAV file, which on a slow line took the way from the live sound.

// INTRODUCED HEURISTIC: enough for a voice at 24 kHz (a browser's recorder takes
// more, and speech is hardly better with it).
export const BITS_A_SECOND = 32000;
const CLUSTER_MS = 10000;
const FRAMES_AT_ONCE = 24000; // samples given to the encoder in one piece
// INTRODUCED HEURISTIC: an encoder that is not done after this, and a tenth of
// the sound's length, is given up (measured: 8 ms for a second of sound).
export const ENCODED_WITHIN_MS = 5000;

// ── WebM ─────────────────────────────────────────────────────────────────

const bytesOf = (text) => Array.from(text, (letter) => letter.charCodeAt(0));
const joinedBytes = (pieces) => {
  const all = new Uint8Array(pieces.reduce((n, piece) => n + piece.length, 0));
  let at = 0;
  pieces.forEach((piece) => { all.set(piece, at); at += piece.length; });
  return all;
};
const numberOf = (value) => {
  const bytes = [];
  let rest = value;
  do { bytes.unshift(rest % 256); rest = Math.floor(rest / 256); } while (rest);
  return bytes;
};
const floatOf = (value) => {
  const view = new DataView(new ArrayBuffer(8));
  view.setFloat64(0, value);
  return new Uint8Array(view.buffer);
};
// A size, always in eight bytes.
const sizeOf = (size) => {
  const bytes = numberOf(size);
  return [1, ...new Array(7 - bytes.length).fill(0), ...bytes];
};
const element = (id, ...content) => {
  const data = joinedBytes(content);
  return joinedBytes([id, sizeOf(data.length), data]);
};

/**
 * One track of Opus as a WebM file.
 *   packets   [{at, data}]: at in ms, data the bytes, in order
 *   ms        how long all of it is
 *   head      the codec's own header ("OpusHead …")
 */
export function webmOf(packets, { ms, head }) {
  const skipped = new DataView(head.buffer, head.byteOffset, head.byteLength).getUint16(10, true);
  const clusters = [];
  packets.forEach((packet) => {
    const last = clusters[clusters.length - 1];
    if (last && packet.at - last.at < CLUSTER_MS) last.packets.push(packet);
    else clusters.push({ at: packet.at, packets: [packet] });
  });
  return new Blob([
    element([0x1A, 0x45, 0xDF, 0xA3], // EBML
      element([0x42, 0x86], [1]), // version
      element([0x42, 0xF7], [1]), // read version
      element([0x42, 0xF2], [4]), // longest id
      element([0x42, 0xF3], [8]), // longest size
      element([0x42, 0x82], bytesOf('webm')),
      element([0x42, 0x87], [4]), // type version
      element([0x42, 0x85], [2])), // type read version
    element([0x18, 0x53, 0x80, 0x67], // Segment
      element([0x15, 0x49, 0xA9, 0x66], // Info
        element([0x2A, 0xD7, 0xB1], numberOf(1000000)), // times are in ms
        element([0x44, 0x89], floatOf(ms)), // duration
        element([0x4D, 0x80], bytesOf('Loore')),
        element([0x57, 0x41], bytesOf('Loore'))),
      element([0x16, 0x54, 0xAE, 0x6B], // Tracks
        element([0xAE],
          element([0xD7], [1]), // number
          element([0x73, 0xC5], [1]), // uid
          element([0x9C], [0]), // no lacing
          element([0x83], [2]), // sound
          element([0x86], bytesOf('A_OPUS')),
          element([0x63, 0xA2], head),
          element([0x56, 0xAA], numberOf(Math.round((skipped * 1e9) / 48000))), // codec delay
          element([0x56, 0xBB], numberOf(80000000)), // seek pre-roll
          element([0xE1],
            element([0xB5], floatOf(48000)),
            element([0x9F], [1])))), // one channel
      ...clusters.map((cluster) => element([0x1F, 0x43, 0xB6, 0x75],
        element([0xE7], numberOf(Math.round(cluster.at))),
        ...cluster.packets.map(({ at, data }) => {
          const time = Math.round(at) - Math.round(cluster.at);
          return element([0xA3], [0x81, time >> 8, time & 0xFF, 0x80], data);
        })))),
  ], { type: 'audio/webm' });
}

// ── Opus ─────────────────────────────────────────────────────────────────

const isOpusHead = (bytes) => String.fromCharCode(...bytes.slice(0, 8)) === 'OpusHead';
const opusHead = (rate) => {
  const head = new DataView(new ArrayBuffer(19));
  bytesOf('OpusHead').forEach((byte, i) => head.setUint8(i, byte));
  head.setUint8(8, 1); // version
  head.setUint8(9, 1); // channels
  head.setUint16(10, 312, true); // samples to skip, at 48 kHz
  head.setUint32(12, rate, true);
  return new Uint8Array(head.buffer);
};

async function encode(samples, rate, onEncoder) {
  const { AudioEncoder, AudioData } = window;
  if (!AudioEncoder || !AudioData) return null;
  const config = {
    codec: 'opus', sampleRate: rate, numberOfChannels: 1, bitrate: BITS_A_SECOND,
  };
  try {
    const { supported } = await AudioEncoder.isConfigSupported(config);
    if (!supported) return null;
    const packets = [];
    let head = null;
    let failed = null;
    const encoder = new AudioEncoder({
      output: (chunk, about) => {
        const { description } = (about && about.decoderConfig) || {};
        if (description && !head) {
          const bytes = ArrayBuffer.isView(description)
            ? new Uint8Array(description.buffer, description.byteOffset, description.byteLength)
            : new Uint8Array(description);
          if (isOpusHead(bytes)) head = bytes.slice();
        }
        const data = new Uint8Array(chunk.byteLength);
        chunk.copyTo(data);
        packets.push({ at: Math.max(0, chunk.timestamp / 1000), data });
      },
      error: (error) => { failed = error; },
    });
    onEncoder(encoder);
    encoder.configure(config);
    for (let i = 0; i < samples.length; i += FRAMES_AT_ONCE) {
      const data = samples.slice(i, i + FRAMES_AT_ONCE);
      const piece = new AudioData({
        format: 's16', sampleRate: rate, numberOfFrames: data.length, numberOfChannels: 1,
        timestamp: Math.round((i / rate) * 1e6), data,
      });
      encoder.encode(piece);
      piece.close();
    }
    await encoder.flush();
    if (failed || !packets.length) return null;
    return webmOf(packets, { ms: (samples.length / rate) * 1000, head: head || opusHead(rate) });
  } catch (error) {
    console.warn('[call] a recording could not be made smaller', error && error.name);
    return null;
  }
}

// One that failed once, or did not answer, is not asked again on this page.
let hasFailed = false;

// The sound as such a file; null where the browser can't (it has no encoder, or
// not for Opus), or is not done in time.
export async function opusOf(samples, rate) {
  if (hasFailed || !samples.length) return null;
  let timer = null;
  let encoder = null;
  const late = new Promise((resolve) => {
    timer = setTimeout(() => {
      console.warn('[call] the encoder did not answer');
      resolve(null);
    }, ENCODED_WITHIN_MS + (samples.length / rate) * 100);
  });
  const file = await Promise.race([
    encode(samples, rate, (one) => { encoder = one; }), late,
  ]);
  clearTimeout(timer);
  hasFailed = !file;
  try { if (encoder && encoder.state !== 'closed') encoder.close(); } catch (e) { /* closed */ }
  return file;
}
