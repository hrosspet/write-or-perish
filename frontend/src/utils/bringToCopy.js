/**
 * The person's own entries, from Loore into their own copy of Loore
 * (docs/FIX-COPIES.md, "Own entries"). This runs in their browser, on a
 * page of the real Loore: it reads their data page by page and hands each
 * page to the copy. The two servers never meet, and nothing is kept here.
 *
 *   const size = await ownSize();
 *   const { entries, left_behind } = await bringToCopy({ ticketUrl, onProgress, signal });
 *
 * When it throws, the copy holds a part of the entries: erase it and make
 * a new one. `error.code`: ticket | too_big | network | copy | loore |
 * browser (this one can't hold the walls of a copy; ask browserFits() first).
 */
import api from '../api';

// One part of what goes to the copy, in characters. The door takes 8 MB.
const PART_CHARS = 2000000;

const problem = (code, cause) => {
  const error = new Error(code);
  error.code = code;
  error.cause = cause;
  return error;
};

const stopped = (signal) => {
  if (signal && signal.aborted) throw signal.reason || new DOMException('Aborted', 'AbortError');
};

/**
 * Whether this browser can keep one's own entries inside a copy. The copy
 * refuses the others in any case (deploy/copies/door.py, KEEPS_THE_RULE).
 */
export function browserFits(brands = navigator.userAgentData && navigator.userAgentData.brands) {
  return (brands || []).some(({ brand, version }) => (
    ['Google Chrome', 'Microsoft Edge'].includes(brand) && Number(version) >= 159));
}

/** {entries, no_ai, documents, recordings}: what would go, before the yes. */
export async function ownSize() {
  return (await api.get('/copy-data/size')).data;
}

async function fromLoore(path, signal) {
  try {
    const answer = await api.get(`/copy-data/${path}`, {
      signal,
      responseType: 'text',
      transformResponse: (text) => text,
      timeout: 180000,
    });
    return answer;
  } catch (e) {
    stopped(signal);
    throw problem('loore', e);
  }
}

async function toCopy(url, { pass, body = '', signal } = {}) {
  let answer;
  try {
    answer = await fetch(url, {
      method: 'POST',
      mode: 'cors',
      // No cookie of any site travels with it: the pass is the only key.
      credentials: 'omit',
      cache: 'no-store',
      referrerPolicy: 'no-referrer',
      headers: pass ? { Authorization: `Bearer ${pass}` } : {},
      body,
      signal,
    });
  } catch (e) {
    stopped(signal);
    throw problem('network', e);
  }
  let said = {};
  try {
    said = await answer.json();
  } catch (e) {
    // Answered below by its status.
  }
  if (answer.ok) return said;
  if (said.error === 'ticket' || said.error === 'started') throw problem('ticket');
  if (said.error === 'full') throw problem('too_big');
  if (said.error === 'browser') throw problem('browser');
  throw problem('copy');
}

/** The lines of a page in parts the copy takes at once. */
function parts(text) {
  const out = [];
  let from = 0;
  while (from < text.length) {
    let to = text.length;
    if (to - from > PART_CHARS) {
      const end = text.lastIndexOf('\n', from + PART_CHARS);
      // A single line longer than a part goes alone.
      to = end > from ? end + 1 : text.indexOf('\n', from) + 1 || text.length;
    }
    out.push(text.slice(from, to));
    from = to;
  }
  return out;
}

export async function bringToCopy({ ticketUrl, onProgress, signal }) {
  const size = await ownSize();
  const base = ticketUrl.split('?')[0];
  const { pass } = await toCopy(ticketUrl, { signal });
  const give = (path, body) => toCopy(`${base}/${path}`, { pass, body, signal });
  const tell = (done) => onProgress && onProgress({ done, total: size.entries });

  tell(0);
  const documents = await fromLoore('documents', signal);
  for (const part of parts(documents.data)) await give('part', part);

  // The newest first: when the copy can't hold all, the older ones stay.
  let sent = 0;
  let before = null;
  let full = false;
  do {
    const page = await fromLoore(`entries${before ? `?before=${before}` : ''}`, signal);
    before = page.headers['x-loore-next'] || null;
    for (const part of parts(page.data)) {
      try {
        await give('part', part);
      } catch (e) {
        if (e.code !== 'too_big' || sent === 0) throw e;
        full = true;
        break;
      }
      sent += part.split('\n').length - 1;
      tell(sent);
    }
  } while (before && !full);

  const got = await give('end');
  // What the copy counted must be what was given to it.
  if (got.entries !== sent) throw problem('copy');
  return {
    entries: sent,
    left_behind: full ? Math.max(0, size.entries - sent) : 0,
    recordings_left: size.recordings,
  };
}
