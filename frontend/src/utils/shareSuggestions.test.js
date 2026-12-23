import { foldLong, forWhom, namesSentences, resultSentences, scopeSentence } from './shareSuggestions';

test('one entry is one', () => {
  expect(scopeSentence({ entries: 1, none: 1 }, false)).toBe(
    'Loore reads your 1 private entry of the last twelve months. 1 more is not read, because its AI usage is None.');
  expect(scopeSentence({ entries: 12, none: 0 }, true)).toBe('Loore reads all 12 private entries of yours.');
});

test('for whom, as a line of its own', () => {
  expect(forWhom('Somebody who keeps bees.')).toBe('For somebody who keeps bees.');
  expect(forWhom('Jemand, der Bienen hält.')).toBe('For: Jemand, der Bienen hält.');
});

test('names and contact in the text are said, and nothing when there is nothing to say', () => {
  expect(namesSentences([], { names: [], contact: false })).toEqual([]);
  expect(namesSentences(['Thomas'], { names: [], contact: false })).toEqual([
    { text: 'These entries name Thomas. The name is not in the text.' }]);
  expect(namesSentences(['Thomas', 'Ada'], { names: ['Thomas', 'Ada'], contact: true }).map((s) => s.text)).toEqual([
    'Thomas and Ada are named in the text now.',
    'The text has a telephone number, an address or a private link in it now.']);
});

test('a long stretch is folded between words, and nothing is lost', () => {
  expect(foldLong('short')).toBeNull();
  const text = Array.from({ length: 400 }, (_, i) => `word${i}`).join(' ');
  const { head, tail, words } = foldLong(text);
  expect(text.startsWith(head)).toBe(true);
  expect(text.endsWith(tail)).toBe(true);
  expect(head.trim().split(' ').length + words + tail.trim().split(' ').length).toBe(400);
});

test('how much was read is said while something waits, or when nothing was found', () => {
  const look = { state: 'done', found: 2, withheld: 0, unread: 0, gone: 0, entries_total: 9, entries_read: 9, entries_none: 0 };
  expect(resultSentences(look, 1)).toEqual(['Loore read 9 entries.']);
  expect(resultSentences(look, 0)).toEqual([]);
  expect(resultSentences({ ...look, entries_read: 7 }, 0)).toEqual(['Loore read 7 entries. 2 could not be read this time.']);
  expect(resultSentences({ ...look, found: 0 }, 0)).toEqual(['Loore found nothing to give this time.', 'Loore read 9 entries.']);
});
