// Small things about sound as numbers: 16-bit samples at 24 kHz.

export function joined(pieces) {
  const all = new Int16Array(pieces.reduce((n, piece) => n + piece.length, 0));
  let at = 0;
  pieces.forEach((piece) => { all.set(piece, at); at += piece.length; });
  return all;
}

export function base64Of(samples) {
  const bytes = new Uint8Array(samples.buffer, samples.byteOffset, samples.byteLength);
  let text = '';
  for (let i = 0; i < bytes.length; i += 0x8000) {
    text += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return window.btoa(text);
}

// The samples at half the rate (each pair's mean): for a recording that
// would be too large to send at the full one.
export function halved(samples) {
  const out = new Int16Array(Math.floor(samples.length / 2));
  for (let i = 0; i < out.length; i += 1) {
    out[i] = Math.round((samples[2 * i] + samples[2 * i + 1]) / 2);
  }
  return out;
}

// A WAV file: 44 bytes of header, then the samples.
export function wavOf(samples, rate) {
  const header = new DataView(new ArrayBuffer(44));
  const text = (at, letters) => {
    for (let i = 0; i < letters.length; i += 1) header.setUint8(at + i, letters.charCodeAt(i));
  };
  const size = samples.byteLength;
  text(0, 'RIFF');
  header.setUint32(4, 36 + size, true);
  text(8, 'WAVEfmt ');
  header.setUint32(16, 16, true);
  header.setUint16(20, 1, true); // PCM
  header.setUint16(22, 1, true); // mono
  header.setUint32(24, rate, true);
  header.setUint32(28, rate * 2, true);
  header.setUint16(32, 2, true);
  header.setUint16(34, 16, true);
  text(36, 'data');
  header.setUint32(40, size, true);
  return new Blob([header.buffer, samples], { type: 'audio/wav' });
}
