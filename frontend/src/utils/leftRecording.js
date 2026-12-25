// What Voice and the writing form do with a recording they offer (A.247): one
// that was left behind, one that Loore made for audio that came after its
// recording had ended, or one that another tab or device still holds
// (`live_elsewhere`). The server's side: backend/utils/recording_pieces.py.
import api from '../api';
import { RECORDING_DEVICE_KEY } from './recordingDevice';
import { unsentMessage } from './recordingSender';
import { forgetRecording, isRecordedHere, sendRestOf } from './unsentAudio';

const DISCARD_FAILED = "The recording couldn't be discarded. Please try again.";
const TEXT_FAILED = "The recording couldn't be turned into text. Please try again.";
const NOT_READY = "The text of this recording isn't ready yet. Please try again in a few minutes.";
const NO_WORDS = "Loore didn't hear any words in this recording. "
  + 'Its audio is saved with what you write and send here.';
const GOES_ON = 'This recording is still in progress in another tab or on another device.';
const ENDED = 'This recording was ended in another tab or on another device.';
// Why the form can't have the recording, by the server's code. Any other
// refusal may pass: the recording stays on offer.
const NOT_FOR_THE_FORM = {
  session_live: GOES_ON,
  session_not_found: ENDED,
  session_not_active: ENDED,
  recording_held: 'Open Voice to continue or discard this recording.',
};

const LOOK_AGAIN_MS = 3000;
// INTRODUCED HEURISTIC: a form that waits for a recording's text gives up
// when nothing new has come for this long. It was five minutes in all, which
// is less than the text of a long recording takes.
const NOTHING_NEW_MS = 5 * 60 * 1000;

const pathOf = (sessionId) => `/drafts/streaming/${sessionId}`;
const wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

// The server's sentence about a refusal; its faults have none for a person.
const wordsOf = (err) => {
  const { status, data } = err.response || {};
  return status < 500 || data?.code ? data?.error : null;
};

/** What the server has for a writing form (GET /drafts/, or the body of its
 * 404), taken apart: { draft, recording }, each null when there is none.
 *
 * *recording* is the one the form offers: one that was left behind, else the
 * one that is held elsewhere. The answer names that one in `live_elsewhere`;
 * in Voice's list the same field marks it. *draft* is the text for the box. A
 * recording left behind isn't: the newest text beside it is, whether it was
 * typed before (`older_draft`) or after (then it is the draft, and the
 * recording is in `interrupted`; #1027). None that this page still sends:
 * the form asks again when it has arrived. */
export function draftAndRecording({ live_elsewhere: held, interrupted, ...found } = {}) {
  const newest = 'content' in found ? found : null;
  const left = newest?.session_id && newest.has_stored_chunks ? newest : null;
  const offered = left || interrupted || (held ? { ...held, live_elsewhere: true } : null);
  return {
    draft: left ? left.older_draft || null : newest,
    recording: offered && !isRecordedHere(offered.session_id) ? offered : null,
  };
}

/** Discard the recording. Resolves to null once it is gone, else to a
 * sentence that says why it is still there. */
export async function discardRecording(sessionId) {
  try {
    await api.delete(`${pathOf(sessionId)}/discard`, {
      params: { device_key: RECORDING_DEVICE_KEY },
    });
  } catch (err) {
    if (err.response?.status !== 404) return wordsOf(err) || DISCARD_FAILED;
  }
  await forgetRecording(sessionId);
  return null;
}

// Take the recording from the tab or device that holds it: that one stops,
// and the recording lies there for a form as one that was left behind.
async function takeFromElsewhere(sessionId) {
  await api.post(`${pathOf(sessionId)}/claim`, {
    device_key: RECORDING_DEVICE_KEY, take_over: true,
  });
  await api.post(`${pathOf(sessionId)}/release`
    + `?device_key=${encodeURIComponent(RECORDING_DEVICE_KEY)}`);
}

/**
 * The text of a recording for the form that takes it over, which ends it.
 * *userId*: whose it is; what this browser still has of it goes first.
 * *onStart*: called when the server begins to make it. *onText*: called with
 * the text so far. *isOver*: the form is gone; the recording then stays where
 * it is, and is offered again.
 *
 * Resolves to { text, recorded, problem, stays }. *text*: null when the form
 * doesn't get the recording; *stays*: it can still be offered here. *recorded*:
 * the settings the recording has now. *problem*: a sentence for the person, or
 * null.
 */
export async function recordingText(recording, { userId, onStart, onText, isOver }) {
  const { session_id: sessionId } = recording;
  const notHere = (problem) => ({ text: null, problem, stays: false });
  const waits = await sendRestOf(sessionId, userId);
  if (waits) {
    // Its text would lack that: nothing is ended.
    const problem = unsentMessage({ ...waits, kept: true, stage: 'stopped' });
    return { text: null, problem, stays: true };
  }
  try {
    if (recording.live_elsewhere) await takeFromElsewhere(sessionId);
    await api.post(`${pathOf(sessionId)}/transcribe-remaining`);
  } catch (err) {
    const { status, data } = err.response || {};
    const why = NOT_FOR_THE_FORM[data?.code] || (status === 404 && ENDED);
    if (why) return notHere(why);
    return { text: null, problem: wordsOf(err) || TEXT_FAILED, stays: true };
  }
  onStart();
  let seen = null;
  let newAt = Date.now();
  while (!isOver() && Date.now() - newAt < NOTHING_NEW_MS) {
    let status = null;
    try {
      // One that never gets an answer isn't waited for any longer than that.
      const answer = await Promise.race([
        api.get(`${pathOf(sessionId)}/status`),
        wait(newAt + NOTHING_NEW_MS - Date.now()),
      ]);
      status = answer?.data;
    } catch (err) {
      if (err.response?.status === 404) return notHere(ENDED);
      // No answer: look again.
    }
    if (status && !isOver()) {
      // Somebody has gone on recording: it is theirs.
      if (status.live) return notHere(GOES_ON);
      const text = status.content || '';
      if (['completed', 'failed'].includes(status.streaming_status)) {
        return { text, recorded: status.recorded, problem: text ? null : NO_WORDS };
      }
      if (text) onText(text);
      const now = `${status.completed_chunks} ${status.failed_chunks} ${text.length}`;
      if (now !== seen) {
        seen = now;
        newAt = Date.now();
      }
    }
    await wait(LOOK_AGAIN_MS);
  }
  return { text: null, problem: NOT_READY, stays: true };
}
