// /introduction/<token>: the page of the person somebody wrote to. It is
// public, asks for the letter alone, and sends nothing but an answer.
import React from 'react';
import {
  render, screen, fireEvent, act, within,
} from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import api from '../api';
import IntroductionLetterPage from './IntroductionLetterPage';
import { OWN, TEXT } from '../utils/introductions';
import { refused } from '../utils/introductionsFixtures';

jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn() },
}));

const LETTER = {
  sender: { name: 'Marek Oduya', handle: 'marek_records' }, title: 'Title 1',
  message: 'You wrote about a loom.\n\nWould you listen?', for_them: 'You would count the strokes.',
  posts: [{ text: 'Post 1', date: '2026-11-05', url: 'https://x.com/person_1/status/1' }],
  answered: null,
};
const AT = '/introductions/page/abc';

async function open(letter) {
  if (letter) api.get.mockResolvedValue({ data: { ...LETTER, ...letter } });
  const view = render(
    <MemoryRouter initialEntries={['/introduction/abc']}>
      <Routes><Route path="/introduction/:token" element={<IntroductionLetterPage />} /></Routes>
    </MemoryRouter>);
  await act(async () => {});
  return view;
}
const click = (name) => act(async () => { fireEvent.click(screen.getByRole('button', { name })); });
const noAnswers = () => {
  [TEXT.letterYes, TEXT.letterNo].forEach((name) => expect(screen.queryByRole('button', { name })).toBeNull());
};

beforeEach(() => jest.resetAllMocks());

test('the message, what could happen, their own post and how it came about', async () => {
  await open({});
  expect(api.get.mock.calls).toEqual([[AT]]);
  expect(screen.getByRole('heading', { level: 1, name: 'Marek Oduya wrote to you' })).toBeInTheDocument();
  expect(screen.getByText('You wrote about a loom.').tagName).toBe('P');
  expect(screen.getByText('Would you listen?').tagName).toBe('P');
  expect(screen.getByText('You would count the strokes.')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'November 5, 2026' })).toHaveAttribute('href', 'https://x.com/person_1/status/1');
  expect(screen.getByText(/writing to you was their decision. Loore contacted nobody, and doesn't tell anybody whether you opened this page/)).toBeInTheDocument();
});

test('a chosen name stands with the account\'s, so that nobody poses as somebody else', async () => {
  const sender = { ...LETTER.sender, username: 'marek_o' };
  const { unmount } = await open({ sender });
  expect(screen.getByRole('heading', { level: 1, name: 'Marek Oduya wrote to you' })).toBeInTheDocument();
  expect(screen.getByText('@marek_o on Loore')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: '@marek_records' })).toHaveAttribute('href', 'https://x.com/marek_records');
  unmount();
  // The account's own name is not said twice.
  await open({ sender: { ...sender, name: 'marek_o' } });
  expect(screen.getByRole('heading', { level: 1, name: 'marek_o wrote to you' })).toBeInTheDocument();
  expect(screen.queryByText('@marek_o on Loore')).toBeNull();
});

test('their own long post is cut later than beside "You"', async () => {
  await open({ posts: [{ ...LETTER.posts[0], text: 'word '.repeat(200) }] });
  const { length } = document.querySelector('blockquote').textContent;
  expect(length).toBeGreaterThan(390);
  expect(length).toBeLessThanOrEqual(402);
});

test('it is not for search engines, and its address is not passed on', async () => {
  const { unmount } = await open({});
  const meta = (name) => document.head.querySelector(`meta[name="${name}"]`);
  expect(meta('robots').content).toBe('noindex, nofollow');
  expect(meta('referrer').content).toBe('no-referrer');
  expect(document.title).toBe('Marek Oduya wrote to you');
  unmount();
  expect(meta('referrer')).toBeNull();
});

test.each([
  ['yes', TEXT.letterYes, 'Thank you. Marek Oduya will see your answer.'],
  ['no', TEXT.letterNo, 'Thank you for saying so. Marek Oduya will see it.'],
])('the answer "%s" goes with the note, once', async (kind, name, thanks) => {
  await open({});
  api.post.mockResolvedValue({ data: {} });
  fireEvent.change(screen.getByRole('textbox', { name: TEXT.sayBack }), { target: { value: ' Send it. ' } });
  await click(name);
  expect(api.post.mock.calls).toEqual([[`${AT}/answer`, { kind, note: 'Send it.' }]]);
  expect(screen.getByText(thanks)).toHaveFocus();
  noAnswers();
});

test('the note stays as it is while the answer is on its way', async () => {
  await open({});
  api.post.mockReturnValue(new Promise(() => {}));
  await click(TEXT.letterYes);
  expect(screen.getByRole('textbox', { name: TEXT.sayBack })).toBeDisabled();
});

test('left out for good only after the question; then nothing of theirs is shown', async () => {
  await open({});
  await click(TEXT.leaveMeOut);
  expect(screen.getByText(TEXT.leaveQuestion)).toBeInTheDocument();
  await click(TEXT.cancel);
  expect(api.post).not.toHaveBeenCalled();
  await click(TEXT.leaveMeOut);
  api.post.mockResolvedValue({ data: {} });
  await click(TEXT.leaveYes);
  expect(api.post).toHaveBeenCalledWith(`${AT}/answer`, { kind: 'leave_out', note: '' });
  expect(screen.getByRole('main').textContent).toBe(TEXT.leftOut);
  // What is kept is said, before and after.
  [TEXT.leaveQuestion, TEXT.leftOut].forEach((text) => {
    expect(text).toMatch(/It keeps only your X handle and account number, to recognise you\.$/);
  });
});

test('opened again after an answer: the thanks, and still a way out', async () => {
  await open({ answered: 'yes' });
  expect(screen.getByText('Thank you. Marek Oduya will see your answer.')).toBeInTheDocument();
  noAnswers();
  expect(screen.getByRole('button', { name: TEXT.leaveMeOut })).toBeInTheDocument();
});

test('opened again after leaving: the one sentence', async () => {
  await open({ sender: { name: '', handle: '' }, message: '', for_them: '', posts: [], answered: 'leave_out' });
  expect(screen.getByRole('main').textContent).toBe(TEXT.leftOut);
});

test('an answer that was not sent is told, with the note kept', async () => {
  await open({});
  api.post.mockRejectedValue(new Error('offline'));
  fireEvent.change(screen.getByRole('textbox', { name: TEXT.sayBack }), { target: { value: 'Send it.' } });
  await click(TEXT.letterYes);
  expect(screen.getByRole('alert')).toHaveTextContent(OWN.answerFailed);
  expect(screen.getByRole('textbox', { name: TEXT.sayBack })).toHaveValue('Send it.');
  expect(screen.getByRole('button', { name: TEXT.letterYes })).toBeEnabled();
});

test('answered in another tab: the answer the server has', async () => {
  await open({});
  api.post.mockRejectedValue(refused(409, 'You have already answered.', 'answered'));
  api.get.mockResolvedValue({ data: { ...LETTER, answered: 'no' } });
  await click(TEXT.letterYes);
  expect(screen.getByText('Thank you for saying so. Marek Oduya will see it.')).toBeInTheDocument();
  noAnswers();
});

test('the person who made it sees the page without anything to answer', async () => {
  await open({ own: true });
  const page = within(screen.getByRole('main'));
  expect(page.getByText('You wrote about a loom.')).toBeInTheDocument();
  expect(page.getByText('This is what they will see. Below it they can answer, or ask to be left out for good.')).toBeInTheDocument();
  expect(page.getByText(TEXT.how)).toBeInTheDocument();
  expect(page.queryAllByRole('button')).toHaveLength(0);
  expect(page.queryAllByRole('textbox')).toHaveLength(0);
});

test('signed in as its maker meanwhile: the answer is refused and the page is their own', async () => {
  await open({});
  api.post.mockRejectedValue(refused(403, 'This is your own page.', 'own_page'));
  api.get.mockResolvedValue({ data: { ...LETTER, own: true } });
  await click(TEXT.letterYes);
  expect(screen.getByText(TEXT.ownPage)).toBeInTheDocument();
  noAnswers();
});

test('an unknown or withdrawn page says so; a failure is not taken for one', async () => {
  api.get.mockRejectedValueOnce(refused(404, 'Not found'));
  const { unmount } = await open();
  expect(screen.getByRole('main').textContent).toBe(TEXT.gone);
  unmount();
  api.get.mockRejectedValueOnce(refused(500, 'x'));
  await open();
  expect(screen.getByRole('main').textContent).toBe(OWN.loadFailed);
});

test('taken down while it was open: the answer finds it gone', async () => {
  await open({});
  api.post.mockRejectedValue(refused(404, 'Not found'));
  await click(TEXT.letterYes);
  expect(screen.getByRole('main').textContent).toBe(TEXT.gone);
});
