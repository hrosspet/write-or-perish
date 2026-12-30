// What a live call asks of Loore's server (docs/LIVE-CALL.md, "Server").

import api from '../api';
import { closingOf } from './closing';
import { RULES } from './engine';

const BASE = process.env.REACT_APP_BACKEND_URL || '';

const wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

// A request that is finished even when the page closes meanwhile. The
// browser takes 64 KB for these; an entry of an hour is less.
const LASTING = { adapter: 'fetch', fetchOptions: { keepalive: true } };
const lasting = (body) => (new Blob([JSON.stringify(body)]).size < 60000 ? LASTING : {});

// A secret opens connections for five minutes, and an account gets so many in
// an hour. Every press on Record is a call, so the next one uses the last
// one's secret again while it is good.
// INTRODUCED HEURISTIC: this long, so that a connection can still be opened.
// Another tab may have signed out and somebody else in: the server is told
// which call it came with, and gives another account its own.
export const SECRET_KEPT_MS = 3 * 60 * 1000;
let kept = null;

const keepSecret = (secret, callId) => {
  kept = secret ? { ...secret, since: Date.now(), callId } : null;
  return kept;
};

export const startCall = async (nodeId) => {
  const have = kept && Date.now() - kept.since < SECRET_KEPT_MS ? kept : null;
  const { data } = await api.post('/call/start', {
    ...(nodeId ? { node_id: nodeId } : {}),
    ...(have ? { have_secret: true, secret_of: have.callId } : {}),
  });
  const given = data.transcription;
  return { ...data, transcription: given ? keepSecret(given, data.call_id) : have };
};

// The start of a conversation. What is said until its answer comes is kept
// (session.js). Rejects with the server's refusal, or without a *response* when
// there was none. isWanted(): false once nobody waits for it any more.
export const askToStart = (nodeId, isWanted = () => true) => new Promise((resolve, reject) => {
  let isLate = false;
  const timer = setTimeout(() => {
    isLate = true;
    reject(new Error('The call did not start in time'));
  }, RULES.START_WITHIN_MS);
  startCall(nodeId).catch(async (error) => {
    if (error && error.response) throw error;
    await wait(RULES.START_AGAIN_MS);
    if (isLate || !isWanted()) throw error;
    return startCall(nodeId);
  }).then(resolve, reject).finally(() => clearTimeout(timer));
});

export const freshSecret = (callId) => (
  api.post('/call/secret', { call_id: callId })
    .then((res) => keepSecret(res.data.transcription || res.data, callId)));

// What the running recording *session* holds from before its chunk *before*
// was said in *entryId*, which is answered: what comes now belongs under
// *parentId*.
export const letGo = ({
  callId, session, before, entryId, parentId,
}) => {
  const send = () => api.post('/call/recording', {
    call_id: callId, session, before, entry_id: entryId, parent_id: parentId,
  });
  return send().catch((error) => (
    mayPass(error) ? wait(1000).then(send) : null)).catch(() => null);
};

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

// The server's word for a refusal: its *code*, or the 402's *error*.
const codeOf = (data) => data.code
  || (typeof data.error === 'string' && !data.error.includes(' ') ? data.error : null);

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
    code: codeOf(data),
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
 *   isTaken()     whether something else has its words now
 * Resolves to {entryId, replyId, then}, to Stop also with {closing, aloud,
 * tools, code} (engine.js, "answered"; closing.js), or {refused: true, entryId, message, code,
 * ends}.
 */
export async function sendTurn(turn, { onTrouble = () => {}, isTaken = () => false } = {}) {
  let errors = 0;
  for (let i = 0; ; i += 1) {
    try {
      // eslint-disable-next-line no-await-in-loop
      const { data } = await api.post('/call/turn', turn, { ...lasting(turn), timeout: 20000 });
      return {
        entryId: data.entry_id,
        replyId: data.reply_id,
        then: data.then || null,
        ...closingOf(data),
        ...(data.code ? { code: data.code } : {}),
      };
    } catch (error) {
      if (error && error.response) errors += 1;
      if (!mayPass(error) || errors >= SERVER_ERRORS) return refusalOf(error);
      if (isTaken()) return { refused: true, message: null, ends: false };
      onTrouble();
      // eslint-disable-next-line no-await-in-loop
      await wait(TURN_RETRY_MS[Math.min(i, TURN_RETRY_MS.length - 1)]);
      if (isTaken()) return { refused: true, message: null, ends: false };
    }
  }
}

export const stopReply = (replyId, heard, ended = false) => {
  const body = { reply_id: replyId, heard, ...(ended ? { ended: true } : {}) };
  const send = () => api.post('/call/stop', body, lasting(body));
  // Tried once more: it stops a model that costs money.
  return send().catch((error) => (
    mayPass(error) ? wait(1000).then(send).catch(() => {}) : undefined));
};

const endBody = ({
  callId, key, text, parentId, seconds, recording, unheard, session,
}) => ({
  call_id: callId,
  key,
  ...(text ? { text } : {}),
  ...(parentId ? { parent_id: parentId } : {}),
  ...(seconds ? { seconds } : {}),
  // Something was said whose words are not known here.
  ...(recording ? { recording: true } : {}),
  // Maybe something was, and live has no word of it.
  ...(unheard ? { unheard: true } : {}),
  // The recording that ran along: it has them.
  ...(session ? { session } : {}),
});

export const endCall = (end) => (
  api.post('/call/end', endBody(end), { ...lasting(endBody(end)), timeout: 15000 })
    .then((res) => res.data || {}));

// A recording that holds nothing, when no call can say so.
export const discardRecording = (session) => (
  api.delete(`/drafts/streaming/${session}/discard`).catch(() => null));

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
  form.append('audio_file', file, file.type === 'audio/webm' ? 'entry.webm' : 'entry.wav');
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
