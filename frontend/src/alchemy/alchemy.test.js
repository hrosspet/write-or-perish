// The web's reading of the server's contract (docs/ALCHEMICAL-MODE.md):
// requests, refusals and what is put into words.
const mockPost = jest.fn();
const mockPatch = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: jest.fn(), delete: jest.fn(),
    post: (...args) => mockPost(...args), patch: (...args) => mockPatch(...args),
  },
}));

import {
  alchemyAvailable, allowanceInWords, changeStep, estimateInWords, minutesInWords, openWalks,
  otherBooks, otherWalks, refusalText, startPath, stoppedWalks, uploadSource,
} from './alchemy';
import {
  meetingQuestion, QUESTION_SEVERAL, QUESTION_TODAY, QUESTION_TRIED,
} from './meeting';
import { walkIdOf } from './useVoiceWalk';

beforeEach(() => {
  mockPost.mockReset().mockResolvedValue({ data: {} });
  mockPatch.mockReset().mockResolvedValue({ data: {} });
});

test('the mode is there only for a user whose payload says so', () => {
  expect(alchemyAvailable({ alchemy_available: true })).toBe(true);
  expect(alchemyAvailable({ username: 'ana' })).toBe(false);
  expect(alchemyAvailable(null)).toBe(false);
});

test('the start of a walk and words for a passage go as the server expects them', () => {
  startPath(3, 'My back is old.');
  expect(mockPost).toHaveBeenLastCalledWith('/alchemy/paths', {
    source_id: 3, about_me: 'My back is old.',
  });
  changeStep(31, { my_words: 'slowly' });
  expect(mockPatch).toHaveBeenLastCalledWith('/alchemy/steps/31', { my_words: 'slowly' });
});

test('an upload sends the file with its title and author', () => {
  const file = new File(['earth'], 'compost.txt', { type: 'text/plain' });
  uploadSource({ file, title: 'Compost', author: 'a neighbour' });
  const [url, form] = mockPost.mock.calls[0];
  expect(url).toBe('/alchemy/sources');
  expect(form.get('file').name).toBe('compost.txt');
  expect(form.get('title')).toBe('Compost');
  expect(form.get('author')).toBe('a neighbour');
});

test("a refusal says the server's sentence, never a bare code", () => {
  const refused = (data) => ({ response: { status: 400, data } });
  expect(refusalText(refused({ error: 'The list has changed.' }), 'Try again.')).toBe('The list has changed.');
  expect(refusalText(refused({ error: 'This one is closed.', text: 'This one is closed.' }), 'x')).toBe('This one is closed.');
  expect(refusalText(refused({ error: 'not_found' }), 'Try again.')).toBe('Try again.');
  expect(refusalText(refused({ error: 'Not found', text: 'Not found' }), 'Try again.')).toBe('Try again.');
  expect(refusalText(new Error('Network Error'), 'Try again.')).toBe('Try again.');
});

test('the other walks the person is on, each with its source', () => {
  const sources = [{ id: 1, title: 'A' }, { id: 2, title: 'B' }];
  const paths = [{ id: 5, source_id: 1, state: 'active' }, { id: 9, source_id: 2, state: 'active' }, { id: 10, source_id: 3, state: 'active' }];
  expect(otherWalks({ sources, paths, path: { id: 5 } }).map((w) => [w.id, w.source.title])).toEqual([[9, 'B']]);
  expect(otherWalks({ sources, path: { id: 5 } })).toEqual([]);
});

test('minutes in words', () => {
  expect(minutesInWords([2, 5])).toBe('2 to 5 minutes');
  expect(minutesInWords([1, 1])).toBe('1 minute');
  expect(minutesInWords(3)).toBe('3 minutes');
  expect(minutesInWords(null)).toBe('');
});

test('what preparing takes is said without a percentage', () => {
  const said = estimateInWords({ words: 84210, minutes: 17.4, allowance_share: 0.06 });
  expect(said).toBe('It has about 84,000 words. Preparing it takes about 18 minutes and uses '
    + 'about a twentieth of your monthly allowance.');
  expect(allowanceInWords(0)).toBe('very little of your monthly allowance');
  expect(allowanceInWords(1.4)).toBe('more than your monthly allowance');
  expect(allowanceInWords(null)).toBe('');
  expect(estimateInWords(null)).toBe('');
});

test('a meeting begins with what was tried, or with how they are', () => {
  expect(meetingQuestion({ trying: [{ text: 'Water one bed.' }] })).toBe(QUESTION_TRIED);
  expect(meetingQuestion({ trying: [{ text: 'A' }, { text: 'B' }] })).toBe(QUESTION_SEVERAL);
  expect(meetingQuestion({ trying: [] })).toBe(QUESTION_TODAY);
  expect(meetingQuestion(null)).toBe(QUESTION_TODAY);
});

test('the walk a Voice address names', () => {
  const of = (query) => walkIdOf(new URLSearchParams(query));
  expect(of('alchemy=5')).toBe(5);
  expect(of('')).toBeNull();
  expect(of('alchemy=five')).toBeNull();
  expect(of('alchemy=-1')).toBeNull();
});

test('stopped walks stand apart, and a book goes on in one walk only', () => {
  const book = (id, more) => ({ id, title: `Book ${id}`, kind: 'book', status: 'ready', ...more });
  const data = {
    sources: [book(1), book(2), book(3), book(4, { status: 'preparing' }), book(7, { kind: 'own' })],
    path: { id: 5, source_id: 1, state: 'active' },
    paths: [
      { id: 5, source_id: 1, state: 'active' },
      { id: 3, source_id: 1, state: 'ended' },
      { id: 4, source_id: 2, state: 'ended' },
      { id: 2, source_id: 99, state: 'ended' },
    ],
  };
  expect(openWalks(data).map((p) => p.id)).toEqual([5]);
  expect(openWalks({ path: data.path, paths: [] }).map((p) => p.id)).toEqual([5]);
  expect(otherWalks(data)).toEqual([]);
  expect(stoppedWalks(data).map((p) => [p.id, p.source.title, p.canTakeUp]))
    .toEqual([[3, 'Book 1', false], [4, 'Book 2', true]]);
  expect(otherBooks(data).map((s) => s.id)).toEqual([2, 3]);
});
