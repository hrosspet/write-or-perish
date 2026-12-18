// "Your Loore is new and empty." on Home (A.202): for an account the
// server says is empty, once (the server is told when it is shown, the
// user is replaced by its answer, and this browser keeps a mark), with a
// link to the Import page, and it can be closed. Before it shows, the user
// is read again, so an entry written since (the first answer, a reply)
// keeps it away (review of PR 920).
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';

let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockPost = jest.fn(() => Promise.resolve({ data: {} }));
const mockGet = jest.fn(() => Promise.resolve({ data: {} }));
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args), get: (...args) => mockGet(...args), put: jest.fn() },
}));

// eslint-disable-next-line import/first
import EmptyAccountNotice from './EmptyAccountNotice';

const TEXT = 'Your Loore is new and empty. You can bring what you have already written: an export of your ChatGPT or Claude conversations, your X archive, or notes as Markdown, Word or PDF.';

// `fresh`: the user the server answers when it is read again (the same by default).
const show = (user, fresh = user) => {
  mockUserCtx = { user, setUser: jest.fn() };
  mockGet.mockResolvedValue({ data: { user: fresh } });
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route path="/" element={<EmptyAccountNotice />} />
        <Route path="/import" element={<div>import-page</div>} />
      </Routes>
    </MemoryRouter>,
  );
};

beforeEach(() => {
  mockPost.mockReset();
  mockPost.mockResolvedValue({ data: {} });
  mockGet.mockReset();
  window.localStorage.clear();
});

test('an empty account is told once, with the way to Import', async () => {
  show({ id: 7, username: 'sam', empty_account_notice: true });
  expect(await screen.findByTestId('empty-account-notice')).toHaveTextContent(TEXT);
  expect(mockGet).toHaveBeenCalledTimes(1);
  expect(mockGet).toHaveBeenCalledWith('/dashboard', { params: { profile: 0 } });
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
  expect(mockPost).toHaveBeenCalledWith('/dashboard/empty-notice');
  fireEvent.click(screen.getByRole('link', { name: 'Import' }));
  expect(screen.getByText('import-page')).toBeInTheDocument();
});

test('it can be closed', async () => {
  show({ id: 7, username: 'sam', empty_account_notice: true });
  fireEvent.click(await screen.findByRole('button', { name: 'Close' }));
  expect(screen.queryByTestId('empty-account-notice')).toBeNull();
});

test('nothing for an account with entries, or once shown', () => {
  show({ username: 'sam', empty_account_notice: false });
  expect(screen.queryByTestId('empty-account-notice')).toBeNull();
  expect(mockPost).not.toHaveBeenCalled();
  expect(mockGet).not.toHaveBeenCalled();
});

test('once shown it does not come back, also before the user is read again', async () => {
  const fresh = { id: 7, username: 'sam', empty_account_notice: false };
  mockPost.mockResolvedValue({ data: { user: fresh } });
  const first = show({ id: 7, username: 'sam', empty_account_notice: true });
  expect(await screen.findByTestId('empty-account-notice')).toBeInTheDocument();
  await waitFor(() => expect(mockUserCtx.setUser).toHaveBeenCalledWith(fresh));
  first.unmount();
  // Home again with the user from before the answer (another page kept it).
  show({ id: 7, username: 'sam', empty_account_notice: true });
  expect(screen.queryByTestId('empty-account-notice')).toBeNull();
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
  expect(screen.queryByTestId('empty-account-notice')).toBeNull();
  expect(mockPost).not.toHaveBeenCalled();
  expect(window.localStorage.getItem('loore:empty-notice-seen')).toBeNull();
});

test('a read that fails keeps what the page had', async () => {
  mockUserCtx = { user: { id: 7, username: 'sam', empty_account_notice: true }, setUser: jest.fn() };
  mockGet.mockRejectedValue(new Error('offline'));
  render(
    <MemoryRouter initialEntries={['/']}>
      <Routes><Route path="/" element={<EmptyAccountNotice />} /></Routes>
    </MemoryRouter>,
  );
  expect(await screen.findByTestId('empty-account-notice')).toHaveTextContent(TEXT);
  expect(mockUserCtx.setUser).not.toHaveBeenCalled();
});
