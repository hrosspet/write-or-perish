/**
 * The words of a dictation come into a box that the person can already change:
 * while they still speak, and after Stop until all of the audio is text
 * (A.247). What they changed stays, and nothing is taken out of the box. What
 * comes is added at its place in the recording; where the person changed the
 * text at that place, at the end, and the form says so. The phone apps have
 * the same rule.
 */

const GAP = '\n\n';

// INTRODUCED HEURISTIC: a place between two paragraphs is found again when so
// many characters before it, or after it, stand in the box as they came, once,
// with the empty line. Half a line: long enough to be there only once, short
// enough that a correction elsewhere in the paragraph doesn't count.
const NEXT_TO_IT = 40;

// What the server puts above the text of a finished dictation that begins a
// thread. Nobody said it, so it may be left out.
const HEADING = /^# \d{4}-\d\d-\d\d \d\d:\d\d:\d\d /;

export const WORDS_AT_THE_END = 'Some of what you said became text later. It '
  + 'is at the end, because you had changed the text where it belongs.';

const paragraphs = (text) => (text ? text.split(GAP) : []);

// What makes an empty line between `text` and what comes after it.
const gapAfter = (text) => {
  if (!text.trim() || text.endsWith(GAP)) return '';
  return text.endsWith('\n') ? '\n' : GAP;
};

// The paragraphs of `has` that aren't in `had` yet, as [{ after, words }]:
// `words` come after the first `after` paragraphs of `had`. null when `has`
// isn't `had` with something added.
function whatIsNew(had, has) {
  const runs = [];
  let after = 0;
  has.forEach((paragraph) => {
    const run = runs[runs.length - 1];
    if (paragraph === had[after]) after += 1;
    else if (run?.after === after) run.words.push(paragraph);
    else runs.push({ after, words: [paragraph] });
  });
  return after === had.length ? runs : null;
}

// Where `box` has the empty line that `text` has at `at`; -1 if it can't be
// said.
function samePlace(box, text, at) {
  if (box === text) return at;
  const after = at + GAP.length;
  const place = [[Math.max(0, at - NEXT_TO_IT), after], [at, after + NEXT_TO_IT]]
    .map(([from, to]) => {
      const found = box.indexOf(text.slice(from, to));
      const once = found >= 0 && box.indexOf(text.slice(from, to), found + 1) < 0;
      return once ? found + at - from : -1;
    });
  return place[0] >= 0 ? place[0] : place[1];
}

/**
 * The text in the box, with what the recording has by now.
 *
 * @param {string} box - what the box has
 * @param {string} typed - what it had when the recording was begun
 * @param {string} had - the recording's text as the form was given it last
 * @param {string} has - the recording's text now
 * @returns {{text: string, moved: boolean, shift: function(number): number}}
 *   `moved`: something is at the end that belongs elsewhere. `shift`: where a
 *   place in `box` (the caret) is in `text`.
 */
export function withLateWords(box, { typed, had, has }) {
  const start = typed + gapAfter(typed);
  const before = had ? start + had : typed;
  const known = paragraphs(had);
  const now = paragraphs(has);
  let runs = whatIsNew(known, now);
  if (!runs && box === before) {
    // The recording's text is another one, and nobody changed it here.
    return { text: has ? start + has : box, moved: false, shift: (at) => at };
  }
  runs = runs || [{ after: -1, words: now.filter((words) => !known.includes(words)) }];

  const inserts = [];
  const atEnd = [];
  let moved = false;
  runs.forEach(({ after, words }) => {
    if (after === known.length) {
      atEnd.push(...words);
      return;
    }
    // Before the first words: right after what was typed before.
    const first = after === 0 && box.startsWith(start);
    let at = first ? start.length : -1;
    if (!first && (after > 0 || (after === 0 && typed.trim()))) {
      at = samePlace(box, before, after
        ? start.length + known.slice(0, after).join(GAP).length
        : start.length - GAP.length);
    }
    const wanted = HEADING.test(words[0]) && (at < 0 || !box.slice(at).trim())
      ? words.slice(1) : words;
    if (!wanted.length) return;
    if (at < 0) {
      atEnd.push(...wanted);
      moved = !!box.trim();
    } else {
      const text = wanted.join(GAP);
      inserts.push({ at, text: first ? text + GAP : GAP + text });
    }
  });
  if (atEnd.length) {
    inserts.push({ at: box.length, text: gapAfter(box) + atEnd.join(GAP) });
  }
  inserts.sort((one, other) => one.at - other.at);
  return {
    text: inserts.reduceRight(
      (text, { at, text: words }) => text.slice(0, at) + words + text.slice(at), box),
    moved,
    shift: (place) => inserts.reduce(
      (to, { at, text }) => (at < place ? to + text.length : to), place),
  };
}
