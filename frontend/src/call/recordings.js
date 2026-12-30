// The sound of a call's entries. Kept in the page until the entry is
// complete, then sent after its turn, one at a time, so that it delays
// nothing. The words are saved already: a recording that cannot be sent is
// given up quietly. Sending goes on after the Voice page was left, as long
// as Loore stays open.

import { RATE } from './voice';
import { halved, joined, wavOf } from './pcm';
import { mayPass, uploadRecording } from './server';
import { opusOf } from './webm';

// INTRODUCED HEURISTICS.
export const RETRY_MS = [2000, 6000, 20000, 60000];
// Where the browser can't make a small file (webm.js): from here on (about seven
// minutes of speech), and on a slow line, half the rate is sent: still all of a
// voice's words, and a file every server takes.
export const LARGE = 7 * 60 * RATE;

// The quietest place about *seconds* before the end: between two words.
function quietPlace(samples, seconds) {
  const each = RATE / 50; // 20 ms
  const from = Math.max(0, samples.length - Math.round((seconds + 0.5) * RATE));
  const to = samples.length - Math.round((seconds - 1) * RATE);
  let place = from;
  let quietest = Infinity;
  for (let at = from; at + 4 * each <= to; at += each) {
    let sum = 0;
    for (let i = at; i < at + 4 * each; i += 1) sum += samples[i] * samples[i];
    if (sum < quietest) { quietest = sum; place = at + 2 * each; }
  }
  return place;
}

export function createRecordings() {
  const segments = new Map();
  return {
    append(number, samples) {
      if (!segments.has(number)) segments.set(number, []);
      segments.get(number).push(samples);
    },
    // The sound of these segments, or about the last *seconds* of it, from a
    // quiet place on. Null when there is none.
    endOf(numbers, seconds) {
      const pieces = numbers.flatMap((n) => segments.get(n) || []);
      if (!pieces.length) return null;
      const samples = joined(pieces);
      return seconds && samples.length > seconds * RATE
        ? samples.slice(quietPlace(samples, seconds)) : samples;
    },
    // The sound of these segments as one; null when there is none.
    soundOf(numbers) {
      const pieces = numbers.flatMap((n) => segments.get(n) || []);
      return pieces.length ? joined(pieces) : null;
    },
    // Their entry is complete: they are let go, and those before them,
    // which held no words.
    forget(numbers) {
      const last = Math.max(0, ...numbers);
      [...segments.keys()].forEach((n) => { if (n <= last) segments.delete(n); });
    },
  };
}

const wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

// A sound as the file that is sent.
export async function fileOf(sound, { isSlow = false } = {}) {
  const small = await opusOf(sound, RATE);
  if (small) return small;
  return isSlow || sound.length > LARGE ? wavOf(halved(sound), RATE / 2) : wavOf(sound, RATE);
}

let queue = Promise.resolve();

const trySending = async ({ sound, ...recording }, isThrough) => {
  const isSlow = await isThrough();
  const file = await fileOf(sound, { isSlow });
  for (let i = 0; ; i += 1) {
    try {
      return await uploadRecording({ ...recording, file }); // eslint-disable-line no-await-in-loop
    } catch (error) {
      if (!mayPass(error) || i >= RETRY_MS.length) {
        console.warn('[call] a recording was not saved',
          (error && error.response && error.response.status) || 'no answer');
        return null;
      }
      await wait(RETRY_MS[i]); // eslint-disable-line no-await-in-loop
    }
  }
};

// Resolves when the recording is saved or given up. *isThrough()* resolves when
// nothing more urgent is on its way, to whether that was slow.
export function sendRecording(recording, { isThrough = async () => false } = {}) {
  if (!recording.sound || !recording.entryId) return Promise.resolve(null);
  const sending = queue.then(() => trySending(recording, isThrough));
  queue = sending;
  return sending;
}

/**
 * The live words were not usable: the entry's words come from its
 * recording. Goes ahead of the queue; the person waits for it.
 *   wantsReply()   asked at every try: false once the call has ended
 * Resolves to {replyId, text} or {error}.
 */
export async function transcribeRecording(
  { sound, ...recording }, { wantsReply = () => true, isSlow = false } = {},
) {
  if (!sound) return { error: null };
  const file = await fileOf(sound, { isSlow });
  for (let i = 0; ; i += 1) {
    try {
      // eslint-disable-next-line no-await-in-loop
      const data = await uploadRecording({
        ...recording, file, transcribe: true, reply: wantsReply(),
      });
      // 202: the transcript takes longer. Asked again, the server waits on.
      if (data.code !== 'still_transcribing') {
        return {
          replyId: data.reply_id, text: data.text || null, error: data.error || null,
          then: data.then || null,
        };
      }
      if (i >= RETRY_MS.length) return { error: null };
    } catch (error) {
      if (!mayPass(error) || i >= RETRY_MS.length) return { error };
      await wait(RETRY_MS[i]); // eslint-disable-line no-await-in-loop
    }
  }
}
