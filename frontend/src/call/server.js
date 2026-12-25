// What a live call asks of Loore's server (docs/LIVE-CALL.md, "Server").

import api from '../api';

const BASE = process.env.REACT_APP_BACKEND_URL || '';

const wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

// A request that is finished even when the page closes meanwhile. The
// browser takes 64 KB for these; an entry of an hour is less.
const LASTING = { adapter: 'fetch', fetchOptions: { keepalive: true } };
const lasting = (body) => (new Blob([JSON.stringify(body)]).size < 60000 ? LASTING : {});

export const startCall = (nodeId) => (
  api.post('/call/start', nodeId ? { node_id: nodeId } : {}).then((res) => res.data));

export const freshSecret = (callId) => (
  api.post('/call/secret', { call_id: callId })
    .then((res) => res.data.transcription || res.data));

// Whether trying again may help: no answer, a busy server, a server error.
// A refusal that names the entry has kept what was said, and stays.
export const mayPass = (error) => {
  const response = error && error.response;
  if (!response || !response.status) return true;
  if (response.data && response.data.entry_id) return false;
  return response.status === 408 || response.status === 429 || response.status >= 500;
};

export const serverText = (error) => {
  const data = error && error.response && error.response.data;
  return (data && typeof data.error === 'string' && data.error.includes(' ') && data.error)
    || (data && data.message) || null;
};

// INTRODUCED HEURISTIC: the waits between tries of a turn. Without an
// answer at all (no network) it is tried until the call ends; a server
// that answers with an error is asked this many times.
const TURN_RETRY_MS = [400, 1000, 2000, 4000, 8000];
const SERVER_ERRORS = 4;

// What a refused turn means for the call.
export const refusalOf = (error) => {
  const response = (error && error.response) || {};
  const data = response.data || {};
  return {
    refused: true,
    entryId: data.entry_id || null,
    message: serverText(error),
    // Not now and not later in this call: spending, AI usage, a waiting
    // approval. Too many at once (429) passes, and so does a recording
    // without words (422).
    ends: !!response.status && response.status < 500 && ![408, 422, 429].includes(response.status),
  };
};

/**
 * Sends one turn until the server has taken or refused it; the same key
 * every time, so a repeated one makes nothing twice.
 *   onTrouble()   a try has failed, another follows
 *   isTaken()     whether its words were given to the call's end instead
 *   isLast()      whether the call is over: no later turn brings its words,
 *                 so it is tried until the server answers
 * Resolves to {entryId, replyId} or {refused: true, entryId, message, ends}.
 */
export async function sendTurn(turn, {
  onTrouble = () => {}, isTaken = () => false, isLast = () => false,
} = {}) {
  let errors = 0;
  for (let i = 0; ; i += 1) {
    try {
      // eslint-disable-next-line no-await-in-loop
      const { data } = await api.post('/call/turn', turn, { ...lasting(turn), timeout: 20000 });
      return { entryId: data.entry_id, replyId: data.reply_id };
    } catch (error) {
      if (error && error.response) errors += 1;
      if (!mayPass(error) || (errors >= SERVER_ERRORS && !isLast())) return refusalOf(error);
      if (isTaken()) return { refused: true, message: null, ends: false };
      onTrouble();
      // eslint-disable-next-line no-await-in-loop
      await wait(TURN_RETRY_MS[Math.min(i, TURN_RETRY_MS.length - 1)]);
      if (isTaken()) return { refused: true, message: null, ends: false };
    }
  }
}

export const stopReply = (replyId, heard) => {
  const body = { reply_id: replyId, heard };
  const send = () => api.post('/call/stop', body, lasting(body));
  // Tried once more: it stops a model that costs money.
  return send().catch((error) => (
    mayPass(error) ? wait(1000).then(send).catch(() => {}) : undefined));
};

const endBody = ({
  callId, key, text, parentId, seconds, recording,
}) => ({
  call_id: callId,
  key,
  ...(text ? { text } : {}),
  ...(parentId ? { parent_id: parentId } : {}),
  ...(seconds ? { seconds } : {}),
  // Its words follow with the recording.
  ...(recording ? { recording: true } : {}),
});

export const endCall = (end) => (
  api.post('/call/end', endBody(end), { ...lasting(endBody(end)), timeout: 15000 })
    .then((res) => res.data || {}));

// The page closes: no answer is waited for.
export function endCallNow(end) {
  const body = JSON.stringify(endBody(end));
  try {
    if (navigator.sendBeacon && navigator.sendBeacon(
      `${BASE}/api/call/end`, new Blob([body], { type: 'application/json' }))) return true;
  } catch (e) { /* the request below */ }
  endCall(end).catch(() => {});
  return false;
}

export const uploadRecording = ({
  callId, entryId, file, transcribe = false, reply = true, silent = false,
}) => {
  const form = new FormData();
  form.append('call_id', callId);
  form.append('audio_file', file, 'entry.wav');
  if (transcribe && !reply) form.append('reply', '0');
  if (transcribe && silent) form.append('silent', '1');
  return api.post(
    `/call/entry/${entryId}/audio${transcribe ? '?transcribe=1' : ''}`, form,
    { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 600000 },
  ).then((res) => res.data);
};

export const fetchSound = (url) => fetch(
  url.startsWith('/') ? `${BASE}${url}` : url, { credentials: 'include' },
).then((res) => {
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.arrayBuffer();
});

const parse = (event) => {
  try { return JSON.parse(event.data || '{}') || {}; } catch (e) { return {}; }
};

// INTRODUCED HEURISTICS: a stream that says nothing for this long is opened
// again; a reply that brings nothing new for this long won't come, or won't
// go on. A model that looks things up first may take a minute. A stream the
// server refuses is tried this often, once a second (a deploy takes some
// seconds).
const QUIET_STREAM_MS = 45000;
const NO_REPLY_MS = 150000;
const REFUSED_STREAMS = 20;

/**
 * Follows a reply as it is written and spoken. Events: text {text}, part
 * {index, url, seconds, text}, listening, done, failed {error}. The browser
 * opens a broken stream again by itself, and the server then tells
 * everything from the start; what is known already changes nothing.
 * Returns the function that stops following.
 */
export function followReply(replyId, onEvent, { Source = window.EventSource } = {}) {
  let source = null;
  let timer = null;
  let over = false;
  let last = Date.now();
  let refused = 0;
  // The last time there was something new: a stream that is opened again
  // tells everything from the start.
  let newsAt = Date.now();
  const told = new Set();

  const stop = () => {
    over = true;
    clearInterval(timer);
    if (source) source.close();
  };

  const open = () => {
    if (source) source.close();
    last = Date.now();
    source = new Source(`${BASE}/api/call/reply/${replyId}`, { withCredentials: true });
    ['text', 'part', 'listening', 'done', 'failed'].forEach((type) => {
      source.addEventListener(type, (event) => {
        if (over) return;
        last = Date.now();
        if (!told.has(event.data)) newsAt = Date.now();
        told.add(event.data);
        if (['listening', 'done', 'failed'].includes(type)) stop();
        onEvent({ ...parse(event), type, replyId });
      });
    });
    source.onopen = () => { last = Date.now(); refused = 0; };
  };

  timer = setInterval(() => {
    if (over) return;
    const quiet = Date.now() - last;
    const isRefused = source.readyState === 2; // closed by an error
    if (Date.now() - newsAt > NO_REPLY_MS || refused >= REFUSED_STREAMS) {
      stop();
      onEvent({ type: 'failed', replyId, error: null });
    } else if (isRefused ? quiet > 1000 : quiet > QUIET_STREAM_MS) {
      if (isRefused) refused += 1;
      open();
    }
  }, 500);
  open();
  return stop;
}
