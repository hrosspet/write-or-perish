// Alchemical Mode (docs/ALCHEMICAL-MODE.md, A.230): the web's reading of
// the server's contract, in one place. Nothing here decides anything about
// a person: these functions only read it and put it into words.
import api from '../api';

export const ALCHEMY_PATH = '/alchemy';

/** Let in to the mode: the user payload has the key only then. */
export function alchemyAvailable(user) {
  return !!(user && user.alchemy_available);
}

// ── Requests ──────────────────────────────────────────────────────────

// The page's state: the walk changed last, or the one *pathId* names while
// it is still there. A person can be on several, one for each book.
export const fetchAlchemy = (pathId = null) => (
  api.get('/alchemy', pathId ? { params: { path: pathId } } : undefined)
    .then((res) => res.data || {}));

export const startPath = (sourceId, aboutMe) => (
  api.post('/alchemy/paths', { source_id: sourceId, about_me: aboutMe }));

export const setPathState = (pathId, state) => api.patch(`/alchemy/paths/${pathId}`, { state });
/** `changes`: any of `{ about_me, note }`, text that may be emptied. */
export const changePath = (pathId, changes) => api.patch(`/alchemy/paths/${pathId}`, changes);
export const deletePath = (pathId) => api.delete(`/alchemy/paths/${pathId}`);

/** `changes`: `{ my_words, found_before? }` or `{ state: 'set_aside' | 'met' }`. */
export const changeStep = (stepId, changes) => api.patch(`/alchemy/steps/${stepId}`, changes);

export const meetInText = (pathId, content) => (
  api.post(`/alchemy/paths/${pathId}/meet`, { content }));

// A book is up to 2,000,000 characters and a PDF of it can be large: as
// long as the other uploads that are read while the person waits.
const UPLOAD_TIMEOUT_MS = 5 * 60 * 1000;

export function uploadSource({ file, title, author }) {
  const form = new FormData();
  form.append('file', file);
  form.append('title', title);
  form.append('author', author);
  return api.post('/alchemy/sources', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: UPLOAD_TIMEOUT_MS,
  });
}

export const prepareSource = (id) => api.post(`/alchemy/sources/${id}/prepare`);
export const fetchSource = (id) => api.get(`/alchemy/sources/${id}`);
export const deleteSource = (id) => api.delete(`/alchemy/sources/${id}`);

// ── Reading the answers ───────────────────────────────────────────────

/**
 * What a refused request says: the server's sentence when it sent one (a
 * code such as "not_found" or a bare "Not found" is not one), else
 * `fallback`, which says what to do.
 */
export function refusalText(err, fallback) {
  const data = (err && err.response && err.response.data) || {};
  return [data.text, data.message, data.error]
    .find((t) => typeof t === 'string' && /\s\S*[.!?]$/.test(t.trim())) || fallback;
}

export const ownSources = (sources) => (sources || []).filter((s) => s.kind === 'own');
export const readySources = (sources) => (sources || []).filter((s) => s.status === 'ready');

export function sourceOfPath(data) {
  const path = data && data.path;
  return (path && (data.sources || []).find((s) => s.id === path.source_id)) || null;
}

// The walks that are not on the page, each with its source.
function walksBeside(data, wanted) {
  const current = data && data.path ? data.path.id : null;
  return ((data && data.paths) || [])
    .filter((p) => p.id !== current && wanted(p))
    .map((p) => ({ ...p, source: (data.sources || []).find((s) => s.id === p.source_id) }))
    .filter((p) => p.source);
}

/** The walks that go on, the one on the page among them. */
export function openWalks(data) {
  const path = data && data.path;
  const listed = (data && data.paths) || [];
  return [...listed, ...(path && !listed.some((p) => p.id === path.id) ? [path] : [])]
    .filter((p) => p.state !== 'ended');
}

const walksWith = (data, sourceId) => openWalks(data).some((p) => p.source_id === sourceId);

/** The other walks the person is on. */
export const otherWalks = (data) => walksBeside(data, (p) => p.state !== 'ended');

/**
 * The walks they stopped. One cannot be taken up again while another walk
 * with the same book goes on: the server keeps one of them open.
 */
export const stoppedWalks = (data) => walksBeside(data, (p) => p.state === 'ended')
  .map((p) => ({ ...p, canTakeUp: canTakeUp(data, p) }));
export const canTakeUp = (data, walk) => !walksWith(data, walk.source_id);

/** The ready books a second walk can start with. */
export const otherBooks = (data) => readySources(data && data.sources)
  .filter((s) => s.kind !== 'own' && !walksWith(data, s.id));

/** "Keeping a Garden by T. Fenn", or the title alone. */
export function bookName(source) {
  if (!source) return '';
  return source.author ? `${source.title} by ${source.author}` : source.title;
}

// ── In words ──────────────────────────────────────────────────────────

/** `[2, 5]` → "2 to 5 minutes"; `[1, 1]` → "1 minute"; else ''. */
export function minutesInWords(minutes) {
  const list = (Array.isArray(minutes) ? minutes : [minutes])
    .filter((m) => typeof m === 'number' && m > 0);
  if (list.length === 0) return '';
  const [from, to] = [Math.min(...list), Math.max(...list)];
  if (from === to) return `${to} minute${to === 1 ? '' : 's'}`;
  return `${from} to ${to} minutes`;
}

// The share of the month's allowance as a person says it: the page shows
// no percentages. The nearest of these is named, "about" before it.
const SHARES = [
  [1 / 50, 'a fiftieth'], [1 / 20, 'a twentieth'], [1 / 10, 'a tenth'],
  [1 / 5, 'a fifth'], [1 / 4, 'a quarter'], [1 / 3, 'a third'], [1 / 2, 'half'],
  [2 / 3, 'two thirds'], [3 / 4, 'three quarters'], [1, 'all'],
];

/** 0.06 → "about a twentieth of your monthly allowance"; '' for nothing. */
export function allowanceInWords(share) {
  if (typeof share !== 'number' || !(share >= 0)) return '';
  if (share < 0.01) return 'very little of your monthly allowance';
  if (share > 1.05) return 'more than your monthly allowance';
  const [, words] = SHARES.reduce((best, one) => (
    Math.abs(one[0] - share) < Math.abs(best[0] - share) ? one : best));
  return `about ${words} of your monthly allowance`;
}

const roundTo = (n, step) => Math.max(step, Math.round(n / step) * step);

/** What preparing a file takes: length, time, and what it costs. */
export function estimateInWords(estimate) {
  if (!estimate) return '';
  const { words, minutes, allowance_share: share } = estimate;
  const sentences = [];
  if (words > 0) {
    sentences.push(`It has about ${roundTo(words, words < 1000 ? 10 : 1000).toLocaleString('en-US')} words.`);
  }
  const uses = allowanceInWords(share);
  const takes = minutes > 0
    ? `takes about ${Math.ceil(minutes)} minute${Math.ceil(minutes) === 1 ? '' : 's'}` : '';
  const parts = [takes, uses && `uses ${uses}`].filter(Boolean);
  if (parts.length) sentences.push(`Preparing it ${parts.join(' and ')}.`);
  return sentences.join(' ');
}
