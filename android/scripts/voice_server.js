#!/usr/bin/env node
/**
 * A stand-in for Loore's server with a recording along the live conversation
 * (docs/LIVE-CALL.md, "Android"): no model, no payment.
 *
 *   node android/scripts/voice_server.js <folder> [port]
 *
 * It starts `ios/scripts/call_server.js` on the next port, which has the thread, the
 * live turns and the transcription (<folder> is described there), and answers in
 * front of it what that one doesn't know: the running recording, Stop's turn, the
 * reply as after a recording with its speech, and the answer that was spoken over.
 * The recordings' pieces are written to <folder>/recordings/<session>.mp4, as the
 * server would join them.
 *
 * GET /test: what has happened, of both. POST /test also changes `recordingSays`, what
 * a recording is transcribed as, `finalTakes`, ms until Stop's turn is answered, and
 * `justListen`: Loore was asked only to listen. `start` none, limit or thread refuses
 * the recording too, as the server does.
 */
const fs = require('fs');
const http = require('http');
const path = require('path');
const { spawn } = require('child_process');

const folder = path.resolve(process.argv[2]);
const port = Number(process.argv[3]) || 5092;
const inner = port + 1;
const recordings = path.join(folder, 'recordings');
fs.mkdirSync(recordings, { recursive: true });

const mode = {
  down: false, signedOut: false, start: null, recordingSays: 'What the recording holds.', finalTakes: 0, justListen: false,
};
const events = [];
const t0 = Date.now();
const note = (what, more = {}) => events.push({ at: (Date.now() - t0) / 1000, what, ...more });

const child = spawn(process.execPath, [path.join(__dirname, '../../ios/scripts/call_server.js'), folder, String(inner)], { stdio: 'inherit' });
child.on('exit', (code) => process.exit(code || 0));
['SIGINT', 'SIGTERM'].forEach((signal) => process.on(signal, () => { child.kill(); process.exit(0); }));

/** One request to the server behind this one: {status, body}. */
const ask = (method, at, body) => new Promise((resolve, reject) => {
  const req = http.request({ host: '127.0.0.1', port: inner, method, path: at, headers: { 'content-type': 'application/json' } }, (res) => {
    const pieces = [];
    res.on('data', (piece) => pieces.push(piece));
    res.on('end', () => {
      let answer = {};
      try { answer = JSON.parse(Buffer.concat(pieces)); } catch (_) { /* no JSON */ }
      resolve({ status: res.statusCode, body: answer });
    });
  });
  req.on('error', reject);
  req.end(body === undefined ? undefined : JSON.stringify(body));
});

// ── What happened behind ────────────────────────────────────────────────

let seen = 0;
async function gather() {
  const { body } = await ask('GET', '/test');
  events.push(...body.events.slice(seen));
  seen = body.events.length;
  return { mode: { ...body.mode, ...mode }, events, nodes: body.nodes };
}

// ── The recordings ──────────────────────────────────────────────────────

const drafts = new Map(); // session: {id, parent, chunks: Map(index: {bytes, storeOnly}), state, says, entry, reply, isOffered}
const ofCall = new Map(); // call: whether it has an entry
let count = 0;

const file = (sid) => path.join(recordings, `${sid}.mp4`);
function join(sid) {
  const { chunks } = drafts.get(sid);
  // The header is in the first piece, also when its sound was let go of.
  const pieces = [...chunks.entries()].sort(([a], [b]) => a - b).map(([, chunk]) => chunk.bytes);
  fs.writeFileSync(file(sid), Buffer.concat(pieces));
}

/** The one binary field "chunk" and the plain ones of a form. */
function form(type, data) {
  const border = Buffer.from(`--${/boundary=([^;]+)/.exec(type)[1].replace(/"/g, '')}`);
  const fields = {};
  let at = data.indexOf(border);
  while (at >= 0) {
    const next = data.indexOf(border, at + border.length);
    if (next < 0) break;
    const part = data.subarray(at + border.length + 2, next - 2);
    const head = part.indexOf('\r\n\r\n');
    const name = /name="([^"]+)"/.exec(part.toString('latin1', 0, head))[1];
    const value = part.subarray(head + 4);
    fields[name] = name === 'chunk' ? Buffer.from(value) : value.toString();
    at = next;
  }
  return fields;
}

const statusOf = (sid, draft) => ({
  session_id: sid, draft_id: draft.id, streaming_status: draft.state, streaming_mime_type: 'audio/mp4',
  total_chunks: draft.total ?? null, completed_chunks: draft.state === 'completed' ? draft.chunks.size : 0, failed_chunks: 0,
  chunks: [...draft.chunks.keys()].map((index) => ({
    chunk_index: index, status: draft.state === 'completed' ? 'completed' : 'stored', text: null, error: null,
  })),
  content: draft.state === 'completed' ? draft.says : '', user_node_id: draft.entry ?? null, llm_node_id: draft.reply ?? null,
});

/** The recording's own way after Stop: written down whole, and answered. */
async function finalize(sid, parent) {
  const draft = drafts.get(sid);
  draft.state = 'finalizing';
  draft.says = mode.recordingSays;
  join(sid);
  await new Promise((done) => setTimeout(done, 1500));
  const { body } = await ask('POST', '/api/call/turn', { key: `recording ${sid}`, text: draft.says, parent_id: parent, silent: true });
  Object.assign(draft, { state: 'completed', entry: body.entry_id, reply: body.reply_id });
  speak(body.reply_id);
}

// ── The reply as after a recording ──────────────────────────────────────

const spoken = new Map(); // reply: {parts, text, isDone}
function speak(id) {
  if (spoken.has(id)) return;
  const reply = { parts: [], text: '', isDone: false };
  spoken.set(id, reply);
  http.get({ host: '127.0.0.1', port: inner, path: `/api/call/reply/${id}` }, (res) => {
    let rest = '';
    res.setEncoding('utf8');
    res.on('data', (piece) => {
      const lines = (rest + piece).split('\n\n');
      rest = lines.pop();
      lines.forEach((event) => {
        const name = /^event: (.*)$/m.exec(event)[1];
        const data = JSON.parse(/^data: (.*)$/m.exec(event)[1]);
        if (name === 'text') reply.text = data.text;
        if (name === 'part') reply.parts.push(data);
        if (name === 'done') reply.isDone = true;
      });
    });
  });
}
const llmStatus = (id, reply) => ({
  node_id: id, status: reply.isDone ? 'completed' : 'processing', progress: reply.isDone ? 100 : 40,
  tts_task_status: 'processing', tts_streaming: true, ...(reply.isDone && { content: reply.text, node: { id } }),
});
function ttsStream(id, after, res) {
  const reply = spoken.get(id);
  let next = after + 1;
  res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
  const send = (event, data) => res.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
  const timer = setInterval(() => {
    for (; next < reply.parts.length; next += 1) {
      send('chunk_ready', { chunk_index: next, audio_url: reply.parts[next].url, duration: reply.parts[next].seconds });
    }
    if (!reply.isDone) return;
    clearInterval(timer);
    send('all_complete', {});
    res.end();
  }, 200);
  res.on('close', () => clearInterval(timer));
}

// ── The answer that was spoken over ─────────────────────────────────────

const cuts = new Map(); // reply: {heard, ended}
function interrupted(content, { heard, ended }) {
  const isInWord = heard < content.length && /\S/.test(content[heard]) && /\S/.test(content[heard - 1] || ' ');
  const at = isInWord ? content.lastIndexOf(' ', heard) + 1 : heard;
  const [said, rest] = [content.slice(0, at).trim(), content.slice(at).trim()];
  if (!rest) return null;
  const line = ended
    ? (said ? "Loore was stopped here. It didn't say the rest:" : 'Loore was stopped before it spoke. It would have said:')
    : (said ? "You spoke here. Loore didn't say the rest:" : 'You spoke before Loore did. It would have said:');
  return { said, line, rest };
}
function mark(value) {
  if (Array.isArray(value)) value.forEach(mark);
  else if (value && typeof value === 'object') {
    if (cuts.has(value.id) && typeof value.content === 'string') value.interrupted = interrupted(value.content, cuts.get(value.id));
    Object.values(value).forEach(mark);
  }
  return value;
}

// ── The routes ──────────────────────────────────────────────────────────

/** [status, answer], or null: the server behind this one knows it. */
async function route(method, at, body, data, headers) {
  if (at === '/api/drafts/streaming/init') {
    if (['none', 'limit', 'thread'].includes(mode.start)) {
      const refused = await ask('POST', '/api/call/start', {});
      return [refused.status, refused.body];
    }
    count += 1;
    const sid = `recording-${t0}-${count}`;
    drafts.set(sid, { id: count, parent: body.parent_id ?? null, chunks: new Map(), state: 'recording', isOffered: false });
    note('recording begins', { session: sid, parent: body.parent_id ?? null });
    return [201, { session_id: sid, draft_id: count, sse_url: null }];
  }
  if (at === '/api/drafts/interrupted') {
    return [200, [...drafts.entries()].filter(([, d]) => d.isOffered).reverse().map(([sid, d]) => ({
      id: d.id, session_id: sid, parent_id: d.parent, label: 'Voice', content: '', chunk_count: d.chunks.size,
      has_stored_chunks: true, streaming_mime_type: 'audio/mp4', created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(), parent_deleted: false, warning: null,
    }))];
  }
  const [, sid, act] = /^\/api\/drafts\/streaming\/([^/]+)\/([a-z-]+)$/.exec(at) || [];
  if (sid) {
    const draft = drafts.get(sid);
    if (!draft) return [404, { error: 'Session not found' }];
    if (act === 'status') return [200, statusOf(sid, draft)];
    if (act === 'audio-chunk') {
      if (draft.state !== 'recording') return [400, { error: 'The recording is over' }];
      const fields = form(headers['content-type'], data);
      const index = Number(fields.chunk_index);
      const storeOnly = fields.store_only === '1';
      draft.chunks.set(index, { bytes: fields.chunk, storeOnly });
      note('piece', { session: sid, index, storeOnly, bytes: fields.chunk.length });
      return [200, { chunk_index: index, status: 'stored' }];
    }
    if (act === 'finalize') {
      if (draft.state !== 'recording') return [400, { error: 'The recording is over' }];
      draft.isOffered = false;
      draft.total = body.total_chunks;
      note('finalize', { session: sid, pieces: draft.chunks.size, total: body.total_chunks, parent: body.parent_id ?? draft.parent });
      finalize(sid, body.parent_id ?? draft.parent);
      return [202, { session_id: sid, status: 'finalizing' }];
    }
    if (act === 'claim') {
      draft.isOffered = false;
      note('claim', { session: sid });
      return [200, { next_chunk_index: Math.max(-1, ...draft.chunks.keys()) + 1 }];
    }
    if (act === 'release') {
      draft.isOffered = draft.state === 'recording';
      note('release', { session: sid });
      return [200, {}];
    }
    if (act === 'discard') {
      drafts.delete(sid);
      note('discard', { session: sid });
      return [200, {}];
    }
  }
  if (at === '/api/call/recording') {
    const draft = drafts.get(body.session);
    note('let go', { session: body.session, before: body.before, entry: body.entry_id, parent: body.parent_id });
    if (draft) draft.parent = body.parent_id;
    return [200, { parent_id: body.parent_id }];
  }
  if (at === '/api/call/turn') {
    ofCall.set(body.call_id, true);
    if (!body.final) return null;
    const draft = drafts.get(body.session);
    if (mode.finalTakes) await new Promise((done) => setTimeout(done, mode.finalTakes));
    if (draft && draft.state !== 'recording') return [404, { code: 'call_over', error: 'The conversation is over.' }];
    const answer = await ask('POST', at, { ...body, silent: true });
    note('final', { entry: answer.body.entry_id, reply: answer.body.reply_id, session: body.session ?? null });
    if (answer.status === 200) speak(answer.body.reply_id);
    if (draft) {
      join(body.session);
      Object.assign(draft, { state: 'completed', says: body.text, entry: answer.body.entry_id, reply: answer.body.reply_id });
    }
    return [answer.status, answer.body];
  }
  if (at === '/api/call/stop') {
    cuts.set(body.reply_id, { heard: body.heard, ended: !!body.ended });
    return null;
  }
  if (at === '/api/call/end') {
    const draft = drafts.get(body.session);
    const isKept = !!draft && draft.state === 'recording' && (!!body.text || !!body.unheard || !ofCall.get(body.call_id));
    note('left', { session: body.session ?? null, unheard: !!body.unheard, text: body.text ?? null, isKept });
    if (!isKept) {
      if (draft && draft.state === 'recording') drafts.delete(body.session);
      return draft ? [200, { entry_id: null }] : null;
    }
    draft.isOffered = true;
    join(body.session);
    return [200, { entry_id: null, recording: true }];
  }
  if (at === '/api/voice/availability') return [200, { allowed: true }];
  if (at === '/api/tool-approvals') return [200, { pending: [] }];
  const reply = /^\/api\/nodes\/(\d+)\/(llm-status|tts|tts-status)$/.exec(at);
  if (reply && spoken.has(Number(reply[1]))) {
    const id = Number(reply[1]);
    if (reply[2] === 'llm-status') return [200, llmStatus(id, spoken.get(id))];
    if (reply[2] === 'tts') return [202, { status: 'processing' }];
    return [200, { node_id: id, status: 'processing', progress: 50 }];
  }
  return null;
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  const at = url.pathname.replace(/\/$/, '');
  const pieces = [];
  req.on('data', (piece) => pieces.push(piece));
  req.on('end', async () => {
    const data = Buffer.concat(pieces);
    let body = {};
    try { body = JSON.parse(data); } catch (_) { /* a form, or nothing */ }
    const say = (status, answer) => {
      res.writeHead(status, { 'content-type': 'application/json' });
      res.end(JSON.stringify(answer));
    };
    try {
      if (at === '/test') {
        if (req.method === 'POST') {
          Object.keys(mode).filter((name) => name in body).forEach((name) => { mode[name] = body[name]; });
          await ask('POST', '/test', body);
        }
        return say(200, await gather());
      }
      if (mode.down) return req.socket.destroy();
      if (!mode.signedOut) {
        const speech = /^\/api\/sse\/nodes\/(\d+)\/tts-stream$/.exec(at);
        if (speech && spoken.has(Number(speech[1]))) return ttsStream(Number(speech[1]), Number(url.searchParams.get('last_chunk') ?? -1), res);
        const live = mode.justListen && /^\/api\/call\/reply\/(\d+)$/.exec(at);
        if (live) {
          await ask('POST', '/api/call/stop', { reply_id: Number(live[1]), heard: 0 });
          res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
          return res.end('event: listening\ndata: {"until_stop": true}\n\n');
        }
        const answer = await route(req.method, at, body, data, req.headers);
        if (answer) return say(...answer);
        if (req.method === 'GET' && /^\/api\/nodes\/\d+$/.test(at)) {
          const node = await ask('GET', req.url);
          return say(node.status, mark(node.body));
        }
      }
      // Everything else as it came, also a stream.
      const on = http.request({ host: '127.0.0.1', port: inner, method: req.method, path: req.url, headers: req.headers }, (answer) => {
        res.writeHead(answer.statusCode, answer.headers);
        answer.pipe(res);
        answer.on('error', () => res.destroy());
      });
      on.on('error', () => res.destroy());
      res.on('close', () => on.destroy());
      return on.end(data);
    } catch (problem) {
      note('stand-in broke', { path: `${req.method} ${at}`, problem: String(problem) });
      return say(500, { error: String(problem) });
    }
  });
});
server.listen(port, '127.0.0.1', () => console.log(`http://127.0.0.1:${port} in front of ${inner}`));
