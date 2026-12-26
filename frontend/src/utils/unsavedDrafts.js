import api from '../api';
import { moment, putUnderWay } from './openForms';
import makeKey from './randomKey';
import { noteUnder } from './writtenUnder';

// What the writing forms hold that the server doesn't have yet: typed a moment
// ago, or without a connection (docs/DRAFTS.md). It stays in this page's
// memory until the server has it, also when its form is closed: it is tried
// again, and the next form at the place goes on with it. When the page is left
// it goes out once more. Nothing is stored in the browser.

// While a text changes it is saved as often, and one that could not be saved
// is tried again.
const AGAIN_MS = 3000;

// A form's text and what the form knows of its draft at the server: one object,
// which goes from a form that was closed to the next one at the place. `form`
// has it now. It says what else a save carries (`more()`) and what a new
// entry's text is under (`under()`, utils/writtenUnder), and hears of the saves
// (`onSaving(is)`, `onSaved(draft)`).
export const newWriting = (place, user, form) => ({
  place,
  // Whose it is: somebody else can sign in while it waits.
  user,
  form,
  // When its form was closed; 0 while it is open.
  closed: 0,
  // What the closed form's more() said, until the next form shows the text.
  kept: null,
  // Which form this is, for the server.
  key: makeKey(),
  // Goes up with each change of the text or of a chosen setting.
  revision: 0,
  // The text of this form's draft, null while it has none.
  text: null,
  // A new entry: the strictest of the account's defaults that it was under here.
  under: null,
  // The stored draft it goes on with, as the server named it when the form
  // took it as its text, or saved it last. Null: none.
  version: null,
  // Its number, for the deletion: a server from before names no version.
  id: null,
  // The revision that was deleted last.
  deleted: 0,
  // The save on the wire: a promise that never rejects. Null: none.
  request: null,
  // Why the last save failed. Null: it didn't.
  error: null,
  // The revision that went out when the page was left.
  sentAlong: 0,
});

const unsaved = new Set();
// Those of the forms that are open on this page.
const open = new Set();

export const isUnsaved = (writing) => unsaved.has(writing);

const versionsOf = (writings) => writings.map(({ version }) => version).filter(Boolean);
const newHere = () => [...open, ...unsaved].filter(({ place }) => place === 'new');

// The names of the drafts that the forms for a new entry have here.
export const versionsHere = () => versionsOf(newHere());

// What the others say of the draft with this *id*, which *writing* takes:
// `others`, the names of the drafts that aren't it, and `unders`, what the texts
// are under that are of it, or can be: no answer has named their draft yet.
export const besides = (writing, id) => {
  const here = newHere().filter((one) => one !== writing && one.user === writing.user);
  const isAnother = (one) => !!one.id && one.id !== id;
  return {
    others: versionsOf(here.filter(isAnother)),
    unders: here.filter((one) => !isAnother(one) && one.text !== null && one.under)
      .map(({ under }) => under),
  };
};

export const note = (writing, was) => {
  if (writing.place === 'new' && writing.text !== null && writing.under) {
    noteUnder(writing.user, writing.version, writing.under, was);
  }
};

// The text is *under* these settings now: the account's defaults were changed,
// or a form has taken it from a draft.
export function holdUnder(writing, under) {
  if (writing.place !== 'new' || writing.text === null) return;
  writing.under = under;
  // An unsaved one that has no draft yet has it beside it.
  if (writing.version || !isUnsaved(writing)) note(writing);
}

// The text, or a setting chosen for it, is another one now.
export function change(writing, text) {
  writing.text = text;
  writing.under = writing.form.under?.() || null;
  writing.revision += 1;
  unsaved.add(writing);
  watch();
}

// The server has the text, or it was sent or discarded.
export function settle(writing) {
  unsaved.delete(writing);
  watch();
}

const bodyOf = (writing) => ({
  content: writing.text,
  ...(writing.kept || writing.form.more()),
  ...(writing.user && { user_id: writing.user }),
  form_key: writing.key,
  revision: writing.revision,
  ...(writing.version && { continues: writing.version }),
});

async function post(writing) {
  const { revision } = writing;
  writing.form.onSaving(true);
  try {
    const { data } = await api.post('/drafts/', bodyOf(writing));
    const was = writing.version;
    writing.version = data.version || writing.version;
    note(writing, was);
    writing.id = data.id || writing.id;
    writing.error = null;
    // Unless it was changed while this request was on its way.
    if (writing.revision === revision) settle(writing);
    writing.form.onSaved(data);
  } catch (err) {
    // It stays unsaved and is tried again.
    console.error('Error saving draft:', err);
    writing.error = err;
  }
}

// Saves the text as it is now. One save at a time: while one is on its way,
// that one is returned.
export function save(writing) {
  writing.request = writing.request || post(writing).then(() => {
    writing.request = null;
    writing.form.onSaving(false);
  });
  return writing.request;
}

// Saves what isn't saved yet, after a save that is on its way.
export async function saveNow(writing) {
  if (writing.request) await writing.request;
  if (isUnsaved(writing)) await save(writing);
}

// The next form at the place asks for its draft after this.
const saveClosed = (writing) => putUnderWay(writing.place, saveNow(writing));

// Its form is closed.
export function leave(writing) {
  open.delete(writing);
  writing.closed = moment();
  writing.kept = writing.kept || writing.form.more();
  if (isUnsaved(writing)) saveClosed(writing);
}

// `form` opens. Returns what it goes on with: the text of the form that was
// closed at the place last, if that isn't saved (an edit only on the same text
// of the entry), else `own`. Other texts left there are saved now, so that the
// form can offer them.
export function enter(own, form) {
  const base = form.more().base_content;
  const left = [...unsaved]
    .filter((one) => one.closed && one.place === own.place && one.user === own.user)
    .sort((a, b) => b.closed - a.closed);
  const writing = left.find(({ kept }) => kept.base_content === base) || own;
  writing.form = form;
  writing.closed = 0;
  open.add(writing);
  if (!isUnsaved(writing)) writing.kept = null;
  left.filter((one) => one !== writing).forEach(saveClosed);
  return writing;
}

// A refusal stays one, so a closed form's text isn't sent to it again and
// again. The next form at the place still gets it.
const refused = ({ error }) => error?.response?.status < 500;

const tryAgain = () => unsaved.forEach((writing) => {
  if (!writing.closed) save(writing);
  else if (!refused(writing)) putUnderWay(writing.place, save(writing));
});

// The page may go away: what is unsaved goes out in requests that outlive it.
// They get no answer here, so if the page stays after all, the text is saved
// as usual.
const SAVE_URL = `${process.env.REACT_APP_API_URL || '/api'}/drafts/`; // as api.js
const sendAlong = () => unsaved.forEach((writing) => {
  if (writing.sentAlong === writing.revision) return;
  try {
    const body = new Blob([JSON.stringify(bodyOf(writing))], { type: 'application/json' });
    // False: the browser doesn't take it along (it takes 64 KB).
    if (navigator.sendBeacon(SAVE_URL, body)) writing.sentAlong = writing.revision;
    // Its answer, with the draft's new version, never comes here.
    note(writing);
  } catch (_) { /* a browser that can't */ }
});
const whenHidden = () => { if (document.visibilityState === 'hidden') sendAlong(); };

// Before the page is closed the browser asks, in its own words. Not about what
// was typed just now, with a connection that works: that goes along.
const beforeLeaving = (event) => {
  sendAlong();
  const goesAlong = (writing) => writing.sentAlong === writing.revision
    && !writing.request && !writing.error;
  if (navigator.onLine && [...unsaved].every(goesAlong)) return;
  event.preventDefault();
  event.returnValue = '';
};

// The timer and the listeners are there only while something is unsaved.
let timer = null;
function watch() {
  if (!!unsaved.size === (timer !== null)) return;
  if (timer === null) timer = setInterval(tryAgain, AGAIN_MS);
  else { clearInterval(timer); timer = null; }
  const turn = timer === null ? 'removeEventListener' : 'addEventListener';
  window[turn]('online', tryAgain);
  window[turn]('pagehide', sendAlong);
  window[turn]('beforeunload', beforeLeaving);
  document[turn]('visibilitychange', whenHidden);
}

export function forgetUnsavedForTests() {
  unsaved.clear();
  watch();
}
