/* eslint-env jest */
/* eslint-disable no-await-in-loop */
// A whole call without a browser: the page's side as it is (session, engine,
// transcriber, recordings, server.js) against a simulated person, microphone,
// recording that runs along, OpenAI, Loore server and loudspeaker, with
// everything that can break.
// Every spoken word carries its number in its sound, so that each can be
// looked for in the thread afterwards. Used by simulation.test.js, which
// replaces the modules around it.
import api from '../api';
import { listenTo } from './microphone';
import { createPlayer } from './player';
import { uploadRecording } from './server';
import { createSession } from './session';
import { FRAME } from './voice';

const RATE = 24000;
const FRAME_MS = 20;
const WORD_FRAMES = 22;
const WORD_MS = WORD_FRAMES * FRAME_MS;
const HEARD_FRAMES = 12; // of a word; with fewer it is not understood
const MARK = 32001; // the next sample is a word's number
const CHUNK_MS = 15000; // of the running recording
const TAPE_BYTES = 16; // and its size for each ms (measured in Chrome)

// Always the same numbers for the same seed.
function randomFrom(seed) {
  let a = seed * 7919 + 13;
  return () => {
    a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// Words that are no more alike than real ones; each says its number.
const SYLLABLES = ['ba', 'ko', 'mi', 'tu', 're', 'sha', 'lo', 'ni', 'pe', 'gu', 'va', 'zo', 'di'];
const nameOf = (id) => `${SYLLABLES[id % SYLLABLES.length]}${id}`;
const misheard = (id) => `xe${id}`;
const numbersIn = (text) => ((text || '').match(/[a-z]+\d+/g) || [])
  .map((word) => Number(word.replace(/\D/g, '')));

// The words in a sound: [{id, frames, end}], *end* in samples.
function wordsIn(samples) {
  const found = new Map();
  for (let at = 0; at + 1 < samples.length; at += FRAME) {
    if (samples[at] === MARK) {
      const id = samples[at + 1];
      const word = found.get(id) || { id, frames: 0 };
      word.frames += 1;
      word.end = at + FRAME;
      found.set(id, word);
    }
  }
  return [...found.values()].filter((word) => word.frames >= HEARD_FRAMES);
}

const settled = async () => { for (let i = 0; i < 12; i += 1) await Promise.resolve(); };

export const USUAL = {
  // How the person speaks. Not "conversation": a few words now and then,
  // whatever Loore does. "conversation": whole sentences with breaths in
  // them, and the next ones after Loore has answered.
  conversation: false,
  openaiFails: true, // connections close, or fall silent
  // Loore's server is gone, hangs, answers 502, or does what it is asked and
  // its answer is lost.
  networkFails: true,
  mutes: true,
  end: 'stop', // or 'leave': the page closes
  endAfter: null, // ms after the last word; null: at some moment
  listening: 0.15, // the share of the turns that Loore answers with silence
  untilStop: 0.1, // of these: that it was asked to only listen
  failed: 0.08, // and with an error
  // A conversation that goes on for so many ms, with much interrupting; then
  // the live time is used up ("then", as before the start of a free period).
  lively: null,
  again: 8, // turns that may go on with the last answer (AGAIN_AFTER)
  lateFinal: 0.05, // and of the segments whose words take seconds
  startsWithin: null, // ms the server may take to answer the start; null: at once
  // The way up: [[from ms, kB a second], ...]; null: all of it goes at once.
  link: null,
  // So many bytes of a connection are held by the browser and the system, and
  // are not in its bufferedAmount (measured in Chrome on a Mac: 150 to 300 kB,
  // which is 3 to 4 s of the live sound).
  hidden: 200000,
  // And so many the router holds: a request waits behind them.
  router: 64000,
  exchanges: 4, // of a conversation
};

export async function simulateCall(seed, options = {}) {
  const o = { ...USUAL, ...options };
  jest.useFakeTimers('modern');
  jest.setSystemTime(1.8e12);
  const random = randomFrom(seed);
  const between = (a, b) => a + random() * (b - a);
  const chance = (share) => random() < share;
  const beganAt = Date.now();
  const log = [];
  const note = (what, data = '') => log.push(`${((Date.now() - beganAt) / 1000).toFixed(2)} ${what} ${
    typeof data === 'string' ? data : JSON.stringify(data)}`);
  const later = (ms, then) => setTimeout(then, ms);

  // ── The way up ─────────────────────────────────────────────────────────
  // All that is being sent shares it equally: the live sound (64 kB for a
  // second of it), each entry's own recording, the running one, requests.
  let flows = []; // {queue: [{left, then}], gone}
  const newFlow = () => ({ queue: [], gone: false });
  const bytesOf = (flow) => flow.queue.reduce((sum, { left }) => sum + left, 0);
  let isWide = !o.link; // everything goes at once
  let carried = 0;
  let waiting = []; // {from, then}: requests, once so much was carried
  const rateNow = () => (isWide ? Infinity
    : o.link.filter(([from]) => from <= Date.now() - beganAt).pop()[1]);
  const sendUp = (bytes, flow, then) => {
    if (isWide) { then(); return; }
    flow.queue.push({ left: bytes, then });
    if (!flows.includes(flow)) flows.push(flow);
  };
  const pump = (ms) => {
    let left = rateNow() * ms;
    const arrived = [];
    flows = flows.filter((flow) => !flow.gone && flow.queue.length);
    while (left > 0.5 && flows.length) {
      const each = left / flows.length;
      left = 0;
      flows.forEach((flow) => {
        let share = each;
        while (share > 0 && flow.queue.length) {
          const [first] = flow.queue;
          if (first.left <= share) {
            share -= first.left;
            arrived.push([flow, first.then]);
            flow.queue.shift();
          } else {
            first.left -= share;
            share = 0;
          }
        }
        left += share;
      });
      flows = flows.filter((flow) => flow.queue.length);
    }
    carried += rateNow() * ms - left;
    const next = waiting.filter(({ from }) => !flows.length || carried >= from);
    waiting = waiting.filter((one) => !next.includes(one));
    arrived.forEach(([flow, then]) => { if (!flow.gone) then(); });
    next.forEach(({ then }) => sendUp(1000, newFlow(), then));
  };
  // A small request, or a new connection's first packet.
  const askUp = (then) => {
    if (isWide) { then(); return; }
    waiting.push({
      from: carried + Math.min(o.router, flows.reduce((sum, flow) => sum + bytesOf(flow), 0)), then,
    });
  };

  const spoken = []; // {id, from, sentence, first, last, frames}
  const byId = (id) => spoken.find((word) => word.id === id);

  // ── OpenAI, with the times measured with the real model ────────────────
  // It understands 3.7 times as fast as people speak, from 0.5 s after a
  // segment's first sound. A word is written when the next one was heard;
  // the last one, with its full stop, only after the commit. A segment that
  // begins or ends inside a sentence is understood wrongly there.
  const openai = { up: true, silent: false, sockets: new Set(), seconds: 0, items: 0 };

  class Socket {
    constructor() {
      this.readyState = 0;
      this.item = null;
      this.dead = openai.silent;
      this.flow = newFlow();
      openai.sockets.add(this);
      later(between(80, 400), () => askUp(() => {
        if (this.readyState === 3 || this.dead) return;
        if (openai.silent) { this.dead = true; return; }
        if (!openai.up) { this.lose(); return; }
        this.readyState = 1;
        this.say('session.created');
      }));
    }

    say(type, data) {
      if (this.readyState !== 1 || this.dead || !this.onmessage) return;
      this.onmessage({ data: JSON.stringify({ type, ...data }) });
    }

    lose() {
      if (this.readyState === 3) return;
      this.close();
      if (this.onclose) this.onclose({});
    }

    close() {
      this.readyState = 3;
      this.flow.gone = true;
      openai.sockets.delete(this);
    }

    get bufferedAmount() { return Math.max(0, bytesOf(this.flow) - o.hidden); }

    send(message) {
      if (this.readyState !== 1) throw new Error('not open');
      sendUp(message.length, this.flow, () => this.take(message));
    }

    take(message) {
      if (this.readyState !== 1) return;
      const { type, audio } = JSON.parse(message);
      if (type === 'input_audio_buffer.append') this.append(audio);
      if (type === 'input_audio_buffer.commit') this.commit();
    }

    append(audio) {
      const bytes = Uint8Array.from(atob(audio), (letter) => letter.charCodeAt(0));
      const samples = new Int16Array(bytes.buffer);
      openai.seconds += samples.length / RATE;
      if (this.dead) return;
      if (!this.item) {
        openai.items += 1;
        this.item = {
          id: `i${openai.items}`, sound: [], understood: 0, startsAt: Date.now() + 500, told: 0,
          committedAt: null,
        };
        this.item.timer = setInterval(this.understand.bind(this, this.item), 50);
      }
      for (let i = 0; i < samples.length; i += 1) this.item.sound.push(samples[i]);
    }

    commit() {
      if (this.dead) return;
      const { item } = this;
      this.item = null;
      if (!item) {
        later(50, () => this.say('error', { error: { code: 'input_audio_buffer_commit_empty' } }));
        return;
      }
      item.committedAt = Date.now() + between(250, 350);
      if (chance(o.lateFinal)) item.committedAt += between(1500, 5000);
      this.say('input_audio_buffer.committed', { item_id: item.id });
    }

    understand(item) {
      if (this.readyState !== 1 || this.dead) { clearInterval(item.timer); return; }
      if (Date.now() < item.startsAt) return;
      item.understood = Math.min(item.sound.length, item.understood + 3.7 * RATE * 0.05);
      const words = wordsIn(item.sound);
      const isOver = item.committedAt !== null && Date.now() >= item.committedAt
        && item.understood === item.sound.length;
      const ready = isOver ? words.length : words.slice(0, -1)
        .filter((word) => word.end + 0.25 * RATE <= item.understood).length;
      const text = words.map((word, i) => {
        const { first, last } = byId(word.id);
        const wrong = i === 0 && !first;
        const stop = last || (i === words.length - 1 && item.falseStop);
        return `${wrong ? misheard(word.id) : nameOf(word.id)}${stop ? '.' : ''}`;
      });
      while (item.told < ready) {
        this.say('conversation.item.input_audio_transcription.delta', {
          item_id: item.id, delta: `${item.told ? ' ' : ''}${text[item.told]}`,
        });
        item.told += 1;
      }
      if (item.committedAt === null && item.falseStop === undefined) item.falseStop = chance(0.6);
      if (!isOver) return;
      clearInterval(item.timer);
      later(between(250, 450), () => {
        note('HEARD', `${item.id} ${text.join(' ')}`);
        this.say('conversation.item.input_audio_transcription.completed', {
          item_id: item.id, transcript: text.join(' '),
        });
      });
    }
  }
  window.WebSocket = Socket;

  // ── Loore's server ─────────────────────────────────────────────────────
  const server = {
    mode: 'up', newest: 100, entries: new Map(), answers: new Map(), replies: new Map(),
    requests: [], // [when, url]
    // The recording that runs along: its chunks, the entry it belongs to.
    recording: {
      status: 'recording', chunks: new Map(), gone: 0, link: null, parent: 5,
    },
    final: null, // the key of the turn that Stop sent
    closings: 0, // those without words
    then: null, // the entry the live time ended with, and what came after
    again: 0,
    lastTurnAt: 0,
  };
  const respond = (value, ms) => new Promise((resolve, reject) => {
    later(ms, () => {
      if (value instanceof Error) reject(value);
      else if (server.mode === 'deaf') reject(new Error('Network Error'));
      else resolve({ data: value });
    });
  });
  const httpError = (status, data = {}) => Object.assign(
    new Error(`HTTP ${status}`), { response: { status, data } });
  const newNode = () => { server.newest += 1; return server.newest; };

  const newReply = (entryId) => {
    const reply = {
      id: newNode(), entryId, events: [], sources: new Set(), stopped: false, done: false,
    };
    server.replies.set(reply.id, reply);
    const say = (type, data) => {
      if (reply.stopped) return;
      reply.events.push([type, data]);
      reply.sources.forEach((source) => source.flush());
    };
    const kind = random();
    let at = between(900, 2200);
    if (kind < o.listening) {
      later(at, () => say('listening', chance(o.untilStop) ? { until_stop: true } : {}));
    } else if (kind < o.listening + o.failed) {
      later(at, () => say('failed', { error: 'Loore failed here.' }));
    } else {
      const parts = Array.from({ length: 1 + Math.floor(random() * 3) },
        (_, i) => `Reply ${reply.id} part ${i} says something calm.`);
      const text = parts.join(' ');
      later(at, () => say('text', { text }));
      parts.forEach((part, index) => {
        at += between(500, 1500);
        later(at, () => say('part', {
          index, url: `/m/${reply.id}/${index}`, seconds: 2, text: part,
        }));
      });
      later(at + between(20, 300), () => {
        reply.done = !reply.stopped;
        say('done', { text, speech: true });
      });
    }
    return reply.id;
  };
  const stopReply = (id, heard = 0) => {
    const reply = server.replies.get(id);
    if (reply) Object.assign(reply, { stopped: true, unheard: heard === 0 });
  };
  // Whether Stop brings Loore's closing turn (live_call_closing.is_closing).
  const isClosing = () => [...server.replies.values()].some((reply) => !reply.unheard
    && reply.events.some(([type]) => type === 'text'));

  const replaceReply = (id) => {
    server.replies.forEach((reply) => { if (reply.entryId === id) stopReply(reply.id); });
  };

  // What the recording holds, joined with the entry it belongs to
  // (live_call_turns.words_of_recording).
  const finalize = () => {
    const { recording } = server;
    if (recording.status !== 'recording') return;
    recording.status = 'completed';
    server.final = 'the recording';
    // The word of each frame, in order.
    const frames = [...recording.chunks].sort(([a], [b]) => a - b).flatMap(([, all]) => all);
    const heard = [...new Set(frames)]
      .filter((id) => frames.filter((other) => other === id).length >= HEARD_FRAMES);
    const entry = server.entries.get(recording.link);
    note('FINALIZED', { link: recording.link, parent: recording.parent, heard });
    const write = (words, parent) => {
      if (words.length) {
        server.entries.set(newNode(), { text: words.map(nameOf).join(' '), parent });
      }
    };
    if (!entry) {
      write(heard, recording.parent);
      return;
    }
    const known = numbersIn(entry.text);
    const answer = [...server.replies.values()]
      .find((reply) => reply.entryId === recording.link && !reply.stopped);
    if (answer && answer.done) {
      write(heard.filter((id) => !known.includes(id)), answer.id);
      return;
    }
    replaceReply(recording.link);
    const stays = known.filter((id) => !heard.includes(id));
    entry.text = [...stays, ...heard].map(nameOf).join(' ');
    entry.waits = false;
  };

  const takeTurn = (body) => {
    const id0 = body.replaces ?? (server.answers.get(body.after) || {}).entry_id;
    let id = id0;
    if (id) {
      replaceReply(id);
      server.entries.get(id).text = body.text;
    } else {
      id = newNode();
      server.entries.set(id, { text: body.text, parent: body.parent_id });
    }
    if (body.recording) server.entries.get(id).waits = true;
    if (body.session && server.recording.status === 'recording') {
      server.recording.link = id;
      if (body.final) server.recording.status = 'completed';
    }
    if (body.final) server.final = body.key;
    server.lastTurnAt = Date.now();
    if (server.then) server.again += 1;
    const answer = {
      entry_id: id,
      reply_id: body.recording ? null : newReply(id),
      ...(body.final ? { closing: isClosing(), aloud: true } : {}),
    };
    if (o.lively && !body.final && Date.now() - beganAt > o.lively) {
      answer.then = 'record';
      server.then = server.then || id;
    }
    note('TURN', { ...answer, text: body.text, recording: body.recording, silent: body.silent });
    return answer;
  };
  // Stop, and nothing is unanswered.
  const takeStop = (body) => {
    const { recording } = server;
    server.final = body.key;
    if (recording.status === 'recording') recording.status = recording.link ? 'completed' : 'dropped';
    server.closings += 1;
    const answer = isClosing() ? {
      entry_id: null, reply_id: newNode(), closing: true, aloud: true,
    } : { entry_id: null, reply_id: null, closing: false };
    note('CLOSES', answer);
    return answer;
  };
  const takeEnd = (body) => {
    let id = null;
    const { recording } = server;
    const isUnheard = !!body.unheard || !server.entries.size;
    const isUnsent = !!(body.text || body.recording);
    const isThere = recording.status === 'recording';
    if (isThere && isUnheard && !isUnsent) {
      if (body.parent_id) recording.parent = body.parent_id;
      note('END', { left: true });
      return { entry_id: null, recording: true };
    }
    if (isThere && !isUnsent) recording.status = recording.link ? 'completed' : 'dropped';
    if (isThere && isUnsent && recording.chunks.size) {
      if (body.parent_id) recording.parent = body.parent_id;
      note('END', { left: true, text: body.text });
      return { entry_id: null, recording: true };
    }
    if (isUnsent) {
      const [newestId, newest] = [...server.entries].pop() || [];
      if (newest && newest.text === body.text && newest.parent === body.parent_id) {
        id = newestId;
      } else {
        id = newNode();
        server.entries.set(id, {
          text: body.text || '', parent: body.parent_id, waits: !!body.recording,
        });
      }
    }
    if (isThere && isUnsent) recording.link = id;
    note('END', { id, text: body.text, recording: body.recording, parent: body.parent_id });
    return { entry_id: id };
  };

  const isBroken = (request) => {
    if (server.mode === 'gone') return respond(new Error('Network Error'), between(5, 200));
    if (server.mode === 'hang') return respond(new Error('timeout'), request === 'turn' ? 20000 : 15000);
    if (server.mode === '502') return respond(httpError(502), between(20, 200));
    return null;
  };
  const takeRequest = (url, body) => {
    server.requests.push([Date.now(), url]);
    const broken = isBroken(url === '/call/turn' ? 'turn' : url);
    if (broken) return broken;
    const ms = between(60, 500);
    if (url === '/call/secret') return respond({ value: 's', url: 'wss://x', expires_at: 0 }, ms);
    if (server.answers.has(body.key)) return respond(server.answers.get(body.key), ms);
    let answer = {};
    if (url === '/call/recording') {
      const { recording } = server;
      if (recording.status !== 'recording') return respond(httpError(404), ms);
      recording.gone = Math.max(recording.gone, body.before);
      recording.chunks.forEach((_, index) => {
        if (index < body.before) recording.chunks.delete(index);
      });
      recording.parent = body.parent_id;
      if (recording.link === body.entry_id) recording.link = null;
      note('LETS GO', { before: body.before, entry: body.entry_id });
    } else if (url === '/call/turn') {
      if (!body.text && !body.recording && !body.final) {
        return respond(httpError(400, { error: 'There are no words.', code: 'empty' }), ms);
      }
      if (server.final) return respond(httpError(404, { code: 'call_over' }), ms);
      if (server.then && !body.final && server.again >= o.again) {
        note('LIVE OVER');
        return respond(httpError(409, { code: 'live_over' }), ms);
      }
      answer = body.text || body.recording ? takeTurn(body) : takeStop(body);
    } else if (url === '/call/stop') {
      stopReply(body.reply_id, body.heard);
      note('STOP', { id: body.reply_id, heard: body.heard });
    } else if (url === '/call/end') answer = takeEnd(body);
    if (body.key) server.answers.set(body.key, answer);
    return respond(answer, ms);
  };
  api.post.mockImplementation((url, body) => (isWide ? takeRequest(url, body)
    : new Promise((resolve) => { later(between(0, 300), () => askUp(resolve)); })
      .then(() => takeRequest(url, body))));
  uploadRecording.mockImplementation(async ({ entryId, file, transcribe, reply = true }) => {
    server.requests.push([Date.now(), 'recording']);
    const broken = isBroken('recording');
    if (broken) await broken;
    if (!isWide) await new Promise((resolve) => { sendUp(file.size, newFlow(), resolve); });
    const entry = server.entries.get(entryId);
    const answer = { entry_id: entryId };
    if (transcribe) {
      answer.text = wordsIn(file.samples).map((word) => nameOf(word.id)).join(' ');
      if (!answer.text) {
        await respond(httpError(422, {
          error: 'No words here.', entry_id: entryId, code: 'no_words',
        }), 1000);
      }
      // What the entry says that is not in the recording stays before it.
      const heard = numbersIn(answer.text);
      const stays = numbersIn(entry.text).filter((n) => !heard.includes(n)).map(nameOf);
      if (entry.waits) {
        Object.assign(entry, { text: [...stays, answer.text].join(' '), waits: false });
      }
      if (reply) {
        const started = [...server.replies.values()]
          .find((one) => one.entryId === entryId && !one.stopped);
        answer.reply_id = started?.id ?? (server.final ? null : newReply(entryId));
      }
      note('TRANSCRIBED', answer);
    }
    return (await respond(answer, transcribe ? between(1000, 3000) : 300)).data;
  });

  class Source {
    constructor(url) {
      this.listeners = {};
      this.told = 0;
      this.readyState = 0;
      this.reply = server.replies.get(Number(url.split('/').pop()));
      later(server.mode === 'up' ? 50 : 100, () => {
        if (this.readyState === 2) return;
        this.readyState = server.mode === 'up' ? 1 : 2;
        if (this.readyState === 2) return;
        if (this.onopen) this.onopen();
        if (this.reply) this.reply.sources.add(this);
        this.flush();
      });
    }

    addEventListener(type, listener) { this.listeners[type] = listener; }

    flush() {
      while (this.reply && this.readyState === 1 && server.mode === 'up'
        && this.told < this.reply.events.length) {
        const [type, data] = this.reply.events[this.told];
        this.told += 1;
        this.listeners[type]({ data: JSON.stringify(data) });
      }
    }

    close() {
      this.readyState = 2;
      if (this.reply) this.reply.sources.delete(this);
    }
  }
  window.EventSource = Source;

  // ── The loudspeaker ────────────────────────────────────────────────────
  let sound = null; // {id, parts, begun, sounded, part, at}
  let voiceEndedAt = 0;
  const begins = []; // [when, reply]
  createPlayer.mockImplementation((told) => ({
    analyser: null,
    load({ replyId, index }) {
      if (!sound || sound.id !== replyId) {
        sound = { id: replyId, parts: [], begun: false, sounded: false, part: 0, at: 0 };
      }
      const part = { ready: false, length: between(1500, 3500) };
      sound.parts[index] = part;
      later(between(60, 300), () => { part.ready = true; });
    },
    begin(id) {
      if (!sound || sound.id !== id || sound.begun) return;
      sound.begun = true;
      begins.push([Date.now(), id]);
      note('BEGIN', String(id));
    },
    step() {
      const part = sound && sound.begun && !sound.held && sound.parts[sound.part];
      if (!part || !part.ready) return;
      if (!sound.sounded) {
        sound.sounded = true;
        told.onSounding(sound.id);
      }
      voiceEndedAt = Date.now();
      sound.at += FRAME_MS;
      if (sound.at < part.length) return;
      sound.part += 1;
      sound.at = 0;
      told.onHeard(sound.id, sound.part - 1);
    },
    quieter() {},
    hold() { if (sound && sound.sounded) sound.held = true; },
    louder() {
      if (!sound || !sound.held) return;
      sound.held = false;
      sound.at = Math.max(0, sound.at - 600);
    },
    silence() { sound = null; },
    position() {
      if (!sound || !sound.sounded) return null;
      const part = sound.parts[sound.part];
      return {
        part: Math.min(sound.part, sound.parts.length - 1),
        share: part ? sound.at / part.length : 1,
      };
    },
    isSounding: () => !!(sound && sound.sounded),
    close() { sound = null; },
  }));

  // ── The microphone, and the recording that runs along ──────────────────
  // Its chunks go out as useStreamingTranscription sends them: five tries,
  // and those that failed again when the network is back.
  let microphone = null;
  const tape = {
    on: true, muted: false, frames: [], next: 0, since: 0, uploads: [], failed: [],
  };
  const upload = async (index, frames, bytes = 0) => {
    if (!isWide) await new Promise((resolve) => { sendUp(bytes, newFlow(), resolve); });
    for (const pause of [2000, 4000, 8000, 16000, 0]) {
      if (server.mode === 'up' || server.mode === 'deaf') {
        await new Promise((resolve) => { later(between(100, 500), resolve); });
        const { recording } = server;
        if (recording.status === 'recording' && index >= recording.gone) {
          recording.chunks.set(index, frames);
        }
        if (server.mode === 'up') return;
      } else await new Promise((resolve) => { later(200, resolve); });
      if (pause) await new Promise((resolve) => { later(pause, resolve); });
    }
    tape.failed.push([index, frames]);
  };
  const cutTape = () => {
    if (tape.since) {
      tape.uploads.push(upload(tape.next, tape.frames, tape.since * TAPE_BYTES));
      tape.next += 1;
    }
    Object.assign(tape, { frames: [], since: 0 });
  };
  const retryFailed = () => {
    tape.failed.splice(0).forEach(([index, frames]) => tape.uploads.push(upload(index, frames)));
  };
  const recorder = {
    session: () => 'rec',
    stream: () => ({}),
    next: async () => { cutTape(); return tape.next; },
    mute: (on) => { tape.muted = on; },
    again: async () => ({}),
    stop: async () => { if (tape.on) { tape.on = false; cutTape(); } },
    saved: async () => { cutTape(); await Promise.all(tape.uploads); },
  };
  listenTo.mockImplementation(async (context, stream, told) => {
    microphone = { onFrame: told.onFrame, open: true, close() { this.open = false; } };
    return microphone;
  });

  // ── What the person says, and what breaks ──────────────────────────────
  let nextId = 1;
  let nextSentence = 1;
  const say = (at, count, pauseAfter, isSentence) => {
    let from = at;
    for (let i = 0; i < count; i += 1) {
      spoken.push({
        id: nextId, from, sentence: nextSentence, first: i === 0,
        last: isSentence && i === count - 1, frames: 0,
      });
      nextId += 1;
      from += WORD_MS + (i < count - 1 ? pauseAfter(i) : 0);
    }
    nextSentence += 1;
    return from;
  };
  // ASSUMED, not measured: 35 breaths in 100 sentences, of 0.3 to 1.3 s, and
  // 0.3 to 2 s between two sentences, most often about 0.7 s.
  const about = (middle, spread) => middle * Math.exp(
    spread * Math.sqrt(-2 * Math.log(1 - random())) * Math.cos(2 * Math.PI * random()));
  const breath = () => Math.min(1300, Math.max(300, about(600, 0.4)));
  const stopBetween = () => Math.min(2000, Math.max(300, about(700, 0.45)));
  const exchanges = []; // [{from, until, sentences}]
  const sayExchange = (at) => {
    const sentences = 1 + Math.floor(random() * 4);
    let from = at;
    for (let i = 0; i < sentences; i += 1) {
      const count = 5 + Math.floor(random() * 9);
      const breathAt = chance(0.35) ? 1 + Math.floor(random() * (count - 2)) : -1;
      from = say(from, count, (k) => (k === breathAt ? breath() : 40), true);
      if (i < sentences - 1) from += stopBetween();
    }
    exchanges.push({ from: at, until: from });
  };

  const plan = []; // [when, what]
  let endAt;
  if (o.conversation || o.lively) {
    sayExchange(800);
    endAt = Infinity;
  } else {
    let at = 600;
    const times = 2 + Math.floor(random() * 6);
    for (let i = 0; i < times; i += 1) {
      at = say(at, 1 + Math.floor(random() * 6),
        () => (chance(0.15) ? between(150, 550) : 40), chance(0.5));
      at += chance(0.5) ? between(400, 3000) : between(3000, 11000);
    }
    const until = spoken[spoken.length - 1].from + WORD_MS;
    if (o.endAfter !== null) endAt = until + o.endAfter;
    else endAt = chance(0.35) ? between(until * 0.3, until) : until + between(0, 9000);
  }

  const breaks = (kinds, apply) => {
    const last = Math.min(endAt, 60000) + 5000;
    let at = between(0, 15000);
    while (at < last) {
      const kind = kinds[Math.floor(random() * kinds.length)];
      const ms = chance(0.5) ? between(200, 3000) : between(3000, 25000);
      plan.push([at, () => apply(kind)], [at + ms, () => apply('up')]);
      at += ms + between(3000, 30000);
    }
  };
  const openaiIs = (how) => {
    note('OPENAI', how);
    openai.up = how === 'up';
    openai.silent = how === 'silent';
    if (how === 'close') [...openai.sockets].forEach((socket) => socket.lose());
    if (how === 'silent') openai.sockets.forEach((socket) => { socket.dead = true; });
  };
  const serverIs = (how) => {
    note('SERVER', how);
    server.mode = how;
    if (how === 'up') { retryFailed(); return; }
    server.replies.forEach((reply) => reply.sources.forEach((source) => { source.readyState = 2; }));
  };
  if (o.openaiFails && chance(0.6)) breaks(['close', 'silent'], openaiIs);
  if (o.networkFails && chance(0.5)) breaks(['gone', 'hang', '502', 'deaf'], serverIs);

  // ── The call, and the page around it (useVoiceSession) ─────────────────
  const over = [];
  let state = null;
  let isAlone = false; // the recording goes on without the call
  let ended = false;
  let endedItselfAt = null; // the call, without anybody pressing Stop
  // The usual Stop of a recording.
  const stopRecording = async () => {
    isAlone = false;
    note('FINALIZES');
    await recorder.stop();
    await Promise.all(tape.uploads);
    server.requests.push([Date.now(), 'finalize']);
    if (server.mode === 'up' || server.mode === 'deaf') finalize();
  };
  Object.defineProperty(window, 'crypto', {
    value: { getRandomValues: (array) => array.fill(7) }, configurable: true,
  });
  const ON = { call_id: 'c', parent_id: 5, transcription: { value: 's', url: 'wss://x' } };
  const startsAfter = o.startsWithin === null ? 0 : between(0, o.startsWithin);
  const session = createSession({
    context: {
      state: 'running', addEventListener() {}, removeEventListener() {},
      resume: () => Promise.resolve(), close: () => Promise.resolve(),
    },
    recorder,
    nodeId: 5,
    starting: o.startsWithin === null ? Promise.resolve(ON) : new Promise((resolve) => {
      later(startsAfter, () => { note('STARTED'); resolve(ON); });
    }),
    onView(view) {
      const next = `${view.state}${view.note ? ` (${view.note.slice(0, 30)})` : ''}`;
      if (next !== state) note('state', next);
      state = next;
    },
    onOver(how) {
      over.push(how);
      note('OVER', how);
      const isOver = how.reason !== 'recording' || how.why === 'finalize';
      if (isOver && !ended) endedItselfAt = Date.now() - beganAt;
      if (how.reason !== 'recording') tape.on = false;
      else if (how.why === 'finalize') stopRecording();
      else isAlone = true;
    },
  });
  const player = createPlayer.mock.results[createPlayer.mock.results.length - 1].value;
  await session.open();
  await settled();

  let muted = false;
  if (o.mutes && !o.conversation && !o.lively && chance(0.3)) {
    const at = between(0, endAt);
    plan.push([at, () => { muted = true; note('MUTES'); session.mute(true); }]);
    plan.push([at + between(500, 5000), () => {
      muted = false; note('UNMUTES'); session.mute(false);
    }]);
  }
  const endCall = () => {
    ended = true;
    note('ENDS', o.end);
    if (o.end === 'leave') {
      session.leave();
      Object.assign(tape, { on: false, frames: [] });
    } else if (isAlone) stopRecording();
    else session.stop();
  };

  // The next exchange, when Loore has answered (or nothing comes).
  const goOn = (t) => {
    const { until } = exchanges[exchanges.length - 1];
    if (t < until + 1000) return;
    const answered = begins.filter(([when]) => when - beganAt > until).pop();
    // Between two parts of the answer there may be a second of silence.
    if (answered ? Date.now() - Math.max(answered[0], voiceEndedAt) < 2000
      : t < until + 15000) return;
    if (exchanges.length < o.exchanges) sayExchange(t + 100);
    else endAt = t;
  };

  // They fall into Loore's words most of the time, soon after it began, and
  // else answer quickly.
  let next = null;
  let interrupted = 0;
  const goOnLively = (t) => {
    if (isAlone || over.length) { endAt = t; return; }
    const { until } = exchanges[exchanges.length - 1];
    if (t < until) return;
    const answered = begins.filter(([when]) => when - beganAt > until).pop();
    if (next === null && answered) next = chance(0.7) ? t + between(200, 2000) : Infinity;
    const isSilent = Date.now() - Math.max(voiceEndedAt, beganAt + until) > 1000;
    if (next !== null ? t >= next || (next === Infinity && isSilent) : t > until + 12000) {
      if (next !== null && !isSilent) interrupted += 1;
      next = null;
      sayExchange(t + 20);
    }
  };

  // Stop as Loore begins to speak: that answer is said to its end.
  const isBeingSaid = () => state === 'speaking' && !over.length;
  for (let t = 0; t < endAt + 9000 || (isBeingSaid() && t < endAt + 60000); t += FRAME_MS) {
    const now = t;
    plan.filter(([when]) => when > now - FRAME_MS && when <= now).forEach(([, what]) => what());
    if (o.lively && !ended) goOnLively(t);
    else if (o.conversation && !ended) goOn(t);
    if (!ended && t >= endAt) endCall();
    const word = spoken.find((w) => now >= w.from && now < w.from + WORD_MS);
    const samples = new Int16Array(FRAME);
    const loud = word ? 5000 + 6000 * Math.abs(Math.sin((t - word.from) / 40 + 0.4)) : 12;
    for (let i = 0; i < FRAME; i += 1) samples[i] = loud * Math.sin(i / 4);
    if (word) {
      if (t < word.from + FRAME_MS) note('says', `${nameOf(word.id)}${word.last ? '.' : ''}`);
      samples[0] = MARK;
      samples[1] = word.id;
      if (!muted && !ended) word.frames += 1;
    }
    jest.advanceTimersByTime(FRAME_MS);
    pump(FRAME_MS);
    player.step();
    const heard = tape.muted ? new Int16Array(FRAME) : samples;
    if (tape.on) {
      if (word && !tape.muted) tape.frames.push(word.id);
      tape.since += FRAME_MS;
      if (tape.since >= CHUNK_MS) cutTape();
      if (microphone.open) microphone.onFrame(heard);
    }
    await settled();
  }

  // Everything works again, and time passes.
  const isStillOn = tape.on || microphone.open;
  const requestsDuring = server.requests.length;
  openaiIs('up');
  serverIs('up');
  isWide = true;
  pump(1);
  for (let i = 0; i < 200; i += 1) { jest.advanceTimersByTime(1000); await settled(); }
  const socketsLeft = openai.sockets.size;
  const requestsThen = server.requests.length;
  for (let i = 0; i < 60; i += 1) { jest.advanceTimersByTime(5000); await settled(); }
  // What the page could not finish it offers when it is opened again.
  const isLeft = server.recording.status === 'recording' && server.recording.chunks.size > 0;
  if (isLeft) finalize();

  // ── What must be true ──────────────────────────────────────────────────
  const problems = [];
  const entries = [...server.entries].map(([id, entry]) => ({ id, ...entry }));
  const places = new Map();
  entries.forEach(({ id, text }) => numbersIn(text).forEach((n) => {
    places.set(n, [...(places.get(n) || []), id]);
  }));
  spoken.forEach((word) => {
    const at = places.get(word.id) || [];
    // A page that closes loses what the recorder had not sent yet, as ever.
    const mayBeLost = o.end === 'leave' && word.from > endAt - CHUNK_MS - WORD_MS;
    if (word.frames >= WORD_FRAMES && !at.length && !mayBeLost) problems.push(`LOST ${word.id}`);
    if (at.length > 1) problems.push(`DOUBLED ${word.id} in ${at}`);
  });
  const order = entries.flatMap(({ text }) => numbersIn(text));
  if (order.some((n, i) => i && n < order[i - 1])) problems.push(`ORDER ${order}`);
  if (isStillOn) problems.push('MICROPHONE ON');
  // Nobody has spoken for three minutes: only then does it end by itself.
  const speaksLast = spoken.some((word) => word.frames && endedItselfAt !== null
    && word.from <= endedItselfAt && word.from > endedItselfAt - 60000);
  if (speaksLast) problems.push(`ENDED ITSELF at ${endedItselfAt}`);
  if (socketsLeft) problems.push('SOCKET OPEN');
  if (server.requests.length !== requestsThen) problems.push('REQUESTS GO ON');
  if (requestsDuring > 45 + 14 * exchanges.length) problems.push(`REQUESTS ${requestsDuring}`);
  if (over.length !== (o.end === 'leave' && !isAlone ? 0 : 1)) problems.push(`OVER ${over.length}`);
  // One answer to an entry; and only the last entry may be without one.
  const standing = [...server.replies.values()].filter((reply) => !reply.stopped);
  const twice = standing.filter((reply, i) => (
    standing.findIndex((other) => other.entryId === reply.entryId) !== i));
  if (twice.length) problems.push(`TWO REPLIES ${twice.map((reply) => reply.entryId)}`);
  if (server.closings > 1) problems.push(`CLOSED ${server.closings} TIMES`);

  // ── How well it went ───────────────────────────────────────────────────
  const talked = spoken.filter((word) => word.frames).length * (WORD_MS + 40) / 1000;
  const turns = server.requests.filter(([, url]) => url === '/call/turn')
    .map(([when]) => when - beganAt);
  const measures = {
    answered: [], // how long each answer's voice took
    talked, sent: openai.seconds, turns: exchanges.length, waits: [], dropped: 0, brokenIn: 0,
    sentences: 0, pieces: 0, misheard: 0, words: spoken.length, interrupted,
  };
  exchanges.forEach(({ from, until }, i) => {
    const next = i + 1 < exchanges.length ? exchanges[i + 1].from : Infinity;
    const own = turns.filter((when) => when > from && when < next);
    const began = begins.map(([when]) => when - beganAt).filter((when) => when > from && when < next);
    const first = began.find((when) => when >= until);
    if (first !== undefined) measures.answered.push(first - until);
    measures.brokenIn += began.filter((when) => when < until).length;
    measures.dropped += Math.max(0, own.length - 1);
    const final = own.filter((when) => when >= until && (!began.length
      || when <= began[began.length - 1])).pop();
    if (final !== undefined) measures.waits.push(final - until);
  });
  const written = entries.map(({ text }) => text).join(' ');
  measures.misheard = (written.match(/xe\d+/g) || []).length;
  if (o.conversation) {
    for (let n = 1; n < nextSentence; n += 1) {
      const words = spoken.filter((word) => word.sentence === n);
      const whole = `${words.map((word) => nameOf(word.id)).join(' ')}.`;
      measures.sentences += 1;
      if (!written.includes(whole)) measures.pieces += 1;
    }
  }
  jest.clearAllTimers();
  jest.useRealTimers();
  return {
    problems, log, entries, measures, over,
    answers: server.replies.size,
    again: server.again,
    afterLimit: server.then ? server.lastTurnAt - beganAt - o.lively : 0,
  };
}
