/* eslint-env jest */
/* eslint-disable no-await-in-loop */
// A whole call without a browser: the page's side as it is (session, engine,
// transcriber, recordings, server.js) against a simulated person, microphone,
// OpenAI, Loore server and loudspeaker, with everything that can break.
// Every spoken word carries its number in its sound, so that each can be
// looked for in the thread afterwards. Used by simulation.test.js, which
// replaces the modules around it.
import api from '../api';
import { askForMicrophone, listenTo } from './microphone';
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
  networkFails: true, // Loore's server is gone, hangs or answers 502
  mutes: true,
  end: 'end', // or 'leave': another page of Loore opens
  endAfter: null, // ms after the last word; null: at some moment
  listening: 0.15, // the share of the turns that Loore answers with silence
  failed: 0.08, // and with an error
  lateFinal: 0.05, // and of the segments whose words take seconds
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
      openai.sockets.add(this);
      later(between(80, 400), () => {
        if (this.readyState === 3 || this.dead) return;
        if (openai.silent) { this.dead = true; return; }
        if (!openai.up) { this.lose(); return; }
        this.readyState = 1;
        this.say('session.created');
      });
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
      openai.sockets.delete(this);
    }

    send(message) {
      if (this.readyState !== 1) throw new Error('not open');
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
  };
  const respond = (value, ms) => new Promise((resolve, reject) => {
    later(ms, () => (value instanceof Error ? reject(value) : resolve({ data: value })));
  });
  const httpError = (status, data = {}) => Object.assign(
    new Error(`HTTP ${status}`), { response: { status, data } });
  const newNode = () => { server.newest += 1; return server.newest; };

  const newReply = (entryId) => {
    const reply = { id: newNode(), entryId, events: [], sources: new Set(), stopped: false };
    server.replies.set(reply.id, reply);
    const say = (type, data) => {
      if (reply.stopped) return;
      reply.events.push([type, data]);
      reply.sources.forEach((source) => source.flush());
    };
    const kind = random();
    let at = between(900, 2200);
    if (kind < o.listening) {
      later(at, () => say('listening', {}));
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
      later(at + between(20, 300), () => say('done', { text, speech: true }));
    }
    return reply.id;
  };
  const stopReply = (id) => { if (server.replies.has(id)) server.replies.get(id).stopped = true; };

  const takeTurn = (body) => {
    let id = body.replaces;
    if (id) {
      server.replies.forEach((reply) => { if (reply.entryId === id) stopReply(reply.id); });
      server.entries.get(id).text = body.text;
    } else {
      id = newNode();
      server.entries.set(id, { text: body.text, parent: body.parent_id });
    }
    if (body.recording) server.entries.get(id).waits = true;
    const answer = { entry_id: id, reply_id: body.recording ? null : newReply(id) };
    note('TURN', { ...answer, text: body.text, recording: body.recording, silent: body.silent });
    return answer;
  };
  const takeEnd = (body) => {
    let id = null;
    if (body.text || body.recording) {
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
    note('END', { id, text: body.text, recording: body.recording, parent: body.parent_id });
    return { entry_id: id };
  };

  const isBroken = (request) => {
    if (server.mode === 'gone') return respond(new Error('Network Error'), between(5, 200));
    if (server.mode === 'hang') return respond(new Error('timeout'), request === 'turn' ? 20000 : 15000);
    if (server.mode === '502') return respond(httpError(502), between(20, 200));
    return null;
  };
  api.post.mockImplementation((url, body) => {
    server.requests.push([Date.now(), url]);
    const broken = isBroken(url === '/call/turn' ? 'turn' : url);
    if (broken) return broken;
    const ms = between(60, 500);
    if (url === '/call/secret') return respond({ value: 's', url: 'wss://x', expires_at: 0 }, ms);
    if (server.answers.has(body.key)) return respond(server.answers.get(body.key), ms);
    let answer = {};
    if (url === '/call/turn') {
      if (!body.text && !body.recording) {
        return respond(httpError(400, { error: 'There are no words.', code: 'empty' }), ms);
      }
      answer = takeTurn(body);
    } else if (url === '/call/stop') {
      stopReply(body.reply_id);
      note('STOP', { id: body.reply_id, heard: body.heard });
    } else if (url === '/call/end') answer = takeEnd(body);
    if (body.key) server.answers.set(body.key, answer);
    return respond(answer, ms);
  });
  uploadRecording.mockImplementation(async ({ entryId, file, transcribe, reply = true }) => {
    server.requests.push([Date.now(), 'recording']);
    const broken = isBroken('recording');
    if (broken) await broken;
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
      if (reply) answer.reply_id = newReply(entryId);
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

  // ── The microphone ─────────────────────────────────────────────────────
  let microphone = null;
  let streams = 0; // not let go
  const openStream = () => {
    let open = true;
    streams += 1;
    const stop = () => { if (open) { open = false; streams -= 1; } };
    return { getTracks: () => [{ stop }], stop };
  };
  listenTo.mockImplementation(async (context, stream, told) => {
    microphone = {
      onFrame: told.onFrame,
      muted: false,
      mute(on) { this.muted = on; },
      close: stream.stop,
    };
    return microphone;
  });
  askForMicrophone.mockImplementation(async () => openStream());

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
  if (o.conversation) {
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
    if (how === 'up') return;
    server.replies.forEach((reply) => reply.sources.forEach((source) => { source.readyState = 2; }));
  };
  if (o.openaiFails && chance(0.6)) breaks(['close', 'silent'], openaiIs);
  if (o.networkFails && chance(0.5)) breaks(['gone', 'hang', '502'], serverIs);

  // ── The call ───────────────────────────────────────────────────────────
  const over = [];
  let state = null;
  Object.defineProperty(window, 'crypto', {
    value: { getRandomValues: (array) => array.fill(7) }, configurable: true,
  });
  const session = createSession({
    context: {
      state: 'running', addEventListener() {}, removeEventListener() {},
      resume: () => Promise.resolve(), close: () => Promise.resolve(),
    },
    stream: openStream(),
    nodeId: 5,
    started: { call_id: 'c', parent_id: 5, transcription: { value: 's', url: 'wss://x' } },
    onView(view) {
      const next = `${view.state}${view.note ? ` (${view.note.slice(0, 30)})` : ''}`;
      if (next !== state) note('state', next);
      state = next;
    },
    onOver(how) { over.push(how); note('OVER', how); },
  });
  const player = createPlayer.mock.results[createPlayer.mock.results.length - 1].value;
  await session.open();
  await settled();

  let muted = false;
  if (o.mutes && !o.conversation && chance(0.3)) {
    const at = between(0, endAt);
    plan.push([at, () => { muted = true; note('MUTES'); session.mute(true); }]);
    plan.push([at + between(500, 5000), () => {
      muted = false; note('UNMUTES'); session.mute(false);
    }]);
  }
  let ended = false;
  const endCall = () => {
    ended = true;
    note('ENDS', o.end);
    if (o.end === 'end') session.end();
    else session.leave();
  };

  // The next exchange, when Loore has answered (or nothing comes).
  const goOn = (t) => {
    const { until } = exchanges[exchanges.length - 1];
    if (t < until + 1000) return;
    const answered = begins.filter(([when]) => when - beganAt > until).pop();
    // Between two parts of the answer there may be a second of silence.
    if (answered ? Date.now() - Math.max(answered[0], voiceEndedAt) < 2000
      : t < until + 15000) return;
    if (exchanges.length < 4) sayExchange(t + 100);
    else endAt = t;
  };

  for (let t = 0; t < endAt + 9000; t += FRAME_MS) {
    const now = t;
    plan.filter(([when]) => when > now - FRAME_MS && when <= now).forEach(([, what]) => what());
    if (o.conversation && !ended) goOn(t);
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
    player.step();
    if (streams) microphone.onFrame(microphone.muted ? new Int16Array(FRAME) : samples);
    await settled();
  }

  // Everything works again, and time passes.
  const streamsLeft = streams;
  const requestsDuring = server.requests.length;
  openaiIs('up');
  serverIs('up');
  for (let i = 0; i < 200; i += 1) { jest.advanceTimersByTime(1000); await settled(); }
  const socketsLeft = openai.sockets.size;
  const requestsThen = server.requests.length;
  for (let i = 0; i < 60; i += 1) { jest.advanceTimersByTime(5000); await settled(); }

  // ── What must be true ──────────────────────────────────────────────────
  const problems = [];
  const entries = [...server.entries].map(([id, entry]) => ({ id, ...entry }));
  const places = new Map();
  entries.forEach(({ id, text }) => numbersIn(text).forEach((n) => {
    places.set(n, [...(places.get(n) || []), id]);
  }));
  spoken.forEach((word) => {
    const at = places.get(word.id) || [];
    if (word.frames >= WORD_FRAMES && !at.length) problems.push(`LOST ${word.id}`);
    if (at.length > 1) problems.push(`DOUBLED ${word.id} in ${at}`);
  });
  const order = entries.flatMap(({ text }) => numbersIn(text));
  if (order.some((n, i) => i && n < order[i - 1])) problems.push(`ORDER ${order}`);
  if (streamsLeft) problems.push('MICROPHONE ON');
  if (socketsLeft) problems.push('SOCKET OPEN');
  if (server.requests.length !== requestsThen) problems.push('REQUESTS GO ON');
  if (requestsDuring > 40 + 12 * exchanges.length) problems.push(`REQUESTS ${requestsDuring}`);
  const last = over[over.length - 1];
  if (!last || last.trying) problems.push('NOT OVER');
  else if (last.unsaved !== null) problems.push(`UNSAVED ${last.unsaved}`);

  // ── How well it went ───────────────────────────────────────────────────
  const talked = spoken.filter((word) => word.frames).length * (WORD_MS + 40) / 1000;
  const turns = server.requests.filter(([, url]) => url === '/call/turn')
    .map(([when]) => when - beganAt);
  const measures = {
    talked, sent: openai.seconds, turns: exchanges.length, waits: [], dropped: 0, brokenIn: 0,
    sentences: 0, pieces: 0, misheard: 0, words: spoken.length,
  };
  exchanges.forEach(({ from, until }, i) => {
    const next = i + 1 < exchanges.length ? exchanges[i + 1].from : Infinity;
    const own = turns.filter((when) => when > from && when < next);
    const began = begins.map(([when]) => when - beganAt).filter((when) => when > from && when < next);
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
  return { problems, log, entries, measures };
}
