import { shortPost } from './introductions';

test('a short post stays word for word; blank lines part its paragraphs', () => {
  expect(shortPost('One.\nTwo, still.\n\n \r\n\nThree. ', 280)).toEqual(['One.\nTwo, still.', 'Three.']);
  expect(shortPost('', 280)).toEqual([]);
});

test('a long one ends after a whole word', () => {
  expect(shortPost('aaa bbb ccc', 11)).toEqual(['aaa bbb ccc']);
  expect(shortPost('aaa bbb ccc', 10)).toEqual(['aaa bbb …']);
  expect(shortPost('aaa bbb ccc', 7)).toEqual(['aaa bbb …']);
});

test('the limit counts over the paragraphs, and leaves no paragraph of dots alone', () => {
  expect(shortPost('aaa bbb\n\nccc ddd', 11)).toEqual(['aaa bbb', 'ccc …']);
  expect(shortPost('aaa bbb\n\nccc ddd', 8)).toEqual(['aaa bbb …']);
  expect(shortPost('aaa bbb\n\nccc ddd', 7)).toEqual(['aaa bbb …']);
});

test('one endless word is cut, never through an emoji', () => {
  expect(shortPost('x'.repeat(20), 5)).toEqual(['xxxxx …']);
  expect(shortPost('🌊'.repeat(20), 3)).toEqual(['🌊🌊🌊 …']);
});
