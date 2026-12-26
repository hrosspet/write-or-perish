// "Loore started your account from your public tweets…" on Home (Peter, 15
// December 2026): an account Loore prepared ahead of its owner, whose owner
// got no letter, is told once. The sentence follows what Loore drafted;
// "Account" opens the Account page; "Got it" closes it; the server is told
// when it is shown and this browser keeps a mark.
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';

let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockPost = jest.fn(() => Promise.resolve({ data: {} }));
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args), get: jest.fn(), put: jest.fn() },
}));

// eslint-disable-next-line import/first
import PreparedAccountNotice from './PreparedAccountNotice';

const WITH_PROFILE = 'Loore started your account from your public tweets and drafted a profile from them, so that you begin with your own words. No other user can read them. If you do not want them, "Delete all my content" on the Account page removes them.';
const WITH_INTENTIONS = 'Loore started your account from your public tweets and drafted a profile and a list of intentions from them, so that you begin with your own words. No other user can read them. If you do not want them, "Delete all my content" on the Account page removes them.';
const TWEETS_ONLY = 'Loore started your account from your public tweets, so that you begin with your own words. No other user can read them. If you do not want them, "Delete all my content" on the Account page removes them.';

const show = (user) => {
  mockUserCtx = { user, setUser: jest.fn() };
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route path="/" element={<PreparedAccountNotice />} />
        <Route path="/account" element={<div>account-page</div>} />
      </Routes>
    </MemoryRouter>,
  );
};

const prepared = (notice) => ({
  id: 7, username: 'pia', prefilled_handle: 'pia', prefill_consent: null,
  prepared_account_notice: notice,
});

beforeEach(() => {
  mockPost.mockReset();
  mockPost.mockResolvedValue({ data: {} });
  window.localStorage.clear();
});

test('a profile and intentions: that sentence, told once, with the way to Account', async () => {
  show(prepared({ profile: true, intentions: true }));
  const note = await screen.findByTestId('prepared-account-notice');
  expect(note).toHaveTextContent(WITH_INTENTIONS);
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
  expect(mockPost).toHaveBeenCalledWith('/dashboard/prepared-notice');
  fireEvent.click(screen.getByRole('link', { name: 'Account' }));
  expect(screen.getByText('account-page')).toBeInTheDocument();
});

test('a profile without intentions', async () => {
  show(prepared({ profile: true, intentions: false }));
  expect(await screen.findByTestId('prepared-account-notice')).toHaveTextContent(WITH_PROFILE);
});

test('tweets only, no profile yet', async () => {
  show(prepared({ profile: false, intentions: false }));
  expect(await screen.findByTestId('prepared-account-notice')).toHaveTextContent(TWEETS_ONLY);
});

test('"Got it" closes it', async () => {
  show(prepared({ profile: true, intentions: true }));
  await screen.findByTestId('prepared-account-notice');
  fireEvent.click(screen.getByRole('button', { name: 'Got it' }));
  expect(screen.queryByTestId('prepared-account-notice')).toBeNull();
});

test('nothing when the server says nothing', () => {
  show(prepared(null));
  expect(screen.queryByTestId('prepared-account-notice')).toBeNull();
  expect(mockPost).not.toHaveBeenCalled();
});

test('once shown it does not come back, also before the user is read again', async () => {
  const fresh = prepared(null);
  mockPost.mockResolvedValue({ data: { user: fresh } });
  const first = show(prepared({ profile: true, intentions: true }));
  expect(await screen.findByTestId('prepared-account-notice')).toBeInTheDocument();
  await waitFor(() => expect(mockUserCtx.setUser).toHaveBeenCalledWith(fresh));
  first.unmount();
  // Home again with the user from before it was shown.
  show(prepared({ profile: true, intentions: true }));
  expect(screen.queryByTestId('prepared-account-notice')).toBeNull();
  expect(mockPost).toHaveBeenCalledTimes(1);
});
