// Recorded audio on its way to Loore, kept in this browser until Loore has
// confirmed it, as the phone apps keep theirs. So a recording goes on while
// the sign-in has ended or nothing answers, and what was recorded then is
// still sent after the page was closed.
//
// A chunk belongs to the account that recorded it and is sent only while
// that account is signed in. It goes when the server has confirmed that very
// audio, or when the person discards it, signs out, or has deleted the account
// and can't restore it any more. Nothing else deletes it: the server gives a
// chunk that comes days later its place.
import api from '../api';
import {
  bytesOf, DISCARDED, HELD, NO_ANSWER, sendPiece, UNUSABLE,
} from './recordingPiece';
import { RECORDING_DEVICE_KEY } from './recordingDevice';

const DB_NAME = 'loore-unsent-audio';
// Two stores under the same keys: what a chunk is, and its audio. A list of
// hours of recordings then reads no audio into memory.
const CHUNKS = 'chunks';
const AUDIO = 'audio';
// INTRODUCED HEURISTIC: a browser whose database does not open in this time
// is treated as one that keeps nothing (a known fault of some Safaris).
const OPEN_WAIT_MS = 5000;

// Sent on `window`: a page has let go of a recording, so what it left unsent
// may go; and the last audio of an unfinished recording has reached Loore.
export const AUDIO_LEFT = 'loore:unsent-audio-left';
export const AUDIO_ARRIVED = 'loore:unsent-audio-arrived';

// *create*: false when only something that is there already is of interest.
function openDb(create) {
  return new Promise((resolve, reject) => {
    const request = window.indexedDB.open(DB_NAME, 1);
    const timer = setTimeout(() => reject(new Error('The database did not open')), OPEN_WAIT_MS);
    request.onupgradeneeded = () => {
      if (!create) { request.transaction.abort(); return; }
      request.result.createObjectStore(CHUNKS, { keyPath: 'key' });
      request.result.createObjectStore(AUDIO, { keyPath: 'key' });
    };
    request.onsuccess = () => { clearTimeout(timer); resolve(request.result); };
    request.onerror = () => { clearTimeout(timer); reject(request.error); };
  });
}

// One transaction over both stores; *work* returns the request whose result
// is wanted, if any.
async function transact(mode, work, create = true) {
  const db = await openDb(create);
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction([CHUNKS, AUDIO], mode);
      const request = work(tx.objectStore(CHUNKS), tx.objectStore(AUDIO));
      tx.oncomplete = () => resolve(request ? request.result : undefined);
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}

function deleteRows(keys) {
  return transact('readwrite', (chunks, audio) => {
    keys.forEach((key) => { chunks.delete(key); audio.delete(key); });
  });
}

// Every chunk kept here, without its audio, as recorded: by recording, and
// within one by number (the numbers of a later stretch are higher).
async function allChunks() {
  if (typeof window.indexedDB === 'undefined') return [];
  const rows = await transact('readonly', (chunks) => chunks.getAll());
  const began = {};
  rows.forEach(({ sessionId, at }) => { began[sessionId] = Math.min(at, began[sessionId] ?? at); });
  return rows.sort((a, b) => began[a.sessionId] - began[b.sessionId]
    || a.sessionId.localeCompare(b.sessionId) || a.chunkIndex - b.chunkIndex);
}

const keyOf = (sessionId, chunkIndex) => `${sessionId}/${chunkIndex}`;

/**
 * Keep a chunk until the server has it. Resolves false when this browser
 * keeps nothing (no room, or a private window without storage): the chunk
 * then lives only as long as the page.
 */
export async function keepChunk({
  userId, sessionId, chunkIndex, blob, sha256 = null, deviceKey, storeOnly = false,
}) {
  try {
    // Bytes, not the Blob: Safari loses stored Blobs.
    const bytes = await bytesOf(blob);
    const key = keyOf(sessionId, chunkIndex);
    await transact('readwrite', (chunks, audio) => {
      chunks.put({
        key, userId, sessionId, chunkIndex, sha256, deviceKey, mimeType: blob.type || 'audio/webm', at: Date.now(),
        ...(storeOnly ? { storeOnly } : {}),
      });
      audio.put({ key, bytes });
    });
    return true;
  } catch (err) {
    console.warn('[UnsentAudio] This browser could not keep a chunk:', err?.name || err);
    return false;
  }
}

/** The server confirmed this chunk's audio. */
export async function forgetChunk(sessionId, chunkIndex) {
  // Not deleted: sent once more by a later page, which the server takes once.
  try { await deleteRows([keyOf(sessionId, chunkIndex)]); } catch (_) { /* as said */ }
}

/** The person discarded the recording: what is left of it here goes. */
export async function forgetRecording(sessionId) {
  recordedHere.get(sessionId)?.();
  try {
    await deleteRows((await allChunks())
      .filter((row) => row.sessionId === sessionId).map((row) => row.key));
  } catch (_) { /* nothing kept */ }
}

// By recording, the first chunk whose audio the server can't use.
const unreadableFrom = new Map();

/** The server can't use a recording's audio from *chunkIndex* on: it stays
 * here and is offered as a file (unreadableAudio). Only the next page tries
 * to send it once more. */
export function setAside(sessionId, chunkIndex) {
  unreadableFrom.set(sessionId, Math.min(chunkIndex, unreadableFrom.get(sessionId) ?? chunkIndex));
}

const isSetAside = (row) => row.chunkIndex >= unreadableFrom.get(row.sessionId);

export async function holdsUnsentAudio(userId) {
  try {
    return (await allChunks()).some((row) => row.userId === userId);
  } catch (_) {
    return false;
  }
}

/** Before signing out, once the person agreed that it goes. */
export async function deleteUnsentAudio(userId) {
  await deleteRows((await allChunks())
    .filter((row) => row.userId === userId).map((row) => row.key));
}

// ── A deleted account ────────────────────────────────────────────────────
// As on the phones (#777): what is kept here for it stays while a sign-in can
// restore the account, and goes after that. `goesAt`: when, in a chunk's row.

// *change* returns a row as it shall be, or null: it goes with its audio.
async function changeRows(change) {
  if (typeof window.indexedDB === 'undefined') return;
  try {
    await transact('readwrite', (chunks, audio) => {
      const all = chunks.getAll();
      all.onsuccess = () => all.result.forEach((row) => {
        const changed = change(row);
        if (changed === null) { chunks.delete(row.key); audio.delete(row.key); }
        else if (changed !== row) chunks.put(changed);
      });
    }, false);
  } catch (_) { /* nothing is kept here */ }
}

/** An account is deleted. The server's words for it: `delete_on`, when it
 * goes for good, and `restorable`: false when nothing brings it back. */
export async function accountDeleted({ user_id: userId, delete_on: deleteOn, restorable }) {
  const goesAt = restorable === false ? 0 : Date.parse(deleteOn);
  if (Number.isNaN(goesAt)) return;
  await changeRows((row) => (row.userId === userId ? { ...row, goesAt } : row));
  await dropEnded();
}

/** At each start of the app. *userId*: who is signed in; that account is
 * there, or there again, and what is kept for it stays. */
export function dropEnded(userId) {
  return changeRows((row) => {
    const { goesAt, ...rest } = row;
    if (goesAt === undefined) return row;
    if (row.userId === userId) return rest;
    return goesAt <= Date.now() ? null : row;
  });
}

// ── Whose recording is it ────────────────────────────────────────────────
// The page that records sends its chunks itself, and holds a lock with the
// recording's name for as long as it lives, so another tab leaves them
// alone. (A browser without Web Locks: both send, which the server takes
// once, and no tab releases the recording.)
const lockName = (sessionId) => `loore-recording-${sessionId}`;
const recordedHere = new Map();  // by recording, its holder's onForget

/** Whether this page records *sessionId*, or still sends it. Then it isn't
 * offered here: the server can't tell it from one that was left behind. */
export const isRecordedHere = (sessionId) => recordedHere.has(sessionId);

/** This page does, until the returned function is called. *onForget*: the
 * person discards it (forgetRecording). */
export function holdRecording(sessionId, onForget) {
  recordedHere.set(sessionId, onForget);
  let letGo;
  const over = new Promise((resolve) => { letGo = resolve; });
  // Resolves once the lock is free again: a tab that looks finds it so.
  const released = navigator.locks?.request
    ? navigator.locks.request(lockName(sessionId), () => over).catch(() => over)
    : over;
  released.then(() => window.dispatchEvent(new Event(AUDIO_LEFT)));
  return () => {
    recordedHere.delete(sessionId);
    letGo();
  };
}

async function lockedNames() {
  try {
    const { held } = await navigator.locks.query();
    return new Set(held.map((lock) => lock.name));
  } catch (_) {
    return null;
  }
}

// One tab at a time sends. Another's turn: *otherwise*.
function alone(work, otherwise) {
  if (!navigator.locks?.request) return work();
  return navigator.locks.request('loore-sends-unsent-audio', { ifAvailable: true },
    (lock) => (lock ? work() : otherwise));
}

// ── Sending ──────────────────────────────────────────────────────────────

let sending = null;

// By chunk, its request under way. A Stop asks for what an earlier page left
// (sendRestOf) while sendKept may be at it: it waits for the same requests.
const onItsWay = new Map();
function sendOnce(row, bytes) {
  if (!onItsWay.has(row.key)) {
    onItsWay.set(row.key, sendPiece({
      ...row, number: row.chunkIndex, blob: new Blob([bytes], { type: row.mimeType }),
    }).finally(() => onItsWay.delete(row.key)));
  }
  return onItsWay.get(row.key);
}

/**
 * Send what earlier pages left for the signed-in account, recording by
 * recording, in order. Ends at the first chunk that finds no answer; the
 * next call goes on there. Resolves with
 * - arrived: per recording that got new audio, and isn't recorded here again:
 *   the server's sentence when the audio became a recording of its own, or null;
 * - unreadable: the recordings with audio the server can't use, which stays
 *   here (unreadableAudio);
 * - waits: null, or why the last recording's audio is not all there:
 *   { reason (NO_ANSWER, SIGNED_OUT, REFUSED), message (the server's words) }.
 */
export function sendKept(userId) {
  if (!sending) {
    const nothing = { arrived: [], unreadable: [], waits: null };
    sending = Promise.resolve(alone(() => send(userId), nothing)).catch((err) => {
      console.warn('[UnsentAudio] Not sent:', err?.name || err);
      return nothing;
    }).finally(() => { sending = null; });
  }
  return sending;
}

/** What an earlier page left of one recording, before this page ends it: its
 * text would lack that. Resolves to sendKept's `waits`. */
export async function sendRestOf(sessionId, userId) {
  try {
    return (await send(userId, sessionId)).waits;
  } catch (err) {
    console.warn('[UnsentAudio] Not sent:', err?.name || err);
    return null;  // this browser keeps nothing
  }
}

async function send(userId, only) {
  const locked = await lockedNames();
  const recordings = new Map();
  const unreadable = new Set();
  (await allChunks()).forEach((row) => {
    if (row.userId !== userId || (only && row.sessionId !== only)) return;
    // What an earlier page left of a recording that goes on here is sent too.
    if (recordedHere.has(row.sessionId) ? row.deviceKey === RECORDING_DEVICE_KEY
      : locked?.has(lockName(row.sessionId))) return;
    if (isSetAside(row)) unreadable.add(row.sessionId);
    else recordings.set(row.sessionId, [...(recordings.get(row.sessionId) || []), row]);
  });
  const arrived = [];
  let waits = null;
  for (const [sessionId, chunks] of recordings) {
    const holders = new Set();  // the recordings on the server that got something
    let message = null;
    waits = null;
    for (const row of chunks) {
      const kept = await transact('readonly', (_, audio) => audio.get(row.key));
      if (!kept) continue;  // discarded meanwhile
      const answer = await sendOnce(row, kept.bytes);
      if (answer.result === HELD) {
        await deleteRows([row.key]);
        if (answer.isNew) holders.add(answer.sessionId);
        // Its sentence about this recording is for the page that recorded:
        // "recording stopped here".
        if (answer.sessionId !== sessionId) message = message || answer.message;
        continue;
      }
      if (answer.result === DISCARDED) {
        await forgetRecording(sessionId);
      } else if (answer.result === UNUSABLE) {
        unreadable.add(sessionId);
        setAside(sessionId, row.chunkIndex);
      } else {
        waits = { reason: answer.result, message: answer.message || null };
      }
      break;
    }
    if (locked) {
      // A chunk is a sign of life: without this it is offered 45 s later.
      for (const holder of [...holders].filter((id) => !recordedHere.has(id))) {
        await api.post(`/drafts/streaming/${holder}/release`
          + `?device_key=${encodeURIComponent(chunks[0].deviceKey)}`).catch(() => {});
      }
    }
    if (holders.size > 0 && (message || !recordedHere.has(sessionId))) arrived.push(message);
    if (waits?.reason === NO_ANSWER) break;
  }
  if (arrived.length > 0) window.dispatchEvent(new Event(AUDIO_ARRIVED));
  return { arrived, unreadable: [...unreadable], waits };
}

/** A recording's audio that the server can't use: { blob, forget }. */
export async function unreadableAudio(sessionId) {
  const rows = (await allChunks()).filter((row) => row.sessionId === sessionId && isSetAside(row));
  const parts = [];
  for (const { key } of rows) {
    parts.push((await transact('readonly', (chunks, audio) => audio.get(key))).bytes);
  }
  return {
    blob: new Blob(parts, { type: rows[0]?.mimeType }),
    forget: () => {
      unreadableFrom.delete(sessionId);
      return deleteRows(rows.map((row) => row.key));
    },
  };
}
