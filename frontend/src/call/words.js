// What heard words mean for a live call (docs/LIVE-CALL.md): whether they
// interrupt Loore, whether they are Loore's own voice coming back through
// the microphone, and how far into a reply its voice has come. Text only.

// INTRODUCED HEURISTIC: words that show the person is listening and, said
// on their own, don't stop Loore. A short list, for the languages people
// have used in Loore so far; anything not on it stops Loore.
const AGREEING = [
  // "M H M." is how the transcription sometimes writes mhm. "No jo" is not
  // here: a "no" would have to wait for the next word.
  'mhm', 'mhmm', 'mmhm', 'mmhmm', 'mmmhmm', 'mm', 'mmm', 'm h m', 'uhhuh', 'aha', 'ah', 'oh', 'yeah', 'yea', 'yep',
  'yup', 'yes', 'right', 'ok', 'okay', 'sure', 'exactly', 'true', 'indeed',
  'i see', 'i know', 'got it', 'of course', 'makes sense', 'go on',
  'thats right', 'thats true',
  'jo', 'jojo', 'to jo', 'jasně', 'přesně', 'přesně tak', 'dobře', 'ano', 'to je pravda',
  'ja', 'genau', 'klar', 'stimmt', 'sí', 'claro', 'vale', 'oui', 'daccord', 'voilà',
];
// Sounds of thinking. They stop nothing and are no answer on their own.
const HESITATING = ['um', 'umm', 'uh', 'uhh', 'uhm', 'er', 'erm', 'eh', 'hm', 'hmm', 'hmmm', 'ehm', 'äh', 'ähm'];

const QUIET_WORDS = new Set([...AGREEING, ...HESITATING].filter((w) => !w.includes(' ')));
const QUIET_PHRASES = AGREEING.filter((w) => w.includes(' ')).map((w) => w.split(' '));
const HESITATING_SET = new Set(HESITATING);

// How a text is written down: where the transcription spells mhm in letters
// ("M H M"), as the word it was. Everything else stays as it was understood.
export function asSaid(text) {
  const whole = String(text || '');
  return whole.replace(/(^|[^\p{L}\p{N}])M H M(?![\p{L}\p{N}])/gu, (all, before, at) => (
    `${before}${/(^|[.?!])\s*$/.test(whole.slice(0, at) + before) ? 'Mhm' : 'mhm'}`));
}

// Scripts that put no spaces between words: each character counts as one.
const UNSPACED = '\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}\\p{Script=Thai}'
  + '\\p{Script=Lao}\\p{Script=Khmer}\\p{Script=Myanmar}';
const LETTERS = `(?:(?![${UNSPACED}])[\\p{L}\\p{N}\\p{M}])+`;
// Hyphens and apostrophes join ("uh-huh" and "d'accord" are one word each).
const JOINING = '[’\'`´\\-‐‑]';
const WORD = new RegExp(`[${UNSPACED}]\\p{M}*|${LETTERS}(?:${JOINING}+${LETTERS})*`, 'gu');
const JOINS = new RegExp(JOINING, 'g');

// The words of a text, lower case, without punctuation, and where each
// begins and ends in it.
export function tokensOf(text) {
  return [...String(text || '').matchAll(WORD)].map((match) => ({
    word: match[0].replace(JOINS, '').toLowerCase(),
    start: match.index,
    end: match.index + match[0].length,
  }));
}

export const wordsOf = (text) => tokensOf(text).map((token) => token.word);

// *text* without its first *count* words, and up to there.
export function textFrom(text, count) {
  const tokens = tokensOf(text);
  if (count <= 0) return String(text || '').trim();
  return count < tokens.length ? text.slice(tokens[count].start).trim() : '';
}
export function textUntil(text, count) {
  const tokens = tokensOf(text);
  return (count < tokens.length ? text.slice(0, tokens[Math.max(0, count)].start) : text).trim();
}

export function hasWords(text) {
  return wordsOf(text).length > 0;
}

// Only sounds of thinking ("um", "hmm"), or nothing.
export function onlyHesitation(text) {
  return wordsOf(text).every((w) => HESITATING_SET.has(w));
}

// How many of the first *words* are a quiet word or phrase.
function quietWordsAt(words) {
  const phrase = QUIET_PHRASES.find((p) => p.every((w, k) => words[k] === w));
  if (phrase) return phrase.length;
  return QUIET_WORDS.has(words[0]) ? 1 : 0;
}

// Whether *words*, the last one perhaps cut, are the beginning of one.
function mayBecomeQuiet(words) {
  const last = words.length - 1;
  const begins = (p) => words.length <= p.length
    && words.every((w, k) => (k === last ? p[k].startsWith(w) : p[k] === w));
  return QUIET_PHRASES.some(begins) || [...QUIET_WORDS].some((q) => begins([q]));
}

// Whether *text* lets Loore go on speaking: nothing but words that show
// the person is listening. While the text is still coming (*final* false)
// its last word may be cut: "ye" waits for "yeah".
export function letsLooreGoOn(text, final = true) {
  let rest = wordsOf(text);
  while (rest.length) {
    const taken = quietWordsAt(rest);
    if (!taken) return !final && mayBecomeQuiet(rest);
    rest = rest.slice(taken);
  }
  return true;
}

// How many of *heard*, in order, are found in *spoken* (longest common
// subsequence).
function inOrder(heard, spoken) {
  let previous = new Array(spoken.length + 1).fill(0);
  heard.forEach((word) => {
    const row = [0];
    for (let j = 1; j <= spoken.length; j += 1) {
      row[j] = spoken[j - 1] === word
        ? previous[j - 1] + 1 : Math.max(previous[j], row[j - 1]);
    }
    previous = row;
  });
  return previous[spoken.length];
}

// INTRODUCED HEURISTIC: this share of the heard words, in order, must be
// what Loore says at that moment for them to be its own voice.
export const ECHO_SHARE = 0.75;

// Whether *heard* is Loore's own voice: the words it is saying (*spoken*,
// the text around the place its voice has reached).
export function isEcho(heard, spoken, final = true) {
  const words = wordsOf(heard);
  const said = wordsOf(spoken);
  if (!words.length || !said.length) return false;
  if (!final) {
    // The last word may be cut in the middle.
    const last = words[words.length - 1];
    if (!said.includes(last) && said.some((w) => w.startsWith(last))) words.pop();
    if (!words.length) return true;
  }
  return inOrder(words, said) / words.length >= ECHO_SHARE;
}

// *heard* without Loore's own words at its start: a person who begins to
// speak over the loudspeaker is heard after a piece of the reply. Only a
// run of at least two words that stands in *spoken* just like that.
export function withoutEcho(heard, spoken) {
  const said = wordsOf(spoken);
  const words = wordsOf(heard);
  let longest = 0;
  for (let start = 0; start < said.length; start += 1) {
    let n = 0;
    while (n < words.length && said[start + n] === words[n]) n += 1;
    longest = Math.max(longest, n);
  }
  return longest < 2 ? String(heard || '').trim() : textFrom(heard, longest);
}

// Whether *text* ends with a sentence's end, in whatever script. Not "…":
// that is how an unfinished sentence is written.
export function endsSentence(text) {
  const end = /[.?!。！？｡؟۔।॥።፧]+["'”’»›)\]」』）]*\s*$/u.exec(String(text || ''));
  return !!end && !end[0].startsWith('..');
}

// ── The same sound heard twice ───────────────────────────────────────────

// INTRODUCED HEURISTIC: what it costs to take one word for another. A word
// that begins like it is probably the same one, heard better.
function difference(a, b) {
  if (a === b) return 0;
  let same = 0;
  while (same < a.length && a[same] === b[same]) same += 1;
  return same >= 2 && same * 2 >= Math.max(a.length, b.length) ? 0.5 : 1;
}

// Finds the words *old* at the beginning of *words* (fewest differences).
// About *skip* of the old ones, the first, were not sent again. Answers how
// many first ones are not there (*skipped*), for each number of old words how
// many of the new stand for them (*places*), the end of the last one that was
// found (*end*), and whether *words* hold them: most of them, and at most one
// in five, or one, left out.
function findAgain(old, words, skip) {
  const size = Math.min(words.length, 2 * old.length + 10);
  const cost = [];
  const from = [];
  for (let i = 0; i <= old.length; i += 1) {
    cost.push(new Float32Array(size + 1));
    from.push(new Uint8Array(size + 1)); // 1 both, 2 an old word more, 3 a new one more
    for (let j = 0; j <= size; j += 1) {
      let best = Infinity;
      if (j === 0) best = skip ? 0.5 * Math.abs(i - skip) : 0.9 * i;
      let way = 0;
      const take = (value, next) => { if (value < best) { best = value; way = next; } };
      if (i && j) take(cost[i - 1][j - 1] + difference(old[i - 1], words[j - 1]), 1);
      if (i) take(cost[i - 1][j] + 1, 2);
      if (j) take(cost[i][j - 1] + 1, 3);
      cost[i][j] = best;
      from[i][j] = way;
    }
  }
  const last = cost[old.length];
  let at = 0;
  for (let j = 1; j <= size; j += 1) if (last[j] <= last[at]) at = j;
  const places = new Array(old.length + 1).fill(0);
  let end = 0;
  let i = old.length;
  let j = at;
  let leftOut = 0;
  let same = 0;
  places[i] = j;
  while (i > 0 && from[i][j]) {
    const way = from[i][j];
    if (way === 1 && difference(old[i - 1], words[j - 1]) < 1) {
      same += 1;
      if (!end) end = j;
    }
    if (way === 2 && end) leftOut += 1;
    if (way !== 2) j -= 1;
    if (way !== 3) { i -= 1; places[i] = j; }
  }
  const found = old.length - i;
  // *skip* comes from the time and may be wrong by a few words. That is no
  // reason to doubt when two or more of the old words were found.
  const isSure = !skip || same >= 2;
  const start = skip ? 0.5 * Math.abs(i - skip) : 0.9 * i;
  return {
    skipped: i,
    places,
    end,
    holds: end > 0 && last[at] - (isSure ? start : 0) <= found / 2,
    whole: leftOut <= Math.max(1, found / 5),
  };
}

/**
 * A sentence with a breath in it is heard in pieces, and wrongly; so the
 * sound of its pieces is sent again together with what follows, as one.
 *   olds   the words of the pieces as they were understood alone
 *   text   what was understood of all of it, and of what follows
 *   final  false while its words are still coming: until there are more of
 *          them than the old ones, the old ones stay, so that nothing that
 *          was shown disappears
 *   skip   the share of the old words whose sound was not sent again
 *   inside the sound begins inside a sentence: its first two words were
 *          understood better before, and stay
 * Answers the words for each piece from now on, and last the new ones. When
 * *text* doesn't hold the old words, or some of them are missing in it, or it
 * is shorter than they are, they stay and only what is new is added: nothing
 * spoken is lost.
 */
export function heardAgain(olds, text, { final = true, skip = 0, inside = skip > 0 } = {}) {
  const old = olds.flatMap(wordsOf);
  const tokens = tokensOf(text);
  if (!tokens.length) return [...olds, ''];
  if (!old.length) return [...olds, text.trim()];
  const skipping = Math.round(skip * old.length);
  if (!final && tokens.length <= old.length - skipping) return [...olds, ''];
  const {
    skipped, places, end, holds, whole,
  } = findAgain(old, tokens.map((token) => token.word), skipping);
  if (!holds) return [...olds, text.trim()];
  const added = textFrom(text, end);
  if (!whole || tokens.length < old.length - skipped) return [...olds, added];
  const cut = (j) => (j < tokens.length ? tokens[j].start : text.length);
  const staying = inside ? Math.max(skipped, Math.min(skipped + 2, old.length - 1)) : skipped;
  let count = 0;
  const next = olds.map((piece) => {
    const first = count;
    count += wordsOf(piece).length;
    if (count <= staying) return piece;
    const stays = first < staying ? textUntil(piece, staying - first) : '';
    // What was heard before the first old word belongs to the first piece.
    const begin = Math.min(end, first <= staying ? (inside ? places[staying] : 0) : places[first]);
    const heard = text.slice(begin ? cut(begin) : 0, cut(Math.min(end, places[count]))).trim();
    return [stays, heard].filter(Boolean).join(' ');
  });
  // A last old word that was not found again was understood wrongly, or
  // left out: what stands in its place counts as new.
  return [...next, added];
}

// Where each part of the speech stands in the reply: [{start, end}] in
// characters. The parts are read aloud without markdown, so a part that is
// not found word for word is placed after the one before it.
export function placesOf(reply, parts) {
  const places = [];
  let from = 0;
  parts.forEach((part) => {
    const text = String((part && part.text) || '').trim();
    let start = text ? reply.indexOf(text, from) : from;
    let end = start + text.length;
    if (start < 0) {
      // Found by its first and last words instead.
      const words = text.split(/\s+/);
      const first = reply.indexOf(words.slice(0, 2).join(' '), from);
      start = first >= 0 ? first : from + reply.slice(from).search(/\S|$/);
      const last = reply.indexOf(words.slice(-2).join(' '), start);
      end = last >= 0 && last - start < text.length * 1.5
        ? last + words.slice(-2).join(' ').length
        : start + text.length;
    }
    if (reply.length) end = Math.min(end, reply.length);
    start = Math.min(start, end);
    places.push({ start, end });
    from = end;
  });
  return places;
}

// The characters of the reply that were heard when its voice is at
// *position* ({part, share}: which part, and how much of it was played):
// up to the end of the last whole word.
export function charactersHeard(reply, parts, position) {
  if (!position || position.part < 0 || !parts.length) return 0;
  const places = placesOf(reply, parts);
  const place = places[Math.min(position.part, places.length - 1)];
  if (position.part >= places.length || position.share >= 1) return place.end;
  const at = place.start + Math.floor((place.end - place.start) * Math.max(0, position.share));
  if (/\s/.test(reply[at] || ' ')) return at;
  const space = reply.slice(place.start, at).search(/\s\S*$/);
  return space < 0 ? place.start : place.start + space;
}

// The sentence of *text* that holds the character *at*. A point inside a
// word or a number ("3.5") ends nothing: a space has to follow.
export function sentenceAt(text, at) {
  const whole = String(text || '');
  const ends = /[.!?…]+["'”’)\]]*(?=\s)|\n+/g;
  let start = 0;
  let sentence = '';
  for (let match = ends.exec(whole); match; match = ends.exec(whole)) {
    const end = match.index + match[0].length;
    const found = whole.slice(start, end).trim();
    if (found) sentence = found;
    if (at < end && found) return found;
    start = end;
  }
  return whole.slice(start).trim() || sentence;
}

// The last words of a long text, from a word's start.
export function tailOf(text, length) {
  const whole = String(text || '');
  if (whole.length <= length) return whole;
  const cut = whole.slice(-length);
  return `… ${cut.slice(cut.search(/\s/) + 1)}`;
}
