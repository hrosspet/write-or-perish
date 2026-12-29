// One piece of recorded audio on its way to Loore, sent alike by the page
// that records (utils/recordingSender) and by a later page that finds what
// an earlier one left (utils/unsentAudio). The server's side of it:
// backend/routes/drafts.py, backend/utils/recording_pieces.py.
import api from '../api';
import { boundRefusalMessage, RECORDING_LIMIT_MESSAGE } from './recordingLimits';

// What became of a piece.
export const HELD = 'held';              // the server has this very audio
export const NO_ANSWER = 'no_answer';    // no answer, or none about this audio
export const SIGNED_OUT = 'signed_out';  // its account is not signed in
export const REFUSED = 'refused';        // not now; `message` says why
export const DISCARDED = 'discarded';    // the person discarded the recording here
export const UNUSABLE = 'unusable';      // never taken, nor what comes after it

// INTRODUCED HEURISTIC: a request ends without an answer after a minute, and
// one second more for every 2 KB (a slow phone connection; a piece of 15 s
// is about 240 KB).
const timeoutFor = (blob) => 60000 + blob.size / 2;

export function bytesOf(blob) {
  if (blob.arrayBuffer) return blob.arrayBuffer();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(blob);
  });
}

/** sha256 of the audio, or null where the browser has none (plain http). */
export async function digestOf(blob) {
  try {
    const hash = await window.crypto.subtle.digest('SHA-256', await bytesOf(blob));
    return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, '0')).join('');
  } catch (_) {
    return null;
  }
}

const pathOf = (sessionId) => `/drafts/streaming/${sessionId}/audio-chunk`;

function formOf({
  number, blob, sha256, userId, deviceKey, storeOnly,
}) {
  // The type may carry codec parameters (';codecs=opus'); the file's ending
  // says the family.
  const type = blob.type || 'audio/webm';
  const ext = type.split(';')[0].trim().toLowerCase() === 'audio/mp4' ? '.mp4' : '.webm';
  const form = new FormData();
  form.append('chunk', blob, `chunk_${number}${ext}`);
  form.append('chunk_index', String(number));
  form.append('mime_type', type);
  form.append('device_key', deviceKey);
  form.append('recorded_by', String(userId));
  if (sha256) form.append('sha256', sha256);
  // A live conversation has the words of it (docs/LIVE-CALL.md).
  if (storeOnly) form.append('store_only', '1');
  return form;
}

/**
 * A page that is hidden may be killed before its request is out (a phone
 * call, the screen locked): sendBeacon outlives it (#88). Nobody hears the
 * answer, so the piece is sent as usual too; the server takes it once.
 */
export function sendPieceByBeacon(piece) {
  try {
    navigator.sendBeacon(
      `${process.env.REACT_APP_BACKEND_URL || ''}/api${pathOf(piece.sessionId)}`, formOf(piece));
  } catch (_) { /* the usual request goes out as well */ }
}

// The server's sentence, not one of its codes.
const wordsOf = (data) => [data?.message, data?.error]
  .find((text) => typeof text === 'string' && text.includes(' ')) || null;

function refusalOf(err) {
  const { status, data } = err.response || {};
  const code = data?.code;
  if (status === 401 || code === 'session_unknown') return { result: SIGNED_OUT };
  if (code === 'session_discarded') return { result: DISCARDED };
  const bound = boundRefusalMessage(err) || (status === 413 ? RECORDING_LIMIT_MESSAGE : null);
  if (bound) return { result: UNUSABLE, full: true, message: bound };
  if ([402, 403, 429].includes(status) && wordsOf(data)) {
    return { result: REFUSED, message: wordsOf(data) };
  }
  // `digest_mismatch`: the audio did not arrive whole.
  if ([400, 415, 422].includes(status) && code !== 'digest_mismatch') {
    return {
      result: UNUSABLE,
      message: 'Your audio recording could not be processed. Please try recording again. '
        + `(${data?.detail || wordsOf(data) || code || status})`,
    };
  }
  return { result: NO_ANSWER };
}

/**
 * Send one piece: { sessionId, number, blob, sha256, userId, deviceKey,
 * storeOnly }.
 * Resolves with { result, … }. HELD also says whether it `isNew` there, the
 * recording that holds it (`sessionId`, which may be another one), what
 * became of the one it was sent to (`recording`: 'open', 'full',
 * 'continued_elsewhere' or 'ended'), and a sentence for the person, if any
 * (`message`).
 */
export async function sendPiece(piece) {
  let response;
  try {
    response = await api.post(pathOf(piece.sessionId), formOf(piece), {
      headers: { 'Content-Type': 'multipart/form-data' }, timeout: timeoutFor(piece.blob),
    });
  } catch (err) {
    return refusalOf(err);
  }
  const data = response.data || {};
  // Other audio stands there under this number: not an answer about this one.
  if (piece.sha256 && data.sha256 && data.sha256 !== piece.sha256) return { result: NO_ANSWER };
  return {
    result: HELD,
    isNew: response.status !== 200,
    sessionId: data.session_id || piece.sessionId,
    recording: data.recording || 'open',
    message: data.message || null,
  };
}
