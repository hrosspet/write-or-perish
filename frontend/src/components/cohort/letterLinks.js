// What a link in the founder's letter shows when the reader points at it
// (LinkPreviews; Peter, 2026-12-04: "display the link preview (statically,
// we know what we're linking ...) in the letter for mouseover"). The cards
// are server data, never part of the app's code (they name other people
// and carry their posts and pictures): the letter page reads them from
// GET /api/invitation/<code>/previews, `{ links, notes }`, only the cards
// of the parts of that letter the reader may read, which the server takes
// from its own folder (backend/utils/letter_assets.py). Nothing is
// fetched from the linked site or from any preview service, and no image
// comes from outside Loore. A link that is not in the table shows nothing.
//
// An entry: `site` (where the link goes), `kind` ("post", "profile" or
// "note"), `handle` and `name` (the author, for X), and, where known,
// `title` and `description` (one or two lines), `text` (a post's own
// words), `date`, `avatar` and `image` (URLs the server gives, under
// /api/invitation/<code>/assets/), `quoted` (the post it quotes: name,
// handle, date, text, avatar) and, for a note, `items` (lines of a list,
// each with `before`, `text`, `after` and an optional `href`).

// Notes (Peter, 2026-12-07): words in the letter with a card of their own
// that lead nowhere. The letter's text writes one as a link to
// "#note-<name>"; the card is the table's `notes[<name>]`. A line of a
// note's list may carry a link; the card of such a note can be entered
// with the mouse.
export const NOTE_HREF = '#note-';

// A note the page adds itself (A.218; Peter, 2026-12-17: "I wouldn't
// place it into the main text, more like another preview"): on the words
// "read public posts" in the opening ("Loore read public posts to find
// people who might be interested."), a card saying that Loore also
// prepared a profile and a list of intentions from those posts. The
// letter's stored text is not changed: the page marks the words where it
// finds them (LetterView.rehypePhraseNote), and a letter without them
// gets no such note. Unlike the server's cards, it names nobody, so it is
// part of the app. The server accepts its "note_opened" for a letter
// whose opening has the words (backend/utils/letter_tracking.py,
// PREPARED_NOTE and PREPARED_NOTE_PHRASE).
export const PREPARED_NOTE = 'prepared-profile';
export const PREPARED_NOTE_PHRASE = 'read public posts';
// A letter part's `phraseNote` (LetterView.RevealMarkdown) for it.
export const PREPARED_PHRASE_NOTE = { phrase: PREPARED_NOTE_PHRASE, note: PREPARED_NOTE };
export const PREPARED_NOTE_CARD = {
  kind: 'note',
  text: 'From your public posts Loore also prepared a first profile and a list of intentions for you, '
    + 'so that your first reflection starts from something. After you sign in you can read them and '
    + 'correct them.',
};

/** The server's notes with the page's own (PREPARED_NOTE) added. */
export function withPreparedNote(notes) {
  return { ...(notes || {}), [PREPARED_NOTE]: PREPARED_NOTE_CARD };
}

/**
 * The table's key for a link: host without "www."/"mobile.", twitter.com
 * as x.com, the path without a trailing slash, no query or fragment; X's
 * paths in lower case (handles are not case-sensitive there).
 */
export function previewKey(href) {
  let url;
  try {
    url = new URL(href);
  } catch (e) {
    return null;
  }
  if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
  let host = url.hostname.toLowerCase().replace(/^(www|mobile)\./, '');
  if (host === 'twitter.com') host = 'x.com';
  let path = url.pathname.replace(/\/+$/, '');
  if (host === 'x.com') path = path.toLowerCase();
  return `${host}${path}`;
}

export function previewFor(href, table) {
  const key = previewKey(href);
  return key && table ? table[key] || null : null;
}

/** The card's last line: where the link goes. */
export function previewSiteLine(entry) {
  if (entry.kind === 'post') {
    return entry.date ? `Post on ${entry.site}, ${entry.date}` : `Post on ${entry.site}`;
  }
  if (entry.kind === 'profile') return `Profile on ${entry.site}`;
  if (entry.kind === 'note') return null;
  return entry.site || null;
}
