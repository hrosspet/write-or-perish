// What the texts for a new entry were written under on this device, by the
// `version` of their drafts (A.254, docs/DRAFTS.md): the strictest of the
// account's defaults that each has been under here. A more open default never
// reaches a text by itself, also not after the page was loaded again. Only the
// two settings are kept, no text, for each account by itself. The server isn't
// told: there the draft names only what the person chose.
import { strictestOf } from './recordingSettings';

// INTRODUCED HEURISTIC: of more drafts for a new entry nobody remembers it.
const MOST = 20;
const nameOf = (account) => `loore_written_under:${account}`;

// Without a store, or with one that can't be read, nothing is remembered: such a
// text opens as one from another device does.
const read = (account) => {
  try {
    const notes = JSON.parse(localStorage.getItem(nameOf(account)));
    return Array.isArray(notes) ? notes.filter((note) => note && typeof note === 'object') : [];
  } catch (_) { return []; }
};
const keep = (account, notes) => {
  try {
    if (notes.length) localStorage.setItem(nameOf(account), JSON.stringify(notes.slice(-MOST)));
    else localStorage.removeItem(nameOf(account));
  } catch (_) { /* no storage */ }
};

// The draft of this *version* is under *settings*. *was*: its version before;
// null: it had none, and a note without one is another draft's. Another tab can
// have noted a stricter one meanwhile.
export function noteUnder(account, version, settings, was = version) {
  if (!account) return;
  const notes = read(account);
  const its = notes.filter((note) => note.version === version || (was && note.version === was));
  const others = notes.filter((note) => !its.includes(note));
  keep(account, [...others, { version, ...strictestOf(settings, ...its) }]);
}

// What the text of *draft*, which a form takes, was written under here; null:
// not known. One that has another version now was changed elsewhere, or no
// answer came to its save. Which one it was isn't known, so the strictest counts
// of those that aren't another draft's (the older one's under it, or *others*,
// versions), and of *unders*, which the forms of this page have.
export function writtenUnder(account, draft, { others = [], unders = [] } = {}) {
  const notes = account ? read(account) : [];
  const its = notes.find(({ version }) => version === (draft.version || null));
  if (its) return strictestOf(its);
  const known = [...others, draft.older_draft?.version].filter(Boolean);
  const left = notes.filter(({ version }) => !known.includes(version));
  if (left.length) keep(account, notes.filter((note) => !left.includes(note)));
  const all = [...left, ...unders];
  return all.length ? strictestOf(...all) : null;
}

// The drafts with these versions are gone: sent or discarded.
export function forgetUnder(account, versions) {
  if (account) keep(account, read(account).filter(({ version }) => !versions.includes(version)));
}

// The server has no draft for a new entry but these.
export function forgetOthers(account, versions) {
  if (account) keep(account, read(account).filter(({ version }) => version && versions.includes(version)));
}
