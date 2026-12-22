// What heard words mean for a live call (docs/LIVE-CALL.md): whether they
// interrupt Loore, whether they are Loore's own voice coming back through
// the microphone, and how far into a reply its voice has come. Text only.

// INTRODUCED HEURISTIC: words that show the person is listening and, said
// on their own, don't stop Loore. A short list, for the languages people
// have used in Loore so far; anything not on it stops Loore.
const AGREEING = [
  // "M H M." is how the transcription sometimes writes mhm.
  'mhm', 'mmhmm', 'mm', 'mmm', 'm h m', 'uhhuh', 'aha', 'ah', 'oh', 'yeah', 'yea', 'yep',
  'yup', 'yes', 'right', 'ok', 'okay', 'sure', 'exactly', 'true', 'indeed',
  'i see', 'got it', 'of course', 'makes sense', 'go on',
  'jo', 'jojo', 'jasně', 'přesně', 'dobře', 'ano',
  'ja', 'genau', 'klar', 'stimmt', 'sí', 'claro', 'vale', 'oui', 'daccord', 'voilà',
];
// Sounds of thinking. They stop nothing and are no answer on their own.
const HESITATING = ['um', 'umm', 'uh', 'uhh', 'uhm', 'er', 'erm', 'eh', 'hm', 'hmm', 'hmmm', 'ehm', 'äh', 'ähm'];

const QUIET_WORDS = new Set([...AGREEING, ...HESITATING].filter((w) => !w.includes(' ')));
const QUIET_PHRASES = AGREEING.filter((w) => w.includes(' ')).map((w) => w.split(' '));
const HESITATING_SET = new Set(HESITATING);

// The words of a text, lower case, without punctuation. Hyphens and
// apostrophes join ("uh-huh" and "d'accord" are one word each).
export function wordsOf(text) {
  return (String(text || '').toLowerCase()
    .replace(/[’'`´\-‐‑]/g, '')
    .match(/[\p{L}\p{N}]+/gu)) || [];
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
  const tokens = String(heard || '').split(/(\s+)/);
  const spots = []; // the token index after each word
  const words = [];
  tokens.forEach((token, i) => {
    wordsOf(token).forEach((w) => { words.push(w); spots.push(i + 1); });
  });
  let longest = 0;
  for (let start = 0; start < said.length; start += 1) {
    let n = 0;
    while (n < words.length && said[start + n] === words[n]) n += 1;
    longest = Math.max(longest, n);
  }
  if (longest < 2) return String(heard || '').trim();
  return tokens.slice(spots[longest - 1]).join('').trim();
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
