import {
  asSaid, charactersHeard, endsSentence, hasWords, heardAgain, isEcho, letsLooreGoOn,
  onlyHesitation, placesOf, sentenceAt, tailOf, withoutEcho, wordsOf,
} from './words';

test('words, whatever the punctuation, case and language', () => {
  expect(wordsOf('Uh-huh, that’s it. 3 dny!')).toEqual(['uhhuh', 'thats', 'it', '3', 'dny']);
  expect(wordsOf('Jasně, přesně')).toEqual(['jasně', 'přesně']);
  expect(hasWords(' … ')).toBe(false);
  expect(hasWords(null)).toBe(false);
});

test('"M H M" is how the transcription writes mhm; other letters stay', () => {
  expect(asSaid('M H M, sure.')).toBe('Mhm, sure.');
  expect(asSaid('Yes. M H M. And then, M H M')).toBe('Yes. Mhm. And then, mhm');
  ['M H', 'AM H M', 'M H Miller', 'm h m', '', null].forEach((text) => {
    expect(asSaid(text)).toBe(text || '');
  });
});

test.each([
  ['mhm', true], ['M H M.', true], ['Mm-hmm.', true], ['Mm-hm.', true], ['Mhmm.', true], ['Yeah, yeah.', true], ['OK, I see.', true],
  ['Přesně tak.', true], ["That's right.", true], ["That's true.", true], ['Mhm, to jo.', true],
  ['Mhm, I know.', true], ["That's right, but", false], ["That's not it", false], ['No jo', false],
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

describe('the same sound heard twice', () => {
  const shown = (olds, text, options) => heardAgain(olds, text, options);

  test('only the last words were sent again, the first of them heard wrongly', () => {
    const old = ['The water was so low that I could', 'hear it.'];
    // How many were left out is told by the time, so it is only about right.
    [0.2, 0.5, 0.8].forEach((skip) => {
      expect(heardAgain(old, 'Good hear it. Then I swam.', { skip }))
        .toEqual([...old, 'Then I swam.']);
    });
    // One word that is the same may be a new one.
    expect(heardAgain(old, 'It was cold.', { skip: 0.2 })).toEqual([...old, 'It was cold.']);
  });

  test.each([
    // what was understood alone, then of the whole
    [['The water was so low.'], 'The water was so low that I could hear the stones.',
      ['The water was so low', 'that I could hear the stones.']],
    [["What I'd like to do with the recordings is"], "What I'd like to do with the recordings is give them to somebody.",
      ["What I'd like to do with the recordings is", 'give them to somebody.']],
    [['I was at the river.', 'The water was so low.'], 'I was at the river. The water was so low that I could hear it.',
      ['I was at the river.', 'The water was so low', 'that I could hear it.']],
    // A word heard better.
    [['Then I could see the stone.'], 'Then I could see the stones in it.', ['Then I could see the stones', 'in it.']],
    [['So'], 'So I went home.', ['So', 'I went home.']],
    // A cough after it: nothing is new.
    [['The water was so low.'], 'The water was so low.', ['The water was so low.', '']],
    [['The water was low.'], 'The water, it was low.', ['The water, it was low.', '']],
    // The same words once more are new words.
    [['No.'], 'No. No, no.', ['No.', 'No, no.']],
    [['水很低。'], '水很低，我能听到石头。', ['水很低，', '我能听到石头。']],
  ])('%j, %s', (olds, text, expected) => {
    expect(shown(olds, text)).toEqual(expected);
  });

  test('comes back without the old words, or shorter: the old ones stay, the new are added', () => {
    expect(shown(['The water was so low.'], 'That I could hear the stones in it.'))
      .toEqual(['The water was so low.', 'That I could hear the stones in it.']);
    expect(shown(['I was at the river this morning before work.'], 'I was at the river and'))
      .toEqual(['I was at the river this morning before work.', 'and']);
    expect(shown(['I was at the river.'], '')).toEqual(['I was at the river.', '']);
    expect(shown(['Um,'], 'I went home.')).toEqual(['Um,', 'I went home.']);
  });

  test('while its words are coming, what was shown stays until there is more', () => {
    const olds = ['The water was so low.'];
    ['The', 'The water was', 'The water was so low'].forEach((text) => {
      expect(shown(olds, text, { final: false })).toEqual([...olds, '']);
    });
    expect(shown(olds, 'The water was so low that', { final: false }))
      .toEqual(['The water was so low', 'that']);
  });

  test('a last word that was wrong, and something in its place, is new', () => {
    // The transcription likes to make "Thank you" of a noise.
    expect(shown(['I was at the river', 'Thank you.'], 'I was at the river this morning.'))
      .toEqual(['I was at the river', '', 'this morning.']);
  });

  test('of a long piece only the end is sent again: the words before it stay', () => {
    const long = 'I was at the river this morning before work and the water was so low.';
    expect(shown([long], 'work and the water was so low that I could hear it.', { skip: 0.5 }))
      .toEqual(['I was at the river this morning before work and the water was so low', 'that I could hear it.']);
    expect(shown([long], 'before work, and the water was so low that I could hear it.', { skip: 0.65 }))
      .toEqual(['I was at the river this morning before work and the water was so low', 'that I could hear it.']);
  });

  test('its first two words were understood better before, inside the sentence', () => {
    const long = 'I was at the river this morning before work and the water was so low.';
    expect(shown([long], 'Dwork and the water was so low that I could hear it.', { skip: 0.5 }))
      .toEqual(['I was at the river this morning before work and the water was so low', 'that I could hear it.']);
    expect(shown(['that I could hear', 'the stones.'], 'Hat I could hear the stones move.', { inside: true }))
      .toEqual(['that I could hear', 'the stones', 'move.']);
  });

  test('words that are left out in the new text stay', () => {
    expect(shown(['I was at the river', 'before work.'], 'I was before work and swam.'))
      .toEqual(['I was at the river', 'before work.', 'and swam.']);
  });

  test('no word is lost or doubled, however the pieces were cut', () => {
    const words = 'one two three four five six seven eight nine ten eleven twelve'.split(' ');
    for (let a = 1; a < 8; a += 1) {
      for (let b = a; b < 12; b += 1) {
        const olds = [words.slice(0, a).join(' '), words.slice(a, b).join(' ')].filter(Boolean);
        expect(shown(olds, words.join(' ')).join(' ').trim()).toBe(words.join(' '));
        expect(shown(olds, words.slice(b).join(' ')).join(' ')).toBe(words.join(' '));
      }
    }
  });
});

test('where a sentence ends, in several scripts', () => {
  ['I see.', 'Really?!', 'He said "no."', '水很低。', 'क्या हुआ।', 'لماذا؟'].forEach((text) => {
    expect(endsSentence(text)).toBe(true);
  });
  ['I see', 'and then...', 'and then…', 'well,', ''].forEach((text) => {
    expect(endsSentence(text)).toBe(false);
  });
});

test('scripts without spaces: each character counts', () => {
  expect(wordsOf('水很低 OK')).toEqual(['水', '很', '低', 'ok']);
  expect(wordsOf("Uh-huh, d'accord")).toEqual(['uhhuh', 'daccord']);
  expect(wordsOf('हिन्दी में')).toEqual(['हिन्दी', 'में']);
});
