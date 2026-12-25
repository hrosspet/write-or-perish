// What the Intentions page needs besides the list itself, for an account
// that has Introductions: its words, and how the server's entries and the
// parsed text belong together. No component imports, so it is testable
// alone.
import { formatLongDate, formatMonthDay } from './date';
import { count } from './introductions';
import { parseIntentions } from './intentions';

export const MATCHING = {
  label: 'Look for people whose intentions meet mine',
  on: "Loore looks when you ask it to, under Introductions. No other user can read an intention you haven't published.",
  off: "While this is off, Loore looks for nobody on your behalf and doesn't suggest you to others. What you published stays on your public page.",
  aiOff: "AI usage is off for this account, so Loore can't look for people. You can turn it on in Settings.",
  failed: "Couldn't save this. Please try again.",
};

/** "October 14", with the year when it was another one. */
const day = (iso) => (new Date(iso).getFullYear() === new Date().getFullYear()
  ? formatMonthDay(iso) : formatLongDate(iso));

export const WORDS = {
  mine: 'This is mine',
  delete: 'Delete',
  undo: 'Undo',
  deleted: (name) => `“${name}” is deleted. Loore won't infer it again.`,
  moved: (name) => `“${name}” is under Endorsed now.`,
  empty: 'There are no intentions on the list.',

  publish: 'Publish',
  published: (iso) => `Published ${formatLongDate(iso)}`,
  // What of an intention others don't read (the server's `others_read`).
  // `iso`: the day of what they read; null when that was changed on its
  // own page since, and the day isn't known.
  added: (iso) => `Others read the words of ${day(iso)}, without what was added since.`,
  notes: (iso) => (iso ? `Others read the words of ${day(iso)}, without the notes.`
    : 'Others read these words, without the notes.'),
  other: (iso) => (iso ? `Others read the words of ${day(iso)}, which differ from these.`
    : 'Others read words that differ from these.'),
  showTheirs: 'Show their version',
  hideTheirs: 'Hide their version',
  notReadable: "Published, but public sharing is off, so others can't read it now.",
  change: 'Change',
  takeBack: 'Take back',
  takeBackQuestion: "Take it back? Others won't be able to read it any more.",
  keepPublished: 'Leave it published',
  changedSince: (iso) => (iso ? `This intention changed after you published it. Others read the words of ${day(iso)}.`
    : 'This intention changed after you published it. Others read words that differ from these.'),
  update: 'Update it',
  keep: 'Leave it as it is',
  apart: 'Published, and no longer on your list',

  publishTitle: 'Publish this intention',
  changeTitle: 'Change what others read',
  whoReads: (username) => `Anyone can read this text on your public page, /@${username}, and in the Commons. Nothing else on this page is published.`,
  replaces: 'It replaces what others read now, at a new address. Replies stay with the earlier text.',
  field: 'What others will read',
  readsNow: 'What others read now',
  tooLong: (over) => `The text is ${count(over)} ${over === 1 ? 'character' : 'characters'} too long.`,
  cancel: 'Cancel',
  close: 'Close',
  settings: 'Open Settings',

  loadFailed: "The buttons for your intentions couldn't be loaded.",
  tryAgain: 'Try again',
  failed: "That couldn't be saved. Please try again.",
  changedElsewhere: 'Your list was changed in another place, so nothing was done. This is the list as it is now.',
  changedWhileWriting: 'This intention was changed in another place, so nothing was published. Copy your text if you want to keep it, and open this again.',
};

/**
 * The sections of the list, each entry with what the server knows about it
 * (`own`: its key, kind and what is published of it) or without, when it is
 * not certain which one is meant: then the entry has no buttons.
 */
export function sectionsWithOwn(content, entries) {
  const sections = parseIntentions(content);
  const shown = sections.flatMap((s) => s.entries);
  const known = entries || [];
  const sameName = (a, b) => a.trim() === b.trim();
  const inOrder = shown.length === known.length
    && shown.every((e, i) => sameName(e.name, known[i].name));
  const only = (list, name) => {
    const found = list.filter((x) => sameName(x.name, name));
    return found.length === 1 ? found[0] : null;
  };
  let n = 0;
  return sections.map((section) => ({
    ...section,
    entries: section.entries.map((entry) => {
      const at = n;
      n += 1;
      const own = inOrder
        ? known[at]
        : only(shown, entry.name) && only(known, entry.name);
      return own ? { ...entry, own } : entry;
    }),
  }));
}

/**
 * What stands in the place of an entry that a button took away: a line
 * that says so. `after` are the keys of the entries (and lines) above it in
 * its section, the nearest first; a line's key is that of its entry.
 */
export function traceOf(items, section, key, what) {
  const at = items.findIndex((item) => item.key === key);
  return {
    ...what,
    key,
    section,
    after: items.slice(0, at).map((item) => item.key).reverse(),
  };
}

/** A section's entries with the lines of *traces* where their entries were. */
export function itemsOf(section, traces) {
  const items = section.entries.map((entry, i) => ({
    key: entry.own ? entry.own.key : `entry-${i}`, entry,
  }));
  traces.filter((t) => t.section === section.title).forEach((trace) => {
    const above = trace.after.find((key) => items.some((item) => item.key === key));
    const at = above === undefined ? 0 : items.findIndex((item) => item.key === above) + 1;
    items.splice(at, 0, { key: trace.key, trace });
  });
  return items;
}
