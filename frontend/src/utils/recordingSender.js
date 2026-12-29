// Sends what this page records to Loore: in order, one piece at a time, each
// until Loore has confirmed that very audio. Until then it is kept in the
// browser too (utils/unsentAudio), so a page that is closed loses nothing.
//
// One sender per recording. It outlives the screen that records: after Stop,
// or when the person goes to another page of Loore, it goes on until the
// last piece is there.
import api from '../api';
import { onPageReturn } from './pageReturn';
import { RECORDING_DEVICE_KEY, TAKEN_OVER_CODE } from './recordingDevice';
import {
  digestOf, DISCARDED, HELD, NO_ANSWER, REFUSED, sendPiece, sendPieceByBeacon,
  SIGNED_OUT, UNUSABLE,
} from './recordingPiece';
import {
  AUDIO_ARRIVED, forgetChunk, forgetRecording, holdRecording, isRecordedHere, keepChunk,
  sendRestOf, setAside,
} from './unsentAudio';

// INTRODUCED HEURISTICS.
// A request without an answer is repeated after these waits (the last one
// again and again), and at once with the next piece, or when the connection
// or the person comes back.
const WAITS_MS = [2000, 4000, 8000, 16000, 30000];
// Audio that has been on its way for this long is said to be.
const SAID_AFTER_MS = 15000;
// The first sign of life while nothing else tells Loore that this page still
// has the recording; its answer names the time of the next.
const ALIVE_AGAIN_MS = 60000;
// A page that is left still gets its recorder's last audio within this time.
const LAST_PIECE_MS = 1000;

/** What the person reads about audio that has not reached Loore (*unsent*,
 * see createSender). */
export function unsentMessage({ reason, message, kept, stage }) {
  if (reason === REFUSED) {
    return `${message} ${kept
      ? 'What you recorded is kept in this browser, and Loore tries again later.'
      : 'Keep this page open: Loore tries again later.'}`;
  }
  if (reason === SIGNED_OUT) {
    if (stage === 'recording') {
      return kept
        ? 'You’ve been signed out. Recording goes on and is kept in this browser; sign in again in another tab to send it to Loore.'
        : 'You’ve been signed out. Recording goes on. Keep this page open, and sign in again in another tab to send it to Loore.';
    }
    return kept
      ? 'You’ve been signed out. What you recorded is kept in this browser; sign in again to send it to Loore.'
      : 'You’ve been signed out. Keep this page open, and sign in again in another tab to send what you recorded to Loore.';
  }
  if (stage === 'recording') {
    return navigator.onLine === false
      ? 'Offline — recording continues, uploads will retry when connection returns'
      : "Loore isn't answering — recording continues, uploads will retry";
  }
  if (!kept) {
    return "Part of your recording hasn't reached Loore yet (no connection?). Keep this page open until it is sent.";
  }
  return "Part of your recording hasn't reached Loore yet (no connection?). It is kept in this browser and uploads when you're back online"
    + (stage === 'left' ? ': then open Voice to continue or discard it.' : '.');
}

const STILL_SENT = 'Part of this recording is still on its way to Loore. Please try again in a moment.';
const REST_UNUSABLE = "Loore can't read the audio from here on, so recording stopped. "
  + 'What you recorded before is kept on Loore: open Voice to continue or discard it.';

/** This recording is no longer this page's: it may be offered to every
 * device. On a page that is going away only a beacon gets out. */
function release(sessionId, pageGoes) {
  const path = `/drafts/streaming/${sessionId}/release`
    + `?device_key=${encodeURIComponent(RECORDING_DEVICE_KEY)}`;
  try {
    if (pageGoes && navigator.sendBeacon(
      `${process.env.REACT_APP_BACKEND_URL || ''}/api${path}`)) return Promise.resolve();
  } catch (_) { /* no beacon: a request */ }
  return api.post(path).catch(() => {});
}

/**
 * The sender of one recording. A page has one for each: a second one would
 * go on recording what the first one, once everything is there, finalizes or
 * offers to other devices. So a recording isn't offered here while it has a
 * sender (isRecordedHere), and a second one throws. The callbacks:
 * - onUnsent(unsent): null, or audio waits here: { reason (NO_ANSWER,
 *   SIGNED_OUT, REFUSED), message (REFUSED: the server's words), kept (by
 *   the browser, not only by this page), stage ('recording', 'stopped', or
 *   'left': the screen went without a Stop) };
 * - onRecording(state, message): the server takes no more of this recording:
 *   'full', 'continued_elsewhere', 'ended', or 'unusable' (it can't use what
 *   is recorded now);
 * - onMessage(message): a sentence for the person, once each.
 */
export function createSender({ sessionId, userId, onUnsent, onRecording, onMessage }) {
  if (isRecordedHere(sessionId)) throw Object.assign(new Error(STILL_SENT), { fatal: true });
  const path = `/drafts/streaming/${sessionId}`;
  const queue = [];           // { blob, digest, number, kept, storeOnly } not confirmed yet
  const others = new Set();   // recordings of their own that got pieces of this one
  const told = new Set();     // sentences
  let next = null;            // the next piece's number; none before begin()
  let continued = false;      // an earlier page, or another device, began it
  let end = null;             // one past the last piece held in this recording
  let state = 'open';
  let kept = true;            // this browser keeps the pieces
  let unusable = false;       // the server can't use this and what follows
  // What follows the last piece: { finalize, isAnswered }, or { settled }, or
  // the recording is offered; and `done`.
  let ending = null;
  const waiting = [];         // for everything to be there (sent)
  let over = false;

  let working = false;
  let trouble = null;         // the last answer that kept a piece here
  let failures = 0;
  let tryAt = 0;
  let movedAt = Date.now();   // since when nothing has got through
  let shown = null;
  let paused = false;
  let aliveAt = 0;
  let aliveAgain = ALIVE_AGAIN_MS;

  const takenAway = () => state === 'continued_elsewhere' || state === 'ended';

  const hear = (recording, message) => {
    if (recording !== 'open' && recording !== state) {
      state = recording;
      if (message) told.add(message);
      onRecording(recording, message);
    } else if (message && !told.has(message)) {
      told.add(message);
      onMessage(message);
    }
  };

  // ── What the person is told ──
  const show = () => {
    let stage = 'recording';
    if (ending) stage = ending.finalize ? 'stopped' : 'left';
    let now = null;
    if (!over && (queue.length > 0 || ending?.finalize)) {
      if (trouble && trouble.reason !== NO_ANSWER) {
        now = { ...trouble, kept, stage };
      } else if ((trouble || ending) && Date.now() - movedAt >= SAID_AFTER_MS) {
        now = { reason: NO_ANSWER, message: null, kept, stage };
      } else if (ending && shown) {
        return;   // on its way again: said until everything is there
      }
    }
    if (JSON.stringify(now) === JSON.stringify(shown)) return;
    shown = now;
    onUnsent(now);
  };

  // ── Signs of life ──
  const alive = async (more = {}) => {
    aliveAt = Date.now();
    try {
      const { data } = await api.post(`${path}/alive`,
        { device_key: RECORDING_DEVICE_KEY, ...more }, { timeout: 15000 });
      if (over) return false;
      if (data?.again_in !== undefined) {
        aliveAgain = data.again_in === null ? Infinity : data.again_in * 1000;
      }
      hear(data?.recording || 'open', data?.message);
      return true;
    } catch (_) {
      return false;
    }
  };

  // ── Pieces ──
  const number = (piece) => {
    piece.number = next;
    next += 1;
    piece.kept = piece.digest.then((sha256) => keepChunk({
      userId, sessionId, chunkIndex: piece.number, blob: piece.blob, sha256,
      deviceKey: RECORDING_DEVICE_KEY, storeOnly: piece.storeOnly,
    }));
    piece.kept.then((there) => { kept = kept && there; });
    const { hidden } = document;
    if (hidden) {
      sendPieceByBeacon({
        sessionId, number: piece.number, blob: piece.blob, userId, deviceKey: RECORDING_DEVICE_KEY,
        storeOnly: piece.storeOnly,
      });
    }
  };

  // The first piece of the queue: whether it is settled.
  const sendFirst = async () => {
    const [piece] = queue;
    // The sign-in ended: ask that before sending all of the audio again.
    if (trouble?.reason === SIGNED_OUT && !(await alive())) return false;
    const answer = await sendPiece({
      sessionId, number: piece.number, blob: piece.blob, sha256: await piece.digest,
      userId, deviceKey: RECORDING_DEVICE_KEY, storeOnly: piece.storeOnly,
    });
    if (answer.result !== HELD) await piece.kept;   // what is said names where it is
    if (over) return true;
    if (answer.result === HELD) {
      queue.shift();
      piece.kept.then(() => forgetChunk(sessionId, piece.number));
      if (answer.sessionId === sessionId) end = Math.max(end, piece.number + 1);
      else others.add(answer.sessionId);
      hear(answer.recording, answer.message);
      return true;
    }
    if (answer.result === DISCARDED) {
      forgetRecording(sessionId);   // drops this sender too
      return true;
    }
    if (answer.result === UNUSABLE) {
      unusable = true;
      setAside(sessionId, piece.number);
      await Promise.all(queue.splice(0).map((left) => left.kept));
      if (answer.full) hear('full', answer.message);
      else hear('unusable', end > 0 ? REST_UNUSABLE : answer.message);
      return true;
    }
    trouble = { reason: answer.result, message: answer.message || null };
    return false;
  };

  // ── The end ──
  const close = (outcome) => {
    if (over) return;
    over = true;
    clearInterval(clock);
    stopListening();
    window.removeEventListener('beforeunload', askBeforeLeaving);
    window.removeEventListener('pagehide', pageGoes);
    show();
    letGo();
    waiting.splice(0).forEach((done) => done());
    ending?.done?.(outcome);
  };

  // After the last piece: whether it is settled.
  const finish = async () => {
    if (ending.finalize && !takenAway() && state !== 'unusable') {
      trouble = continued ? await sendRestOf(sessionId, userId) : null;
      if (over) return true;
      if (trouble) return false;
      try {
        await api.post(`${path}/finalize`, {
          ...ending.finalize, total_chunks: end, device_key: RECORDING_DEVICE_KEY,
        }, { timeout: 120000 });
      } catch (err) {
        const { status, data } = err.response || {};
        if (over) return true;
        if (data?.code === 'session_ended' || data?.code === TAKEN_OVER_CODE) {
          hear(data.code === TAKEN_OVER_CODE ? 'continued_elsewhere' : 'ended', data.error);
        } else if (!status || status === 401 || status === 408 || status === 429 || status >= 500) {
          trouble = { reason: status === 401 ? SIGNED_OUT : NO_ANSWER, message: null };
          return false;
        } else if (await ending.isAnswered?.(status)) {
          // A live conversation has its answer: nothing is left to finalize.
        } else if (over) {
          return true;
        } else {
          console.error('[RecordingSender] The finalize was refused:', data || err);
          hear('ended', 'What you said is kept on Loore: open Voice to continue or discard it.');
          others.add(sessionId);
        }
      }
    } else if (ending.settled) {
      // The server knows how it ended.
    } else if (state === 'unusable' && end === 0) {
      // Nothing of it is there.
      await api.delete(`${path}/discard`).catch(() => {});
    } else {
      others.add(sessionId);
    }
    await Promise.all([...others].map((id) => release(id)));
    close();
    if (others.size > 0) window.dispatchEvent(new Event(AUDIO_ARRIVED));
    return true;
  };

  const work = async () => {
    if (working || over || next === null) return;
    working = true;
    try {
      while (!over && (queue.length > 0 || ending)) {
        if (!(await (queue.length > 0 ? sendFirst() : finish()))) {
          tryAt = Date.now() + WAITS_MS[Math.min(failures, WAITS_MS.length - 1)];
          failures += 1;
          break;
        }
        trouble = null;
        failures = 0;
        movedAt = Date.now();
      }
    } finally {
      working = false;
      if (queue.length === 0) waiting.splice(0).forEach((done) => done());
      if (!over) show();
    }
  };

  const tick = () => {
    const now = Date.now();
    // What is refused is asked again when the person or the connection comes
    // back, not on the clock.
    if (now >= tryAt && trouble?.reason !== REFUSED) work();
    if (now - aliveAt >= aliveAgain && now - movedAt >= (paused ? 0 : ALIVE_AGAIN_MS)
        && (paused || queue.length > 0)) alive();
    show();
  };

  const askBeforeLeaving = (event) => {
    if (queue.length === 0 || kept) return;
    event.preventDefault();
    event.returnValue = '';
  };

  const drop = () => {
    queue.length = 0;
    close();
  };

  // The page goes: its recording is offered at once, unless audio is left
  // here, which a later page sends first.
  const pageGoes = () => {
    if (!ending && next !== null && queue.length === 0) release(sessionId, true);
  };

  const clock = setInterval(tick, 1000);
  const stopListening = onPageReturn(() => { failures = 0; work(); });
  window.addEventListener('beforeunload', askBeforeLeaving);
  window.addEventListener('pagehide', pageGoes);
  const letGo = holdRecording(sessionId, drop);

  return {
    /** The number of this recording's first piece here. */
    begin(first) {
      continued = first > 0;
      next = first;
      end = first;
      queue.forEach(number);
      work();
    },
    /** A piece from the recorder. *storeOnly*: a live conversation has its
     * words, so it is not turned into text. */
    add(blob, { storeOnly = false } = {}) {
      const piece = { blob, digest: digestOf(blob), storeOnly };
      if (next !== null) number(piece);
      if (unusable) return;   // kept here only
      if (queue.length === 0) movedAt = Date.now();
      queue.push(piece);
      aliveAgain = Math.min(aliveAgain, ALIVE_AGAIN_MS);
      work();
    },
    setPaused(value) {
      if (paused === value) return;
      paused = value;
      aliveAgain = ALIVE_AGAIN_MS;
      alive(value ? {} : { resumed: true });
    },
    /** Stop was pressed and the recorder has handed over its last piece:
     * finalize with *payload* once everything is there, also what an earlier
     * page left. Resolves when that is done, or when there is nothing to
     * finalize any more. *isAnswered(status)*: asked when the finalize is
     * refused, whether a live conversation has ended the recording. */
    finish(payload, { isAnswered } = {}) {
      return new Promise((done) => {
        if (over) { done(); return; }
        ending = { finalize: payload, isAnswered, done };
        if (!shown) movedAt = Date.now();
        failures = 0;
        work();
      });
    },
    /** The recording ends here without a Stop: what is left is sent, and the
     * recording offered where interrupted ones are. */
    leave() {
      if (ending || over) return;
      ending = {};
      tryAt = Date.now() + LAST_PIECE_MS;
    },
    /** Resolves when all it has got so far is there, or nothing more is sent. */
    sent() {
      return new Promise((done) => {
        if (over || queue.length === 0) done();
        else waiting.push(done);
      });
    },
    /** A live conversation has ended the recording, and has told the server:
     * what is left is sent, and nothing is finalized or offered from here.
     * Resolves when that is done. */
    settle() {
      return new Promise((done) => {
        if (over) { done(); return; }
        ending = { settled: true, done };
        work();
      });
    },
    /** Nothing of it is wanted. */
    drop,
  };
}
