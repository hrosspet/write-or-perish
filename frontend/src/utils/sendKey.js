// The key a form sends with a new entry (#1008, docs/SEND-ONCE.md). On a
// weak connection the entry can be saved while its answer is lost; the
// person presses Send again, and by the key the server finds the entry it
// saved instead of saving a second one.
//
// One key per place: under the entry `parentId`, or a new top-level entry.
// It is made at the first press and kept until an answer says the entry is
// saved. An error keeps it. Nothing here compares the text or the settings:
// the server does, and saves a changed one as an entry of its own.
//
// Kept in localStorage, so a reload that brings the draft back finds it;
// and in this page, so that a Send from another tab at the same place does
// not take it away. A form that pressed Send holds on to its key itself
// (`own`): another form at the place can forget the place's. So does a form
// that took the draft as its text (placeKey, read before it asks for the
// draft): the answer to an earlier press, whose form was closed, can take
// the draft and the place's key away while the new form shows the text.
import makeKey from './randomKey';

const kept = new Map();
const nameOf = (parentId) => `loore_send_key:${parentId || 'new'}`;

// The place's key, or null when it has none.
export function placeKey(parentId) {
  const name = nameOf(parentId);
  if (kept.has(name)) return kept.get(name);
  try { return localStorage.getItem(name); } catch (_) { return null; }
}

export function sendKeyFor(parentId, own = null) {
  const name = nameOf(parentId);
  kept.set(name, own || placeKey(parentId) || makeKey());
  try { localStorage.setItem(name, kept.get(name)); } catch (_) { /* this page only */ }
  return kept.get(name);
}

// The entry is saved, its text was discarded, or a form opened and the
// place has no draft: the next one gets a new key, also when its text is
// the same.
export function forgetSendKey(parentId) {
  const name = nameOf(parentId);
  kept.delete(name);
  try { localStorage.removeItem(name); } catch (_) { /* no storage */ }
}

// The recording this text came from is no longer open for saving (it is
// part of an entry already): the form lets go of it, and its next Send
// saves the text as typed.
export const isRecordingClosed = (err) =>
  err?.response?.data?.code === 'recording_closed';
