import { withLateWords } from './lateWords';

const HEADING = '# 2026-12-25 07:00:00 Voice note';
const put = (box, words) => withLateWords(box, { typed: '', had: '', has: '', ...words });
const text = (...args) => put(...args).text;

describe('nothing was changed in the box', () => {
  test.each([
    ['the first words', '', '', 'one', 'one'],
    ['the first words, after a typed text', 'Typed.', '', 'one', 'Typed.\n\none'],
    ['after a typed line that was ended', 'Typed.\n', '', 'one', 'Typed.\n\none'],
    ['after a typed text with an empty line', 'Typed.\n\n', '', 'one', 'Typed.\n\none'],
    ['the next words', 'Typed.', 'one', 'one\n\ntwo', 'Typed.\n\none\n\ntwo'],
    ['words between two others', 'Typed.', 'one\n\nthree', 'one\n\ntwo\n\nthree',
      'Typed.\n\none\n\ntwo\n\nthree'],
    ['words before the first ones', 'Typed.', 'two', 'one\n\ntwo', 'Typed.\n\none\n\ntwo'],
    ['the same words again', 'Typed.', 'one', 'one', 'Typed.\n\none'],
    ['said twice', '', 'Yes.\n\nYes.', 'Yes.\n\nNo.\n\nYes.\n\nYes.', 'Yes.\n\nNo.\n\nYes.\n\nYes.'],
    ['the finished text with its heading', 'Typed.', 'one', `${HEADING}\n\none\n\ntwo`,
      `Typed.\n\n${HEADING}\n\none\n\ntwo`],
    ['nothing was said', '', '', `${HEADING}\n\n`, `${HEADING}\n\n`],
    ['another text than before', 'Typed.', 'one', 'won\n\ntwo', 'Typed.\n\nwon\n\ntwo'],
    ['no text at all any more', 'Typed.', 'one', '', 'Typed.\n\none'],
  ])('%s', (_what, typed, had, has, becomes) => {
    const box = had ? `${text(typed, { typed, has: had })}` : typed;
    expect(put(box, { typed, had, has })).toMatchObject({ text: becomes, moved: false });
  });
});

describe('the person changed the text', () => {
  const had = 'I walked to the river in the morning, before it rained.\n\n'
    + 'Then I met an old friend, and we talked for an hour about the summer.';
  const [first, second] = had.split('\n\n');

  test('a correction stays, and the next words come after the text', () => {
    const box = had.replace('river', 'lake');
    expect(put(box, { had, has: `${had}\n\nIt was good.` }))
      .toMatchObject({ text: `${box}\n\nIt was good.`, moved: false });
  });

  test('what was typed at the end stays before the next words', () => {
    expect(text(`${had} Typed on.\n`, { had, has: `${had}\n\nNext.` }))
      .toBe(`${had} Typed on.\n\nNext.`);
  });

  test('what was typed before the first words came stays', () => {
    expect(text('Typed while I spoke.', { has: 'one' })).toBe('Typed while I spoke.\n\none');
    expect(text('Typed. And on.', { typed: 'Typed.', has: 'one' })).toBe('Typed. And on.\n\none');
  });

  const late = `${first}\n\nNobody else was there.\n\n${second}`;

  test.each([
    ['changed elsewhere', (words) => `Before. ${words.replace('summer', 'winter')} After.`],
    ['changed right before it', (words) => words.replace('before it rained', 'before the rain')],
    ['changed right after it', (words) => words.replace('Then I met', 'I met')],
    ['typed right after it', (words) => words.replace(second, `And this. ${second}`)],
  ])('words between two others come to their place: %s', (_what, change) => {
    expect(put(change(had), { had, has: late })).toMatchObject({
      text: change(late), moved: false,
    });
  });

  test.each([
    ['changed on both sides', had.replace('it rained', 'the rain').replace('Then I', 'I')],
    ['the empty line is gone', had.replace('\n\n', ' ')],
    ['a paragraph is gone', second],
    ['the place is there twice', `${had}\n\n${had}`],
  ])('they come to the end when it can not be told: %s', (_what, box) => {
    expect(put(box, { had, has: late })).toMatchObject({
      text: `${box}\n\nNobody else was there.`, moved: true,
    });
  });

  test('those for the end come after those that lost their place', () => {
    expect(text(second, { had, has: `${late}\n\nLast.` }))
      .toBe(`${second}\n\nNobody else was there.\n\nLast.`);
  });

  test('words before the first ones come after what was typed before', () => {
    const box = `Typed.\n\n${had.replace('I walked', 'We walked')}`;
    expect(put(box, { typed: 'Typed.', had, has: `Early.\n\n${had}` })).toMatchObject({
      text: `Typed.\n\nEarly.\n\n${had.replace('I walked', 'We walked')}`, moved: false,
    });
    // Also when that was changed, or they were; not both.
    const early = { typed: 'Typed.', had, has: `Early.\n\n${had}` };
    expect(put(`Typed again.\n\n${had}`, early))
      .toMatchObject({ text: `Typed again.\n\nEarly.\n\n${had}`, moved: false });
    expect(put(`Typed again.\n\nSo ${had}`, early))
      .toMatchObject({ text: `Typed again.\n\nSo ${had}\n\nEarly.`, moved: true });
  });

  test('the box was emptied: only what comes, and nothing to explain', () => {
    expect(put('', { typed: 'Typed.', had, has: late }))
      .toMatchObject({ text: 'Nobody else was there.', moved: false });
    expect(put('Anew.', { typed: 'Typed.', had, has: `${had}\n\nNext.` }).text)
      .toBe('Anew.\n\nNext.');
  });

  test('the heading of the finished text stands above its words, or nowhere', () => {
    const has = `${HEADING}\n\n${had}`;
    const corrected = had.replace('I walked', 'We walked');
    expect(put(corrected, { had, has }))
      .toMatchObject({ text: `${HEADING}\n\n${corrected}`, moved: false });
    expect(put(`Typed!\n\n${corrected}`, { typed: 'Typed.', had, has }))
      .toMatchObject({ text: `Typed!\n\n${corrected}`, moved: false });
    expect(put('Typed.\n\n', { typed: 'Typed.', had, has })).toMatchObject({ text: 'Typed.\n\n' });
    expect(put('', { had, has })).toMatchObject({ text: '', moved: false });
  });

  test('a recording whose text is another one than before: only added to', () => {
    expect(put(`${first} Typed.`, { had, has: `${second}\n\nOther words.` }))
      .toMatchObject({ text: `${first} Typed.\n\nOther words.`, moved: true });
  });
});

test('the caret stays at its letter', () => {
  const had = 'one\n\nthree';
  const box = `Typed.\n\n${had}`;
  const { text: whole, shift } = put(box, {
    typed: 'Typed.', had, has: 'zero\n\none\n\ntwo\n\nthree\n\nfour',
  });
  const at = (words) => box.indexOf(words) + words.length;
  ['Typ', 'on', 'one', 'thr', 'three'].forEach((words) => {
    expect(whole.slice(0, shift(at(words))).endsWith(words)).toBe(true);
  });
  // At the end of the text it is before what comes.
  expect(shift(at('three'))).toBe(whole.indexOf('\n\nfour'));
});

// Paragraphs come in any order, and the person changes the box in between.
test('whatever comes when, nothing is lost, doubled or out of order', () => {
  const random = (seed) => () => {
    // mulberry32
    seed += 0x6D2B79F5;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  let changedRuns = 0;
  let placed = 0;
  for (let seed = 1; seed <= 600; seed += 1) {
    const next = random(seed);
    const upTo = (n) => Math.floor(next() * n);
    const typed = ['', 'Typed before.', 'Typed before.\n', 'Typed\n\n'][upTo(4)];
    const said = Array.from({ length: 2 + upTo(6) }, (_, n) => (
      `[${n}] ${'some words said here '.repeat(upTo(4))}${n}.`));
    const there = new Set();
    let box = typed;
    let had = '';
    let changes = 0;
    let everMoved = false;
    while (there.size < said.length) {
      if (box && next() < 0.5) {
        // The person types something, or puts it over a piece of the text.
        const at = upTo(box.length + 1);
        const upToHere = next() < 0.7 ? at : Math.min(box.length, at + upTo(60));
        box = `${box.slice(0, at)}<${changes}>${box.slice(upToHere)}`;
        changes += 1;
      } else {
        const come = said.map((_, n) => n).filter((n) => !there.has(n) && next() < 0.4);
        come.forEach((n) => there.add(n));
        const has = said.filter((_, n) => there.has(n)).join('\n\n');
        const { text: whole, moved, shift } = withLateWords(box, { typed, had, has });
        everMoved = everMoved || moved;
        // Each letter of the box is there, in the same order.
        for (let i = 0; i < box.length; i += 1) {
          if (whole[shift(i + 1) - 1] !== box[i]) throw new Error(`seed ${seed}: letter ${i}`);
        }
        come.forEach((n) => {
          expect([seed, n, whole.split(`[${n}]`).length]).toEqual([seed, n, 2]);
        });
        if (come.length && come[0] < Math.max(...there) && changes && !moved) placed += 1;
        box = whole;
        had = has;
      }
    }
    if (changes) changedRuns += 1;
    else {
      expect([seed, box]).toEqual([seed,
        (typed ? `${typed.trimEnd()}\n\n` : '') + said.join('\n\n')]);
    }
    if (!everMoved) {
      const order = [...box.matchAll(/\[(\d+)\]/g)].map(([, n]) => Number(n));
      expect([seed, order]).toEqual([seed, [...order].sort((a, b) => a - b)]);
    }
  }
  // The runs were of the kind that is asked about.
  expect(changedRuns).toBeGreaterThan(300);
  expect(placed).toBeGreaterThan(50);
});
