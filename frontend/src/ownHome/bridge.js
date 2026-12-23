// What a person's Home page may ask of Loore, and the only place where it
// is answered (OWN_HOME_V1, docs/OWN-HOME.md, "What a page can ask").
//
// The page runs cut off in a frame (frameDoc.js, public/own-home/frame.js)
// and can send nothing but the requests named here. Each is checked again
// and answered from the ordinary API as the signed-in person, so the
// server's own rules hold for it as for everything else in Loore.
import api from '../api';
import { parseIntentions } from '../utils/intentions';

// What each read needs of the page's first line, and so of the person's
// agreement.
const NEEDS = {
  intentions: ['intentions'],
  entries: ['entries'],
  entry: ['entries', 'texts'],
  todo: ['todo'],
};

export const PLACES = {
  voice: '/voice',
  text: '/textmode',
  log: '/log',
  intentions: '/artifacts/intentions',
  todo: '/todo',
  profile: '/profile',
  artifacts: '/artifacts',
  references: '/references',
  share: '/share',
  account: '/account',
};

// ── Heuristics (named in docs/OWN-HOME.md) ──────────────────────────────
export const MAX_ENTRIES = 50;
export const MAX_READS_PER_MINUTE = 60;
export const MAX_MEMORY_CHARS = 8000;
const LOG_PAGE = 100;
const LOG_PAGES = 3;
const WORDS_IN_A_ROW = 6;
const SIGNS_IN_A_ROW = 15;

class Refused extends Error {}

// ── The person's words in what a page keeps ─────────────────────────────

const UNSPACED = /[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]/gu;

// Every six words in a row, and every fifteen characters in a row of
// writing without spaces (the server's own_home._runs).
export function runsOf(text) {
  const flat = String(text || '').normalize('NFKC').replace(/\p{Cf}/gu, '')
    .replace(/(\p{L})['\u2019\u02bc](?=\p{L})/gu, '$1').toLowerCase();
  const words = flat.match(/[\p{L}\p{N}]+/gu) || [];
  const signs = (flat.match(UNSPACED) || []).join('');
  const runs = new Set();
  for (let i = 0; i + WORDS_IN_A_ROW <= words.length; i += 1) {
    runs.add(words.slice(i, i + WORDS_IN_A_ROW).join(' '));
  }
  for (let i = 0; i + SIGNS_IN_A_ROW <= signs.length; i += 1) {
    runs.add(signs.slice(i, i + SIGNS_IN_A_ROW));
  }
  return runs;
}

function textsIn(value, out = []) {
  if (typeof value === 'string') out.push(value);
  else if (value && typeof value === 'object') {
    Object.entries(value).forEach(([key, inner]) => {
      out.push(key);
      textsIn(inner, out);
    });
  }
  return out;
}

const runsIn = (value) => {
  const runs = new Set();
  textsIn(value).forEach((text) => runsOf(text).forEach((r) => runs.add(r)));
  return runs;
};

// ── What the ordinary API holds, in the page's words ────────────────────

// Loore often begins an intention's text with its title; a page that shows
// both would say the same sentence twice.
const withoutTitle = (text, title) => {
  const rest = text.slice(title.length);
  return text.startsWith(title) && /^\s*([.!?:]|$)/.test(rest)
    ? rest.replace(/^\s*[.!?:]*\s*/, '') : text;
};

export function intentionsFrom(markdown) {
  return parseIntentions(markdown).flatMap((section) => section.entries
    .map((entry) => ({
      title: entry.name,
      status: entry.status,
      text: withoutTitle(entry.body.join('\n'), entry.name),
      notes: entry.notes,
      section: section.title,
    })));
}

export function todoFrom(markdown) {
  const list = [];
  let section = '';
  String(markdown || '').split('\n').forEach((line) => {
    const heading = line.match(/^#{1,6}\s+(.+)/);
    if (heading) { section = heading[1].trim(); return; }
    const item = line.match(/^\s*[-*]\s+\[([ xX])\]\s+(.+)/);
    if (item) {
      list.push({ text: item[2].trim(), done: item[1] !== ' ', section });
    }
  });
  return list;
}

// The Log's own cards, without a session nobody has said anything in yet
// (its card is Loore's prompt or question).
const isTheirs = (card) => card.node_type !== 'llm' && !card.prompt_key;

async function lastEntries(count) {
  const found = [];
  let cursor = null;
  for (let i = 0; i < LOG_PAGES; i += 1) {
    const { data } = await api.get('/log', {
      params: { per_page: LOG_PAGE, ...(cursor ? { cursor } : {}) },
    });
    found.push(...(data.nodes || []).filter(isTheirs));
    cursor = data.next_cursor;
    // Pinned threads stand first in the Log whatever their age, so the
    // first page is read whole before the newest are taken.
    if (!cursor || found.length >= count) break;
  }
  return found
    .sort((a, b) => new Date(b.created_at) - new Date(a.created_at))
    .slice(0, count)
    .map((card) => ({
      id: card.id,
      date: Date.parse(card.created_at),
      start: card.preview || '',
      voice: !!card.has_original_audio,
    }));
}

/**
 * @param {string[]} reads     what the page may read: named in its first
 *                             line and agreed to by the person
 * @param {object} memory      what the page kept last
 * @param {Function} saveMemory (object) => Promise: keeps it
 * @param {object} deeds       record, write, open, play, go: what Loore's
 *                             page does (Home), or says it would do (the
 *                             look at a page not kept yet)
 * @param {Function} onReadFailed called when Loore could not read something
 * @param {Function} onNotKept  called when words of the person's writing
 *                             were in what the page wanted to keep
 */
export function createBridge({
  reads, memory, saveMemory, deeds, onReadFailed = () => {},
  onNotKept = () => {}, clock = () => Date.now(),
}) {
  let kept = memory || {};
  const known = new Set(); // entries this page has been given
  const given = []; // every text it has been given
  let times = [];

  async function read(name, get) {
    if (!NEEDS[name].every((need) => reads.includes(need))) {
      throw new Refused(`This page does not read this: ${name}.`);
    }
    times = times.filter((t) => clock() - t < 60000);
    if (times.length >= MAX_READS_PER_MINUTE) {
      throw new Refused('Too many requests in one minute.');
    }
    times.push(clock());
    let value;
    try {
      value = await get();
    } catch (error) {
      onReadFailed(name);
      throw new Refused('Loore could not read this just now.');
    }
    given.push(...textsIn(value));
    return value;
  }

  function entryId(args) {
    const id = Number(args.id);
    if (!known.has(id)) throw new Refused('The page was not given this entry.');
    return id;
  }

  const question = (args) => {
    const text = String(args.question || '').replace(/\s+/g, ' ').trim();
    return text.length <= 300 ? text : '';
  };

  const answers = {
    intentions: () => read('intentions', async () => {
      const res = await api.get('/artifacts/intentions', {
        validateStatus: (status) => status === 200 || status === 404,
      });
      return res.status === 404 ? []
        : intentionsFrom(res.data.artifact?.content);
    }),
    entries: (args) => read('entries', async () => {
      const wanted = Math.floor(Number(args.count)) || 10;
      const list = await lastEntries(Math.min(MAX_ENTRIES, Math.max(1, wanted)));
      list.forEach((entry) => known.add(entry.id));
      return list;
    }),
    entry: (args) => {
      const id = entryId(args);
      return read('entry', async () => {
        const { data } = await api.get(`/nodes/${id}`);
        return {
          id,
          date: Date.parse(data.created_at),
          text: data.content || '',
          voice: !!data.has_original_audio,
        };
      });
    },
    todo: () => read('todo', async () => {
      const { data } = await api.get('/todo');
      return todoFrom(data.todo?.content);
    }),
    recall: async () => kept,
    remember: async (args, typed) => {
      const text = String(args.value ?? '');
      let next;
      try { next = JSON.parse(text); } catch { next = null; }
      if (!next || typeof next !== 'object' || Array.isArray(next)) {
        throw new Refused('Only an object can be kept.');
      }
      if (text.length > MAX_MEMORY_CHARS) {
        throw new Refused('More than 8,000 characters.');
      }
      // What it was given to read is read again at each visit. Kept here,
      // an entry would outlive its own deletion. What the person typed on
      // the page is theirs to keep there.
      const runs = runsIn(next);
      [...runsIn(kept), ...runsIn(typed || [])].forEach((r) => runs.delete(r));
      if (runs.size && given.some((t) => {
        for (const r of runsOf(t)) if (runs.has(r)) return true;
        return false;
      })) {
        onNotKept();
        throw new Refused("Not kept: words of the person's own writing.");
      }
      await saveMemory(next);
      kept = next;
      return null;
    },
    record: async (args) => deeds.record(question(args)),
    write: async (args) => deeds.write(question(args)),
    open: async (args) => deeds.open(entryId(args)),
    play: async (args) => deeds.play(entryId(args)),
    go: async (args) => {
      const path = Object.prototype.hasOwnProperty.call(PLACES, args.place)
        ? PLACES[args.place] : null;
      if (!path) throw new Refused('Loore has no such page.');
      return deeds.go(args.place, path);
    },
  };

  // {ok, value} or {ok: false, why}: *why* is Loore's own sentence, never
  // an error of the server's.
  return async function answer(name, args = {}, typed = []) {
    if (!Object.prototype.hasOwnProperty.call(answers, name)) {
      return { ok: false, why: 'Loore does not know this.' };
    }
    try {
      return { ok: true, value: (await answers[name](args || {}, typed)) ?? null };
    } catch (error) {
      return {
        ok: false,
        why: error instanceof Refused ? error.message : 'This did not work.',
      };
    }
  };
}
