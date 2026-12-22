// /introductions, state by state (docs/INTRODUCTIONS.md). Everybody in it
// is invented (utils/introductionsFixtures).
import React from 'react';
import {
  render, screen, fireEvent, act, within,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../api';
import IntroductionsPage from './IntroductionsPage';
import { AUTOSAVE_MS, forgetUnsaved } from '../hooks/useAutosave';
import { POLL_MS } from '../hooks/useIntroductions';
import { OWN, TEXT } from '../utils/introductions';
import {
  DONE, LINES, WITH_LINES, introduction, overview, refused, search,
} from '../utils/introductionsFixtures';

jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: jest.fn(), post: jest.fn(), put: jest.fn(), patch: jest.fn(), delete: jest.fn(),
  },
}));
let mockUser;
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
// The field stands in as its numbers.
jest.mock('../components/introductions/PeopleField', () => {
  const { forwardRef, useImperativeHandle } = jest.requireActual('react');
  return {
    __esModule: true,
    default: forwardRef(function Field({ people, phase, read, chosen, written, found }, ref) {
      useImperativeHandle(ref, () => ({ foundPoints: () => [] }));
      return <div data-testid="field">{[people, phase, read, chosen, written, found].join(' ')}</div>;
    }),
  };
});

const pass = (ms) => act(async () => { jest.advanceTimersByTime(ms); });
const answers = (data) => api.get.mockResolvedValue({ data: overview(data) });
async function open(data) {
  if (data) answers(data);
  const view = render(<MemoryRouter><IntroductionsPage /></MemoryRouter>);
  await act(async () => {});
  return view;
}
const button = (name) => screen.getByRole('button', { name });
const noButton = (name) => expect(screen.queryByRole('button', { name })).toBeNull();
const click = (name) => act(async () => { fireEvent.click(button(name)); });
const type = (el, value) => fireEvent.change(el, { target: { value } });
const one = (id) => screen.getByRole('article', { name: `Title ${id}` });
const field = () => screen.queryByTestId('field');
const comeBack = () => act(async () => { window.dispatchEvent(new Event('focus')); });
// A request answered by hand: [the promise, its answer].
const later = () => {
  let answer;
  const request = new Promise((ok, no) => { answer = { ok: () => ok({ data: {} }), no }; });
  return [request, answer];
};

beforeEach(() => {
  jest.useFakeTimers();
  jest.resetAllMocks();
  forgetUnsaved();
  mockUser = { id: 1, introductions_available: true };
});
afterEach(() => jest.useRealTimers());

test('an account without it reads one sentence, and nothing is asked', async () => {
  mockUser = { id: 1 };
  await open();
  expect(screen.getByText(OWN.unavailable)).toBeInTheDocument();
  expect(api.get).not.toHaveBeenCalled();
});

test('a page that cannot be loaded says so', async () => {
  api.get.mockRejectedValue(refused(500, 'x'));
  await open();
  expect(screen.getByText(OWN.loadFailed)).toBeInTheDocument();
});

describe('before a search', () => {
  test('nothing yet: what this is, the size of the pool, one button', async () => {
    await open({});
    expect(screen.getByRole('heading', { level: 1, name: TEXT.title })).toBeInTheDocument();
    expect(screen.getByText(/what 1,228 people have said in public/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Community Archive' })).toHaveAttribute('href', TEXT.archiveUrl);
    expect(field()).toHaveTextContent('1228 still 0 0 0 0');
    api.post.mockResolvedValue({ data: {} });
    await click(TEXT.writeLines);
    expect(api.post).toHaveBeenCalledWith('/introductions/lines/draft');
    expect(screen.getByText(TEXT.drafting)).toBeInTheDocument();
    noButton(TEXT.writeLines);
  });

  test('an account that cannot use it reads why, without a button', async () => {
    await open({ can_search: false, refusal: { code: 'capped', text: 'The month is used up.' } });
    expect(screen.getByText('The month is used up.')).toBeInTheDocument();
    noButton(TEXT.writeLines);
  });

  test('lines that could not be written: why, tried again, or written by the person', async () => {
    const why = 'Loore has nothing of yours to read yet. You can write the lines yourself.';
    await open({ lines: { state: 'failed', error: why, lines: [] } });
    expect(screen.getByRole('alert')).toHaveTextContent(why);
    api.post.mockRejectedValue(refused(409, 'There is nothing to read yet.'));
    await click(TEXT.tryAgain);
    expect(screen.getByText('There is nothing to read yet.')).toBeInTheDocument();
    // An empty line stands ready.
    const line = screen.getByRole('textbox', { name: TEXT.sideAfter });
    expect(line).toHaveValue('');
    api.put.mockImplementation((_, body) => Promise.resolve({ data: { state: 'ready', error: null, ...body } }));
    act(() => line.focus());
    type(line, 'You bake for the street.');
    await pass(AUTOSAVE_MS);
    expect(api.put.mock.calls[0][1].lines).toEqual([{ side: 'after', text: 'You bake for the street.', from: '', on: true }]);
    // Saved, it is the same field still, with the person in it.
    expect(line).toHaveFocus();
    expect(button(TEXT.look)).toBeEnabled();
    // Now a draft would replace something.
    api.post.mockClear();
    await click(TEXT.tryAgain);
    expect(screen.getByText(TEXT.againQuestion)).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });

  test('lines that could not be written again: why, above the ones there are', async () => {
    await open({ lines: { ...WITH_LINES.lines, state: 'failed', error: null } });
    expect(screen.getByRole('alert')).toHaveTextContent(TEXT.draftFailed);
    expect(screen.getByRole('textbox', { name: TEXT.sideAfter })).toHaveValue(LINES[0].text);
    expect(screen.getByRole('textbox', { name: TEXT.sideHas })).toHaveValue(LINES[1].text);
  });
});

describe('the lines', () => {
  const lines = () => [
    ...screen.getAllByRole('textbox', { name: TEXT.sideAfter }),
    ...screen.getAllByRole('textbox', { name: TEXT.sideHas }),
  ];

  test('stand under their two headings, with the intention they came from', async () => {
    await open(WITH_LINES);
    expect(lines().map((l) => l.value)).toEqual(LINES.map((l) => l.text));
    expect(screen.getByText('From your intention “Build the rain organ”')).toBeInTheDocument();
  });

  test('a change saves by itself after a pause, and at once on leaving the line', async () => {
    await open(WITH_LINES);
    api.put.mockImplementation((_, body) => Promise.resolve({ data: { state: 'ready', error: null, ...body } }));
    type(lines()[0], 'Changed.');
    expect(api.put).not.toHaveBeenCalled();
    await pass(AUTOSAVE_MS);
    expect(api.put).toHaveBeenCalledWith('/introductions/lines', { lines: [{ ...LINES[0], text: 'Changed.' }, LINES[1]] });
    expect(screen.getByText(OWN.saved)).toBeInTheDocument();
    type(lines()[0], 'Again.');
    await act(async () => { fireEvent.blur(lines()[0]); });
    expect(api.put).toHaveBeenCalledTimes(2);
    expect(lines()[0]).toHaveValue('Again.');
  });

  test('a failed save is told, the text stays, and it is sent again', async () => {
    await open(WITH_LINES);
    api.put.mockRejectedValue(new Error('offline'));
    type(lines()[0], 'Changed.');
    await pass(AUTOSAVE_MS);
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.saveFailed);
    expect(lines()[0]).toHaveValue('Changed.');
    // No search on lines the server does not have.
    await click(TEXT.look);
    expect(api.post).not.toHaveBeenCalled();
    api.put.mockResolvedValue({ data: {} });
    await click(TEXT.tryAgain);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  test('"Leave out" and "Use again" save; no search with every line left out', async () => {
    await open({ lines: { state: 'ready', error: null, lines: [LINES[0]] } });
    api.put.mockResolvedValue({ data: {} });
    await click(TEXT.leaveOut);
    expect(api.put.mock.calls[0][1].lines[0].on).toBe(false);
    await click(TEXT.look);
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.noLineOn);
    expect(api.post).not.toHaveBeenCalled();
    await click(TEXT.useAgain);
    expect(api.put.mock.calls[1][1].lines[0].on).toBe(true);
  });

  test('a line can be added; one left empty is none', async () => {
    await open(WITH_LINES);
    api.put.mockResolvedValue({ data: {} });
    const [add] = screen.getAllByRole('button', { name: TEXT.addLine });
    fireEvent.click(add);
    expect(lines()[1]).toHaveFocus();
    await act(async () => { fireEvent.blur(lines()[1]); });
    expect(lines()).toHaveLength(2);
    expect(api.put).not.toHaveBeenCalled();
    fireEvent.click(add);
    type(lines()[1], 'You bake for the street.');
    await pass(AUTOSAVE_MS);
    expect(api.put.mock.calls[0][1].lines[2]).toEqual({ side: 'after', text: 'You bake for the street.', from: '', on: true });
  });

  test('"Write them again" asks first', async () => {
    await open(WITH_LINES);
    await click(TEXT.again);
    expect(screen.getByText(TEXT.againQuestion)).toBeInTheDocument();
    await click(TEXT.againNo);
    expect(api.post).not.toHaveBeenCalled();
    await click(TEXT.again);
    api.post.mockResolvedValue({ data: {} });
    await click(TEXT.againYes);
    expect(api.post).toHaveBeenCalledWith('/introductions/lines/draft');
  });

  test('"Write them again" waits for the save, and stays off when it fails', async () => {
    await open(WITH_LINES);
    const [request, saved] = later();
    api.put.mockReturnValueOnce(request).mockRejectedValue(new Error('offline'));
    api.post.mockResolvedValue({ data: {} });
    const again = async () => {
      type(lines()[0], 'Changed.');
      await click(TEXT.again);
      await click(TEXT.againYes);
    };
    await again();
    expect(api.post).not.toHaveBeenCalled();
    await act(async () => { saved.no(new Error('offline')); });
    expect(api.post).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.saveFailed);
    expect(lines()[0]).toHaveValue('Changed.');
    api.put.mockResolvedValue({ data: {} });
    await click(TEXT.againYes);
    expect(api.post).toHaveBeenCalledWith('/introductions/lines/draft');
  });

  test('a change that is not saved is there after another page of the app, and is sent again', async () => {
    const { unmount } = await open(WITH_LINES);
    api.put.mockRejectedValue(new Error('offline'));
    type(lines()[0], 'Changed.');
    await pass(AUTOSAVE_MS);
    unmount();
    await act(async () => {});
    await open(WITH_LINES);
    expect(lines()[0]).toHaveValue('Changed.');
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.saveFailed);
    api.put.mockResolvedValue({ data: {} });
    await click(TEXT.tryAgain);
    expect(api.put.mock.lastCall[1].lines[0].text).toBe('Changed.');
    expect(screen.getByText(OWN.saved)).toBeInTheDocument();
  });

  test('changed in another tab: taken over on coming back, not over what is typed here', async () => {
    const there = (text) => ({ lines: { state: 'ready', error: null, lines: [{ ...LINES[0], text }, LINES[1]] } });
    await open(WITH_LINES);
    answers(there('From the phone.'));
    await comeBack();
    expect(lines().map((l) => l.value)).toEqual(['From the phone.', LINES[1].text]);

    // The person is in a line that is the same there: it stays their field.
    const mine = lines()[1];
    act(() => mine.focus());
    answers(there('Once more.'));
    await comeBack();
    expect(lines().map((l) => l.value)).toEqual(['Once more.', LINES[1].text]);
    expect(mine).toHaveFocus();

    // In the line that was changed: not under their hands, but on leaving it.
    act(() => lines()[0].focus());
    answers(there('And again.'));
    await comeBack();
    expect(lines()[0]).toHaveValue('Once more.');
    await act(async () => { lines()[0].blur(); });
    expect(lines()[0]).toHaveValue('And again.');

    // Not saved yet: what is typed here comes first.
    type(lines()[0], 'Mine.');
    answers(there('Theirs.'));
    await comeBack();
    expect(lines()[0]).toHaveValue('Mine.');
  });

  test('"Look for somebody" waits for the save', async () => {
    await open(WITH_LINES);
    let saved;
    api.put.mockReturnValue(new Promise((ok) => { saved = ok; }));
    api.post.mockResolvedValue({ data: search('queued') });
    type(lines()[0], 'Changed.');
    await click(TEXT.look);
    expect(api.post).not.toHaveBeenCalled();
    await act(async () => { saved({ data: {} }); });
    expect(api.post).toHaveBeenCalledWith('/introductions/search');
    expect(screen.getByText(TEXT.queued)).toBeInTheDocument();
  });
});

describe('the search', () => {
  const SEARCHING = [
    ['queued', {}, 'Starting.', '1228 still 0 0 0 0'],
    // The model works out what could complete each line: nobody is read yet.
    ['reading', {}, 'Working out what kind of people to look for, for each of your lines.', '1228 still 0 0 0 0'],
    ['reading', { people_read: 75 }, 'Reading what 1,228 people have said. 75 so far.', '1228 reading 75 0 0 0'],
    ['writing', { people_read: 1228, written_total: 24 }, 'Thinking through the 24 who might fit.', '1228 writing 1228 24 0 0'],
    ['writing', { people_read: 1228, written_total: 24, written: 6 }, 'Thinking through the 24 who might fit. 6 so far.', '1228 writing 1228 24 6 0'],
    ['choosing', { people_read: 1228, written_total: 24, written: 24 }, 'Choosing. At most three stay.', '1228 choosing 1228 24 24 0'],
  ];
  test.each(SEARCHING)('%s %j: in words and as the field', async (state, numbers, words, drawn) => {
    const { container } = await open({ ...WITH_LINES, search: search(state, numbers) });
    expect(container.querySelector('.intro-searching').textContent).toBe(words);
    expect(field().textContent).toBe(drawn);
    expect(screen.getByText(TEXT.leave)).toBeInTheDocument();
    noButton(TEXT.look);
  });

  test('the page follows it to the end: the field closes and the introductions are there', async () => {
    await open({ ...WITH_LINES, search: search('choosing', { people_read: 1228, written_total: 24, written: 24 }) });
    answers(DONE);
    await pass(POLL_MS);
    expect(field().textContent).toBe('1228 leaving 1228 24 24 2');
    await pass(5000);
    expect(field()).toBeNull();
    expect(screen.getByRole('heading', { level: 1, name: 'Two introductions' })).toBeInTheDocument();
  });

  test('a server that does not answer is told, and the numbers stay', async () => {
    await open({ ...WITH_LINES, search: search('reading', { people_read: 75 }) });
    api.get.mockRejectedValue(new Error('offline'));
    for (let i = 0; i < 3; i += 1) await pass(POLL_MS);
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.lost);
    expect(field().textContent).toBe('1228 reading 75 0 0 0');
  });

  test('stopped before it was done: "Look again" starts one', async () => {
    await open({ ...WITH_LINES, search: search('failed', { error: 'x' }) });
    expect(screen.getByRole('alert')).toHaveTextContent("The search stopped before it was done. It doesn't count as your search for this week.");
    api.post.mockResolvedValue({ data: search('queued', { id: 8 }) });
    await click(TEXT.lookAgain);
    expect(api.post).toHaveBeenCalledWith('/introductions/search');
    expect(screen.getByText(TEXT.queued)).toBeInTheDocument();
  });

  test('nobody: said plainly, with the day of the next search', async () => {
    await open({
      ...WITH_LINES, can_search: false, next_search_at: '2026-12-27T12:00:00Z',
      search: search('done', { people_read: 1228, written_total: 24, written: 24 }),
    });
    expect(screen.getByRole('heading', { level: 1, name: TEXT.nobody })).toBeInTheDocument();
    expect(screen.getByText(/Loore read 1,228 people and found no introduction good enough/)).toBeInTheDocument();
    expect(screen.getByText(/The next search opens on December 27, 2026/)).toBeInTheDocument();
    expect(field()).toHaveTextContent('1228 nobody');
    noButton(TEXT.look);
  });
});

describe('an introduction', () => {
  test('is there after a reload without being played, with everything it says', async () => {
    await open(DONE);
    expect(field()).toBeNull();
    const first = within(one(1));
    ['Yours 1', 'Theirs 1', 'Event 1', 'First 1', 'For you 1', 'For them 1', 'Weak 1'].forEach((text) => {
      expect(first.getByText(text)).toBeInTheDocument();
    });
    expect(first.getByText('Post 1').parentElement.tagName).toBe('BLOCKQUOTE');
    expect(first.getByRole('link', { name: 'November 5, 2026' })).toHaveAttribute('href', 'https://x.com/person_1/status/1');
    expect(first.getByRole('link', { name: '@person_1' })).toHaveAttribute('href', 'https://x.com/person_1');
  });

  test('a long post is cut after a word, its blank lines are paragraphs, the date leads to all of it', async () => {
    const text = `First.\n\n\n\n${'word '.repeat(200)}`;
    const url = 'https://x.com/person_1/status/2';
    await open({ ...DONE, introductions: [introduction(1, { posts: [{ text, date: '2026-11-06', url }] })] });
    const [first, second, ...more] = one(1).querySelectorAll('blockquote p');
    expect(more).toHaveLength(0);
    expect(first.textContent).toBe('First.');
    expect(second.textContent).toMatch(/^(word )+…$/);
    expect(first.textContent.length + second.textContent.length).toBeLessThanOrEqual(282);
    expect(screen.getByRole('link', { name: 'November 6, 2026' })).toHaveAttribute('href', url);
  });

  test('older ones stay under the day they were found', async () => {
    await open({
      ...DONE, introductions: [...DONE.introductions,
        introduction(3, { search_id: 5, position: 1, created_at: '2026-12-10T12:00:00Z' })],
    });
    expect(screen.getAllByRole('heading', { name: /introductions$|^December/ }).map((h) => h.textContent))
      .toEqual(['Two introductions', 'December 10, 2026']);
  });

  test('set aside with a reason, and undone in its place', async () => {
    await open(DONE);
    api.patch.mockResolvedValue({ data: {} });
    fireEvent.click(within(one(1)).getByRole('button', { name: TEXT.notThisOne }));
    fireEvent.click(screen.getByRole('radio', { name: 'Too general' }));
    type(screen.getByRole('textbox', { name: TEXT.anythingElse }), 'Could be anybody.');
    await click(TEXT.setAside);
    expect(api.patch).toHaveBeenLastCalledWith('/introductions/1', { state: 'set_aside', reason: 'too_general', note: 'Could be anybody.' });
    expect(screen.queryByRole('article', { name: 'Title 1' })).toBeNull();
    expect(button(TEXT.undo)).toHaveFocus();
    await click(TEXT.undo);
    expect(api.patch.mock.calls[1][1].state).toBe('new');
    expect(one(1)).toBeInTheDocument();
  });

  test('one set aside earlier is folded at the end, and comes back from there', async () => {
    await open({ ...DONE, introductions: [introduction(1), introduction(2, { state: 'set_aside' })] });
    expect(screen.getByRole('heading', { level: 1, name: 'One introduction' })).toBeInTheDocument();
    expect(screen.queryByText('Title 2')).toBeNull();
    await click('Set aside (1)');
    api.patch.mockResolvedValue({ data: {} });
    await click(TEXT.undo);
    expect(one(2)).toBeInTheDocument();
    noButton('Set aside (1)');
  });

  test('somebody who asked to be left out: one quiet sentence, not counted', async () => {
    // All the server still has of them (state "left_out").
    const left = (id, searchId) => ({
      id, search_id: searchId, position: id, state: 'left_out', created_at: '2026-12-10T12:00:00Z',
    });
    await open({ ...DONE, introductions: [introduction(1), left(2, 7), left(3, 5)] });
    expect(screen.getByRole('heading', { level: 1, name: 'One introduction' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: 'December 10, 2026' })).toBeInTheDocument();
    expect(screen.getAllByText('Somebody you wrote to asked to be left out. Loore deleted this introduction and what it kept about them.')).toHaveLength(2);
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: TEXT.write })).toHaveLength(1);
  });

  test('a refusal leaves it where it is and says why', async () => {
    await open(DONE);
    api.patch.mockRejectedValue(refused(500, 'x'));
    fireEvent.click(within(one(1)).getByRole('button', { name: TEXT.notThisOne }));
    await click(TEXT.setAside);
    expect(within(one(1)).getByRole('alert')).toHaveTextContent(OWN.stateFailed);
  });

  test('their answer stands with it', async () => {
    await open({
      ...DONE,
      introductions: [
        introduction(1, { state: 'written', answer: { kind: 'yes', note: 'Send it.', at: 'x' } }),
        introduction(2, { state: 'written', answer: { kind: 'no', note: '', at: 'x' } }),
      ],
    });
    expect(within(one(1)).getByText(TEXT.answeredYes)).toBeInTheDocument();
    expect(within(one(1)).getByText('Send it.')).toBeInTheDocument();
    expect(within(one(2)).getByText(TEXT.answeredNo)).toBeInTheDocument();
  });
});

describe('writing to them', () => {
  const DRAFT = { state: 'ready', message: 'Dear 1', for_them: 'You would listen.', error: null };
  const PAGE = { url: 'https://loore.test/introduction/abc', made_at: '2026-12-20T10:00:00Z', name: 'marek_o' };
  const openOne = (rest) => open({ ...DONE, introductions: [introduction(1, rest)] });
  const message = () => screen.getByRole('textbox', { name: TEXT.message });
  const forThem = () => screen.getByRole('textbox', { name: TEXT.forThem });

  test('an empty message with a hint; a draft fills both texts', async () => {
    await openOne();
    await click(TEXT.write);
    expect(message()).toHaveAttribute('placeholder', TEXT.messagePlaceholder);
    expect(button(TEXT.makePage)).toBeDisabled();
    api.post.mockResolvedValue({ data: {} });
    await click(TEXT.draft);
    expect(api.post).toHaveBeenCalledWith('/introductions/1/message/draft');
    expect(screen.getByText(TEXT.draftingMessage)).toBeInTheDocument();
    answers({ ...DONE, introductions: [introduction(1, { message: DRAFT })] });
    await pass(POLL_MS);
    expect(message()).toHaveValue('Dear 1');
    expect(forThem()).toHaveValue('You would listen.');
    // A draft never replaces words.
    noButton(TEXT.draft);
  });

  test('a draft that failed is told, with the reason when there is one', async () => {
    const { unmount } = await openOne({ message: { state: 'failed', message: '', for_them: '', error: 'The month is used up.' } });
    expect(screen.getByRole('alert')).toHaveTextContent('The month is used up.');
    expect(button(TEXT.draft)).toBeEnabled();
    unmount();
    await openOne({ message: { state: 'failed', message: '', for_them: '', error: null } });
    expect(screen.getByRole('alert')).toHaveTextContent(TEXT.messageFailed);
  });

  test('a draft would replace both texts: offered only while both are empty', async () => {
    await openOne();
    await click(TEXT.write);
    expect(button(TEXT.draft)).toBeEnabled();
    type(forThem(), 'My own words.');
    noButton(TEXT.draft);
    type(forThem(), '');
    expect(button(TEXT.draft)).toBeEnabled();
  });

  test('a draft waits for the save before it, and stays off when that fails', async () => {
    await openOne();
    await click(TEXT.write);
    const [request, saved] = later();
    api.put.mockReturnValueOnce(request).mockResolvedValue({ data: {} });
    api.post.mockResolvedValue({ data: {} });
    // Something typed and taken away again: that is a save, too.
    type(message(), 'x');
    type(message(), '');
    await click(TEXT.draft);
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(api.post).not.toHaveBeenCalled();
    expect(message()).toBeDisabled();
    await act(async () => { saved.no(new Error('offline')); });
    expect(api.post).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.saveFailed);
    expect(message()).toBeEnabled();
    await click(TEXT.draft);
    expect(api.post).toHaveBeenCalledWith('/introductions/1/message/draft');
  });

  test('what is typed saves by itself and is there after a reload', async () => {
    const { unmount } = await openOne({ message: DRAFT });
    api.put.mockResolvedValue({ data: {} });
    type(message(), 'Dear 1, hello');
    await pass(AUTOSAVE_MS);
    expect(api.put).toHaveBeenCalledWith('/introductions/1/message', { message: 'Dear 1, hello', for_them: 'You would listen.' });
    unmount();
    await openOne({ message: { ...DRAFT, message: 'Dear 1, hello' } });
    expect(message()).toHaveValue('Dear 1, hello');
  });

  test('a message that is not saved is there after another page of the app', async () => {
    const { unmount } = await openOne({ message: DRAFT });
    api.put.mockRejectedValue(new Error('offline'));
    type(message(), 'Dear 1, hello');
    await pass(AUTOSAVE_MS);
    unmount();
    await act(async () => {});
    await openOne({ message: DRAFT });
    expect(message()).toHaveValue('Dear 1, hello');
    expect(forThem()).toHaveValue('You would listen.');
    api.put.mockResolvedValue({ data: {} });
    await click(TEXT.tryAgain);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(api.put).toHaveBeenLastCalledWith('/introductions/1/message', { message: 'Dear 1, hello', for_them: 'You would listen.' });
  });

  test('closed and opened again while the save is on its way: the newest text', async () => {
    await openOne({ message: DRAFT });
    api.put.mockReturnValue(new Promise(() => {}));
    api.patch.mockResolvedValue({ data: {} });
    type(message(), 'Dear 1, hello');
    fireEvent.blur(message());
    await click(TEXT.haveWritten);
    expect(screen.queryByRole('textbox', { name: TEXT.message })).toBeNull();
    await click(TEXT.message);
    expect(message()).toHaveValue('Dear 1, hello');
  });

  test('changed in another tab: taken over on coming back, not over what is typed here', async () => {
    const there = (m, f, page = null) => answers({
      ...DONE, introductions: [introduction(1, { message: { ...DRAFT, message: m, for_them: f }, page })],
    });
    await openOne({ message: DRAFT });
    there('From the phone.', 'You would count.', { ...PAGE, name: 'Marek' });
    await comeBack();
    expect(message()).toHaveValue('From the phone.');
    expect(forThem()).toHaveValue('You would count.');
    expect(screen.getByRole('textbox', { name: TEXT.yourName })).toHaveValue('Marek');

    // The field the person is in keeps its text until they leave it.
    act(() => message().focus());
    there('Once more.', 'You would wait.');
    await comeBack();
    expect(message()).toHaveValue('From the phone.');
    expect(forThem()).toHaveValue('You would wait.');
    await act(async () => { message().blur(); });
    expect(message()).toHaveValue('Once more.');

    type(message(), 'Mine.');
    there('Theirs.', 'You would wait.');
    await comeBack();
    expect(message()).toHaveValue('Mine.');
  });

  test('"Copy" says "Copied", and that it failed', async () => {
    const writeText = jest.fn().mockResolvedValue();
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    await openOne({ message: DRAFT });
    await click(TEXT.copy);
    expect(writeText).toHaveBeenCalledWith('Dear 1');
    expect(button(TEXT.copied)).toBeInTheDocument();
    await pass(2000);
    writeText.mockRejectedValue(new Error('denied'));
    await click(TEXT.copy);
    expect(screen.getByRole('alert')).toHaveTextContent(OWN.copyFailed);
  });

  test('a page is made with both texts, updated and taken down', async () => {
    await openOne({ message: DRAFT });
    api.post.mockResolvedValue({ data: introduction(1, { message: DRAFT, page: PAGE }) });
    await click(TEXT.makePage);
    expect(api.post).toHaveBeenCalledWith('/introductions/1/page', { message: 'Dear 1', for_them: 'You would listen.', name: 'marek_o' });
    expect(screen.getByRole('link', { name: 'loore.test/introduction/abc' })).toHaveAttribute('href', PAGE.url);
    expect(screen.getByText(TEXT.notTold)).toBeInTheDocument();
    expect(button(TEXT.copyLink)).toBeInTheDocument();
    await click(TEXT.updatePage);
    expect(button(OWN.updated)).toBeInTheDocument();
    // The link may be sent already: taking it down asks first.
    api.delete.mockRejectedValueOnce(refused(500, 'x')).mockResolvedValue({ data: {} });
    await click(TEXT.takeDown);
    expect(screen.getByText(TEXT.takeDownQuestion)).toBeInTheDocument();
    await click(TEXT.cancel);
    expect(api.delete).not.toHaveBeenCalled();
    await click(TEXT.takeDown);
    await click(TEXT.takeDown);
    expect(screen.getByRole('alert')).toHaveTextContent('The page may still be up. Try again.');
    await click(TEXT.takeDown);
    expect(api.delete).toHaveBeenCalledWith('/introductions/1/page');
    expect(button(TEXT.makePage)).toHaveFocus();
  });

  test('a page that is up: whether it shows what stands here', async () => {
    const { unmount } = await openOne({ message: DRAFT });
    expect(screen.queryByText(TEXT.pageChanges)).toBeNull();
    api.put.mockResolvedValue({ data: {} });
    api.post.mockResolvedValue({ data: introduction(1, { message: DRAFT, page: PAGE }) });
    await click(TEXT.makePage);
    expect(screen.getByText(TEXT.pageChanges)).toBeInTheDocument();
    const name = screen.getByRole('textbox', { name: TEXT.yourName });
    for (const [el, was] of [[message(), 'Dear 1'], [forThem(), 'You would listen.'], [name, 'marek_o']]) {
      type(el, 'Changed.');
      await pass(AUTOSAVE_MS);
      expect(screen.getByText(TEXT.pageBehind)).toBeInTheDocument();
      type(el, was);
      await pass(AUTOSAVE_MS);
      expect(screen.getByText(TEXT.pageChanges)).toBeInTheDocument();
    }
    unmount();
    // After a reload Loore can't tell, but for the name.
    await openOne({ message: { ...DRAFT, message: 'Changed.' }, page: PAGE });
    expect(screen.getByText(TEXT.pageChanges)).toBeInTheDocument();
    type(screen.getByRole('textbox', { name: TEXT.yourName }), 'Marek');
    expect(screen.getByText(TEXT.pageBehind)).toBeInTheDocument();
  });

  test('text typed while the page is being made is saved after it, also when it fails', async () => {
    await openOne({ message: DRAFT });
    api.put.mockResolvedValue({ data: {} });
    for (const [end, text] of [['no', 'Newer.'], ['ok', 'Newest.']]) {
      const [request, made] = later();
      api.post.mockReturnValue(request);
      await click(TEXT.makePage);
      type(message(), text);
      await pass(AUTOSAVE_MS);
      expect(api.put).not.toHaveBeenCalled();
      await act(async () => { made[end](refused(500, 'x')); });
      await act(async () => {});
      expect(message()).toHaveValue(text);
      expect(api.put.mock.calls).toEqual([['/introductions/1/message', { message: text, for_them: 'You would listen.' }]]);
      api.put.mockClear();
    }
  });

  test('the name they will see: the page\'s, else the sender\'s; changed, it is in the preview and the page', async () => {
    const name = () => screen.getByRole('textbox', { name: TEXT.yourName });
    const { unmount } = await openOne({ message: DRAFT });
    expect(name()).toHaveValue('marek_o');
    expect(name()).toHaveAccessibleDescription('The page also shows your X account, @marek_records.');
    type(name(), ' Marek ');
    expect(name()).toHaveAccessibleDescription('The page also shows your name on Loore, marek_o, and your X account, @marek_records.');
    await click(TEXT.preview);
    expect(screen.getByRole('dialog', { name: 'Marek wrote to you' })).toBeInTheDocument();
    expect(within(screen.getByRole('dialog')).getByText('marek_o on Loore')).toBeInTheDocument();
    await click(OWN.close);
    api.post.mockResolvedValue({ data: introduction(1, { message: DRAFT, page: { ...PAGE, name: 'Marek' } }) });
    await click(TEXT.makePage);
    expect(api.post.mock.calls[0][1].name).toBe('Marek');
    // A page needs a name.
    type(name(), ' ');
    expect(button(TEXT.updatePage)).toBeDisabled();
    expect(button(TEXT.preview)).toBeDisabled();
    unmount();
    await openOne({ message: DRAFT, page: { ...PAGE, name: 'Marek' } });
    expect(name()).toHaveValue('Marek');
  });

  test('a page the server refuses says why and keeps the words', async () => {
    await openOne({ message: DRAFT });
    api.post.mockRejectedValue(refused(409, 'Their posts are gone.'));
    await click(TEXT.makePage);
    expect(screen.getByRole('alert')).toHaveTextContent('Their posts are gone.');
    expect(message()).toHaveValue('Dear 1');
  });

  test('"See it as they will" shows their page, without anything to answer', async () => {
    await openOne({ message: DRAFT });
    await click(TEXT.preview);
    const preview = within(screen.getByRole('dialog', { name: 'marek_o wrote to you' }));
    expect(preview.getByText('Dear 1')).toBeInTheDocument();
    expect(preview.getByText('Post 1')).toBeInTheDocument();
    expect(preview.getByText(TEXT.ownPage)).toBeInTheDocument();
    expect(preview.getAllByRole('button').map((b) => b.textContent)).toEqual([OWN.close]);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(button(TEXT.preview)).toHaveFocus();
  });

  test('"I\'ve written to them", and back', async () => {
    await openOne({ message: DRAFT });
    api.patch.mockResolvedValue({ data: {} });
    await click(TEXT.haveWritten);
    expect(api.patch).toHaveBeenLastCalledWith('/introductions/1', { state: 'written', reason: null, note: '' });
    expect(screen.getByText(TEXT.youWrote)).toBeInTheDocument();
    await click(TEXT.notYet);
    expect(api.patch.mock.calls[1][1].state).toBe('new');
    expect(screen.queryByText(TEXT.youWrote)).toBeNull();
  });
});
