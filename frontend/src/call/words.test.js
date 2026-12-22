import {
  charactersHeard, hasWords, isEcho, letsLooreGoOn, onlyHesitation, placesOf,
  sentenceAt, tailOf, withoutEcho, wordsOf,
} from './words';

test('words, whatever the punctuation, case and language', () => {
  expect(wordsOf('Uh-huh, that’s it. 3 dny!')).toEqual(['uhhuh', 'thats', 'it', '3', 'dny']);
  expect(wordsOf('Jasně, přesně')).toEqual(['jasně', 'přesně']);
  expect(hasWords(' … ')).toBe(false);
  expect(hasWords(null)).toBe(false);
});

test.each([
  ['mhm', true], ['M H M.', true], ['Mm-hmm.', true], ['Yeah, yeah.', true], ['OK, I see.', true],
  ['right', true], ['Got it.', true], ['Jasně.', true], ['', true], ['um', true],
  ['no', false], ['stop', false], ['wait', false], ['Yeah, but', false],
  ['okay so', false], ['I see what you mean', false], ['Right side', false],
])('%s lets Loore go on: %s', (text, expected) => {
  expect(letsLooreGoOn(text)).toBe(expected);
});

test('a word cut in the middle waits for its end', () => {
  expect(letsLooreGoOn('ye', false)).toBe(true);
  expect(letsLooreGoOn('ye', true)).toBe(false);
  expect(letsLooreGoOn('I', false)).toBe(true);
  expect(letsLooreGoOn('I', true)).toBe(false);
  expect(letsLooreGoOn('I th', false)).toBe(false);
  expect(letsLooreGoOn('sto', false)).toBe(false);
});

test('sounds of thinking', () => {
  expect(onlyHesitation('Um, hmm.')).toBe(true);
  expect(onlyHesitation('Um, mhm.')).toBe(false);
  expect(onlyHesitation('Um, so')).toBe(false);
});

describe('Loore heard through the microphone', () => {
  const spoken = 'A free evening, and the kitchen got it instead of your brother.';
  test.each([
    ['the kitchen got it', true, true],
    ['a free evening in the kitchen', true, true],
    ['the kit', false, true],
    ['no, wait', true, false],
    ['my brother is ill', true, false],
    ['it was not the kitchen at all', true, false],
    ['', true, false],
  ])('%s (final %s): %s', (heard, final, expected) => {
    expect(isEcho(heard, spoken, final)).toBe(expected);
  });
  test('nothing is said, nothing is an echo', () => {
    expect(isEcho('hello', '')).toBe(false);
  });
  test('its words are taken off the start, the person’s stay as they are', () => {
    expect(withoutEcho('The kitchen got it. No, listen: I wrote!', spoken)).toBe('No, listen: I wrote!');
    expect(withoutEcho('Your brother', spoken)).toBe('');
    // One word in common is no echo.
    expect(withoutEcho('The letter is done', spoken)).toBe('The letter is done');
    expect(withoutEcho('No, the kitchen got it', spoken)).toBe('No, the kitchen got it');
  });
});

describe('how much was heard', () => {
  const reply = '**A free evening.** The kitchen got it. And your brother?';
  const parts = [
    { text: 'A free evening.' }, { text: 'The kitchen got it. And your brother?' },
  ];
  test('each part stands where its words are', () => {
    const [one, two] = placesOf(reply, parts);
    expect(reply.slice(one.start, one.end)).toBe('A free evening.');
    expect(reply.slice(two.start, two.end)).toBe('The kitchen got it. And your brother?');
  });
  test('a part whose markdown was taken out', () => {
    const text = 'One. Then *really* go to the [shop](https://x.y) today. End.';
    const [, two, three] = placesOf(text, [
      { text: 'One.' }, { text: 'Then really go to the shop today.' }, { text: 'End.' }]);
    expect(two.start).toBe(5);
    expect(two.end).toBeGreaterThan(30);
    expect(text.slice(three.start, three.end)).toBe('End.');
  });
  test('whole words only', () => {
    expect(charactersHeard(reply, parts, null)).toBe(0);
    expect(charactersHeard(reply, parts, { part: 0, share: 0 })).toBe(2);
    expect(reply.slice(0, charactersHeard(reply, parts, { part: 0, share: 0.4 }))).toBe('**A free');
    expect(charactersHeard(reply, parts, { part: 0, share: 1 })).toBe(17);
    expect(reply.slice(0, charactersHeard(reply, parts, { part: 1, share: 0.5 })))
      .toMatch(/The kitchen got$/);
    expect(charactersHeard(reply, parts, { part: 1, share: 1 })).toBe(reply.length);
    expect(charactersHeard(reply, parts, { part: 5, share: 0 })).toBe(reply.length);
  });
});

test('the sentence at a place', () => {
  const text = 'It took 3.5 hours. Really? "Yes."\n\nThen we left';
  expect(sentenceAt(text, 0)).toBe('It took 3.5 hours.');
  expect(sentenceAt(text, 20)).toBe('Really?');
  expect(sentenceAt(text, 28)).toBe('"Yes."');
  expect(sentenceAt(text, 40)).toBe('Then we left');
  expect(sentenceAt(text, 4000)).toBe('Then we left');
  expect(sentenceAt('Done.', 5)).toBe('Done.');
  expect(sentenceAt('', 0)).toBe('');
});

test('the end of a long text begins at a word', () => {
  expect(tailOf('one two', 20)).toBe('one two');
  expect(tailOf('one two three four', 11)).toBe('… three four');
});
