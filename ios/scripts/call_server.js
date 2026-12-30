#!/usr/bin/env node
/**
 * A stand-in for Loore's server and the transcription service, for whole live
 * conversations and the recordings along with them, without a model, a microphone
 * or a payment (docs/LIVE-CALL.md, "iPhone").
 *
 *   node ios/scripts/call_server.js <folder> [port]
 *
 * <folder>/conversation.json:
 *   {"user": "ines", "clips": [{"file": "1.wav", "words": [[0.4, "Hi."], …]}],
 *    "replies": [["a word they said", "What Loore answers."], …], "silent": "Take your time.",
 *    "log": [{"at": "2026-12-27T19:10:00Z", "you": "…", "loore": "…"}]}
 *
 * The clips are the ones the app plays as the microphone (-LooreDebugCallSound).
 * The transcription knows them by their samples: a word is understood when the
 * sound at its second has arrived. The reply is the last one whose word was said,
 * else "[listening]" (Loore waits), and "silent" is what it says when the person
 * says nothing more. "[silent until stop]" as an answer: Loore only listens from then
 * on. Its speech is made by macOS `say` into files in <folder>/voice, never aloud; the
 * reply after Stop is a silent file of the same length: Loore's closing turn when it has
 * answered in the conversation ("closing": its words), else the usual one. The recording
 * can't be understood here: its text is every word that was understood and never sent.
 *
 * GET /test: what has happened. POST /test {"down": true, …} changes `mode`.
 */
const fs = require('fs');
const http = require('http');
const path = require('path');
const { execFileSync } = require('child_process');
const WebSocket = require(path.join(__dirname, '../../frontend/node_modules/ws'));

const folder = path.resolve(process.argv[2]);
const port = Number(process.argv[3]) || 5091;
const conversation = JSON.parse(fs.readFileSync(path.join(folder, 'conversation.json')));
const user = conversation.user || 'ines';
const FRAME = 480; // 20 ms at 24 kHz
const MODEL = 'claude-opus-5.5';

const mode = {
  down: false, // no connection at all
  start: null, // a refusal of the conversation's start: none | hour | limit | thread
  record: null, // a refusal of the recording's start, the same
  startTakes: 0, // ms until the conversation's start is answered
  turn: null, // a refusal of a turn: limit
  signedOut: false, // 401 for everything
  aiUsage: 'chat',
  liveCall: true,
  firstWord: 900, // ms until a reply begins
  openAfter: 0, // ms until a recording is open
  startAfter: 0, // ms until the start of a conversation is answered
  offers: false, // recordings that were left are offered as unfinished
  closing: 'aloud', // the closing turn: aloud | silent (only shown) | nothing (to say) | failed
  closingWords: 1500, // ms until its words are there
  closingDone: 6000, // and until its tools are done
  closingCard: false, // and have proposed a change to the todo list
};
const events = [];
const unsent = []; // words that were understood, and are in no entry
const t0 = Date.now();
const note = (what, more = {}) => events.push({ at: (Date.now() - t0) / 1000, what, ...more });

// ── The clips, and what is said in them ─────────────────────────────────

function samplesOf(file) {
  const data = fs.readFileSync(file);
  let at = 12;
  while (data.toString('latin1', at, at + 4) !== 'data') at += 8 + data.readUInt32LE(at + 4);
  const size = data.readUInt32LE(at + 4);
  return new Int16Array(data.buffer.slice(data.byteOffset + at + 8, data.byteOffset + at + 8 + size));
}

const loudness = (frame) => frame.reduce((sum, x) => sum + Math.abs(x), 0) / frame.length;
const QUIET = 120;
const clips = conversation.clips.map(({ file, words }) => {
  const samples = samplesOf(path.join(folder, file));
  // A word is where its sound begins: no silence before it reaches the transcription.
  const loudFrom = (frame) => {
    const from = frame * FRAME;
    return from >= samples.length || loudness(samples.slice(from, from + FRAME)) >= QUIET ? frame : loudFrom(frame + 1);
  };
  return { samples, words: words.map(([second, text]) => ({ frame: loudFrom(Math.round(second * 50)), text })) };
});
const isAt = (frame, clip, at) => {
  const from = at * FRAME;
  if (from + FRAME > clip.samples.length) return false;
  let off = 0;
  for (let i = 0; i < FRAME; i += 4) off += Math.abs(frame[i] - clip.samples[from + i]);
  return off / (FRAME / 4) < 12;
};

// Follows the sound frame by frame: which clip, and where in it. A quiet frame
// can't be placed; the next loud one says where those before it were (`from`).
function createEar() {
  let where = null;
  let unplaced = 0;
  return (frame) => {
    // The app's own pause between a sound that is sent again and the new one.
    if (frame.every((x) => x === 0)) {
      unplaced = 0;
      return (where = null);
    }
    if (where) where = { clip: where.clip, at: where.at + 1, from: where.at + 1 };
    else unplaced += 1;
    if (where && where.at * FRAME >= where.clip.samples.length) {
      where = null;
      unplaced = 1;
    }
    if (loudness(frame) < QUIET) return where;
    if (where && isAt(frame, where.clip, where.at)) return where;
    if (where) unplaced = 1;
    where = null;
    for (const clip of clips) {
      const count = Math.floor(clip.samples.length / FRAME);
      for (let at = 0; at < count; at += 1) {
        if (isAt(frame, clip, at)) return (where = { clip, at, from: at - unplaced + 1 });
      }
    }
    return null;
  };
}

// ── The transcription ───────────────────────────────────────────────────

let items = 0;
const sockets = new Set();
function transcribe(socket) {
  sockets.add(socket);
  socket.on('close', () => sockets.delete(socket));
  const say = (type, more = {}) => socket.readyState === 1 && socket.send(JSON.stringify({ type, ...more }));
  let segment;
  const fresh = () => { items += 1; segment = { id: `item_${items}`, words: [], rest: [], seconds: 0, ear: createEar() }; };
  fresh();
  note('transcription opened');
  say('session.created');
  socket.on('message', (data) => {
    const message = JSON.parse(data);
    if (message.type === 'input_audio_buffer.append') {
      const bytes = Buffer.from(message.audio, 'base64');
      segment.rest.push(...new Int16Array(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length)));
      const mine = segment;
      while (mine.rest.length >= FRAME) {
        const place = mine.ear(mine.rest.splice(0, FRAME));
        mine.seconds += 0.02;
        const heard = place ? place.clip.words.filter((w) => w.frame >= place.from && w.frame <= place.at) : [];
        heard.forEach((word) => {
          mine.words.push(word.text);
          setTimeout(() => say('conversation.item.input_audio_transcription.delta',
            { item_id: mine.id, delta: `${word.text} ` }), 350);
        });
      }
    } else if (message.type === 'input_audio_buffer.commit') {
      const done = segment;
      fresh();
      say('input_audio_buffer.committed', { item_id: done.id });
      const transcript = done.words.join(' ');
      setTimeout(() => {
        note('understood', { transcript, seconds: Math.round(done.seconds * 10) / 10 });
        if (transcript) unsent.push(transcript);
        say('conversation.item.input_audio_transcription.completed', { item_id: done.id, transcript });
      }, 500);
    }
  });
}

// ── The thread ──────────────────────────────────────────────────────────

let ids = 500;
const nodes = new Map();
function add(parent, type, content, at = new Date().toISOString()) {
  ids += 1;
  const node = { id: ids, parent, type, content, at, audio: 0, status: null };
  nodes.set(node.id, node);
  return node;
}
(conversation.log || []).forEach(({ at, you, loore }) => {
  const entry = add(null, 'user', you, at);
  if (loore) add(entry.id, 'llm', loore, at);
});

const childrenOf = (id) => [...nodes.values()].filter((n) => n.parent === id);
// An answer that was spoken over, at the border between two words.
function interrupted(n) {
  if (n.heard === undefined || n.heard >= n.content.length) return {};
  const at = n.heard === 0 ? 0 : n.content.lastIndexOf(' ', n.heard);
  const [said, rest] = [n.content.slice(0, Math.max(0, at)).trim(), n.content.slice(Math.max(0, at)).trim()];
  const line = said ? 'You spoke here. Loore didn\'t say the rest:' : 'You spoke before Loore did. It would have said:';
  return rest ? { interrupted: { said, line, rest } } : {};
}
const base = (n) => ({
  id: n.id,
  content: n.content,
  ...interrupted(n),
  node_type: n.type,
  user_id: n.type === 'llm' ? 30 : 5,
  username: n.type === 'llm' ? MODEL : user,
  llm_model: n.type === 'llm' ? MODEL : null,
  llm_task_status: n.type === 'llm' ? n.status || 'completed' : null,
  created_at: n.at,
  updated_at: n.at,
  ai_usage: mode.aiUsage,
  privacy_level: 'private',
  has_original_audio: n.audio > 0,
  has_tts: false,
  origin: null,
  is_system_prompt: false,
  parent_user_id: 5,
  child_count: childrenOf(n.id).length,
});
const tree = (n) => ({ ...base(n), descendant_count: 0, children: childrenOf(n.id).map(tree) });
function detail(n) {
  const ancestors = [];
  for (let up = nodes.get(n.parent); up; up = nodes.get(up.parent)) ancestors.unshift(base(up));
  return {
    ...base(n), ancestors, children: childrenOf(n.id).map(tree), pinned_at: null, permalink: null,
    in_read_thread: false, read_reply_above: false, user: { id: 5, username: n.type === 'llm' ? MODEL : user },
  };
}
const newestUnder = (n) => childrenOf(n.id).reduce((_, child) => newestUnder(child), n);
const log = () => [...nodes.values()].filter((n) => n.parent === null).reverse().map((n) => ({
  ...base(n), can_rename: true, newest_node_id: newestUnder(n).id, pinned_at: null, preview: n.content.slice(0, 200),
  prompt_key: 'voice', thread_name: null, thread_root_id: n.id, human_owner_username: null,
}));

// ── Loore's answer ──────────────────────────────────────────────────────

const replies = new Map(); // id: {parts, over}
function speech(text) {
  const voice = path.join(folder, 'voice');
  fs.mkdirSync(voice, { recursive: true });
  const name = `${require('crypto').createHash('sha1').update(text).digest('hex').slice(0, 12)}.wav`;
  const file = path.join(voice, name);
  if (!fs.existsSync(file)) execFileSync('say', ['-o', file, '--data-format=LEI16@24000', text]);
  return { url: `/media/voice/${name}`, seconds: samplesOf(file).length / 24000 };
}
// As long, and nothing to hear: the app plays it by the Mac's loudspeaker.
function quiet(text) {
  const name = path.basename(speech(text).url);
  const data = fs.readFileSync(path.join(folder, 'voice', name));
  data.fill(0, data.indexOf('data') + 8);
  fs.writeFileSync(path.join(folder, 'voice', `quiet-${name}`), data);
  return { audio_url: `/media/voice/quiet-${name}`, duration: samplesOf(path.join(folder, 'voice', name)).length / 24000 };
}
const partsOf = (text) => {
  const sentences = text.match(/[^.?!]+[.?!]+\s*/g) || [text];
  return [sentences[0], sentences.slice(1).join('')].filter(Boolean);
};
function answer(entry, silent) {
  const found = conversation.replies.filter(([word]) => entry.content.includes(word)).pop()
    || (silent && ['', conversation.silent || 'Take your time.']);
  const reply = add(entry.id, 'llm', '');
  reply.status = 'processing';
  const untilStop = !!found && found[1] === '[silent until stop]';
  if (!found || untilStop) {
    replies.set(reply.id, { listening: true, untilStop, began: Date.now() });
    nodes.delete(reply.id);
    note('Loore waits', { entry: entry.id });
  } else {
    replies.set(reply.id, { parts: partsOf(found[1]), text: found[1], began: Date.now() });
    note('Loore answers', { entry: entry.id, reply: reply.id });
  }
  return reply.id;
}
// The usual Voice reply, after Stop or a recording.
function usual(entry) {
  const found = conversation.replies.filter(([word, text]) => entry.content.includes(word) && !text.startsWith('['));
  const reply = add(entry.id, 'llm', (found.pop() || ['', conversation.afterStop || 'I have it all.'])[1]);
  note('the usual reply', { entry: entry.id, reply: reply.id });
  return reply.id;
}

// Loore's closing turn, under what it closes: its words come first, then its tools run.
function closes(under) {
  const words = conversation.closing || 'Then sleep on it tonight. What you want to tell her is noted.';
  const reply = add(under ?? null, 'llm', '');
  Object.assign(reply, { status: 'processing', closing: mode.closing, words, began: Date.now() });
  note('the closing turn', { under: under ?? null, reply: reply.id });
  const isAloud = mode.closing === 'aloud';
  if (isAloud) quiet(words);
  if (mode.closing === 'nothing') setTimeout(() => nodes.delete(reply.id), mode.closingWords);
  else if (mode.closing === 'failed') setTimeout(() => { reply.status = 'failed'; }, mode.closingWords);
  else {
    setTimeout(() => { reply.content = words; }, mode.closingWords);
    const card = mode.closingCard ? '\n\n### New Tasks\n- [ ] Call her on Sunday' : '';
    setTimeout(() => { Object.assign(reply, { status: 'completed', content: words + card }); }, mode.closingDone);
  }
  return { reply_id: reply.id, closing: true, aloud: isAloud };
}
// The reply to Stop.
const afterStop = (entry, session) => (recordings.get(session)?.hasAnswer && !recordings.get(session).gaveWay
  ? closes(entry.id) : { reply_id: usual(entry), closing: false });

// As the server's stream: the text as it is written, the parts as they are spoken.
function stream(id, after, res) {
  const reply = replies.get(id);
  res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
  const send = (event, data, number) => res.write(
    `${number === undefined ? '' : `id: ${number}\n`}event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
  const steps = [];
  if (reply.listening) steps.push([mode.firstWord, () => send('listening', reply.untilStop ? { until_stop: true } : {})]);
  else {
    let text = '';
    reply.parts.forEach((part, index) => {
      steps.push([mode.firstWord + index * 700, () => {
        text += part;
        if (nodes.has(id)) nodes.get(id).content = text.trim();
        send('text', { text: text.trim() });
        if (index > after) send('part', { index, ...speech(part.trim()), text: part.trim() }, index);
      }]);
    });
    steps.push([mode.firstWord + reply.parts.length * 700, () => {
      if (nodes.has(id)) nodes.get(id).status = 'completed';
      send('done', { text: reply.text, speech: true, parent_id: id });
    }]);
  }
  const open = steps.map(([ms, act]) => setTimeout(() => !reply.stopped && act(), Math.max(0, reply.began + ms - Date.now())));
  open.push(setTimeout(() => res.end(), Math.max(0, reply.began + steps[steps.length - 1][0] - Date.now()) + 50));
  res.on('close', () => open.forEach(clearTimeout));
}

// ── The routes ──────────────────────────────────────────────────────────

const REFUSALS = {
  none: [403, { code: 'ai_usage_none', error: 'AI usage is set to None, so Loore can’t listen or answer. You can change it in Account.' }],
  hour: [429, { code: 'too_many_secrets', error: 'Too many calls were started in the last hour. You can call again in 12 minutes.', retry_after: 700 }],
  limit: [402, { code: 'spend_cap', error: 'You’ve reached this month’s limit.' }],
  trouble: [502, { error: 'Bad gateway' }],
  thread: [409, { code: 'thread_too_long', error: 'This thread is too long for another reply. Start a new one.' }],
};
const fixture = (name) => JSON.parse(fs.readFileSync(path.join(__dirname, `../LooreTests/Fixtures/${name}.json`)));
const me = () => ({
  ...fixture('dashboard').user, username: user, email: `${user}@example.invalid`, live_call: mode.liveCall,
  voice_mode_enabled: true, default_ai_usage: mode.aiUsage, has_own_entries: true,
});
const secret = () => ({ value: 'secret', url: `ws://127.0.0.1:${port}/transcription`, expires_at: null, model: 'fake' });
const answered = new Map(); // key: the first answer
const recordings = new Map(); // session: {chunks, under, entry, reply, text, isOver}

function route(method, url, body, headers) {
  const at = url.pathname.replace(/\/$/, '');
  const once = (act) => {
    if (!answered.has(body.key)) answered.set(body.key, act());
    return answered.get(body.key);
  };
  if (at === '/api/dashboard') return [200, { user: me(), latest_profile: null }];
  if (at === '/api/updates') return [200, fixture('updates_empty')];
  if (at === '/api/log') return [200, { nodes: log(), has_more: false, next_cursor: null }];
  if (at === '/api/nodes/models') return [200, fixture('models')];
  if (at === '/api/drafts/interrupted') {
    const left = [...recordings].filter(([, r]) => mode.offers && r.isLeft && !r.isOver && r.chunks.length);
    return [200, left.map(([session, r], id) => ({ id, session_id: session, label: 'Voice', content: '', has_stored_chunks: true, parent_deleted: false, chunk_count: r.chunks.length, parent_id: r.under, streaming_mime_type: 'audio/mp4', created_at: new Date(t0).toISOString() }))];
  }
  if (at === '/api/drafts') return [404, { error: 'No draft' }];
  if (at === '/api/voice/timing/clock') return [200, { t: Date.now() / 1000 }];
  if (at === '/api/voice/timing') { note('timing', { reply: body.node_id, marks: body.marks, offset: body.offset_ms, rtt: body.rtt_ms }); return [200, {}]; }
  if (at === '/api/call/start') {
    note('start', { node: body.node_id ?? null, languages: headers['accept-language'] });
    if (mode.start) return REFUSALS[mode.start];
    return [200, { call_id: `call-${Date.now()}`, parent_id: body.node_id ?? null, transcription: secret() }];
  }
  if (at === '/api/call/secret') { note('secret', { languages: headers['accept-language'] }); return [200, secret()]; }
  if (at === '/api/call/turn') return once(() => {
    if (body.final && !body.text && !body.recording) {
      note('turn', { entry: null, parent: body.parent_id ?? null, text: '', final: true });
      const closing = recordings.get(body.session)?.hasAnswer
        ? closes(body.parent_id) : { reply_id: null, closing: false };
      Object.assign(recordings.get(body.session) || {}, { isOver: true, text: '', reply: closing.reply_id });
      return [200, { entry_id: null, ...closing }];
    }
    let entry = nodes.get(body.replaces);
    if (entry) {
      childrenOf(entry.id).forEach((child) => nodes.delete(child.id));
      entry.content = body.text;
    } else entry = add(body.parent_id ?? null, 'user', body.text);
    unsent.length = 0;
    note('turn', { entry: entry.id, parent: entry.parent, replaces: body.replaces ?? null, text: body.text, silent: !!body.silent, final: !!body.final });
    let reply = { reply_id: null };
    if (!mode.turn) reply = body.final ? afterStop(entry, body.session) : { reply_id: answer(entry, body.silent) };
    if (body.final) Object.assign(recordings.get(body.session) || {}, { isOver: true, text: '', entry: entry.id, reply: reply.reply_id });
    else if (nodes.has(reply.reply_id)) Object.assign(recordings.get(body.session) || {}, { hasAnswer: true });
    if (mode.turn) return [REFUSALS[mode.turn][0], { ...REFUSALS[mode.turn][1], entry_id: entry.id, reply_id: null }];
    return [200, { entry_id: entry.id, ...reply }];
  });
  if (at === '/api/call/stop') {
    const [node, reply] = [nodes.get(body.reply_id), replies.get(body.reply_id)];
    note('stop', { reply: body.reply_id, heard: body.heard });
    if (reply) reply.stopped = true;
    if (!node) return [200, { parent_id: null }];
    node.status = 'completed';
    node.heard = body.heard;
    if (!node.content) { nodes.delete(node.id); return [200, { parent_id: node.parent }]; }
    return [200, { parent_id: node.id }];
  }
  if (at === '/api/call/end') return once(() => {
    const entry = body.text ? add(body.parent_id ?? null, 'user', body.text) : null;
    note('end', { entry: entry && entry.id, text: body.text ?? null });
    if (entry) unsent.length = 0;
    return [200, { entry_id: entry && entry.id }];
  });
  // What was answered is let go of.
  if (at === '/api/call/recording') {
    note('let go', { before: body.before, parent: body.parent_id });
    Object.assign(recordings.get(body.session) || {}, { under: body.parent_id });
    return [200, {}];
  }

  // The usual recording.
  if (at === '/api/drafts/streaming/init') {
    if (mode.record) return REFUSALS[mode.record];
    const session = `recording-${recordings.size + 1}`;
    recordings.set(session, { chunks: [], under: body.parent_id ?? null });
    note('recording begins', { session, parent: body.parent_id ?? null });
    return [200, { session_id: session, draft_id: recordings.size }];
  }
  const [, session, what] = at.match(/^\/api\/drafts\/streaming\/([^/]+)\/([a-z-]+)$/) || [];
  if (session) {
    const recording = recordings.get(session);
    if (!recording) return [404, { error: 'Session not found' }];
    if (what === 'audio-chunk') {
      recording.chunks.push(Number(headers['content-length']));
      note('chunk', { session, number: recording.chunks.length - 1, storeOnly: body.storeOnly });
      return [202, {}];
    }
    if (what === 'finalize') {
      const entry = add(recording.under, 'user', unsent.join(' ') || conversation.recorded || 'What I said in the recording.');
      unsent.length = 0;
      recording.gaveWay = !!body.gave_way;
      const { reply_id: reply, ...closing } = afterStop(entry, session);
      Object.assign(recording, { isOver: true, text: entry.content, entry: entry.id, reply, closing });
      note('finalize', { session, entry: entry.id, text: entry.content, parent: entry.parent, gaveWay: recording.gaveWay });
      return [200, {}];
    }
    if (what === 'status') return [200, { session_id: session, streaming_status: recording.isOver ? 'completed' : 'recording', content: recording.text || '', chunks: [], user_node_id: recording.entry, llm_node_id: recording.reply, ...(recording.closing || {}) }];
    note(what, { session });
    if (what === 'release') recording.isLeft = true;
    if (what === 'discard') recordings.delete(session);
    return [200, {}];
  }
  const id = Number(at.split('/').find((x) => /^\d+$/.test(x)));
  if (/^\/api\/call\/entry\/\d+\/audio$/.test(at)) {
    nodes.get(id).audio = headers['content-length'];
    note('recording', { entry: id, bytes: Number(headers['content-length']) });
    return [200, { entry_id: id }];
  }
  if (/^\/api\/nodes\/\d+$/.test(at)) return nodes.has(id) ? [200, detail(nodes.get(id))] : [404, { error: 'Node not found' }];
  if (/llm-status$/.test(at)) {
    const node = nodes.get(id);
    if (node?.closing) {
      const isAloud = node.closing === 'aloud';
      return [200, { node_id: id, status: node.status, ...(node.content ? { content: node.content } : {}), closing: true, aloud: isAloud, warnings: [], tts_streaming: isAloud, tts_task_status: isAloud ? 'processing' : null }];
    }
    return node ? [200, { node_id: id, status: 'completed', content: node.content, warnings: [], tts_streaming: false, tts_task_status: null }] : [404, { error: 'Node not found' }];
  }
  if (/^\/api\/nodes\/\d+\/tts$/.test(at)) return [202, { status: 'started' }];
  if (at === '/api/tool-approvals') return [200, { approvals: [] }];
  if (at === '/api/voice/approval-announcement') return [200, { count: 0 }];
  if (/resolve-quotes$/.test(at)) return [200, fixture('resolve_quotes_empty')];
  return [404, { error: 'Not found' }];
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  const pieces = [];
  req.on('data', (piece) => pieces.push(piece));
  req.on('end', () => {
    let body = {};
    const sent = Buffer.concat(pieces);
    try { body = JSON.parse(sent); } catch (_) { body = { storeOnly: sent.includes('name="store_only"') }; /* a recording, or nothing */ }
    const say = (status, answer) => {
      res.writeHead(status, { 'content-type': 'application/json' });
      res.end(JSON.stringify(answer));
    };
    if (url.pathname === '/test') {
      if (req.method === 'POST') {
        Object.assign(mode, body);
        note('mode', body);
        if (mode.down) { sockets.forEach((s) => s.terminate()); replies.forEach((r) => r.res && r.res.destroy()); }
      }
      return say(200, { mode, events, nodes: [...nodes.values()] });
    }
    if (mode.down) return req.socket.destroy();
    if (mode.signedOut) return say(401, { error: 'Unauthorized' });
    if (url.pathname.startsWith('/media/voice/')) {
      // AVPlayer asks for parts of a file, and plays none that comes without them.
      const data = fs.readFileSync(path.join(folder, 'voice', path.basename(url.pathname)));
      const headers = { 'content-type': 'audio/wav', 'accept-ranges': 'bytes' };
      const [, from, to] = (req.headers.range || '').match(/^bytes=(\d+)-(\d*)$/) || [];
      if (from === undefined) {
        res.writeHead(200, { ...headers, 'content-length': data.length });
        return res.end(data);
      }
      const part = data.subarray(Number(from), to ? Number(to) + 1 : undefined);
      res.writeHead(206, { ...headers, 'content-length': part.length, 'content-range': `bytes ${from}-${Number(from) + part.length - 1}/${data.length}` });
      return res.end(part);
    }
    const follow = url.pathname.match(/^\/api\/call\/reply\/(\d+)$/);
    if (follow) {
      const id = Number(follow[1]);
      if (!replies.has(id)) return say(404, { error: 'Not found' });
      replies.get(id).res = res;
      const last = req.headers['last-event-id'] ?? url.searchParams.get('after');
      return stream(id, last ? Number(last) : -1, res);
    }
    const spoken = url.pathname.match(/^\/api\/sse\/nodes\/(\d+)\/tts-stream$/);
    if (spoken && nodes.has(Number(spoken[1]))) {
      const { content, words, began } = nodes.get(Number(spoken[1]));
      res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
      const say = () => {
        res.write(`event: chunk_ready\ndata: ${JSON.stringify({ chunk_index: 0, ...quiet(words || content) })}\n\n`);
        res.end(`event: all_complete\ndata: ${JSON.stringify({ continuation_node_id: null, preview: (words || content).slice(0, 40) })}\n\n`);
      };
      return words ? setTimeout(say, Math.max(0, began + mode.closingWords - Date.now())) : say();
    }
    const act = () => {
      const [status, answer] = route(req.method, url, body, req.headers);
      if (status === 404) note('not found', { path: `${req.method} ${url.pathname}` });
      if (url.pathname === '/api/drafts/streaming/init') setTimeout(say, mode.openAfter, status, answer);
      else if (url.pathname === '/api/call/start') setTimeout(say, mode.startAfter, status, answer);
      else say(status, answer);
    };
    return url.pathname === '/api/call/start' && mode.startTakes ? setTimeout(act, mode.startTakes) : act();
  });
});
const wss = new WebSocket.Server({ noServer: true });
server.on('upgrade', (req, socket, head) => {
  if (mode.down) return socket.destroy();
  return wss.handleUpgrade(req, socket, head, transcribe);
});
server.listen(port, '127.0.0.1', () => console.log(`http://127.0.0.1:${port}`));
