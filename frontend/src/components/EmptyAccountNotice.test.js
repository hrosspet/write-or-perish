// "Your Loore is new and empty." on Home (A.202): for an account the
// server says is empty, once (the server is told when it is shown, the
// user is replaced by its answer, and this browser keeps a mark), with the
// way to the Import page, and it can be closed. Before it shows, the user
// is read again, so an entry written since (the first answer, a reply)
// keeps it away (review of PR 920). A dialog since 17 December 2026
// (Peter: "it should be a modal"): Import and "Not now", Escape and a
// click beside the card close it, and it waits while another dialog of
// the app is open.
import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { AppDialogProvider } from '../contexts/AppDialogContext';

let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
let mockTheme = 'dark';
jest.mock('../contexts/ThemeContext', () => ({
  useTheme: () => ({ theme: mockTheme }),
}));
const mockPost = jest.fn(() => Promise.resolve({ data: {} }));
const mockGet = jest.fn(() => Promise.resolve({ data: {} }));
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args), get: (...args) => mockGet(...args), put: jest.fn() },
}));

// eslint-disable-next-line import/first
import EmptyAccountNotice from './EmptyAccountNotice';
// eslint-disable-next-line import/first
import { EMPTY_NOTICE } from '../utils/tweetSeed';

// The card's words, unchanged: the dialog's title and its text.
const TITLE = 'Your Loore is new and empty.';
const BODY = 'You can bring what you have already written: an export of your ChatGPT or Claude conversations, your X archive, or notes as Markdown, Word or PDF.';

const tree = (otherDialog) => (
  <AppDialogProvider value={otherDialog}>
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route path="/" element={<EmptyAccountNotice />} />
        <Route path="/import" element={<div>import-page</div>} />
      </Routes>
    </MemoryRouter>
  </AppDialogProvider>
);

// `fresh`: the user the server answers when it is read again (the same by default).
const show = (user, fresh = user, otherDialog = false) => {
  mockUserCtx = { user, setUser: jest.fn() };
  mockGet.mockResolvedValue({ data: { user: fresh } });
  return render(tree(otherDialog));
};

beforeEach(() => {
  mockPost.mockReset();
  mockPost.mockResolvedValue({ data: {} });
  mockGet.mockReset();
  mockTheme = 'dark';
  window.localStorage.clear();
});

test('the card\'s words are kept, split into the title and the text', () => {
  expect(EMPTY_NOTICE).toBe(`${TITLE} ${BODY}`);
});

test('an empty account is told once, in a dialog, with the way to Import', async () => {
  show({ id: 7, username: 'sam', empty_account_notice: true });
  const dialog = await screen.findByRole('dialog', { name: TITLE });
  expect(dialog).toHaveAttribute('aria-modal', 'true');
  expect(screen.getByRole('heading', { name: TITLE })).toBeInTheDocument();
  expect(dialog).toHaveTextContent(BODY);
  expect(dialog).toHaveAccessibleDescription(BODY);
  expect(mockGet).toHaveBeenCalledTimes(1);
  expect(mockGet).toHaveBeenCalledWith('/dashboard', { params: { profile: 0 } });
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
  expect(mockPost).toHaveBeenCalledWith('/dashboard/empty-notice');
  // The first button has the focus.
  expect(screen.getByRole('link', { name: 'Import' })).toHaveFocus();
  fireEvent.click(screen.getByRole('link', { name: 'Import' }));
  expect(screen.getByText('import-page')).toBeInTheDocument();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(mockPost).toHaveBeenCalledTimes(1);
});

test('"Not now" closes it', async () => {
  show({ id: 7, username: 'sam', empty_account_notice: true });
  fireEvent.click(await screen.findByRole('button', { name: 'Not now' }));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByText('import-page')).toBeNull();
});

test('Escape and a click beside the card close it; a click on the card does not', async () => {
  show({ id: 7, username: 'sam', empty_account_notice: true });
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(dialog);
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();

  window.localStorage.clear();
  show({ id: 8, username: 'kim', empty_account_notice: true });
  await screen.findByRole('dialog');
  fireEvent.click(screen.getByTestId('empty-account-notice-veil'));
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('Tab stays inside the dialog', async () => {
  show({ id: 7, username: 'sam', empty_account_notice: true });
  await screen.findByRole('dialog');
  const importLink = screen.getByRole('link', { name: 'Import' });
  const notNow = screen.getByRole('button', { name: 'Not now' });
  notNow.focus();
  fireEvent.keyDown(window, { key: 'Tab' });
  expect(importLink).toHaveFocus();
  fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });
  expect(notNow).toHaveFocus();
});

test('the backdrop follows the theme', async () => {
  mockTheme = 'light';
  show({ id: 7, username: 'sam', empty_account_notice: true });
  await screen.findByRole('dialog');
  expect(screen.getByTestId('empty-account-notice-veil').style.background).toBe('rgba(0, 0, 0, 0.45)');
});

test('it waits while another dialog is open, and the server is told only once it shows', async () => {
  const user = { id: 7, username: 'sam', empty_account_notice: true };
  const view = show(user, user, true);
  await waitFor(() => expect(mockGet).toHaveBeenCalledTimes(1));
  // The terms (or the updates, …) are open: nothing yet, nothing told.
  await act(async () => { await Promise.resolve(); });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(mockPost).not.toHaveBeenCalled();
  expect(window.localStorage.getItem('loore:empty-notice-seen')).toBeNull();
  // The other dialog closes: this one opens and the server is told.
  view.rerender(tree(false));
  expect(await screen.findByRole('dialog', { name: 'Your Loore is new and empty.' })).toBeInTheDocument();
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
  expect(window.localStorage.getItem('loore:empty-notice-seen')).toBe('7');
  // Another dialog opens over Home: this one steps aside and comes back.
  view.rerender(tree(true));
  expect(screen.queryByRole('dialog')).toBeNull();
  view.rerender(tree(false));
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  expect(mockPost).toHaveBeenCalledTimes(1);
});

test('nothing for an account with entries, or once shown', () => {
  show({ username: 'sam', empty_account_notice: false });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(mockPost).not.toHaveBeenCalled();
  expect(mockGet).not.toHaveBeenCalled();
});

test('once shown it does not come back, also before the user is read again', async () => {
  const fresh = { id: 7, username: 'sam', empty_account_notice: false };
  mockPost.mockResolvedValue({ data: { user: fresh } });
  const first = show({ id: 7, username: 'sam', empty_account_notice: true });
  expect(await screen.findByRole('dialog')).toBeInTheDocument();
  await waitFor(() => expect(mockUserCtx.setUser).toHaveBeenCalledWith(fresh));
  first.unmount();
  // Home again with the user from before the answer (another page kept it).
  show({ id: 7, username: 'sam', empty_account_notice: true });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(mockPost).toHaveBeenCalledTimes(1);
});

// Review of PR 920: the person answered the first question and wrote a
// reply; the page still held the user from before. Home reads it again
// and says nothing.
test('after the first answer and a reply, Home says nothing', async () => {
  const before = { id: 7, username: 'sam', empty_account_notice: true };
  const now = { id: 7, username: 'sam', empty_account_notice: false };
  show(before, now);
  await waitFor(() => expect(mockUserCtx.setUser).toHaveBeenCalledWith(now));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(mockPost).not.toHaveBeenCalled();
  expect(window.localStorage.getItem('loore:empty-notice-seen')).toBeNull();
});

test('a read that fails keeps what the page had', async () => {
  mockUserCtx = { user: { id: 7, username: 'sam', empty_account_notice: true }, setUser: jest.fn() };
  mockGet.mockRejectedValue(new Error('offline'));
  render(tree(false));
  expect(await screen.findByRole('dialog')).toHaveTextContent(BODY);
  expect(mockUserCtx.setUser).not.toHaveBeenCalled();
});
