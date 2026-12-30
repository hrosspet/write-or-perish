// The live transcription of a call: a WebSocket from the browser straight to
// OpenAI, opened with a short-lived secret the server made. Sound goes in,
// words come out, per segment (engine.js). The sound of a segment is kept
// until its final words are in: when the connection breaks, a new one is
// opened with a fresh secret and gets it again, so nothing spoken is lost.

import { base64Of, joined } from './pcm';

const RATE = 24000;
// Between a sound that is sent again and the new one.
const PAUSE = RATE / 10;
// The service takes no less than 0.1 s.
const SHORTEST = RATE / 10;

// INTRODUCED HEURISTICS.
// The last words take 0.3 to 0.8 s; without them for this long the
// connection is taken for dead although nothing says so.
export const NO_ANSWER_MS = 6000;
// So often a segment is sent to a service that takes it and says nothing;
// then its words come from the recording.
export const UNANSWERED = 2;
export const OPEN_TIMEOUT_MS = 10000;
// A session ends after 60 minutes: a new one is opened before, in silence.
export const RENEW_AFTER_MS = 50 * 60 * 1000;
// A secret opens connections for five minutes. The server gives only so many
// in an hour, so one is used again: until it is this old, or this many
// connections with it did not open.
export const SECRET_LASTS_MS = 4 * 60 * 1000;
export const SECRET_TRIES = 3;
// The waits between tries.
export const RETRY_MS = [0, 500, 1000, 2000, 4000, 8000, 15000, 30000, 60000];
// A connection that lasted this long was a good one: the waits begin anew.
const GOOD_AFTER_MS = 30 * 1000;

/**
 *   ready                       a promise: before it nothing is opened, and
 *                               the sound is kept
 *   getSecret()                 resolves to {value, url, since}: since when
 *                               it is known, when that was not now
 *   onWords({segment, text, final, lost})  lost: the service gave up on it
 *   onOffline(), onOnline()     onOnline also when the first one is open
 */
export function createTranscriber({
  getSecret, onWords, onOffline, onOnline, ready = null,
  clock = () => Date.now(), Socket = window.WebSocket,
}) {
  let socket = null; // the one in use
  let opening = null; // the one being opened
  let openedAt = 0;
  let isReady = !ready;
  let isFirst = true;
  let isOffline = false;
  let failures = 0;
  let timer = null;
  let closed = false;
  let kept = null;

  let current = 1;
  let segments = []; // those without their final words, in order
  let sent = 0; // samples, for the bill

  const now = () => clock();

  const segmentNow = () => {
    let segment = segments.find((s) => s.number === current);
    if (!segment) {
      segment = {
        number: current, sound: [], samples: 0, itemId: null, text: '', shown: '',
        committed: false, committedAt: null, unanswered: 0,
      };
      segments.push(segment);
    }
    return segment;
  };

  const send = (message) => socket.send(JSON.stringify(message));

  const sendSound = (samples) => {
    // Pieces of at most a second: a kept sentence is several.
    for (let i = 0; i < samples.length; i += RATE) {
      const piece = samples.slice(i, i + RATE);
      sent += piece.length;
      send({ type: 'input_audio_buffer.append', audio: base64Of(piece) });
    }
  };

  const sendCommit = (segment) => {
    if (segment.samples < SHORTEST) sendSound(new Int16Array(SHORTEST - segment.samples));
    send({ type: 'input_audio_buffer.commit' });
    segment.committedAt = now();
  };

  const finished = (segment, text, lost = false) => {
    segments = segments.filter((s) => s !== segment);
    onWords({ segment: segment.number, text, final: true, lost });
  };

  // What was kept is sent at once, and understood one after another, about
  // four times as fast as it was spoken: those that wait for their turn, and
  // the rest of this one, are not late while words come.
  const goesOn = (segment) => {
    segments.forEach((s) => {
      if (s.number >= segment.number && s.committedAt !== null) s.committedAt = now();
    });
  };

  // The service names a segment by its own id, in the order they were sent.
  const segmentOf = (itemId) => {
    const known = segments.find((s) => s.itemId === itemId);
    if (known) return known;
    const next = segments.find((s) => s.itemId === null);
    if (next) next.itemId = itemId;
    return next;
  };

  const onMessage = (data) => {
    let message;
    try { message = JSON.parse(data); } catch (e) { return; }
    const type = message.type || '';
    if (type === 'input_audio_buffer.committed') {
      segmentOf(message.item_id);
    } else if (type.endsWith('input_audio_transcription.delta')) {
      const segment = segmentOf(message.item_id);
      if (!segment) return;
      goesOn(segment);
      segment.text += message.delta || '';
      // Sent again after a break, a segment's words begin anew: what was
      // understood before stays until there is more.
      if (segment.text.length > segment.shown.length) {
        segment.shown = segment.text;
        onWords({
          segment: segment.number, text: segment.text.trim(), final: false, lost: false,
        });
      }
    } else if (type.endsWith('input_audio_transcription.completed')) {
      const segment = segmentOf(message.item_id);
      if (!segment) return;
      goesOn(segment);
      finished(segment, (message.transcript || '').trim());
    } else if (type.endsWith('input_audio_transcription.failed')) {
      const segment = segmentOf(message.item_id);
      if (segment) finished(segment, segment.shown.trim(), true);
    } else if (type === 'error') {
      const code = message.error && message.error.code;
      if (code === 'input_audio_buffer_commit_empty') {
        const segment = segments.find((s) => s.committed && s.itemId === null);
        if (segment) finished(segment, '');
      } else {
        // The kind only: a message may hold what was said.
        console.warn('[call] transcription error', code || 'unknown');
      }
    }
  };

  const drop = (which) => {
    if (!which) return;
    which.onopen = null;
    which.onmessage = null;
    which.onerror = null;
    which.onclose = null;
    try { which.close(); } catch (e) { /* already closed */ }
  };

  const goOffline = () => {
    if (isOffline || closed) return;
    isOffline = true;
    onOffline();
  };

  const changeTo = (next) => {
    drop(socket);
    socket = next;
    opening = null;
    openedAt = now();
    segments.forEach((segment) => {
      segment.itemId = null;
      segment.text = '';
      sendSound(joined(segment.sound));
      if (segment.committed) sendCommit(segment);
    });
    if (isFirst || isOffline) onOnline();
    isFirst = false;
    isOffline = false;
  };

  const retry = () => {
    if (closed || timer || opening) return;
    const wait = RETRY_MS[Math.min(failures, RETRY_MS.length - 1)];
    failures += 1;
    timer = setTimeout(() => {
      timer = null;
      connect();
    }, wait);
  };

  const broken = () => {
    if (now() - openedAt > GOOD_AFTER_MS) failures = 0;
    drop(socket);
    socket = null;
    goOffline();
    retry();
  };

  async function connect() {
    if (closed || opening || !isReady) return;
    const attempt = { cancelled: false };
    opening = attempt;
    const giveUp = () => {
      if (opening !== attempt) return;
      attempt.cancelled = true;
      clearTimeout(attempt.timer);
      drop(attempt.socket);
      if (attempt.key) attempt.key.failed += 1;
      opening = null;
      if (!socket) {
        goOffline();
        retry();
      } else {
        // The new one for the old: tried again in a minute.
        openedAt = now() - RENEW_AFTER_MS + 60000;
      }
    };
    attempt.timer = setTimeout(giveUp, OPEN_TIMEOUT_MS);
    try {
      if (!kept || kept.failed >= SECRET_TRIES || now() - kept.since > SECRET_LASTS_MS) {
        const since = now();
        kept = { since, ...await getSecret(), failed: 0 };
      }
      if (attempt.cancelled || closed) return;
      const key = kept;
      attempt.key = key;
      const next = new Socket(key.url, ['realtime', `openai-insecure-api-key.${key.value}`]);
      attempt.socket = next;
      // The service greets a connection it takes (session.created). One that
      // opens and is closed without a word was refused.
      next.onmessage = (event) => {
        if (attempt.cancelled || closed) { drop(next); return; }
        if (/"type"\s*:\s*"error"/.test(event.data)) { giveUp(); return; }
        clearTimeout(attempt.timer);
        key.failed = 0;
        next.onmessage = (message) => onMessage(message.data);
        next.onerror = null;
        next.onclose = () => { if (socket === next) { socket = null; broken(); } };
        changeTo(next);
      };
      next.onerror = giveUp;
      next.onclose = giveUp;
    } catch (e) {
      giveUp();
    }
  }

  const isOpen = () => !!socket && socket.readyState === 1;

  // The browser says the network is gone or back: no need to wait for the
  // connection to notice.
  const networkLost = () => { if (socket) broken(); };
  const networkBack = () => {
    if (closed || isOpen()) return;
    clearTimeout(timer);
    timer = null;
    connect();
  };
  window.addEventListener('offline', networkLost);
  window.addEventListener('online', networkBack);

  if (ready) ready.then(() => { isReady = true; connect(); }, () => {});
  else connect();

  return {
    // Before the current segment's own sound: *samples*, sent before already,
    // once more, so that both are understood as one.
    again(number, samples) {
      if (closed || number !== current || segments.some((s) => s.number === number)) return;
      this.append(samples);
      this.append(new Int16Array(PAUSE));
    },
    // More of the current segment's sound.
    append(samples) {
      if (closed) return;
      const segment = segmentNow();
      segment.sound.push(samples);
      segment.samples += samples.length;
      if (isOpen()) sendSound(samples);
    },
    // The segment is complete: its final words, please.
    commit(number) {
      if (closed || number !== current) return;
      const segment = segments.find((s) => s.number === number);
      current += 1;
      if (!segment) {
        onWords({ segment: number, text: '', final: true, lost: false });
        return;
      }
      segment.committed = true;
      if (isOpen()) sendCommit(segment);
    },
    // Called several times a second.
    tick() {
      if (closed) return;
      const late = segments.filter((s) => s.committedAt !== null
        && now() - s.committedAt > NO_ANSWER_MS);
      if (isOpen() && late.length) {
        segments.forEach((s) => { s.committedAt = null; });
        broken();
        late.forEach((s) => {
          s.unanswered += 1;
          if (s.unanswered >= UNANSWERED) finished(s, s.shown.trim(), true);
        });
      } else if (isOpen() && !opening && !segments.length
          && now() - openedAt > RENEW_AFTER_MS) {
        connect();
      }
    },
    // The seconds of sound sent since the last time this was asked.
    takeSeconds() {
      const seconds = sent / RATE;
      sent = 0;
      return Math.round(seconds * 10) / 10;
    },
    close() {
      closed = true;
      clearTimeout(timer);
      window.removeEventListener('offline', networkLost);
      window.removeEventListener('online', networkBack);
      if (opening) {
        opening.cancelled = true;
        clearTimeout(opening.timer);
        drop(opening.socket);
      }
      drop(socket);
      socket = null;
      segments = [];
    },
  };
}
