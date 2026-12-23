// "Look through my writing for something to give" (SHARE_SUGGEST_V1,
// docs/SHARE-SUGGESTIONS.md): the words of its pages.
import { countWord, joinPlain } from './circles';
import { formatLongDate } from './date';

export const LOOK_LABEL = 'Look through my writing for something to give';
export const ENTRY_LABEL = 'Is there something in this to give?';
export const ACTIVE_LOOK = ['queued', 'reading', 'choosing', 'writing'];
export const isLooking = (look) => !!look && ACTIVE_LOOK.includes(look.state);

// What taking back can't undo: said before anything leaves, and again
// where it is taken back.
export const TAKE_BACK_LATER = 'You can take it back later. Whoever has read it by then has read it, '
  + 'and may have copied it.';

const many = (n, one, more) => `${n} ${n === 1 ? one : more}`;
// "Somebody who starts one." as a line of its own: "For somebody who ...".
export const forWhom = (text) => (/^Somebody\b/.test(text)
  ? `For s${text.slice(1)}` : `For: ${text}`);
const first = (text) => text.charAt(0).toUpperCase() + text.slice(1);

// Before a look: what would be read.
export function scopeSentence({ entries, none }, everything) {
  const which = everything
    ? `all ${many(entries, 'private entry', 'private entries')} of yours`
    : `your ${many(entries, 'private entry', 'private entries')} of the last twelve months`;
  const left = none > 0
    ? ` ${none} more ${none === 1 ? 'is' : 'are'} not read, because ${none === 1 ? 'its' : 'their'} AI usage is None.`
    : '';
  return `Loore reads ${which}.${left}`;
}

// While it runs.
export function progressSentence(look) {
  if (look.state === 'queued') return 'Loore starts in a moment.';
  if (look.node_id) {
    return look.state === 'writing'
      ? 'Loore has read the entry. Now it writes, and checks every sentence for what should stay with you.'
      : 'Loore reads the entry.';
  }
  if (look.state === 'reading') {
    return look.entries_total
      ? `Loore reads your entries: ${look.entries_read} of ${look.entries_total}.`
      : 'Loore reads your entries.';
  }
  if (look.state === 'choosing') return 'Loore has read them and chooses what could help somebody.';
  const texts = look.texts_total === 1 ? 'a text' : `${countWord(look.texts_total)} texts`;
  return `Loore writes ${texts}, and checks every sentence for what should stay with you.`
    + (look.texts_total > 1 && look.texts_done > 0
      ? ` ${first(countWord(look.texts_done))} of ${countWord(look.texts_total)} done.` : '');
}

// After it: what it found is on the page; these say the rest. When all of
// it is decided (``waiting`` is 0), how much was read is no news any more.
export function resultSentences(look, waiting) {
  if (!look || look.state !== 'done') return [];
  const out = [];
  if (look.found === 0) {
    out.push(look.node_id
      ? 'Loore found nothing in the entry to give.'
      : 'Loore found nothing to give this time.');
    if (look.note) out.push(look.note);
  }
  const texts = (n) => (n === 1 ? 'One text' : `${first(countWord(n))} texts`);
  if (look.withheld > 0) {
    out.push(`${texts(look.withheld)} said too little once everything that should stay with you was out, so `
      + `${look.withheld === 1 ? 'it is' : 'they are'} not here.`);
  }
  if (look.unread > 0) {
    out.push(`${texts(look.unread)} could not be checked to the end, so ${look.unread === 1 ? 'it is' : 'they are'} `
      + 'not here. You can look again.');
  }
  if (look.gone > 0) {
    out.push(`${texts(look.gone)} came from an entry you changed, deleted or set to None meanwhile, so `
      + `${look.gone === 1 ? 'it is' : 'they are'} not here.`);
  }
  const unread = look.entries_total - look.entries_read;
  if (!look.node_id && (waiting > 0 || look.found === 0 || unread > 0)) {
    const since = look.read_from ? ` since ${formatLongDate(look.read_from, { timeZone: 'UTC' })}` : '';
    out.push(`Loore read ${many(look.entries_read, 'entry', 'entries')}${since}.`
      + (unread > 0 ? ` ${unread} could not be read this time.` : '')
      + (look.entries_none > 0
        ? ` ${look.entries_none} more ${look.entries_none === 1 ? 'was' : 'were'} not read, because `
          + `${look.entries_none === 1 ? 'its' : 'their'} AI usage is None.` : ''));
  }
  return out;
}

// Under the text that would leave: whether a name of the entries is in it,
// or part of what is marked in them. The server looks each time the text
// changes; it stops nobody. It says what Loore did: no list of endings has
// every form a name can take.
export function namesSentences(names, lookOver) {
  const out = [];
  const inside = lookOver?.names || [];
  const maybe = lookOver?.maybe || [];
  if (inside.length > 0) {
    out.push({
      warn: true,
      text: `${joinPlain(inside)} ${inside.length === 1 ? 'is' : 'are'} named in the text now.`,
    });
  }
  if (maybe.length > 0) {
    out.push({ warn: true, text: `${joinPlain(maybe)} may be named in the text now.` });
  }
  if (out.length === 0 && names?.length > 0) {
    out.push({
      text: `These entries name ${joinPlain(names)}. Loore looked for `
        + (names.length === 1 ? 'the name in the text and did not find it.' : 'these names in the text and found none.'),
    });
  }
  if (lookOver?.marked) {
    out.push({ warn: true, text: 'Part of what is marked in your entries stands in the text now.' });
  }
  if (lookOver?.contact) {
    out.push({ warn: true, text: 'The text has a telephone number, an address or a private link in it now.' });
  }
  return out;
}

// Why a place stays, written behind it.
const WHY = {
  person: 'about somebody else', health: 'health', money: 'money', love: 'love',
  family: 'family', anger: 'anger', work: 'work', trouble: 'trouble',
  safety: 'safety', place: 'when or where', confidence: 'told in confidence',
  others_words: "somebody else's words",
};
export const whyItStays = (why) => WHY[why] || WHY.person;

// Words; in scripts without spaces between them (Chinese, Japanese, Thai
// and others) about two or four signs are one, as the server counts them.
const TWO = /[\u3005-\u3007\u3040-\u30fa\u30fc-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/g;
const FOUR = /[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff]/g;
export function countWords(text) {
  const signs = (kind) => (text.match(kind) || []).length;
  const spaced = text.replace(TWO, ' ').replace(FOUR, ' ').split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w));
  return spaced.length + Math.floor(signs(TWO) / 2) + Math.floor(signs(FOUR) / 4);
}

// A long stretch that was left out is folded to its two ends, cut between
// words; null when it is short enough to stand whole.
export function foldLong(text, limit = 700, end = 180) {
  if (text.length <= limit) return null;
  const head = text.slice(0, text.lastIndexOf(' ', end) + 1 || end);
  const from = text.length - end;
  const at = text.indexOf(' ', from);
  const tail = text.slice(at < 0 ? from : at);
  return { head, tail, words: countWords(text.slice(head.length, text.length - tail.length)) };
}

// Who can read a text that is out, as the server says it of the entry the
// text became ("read_by"): the person can change that in the entry's own
// form too. When it says nothing that is known here, nor does the page.
export const UNKNOWN_READERS = 'Loore could not find out who can read it now.';
export function whoCanReadIt(share, joinNames) {
  const when = `${share.status === 'published' ? 'Published' : 'Shared'} on ${formatLongDate(share.published_at)}.`;
  switch (share.read_by) {
    case 'everybody':
      return `${when} Everybody can read it${share.status === 'published' ? '' : ' now'}.`;
    case 'people':
      return share.readers?.length > 0
        ? `${when} ${joinNames(share.readers)} can read it, and nobody else.`
        : 'Nobody is in the circle you gave it to, so nobody else can read it now.';
    case 'only_you': return `${when} Its entry is private now, so nobody else can read it.`;
    case 'gone': return `${when} Its entry is deleted, so nobody else can read it.`;
    default: return UNKNOWN_READERS;
  }
}
export const CHAT_ONLY = 'Its AI usage is Chat, because not every entry it was made from allows Train.';

export const errorOf = (err, fallback = 'This did not work. Please try again.') =>
  err?.response?.data?.error || fallback;
