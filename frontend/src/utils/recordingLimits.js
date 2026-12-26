// The server's limits on one recording and on an account's recordings
// (backend/utils/recording_limits.py).
//
// Audio kept without its text: past the length one recording may have
// transcribed (two hours, MAX_TRANSCRIBED_SECONDS; Peter, 2026-11-21), the
// server stores the rest of a recording as audio and does not turn it into
// text. The recording goes on, and its text ends with a note. Said once, at
// two hours of the page's own clock or when the transcription stream says it
// (a `chunk_error` that carries this code), whichever comes first, with the
// chime of the 59-minute warning (hooks/useLongRecordingWarning).
export const UNTRANSCRIBED_MESSAGES = {
  recording_too_long:
    'This recording is longer than two hours. The rest of it is saved as '
    + 'audio, but not turned into text. For more text, continue in a new '
    + 'recording.',
};

export function untranscribedMessage(code) {
  return (code && UNTRANSCRIBED_MESSAGES[code]) || null;
}

export const RECORDING_LIMIT_MESSAGE =
  'This recording is larger than Loore accepts. Everything before this part '
  + 'is saved.';

// Past what one recording may hold: about four hours
// (`chunk_index_out_of_range`, backend MAX_STREAMING_CHUNKS), its bytes
// (`recording_too_large`), or one chunk's size (`chunk_too_large`). Every
// chunk before it is on the server. For the first two the server takes no
// later chunk either; for `chunk_too_large` it would take a smaller one, but
// the recording stops all the same. The recording stops and is finalized
// with the chunks taken (iPhone `ChunkUploader.limitCodes`). Keyed on the
// code, never the words.
const BOUND_CHUNK_CODES = new Set([
  'chunk_too_large', 'chunk_index_out_of_range', 'recording_too_large',
]);

// The server's words at the four-hour bound (backend LONGEST_RECORDING_TEXT),
// for an answer that carries none.
export const LONGEST_RECORDING_MESSAGE =
  'This recording has reached the longest Loore takes, about four hours, and '
  + 'has stopped. Everything before this is saved.';

// The server's words for a chunk past the recording's bound, or null.
export function boundRefusalMessage(err) {
  const data = err?.response?.data;
  if (!data || !BOUND_CHUNK_CODES.has(data.code)) return null;
  if (data.error) return data.error;
  return data.code === 'chunk_index_out_of_range'
    ? LONGEST_RECORDING_MESSAGE : RECORDING_LIMIT_MESSAGE;
}

const SPEND_CAP_ERROR = 'monthly_spend_limit_reached';

// Why "Continue recording" was refused, in the server's words: it is checked
// as a new start is (the usage limit, the account's open recordings,
// `usage_catching_up`: Loore is still transcribing earlier audio). Null for
// any other failure.
const CONTINUE_REFUSAL_CODES = new Set(['too_many_recordings', 'usage_catching_up']);

export function continueRefusalMessage(err) {
  const data = err?.response?.data;
  if (!data) return null;
  if (data.error === SPEND_CAP_ERROR) return data.message || null;
  return CONTINUE_REFUSAL_CODES.has(data.code) ? data.error || null : null;
}

// A new recording refused while the account holds several open
// recordings, after many starts without audio, or while Loore is still
// transcribing the account's earlier audio (`usage_catching_up`, not the
// usage limit): shown in the server's words; the person can try again.
const START_REFUSAL_CODES = new Set([
  'too_many_recordings', 'too_many_starts', 'usage_catching_up',
]);

export const TOO_MANY_RECORDINGS_MESSAGE =
  'You have several recordings that are not finished. Save, finish or '
  + 'discard one of them, then start a new one.';

export function isStartRefusal(err) {
  return START_REFUSAL_CODES.has(err?.response?.data?.code);
}

// The start request got no answer, or the server can't answer now.
export function isNotReached(err) {
  return !err?.response || (err.response.status >= 500 && !isStartRefusal(err));
}

// Why a recording didn't start, in words for the person: Loore wasn't
// reached, or a refusal, in the server's own words.
export function startFailureMessage(err) {
  if (isStartRefusal(err)) {
    return err.response.data.error || TOO_MANY_RECORDINGS_MESSAGE;
  }
  if (isNotReached(err)) {
    return err?.response
      ? "Recording didn't start: Loore can't be reached right now. Try again "
        + 'in a moment.'
      : "Recording didn't start: Loore can't be reached. Check your "
        + 'connection and try again.';
  }
  // Not a bare code ("no_subscription", whose sentence is the message).
  const { message, error } = err.response.data || {};
  return [message, error].find((text) => /\s/.test(text || ''))
    || "Recording didn't start. Reload the page and try again.";
}
