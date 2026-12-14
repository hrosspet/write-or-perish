// The waitlist page is the only page an unapproved account can reach, so
// the email step (#260) must never dead-end here: a pending address keeps
// a way to get another link or to change the address, expired or not.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args) },
}));
jest.mock('../utils/Fade', () => ({ children }) => <div>{children}</div>);
jest.mock('../components/PrefillConsentCard', () => () => null);

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AlphaThankYouPage from './AlphaThankYouPage';

const renderPage = (user) => {
  mockUserCtx = {
    user: { username: 'waiting', approved: false, email: null,
            pending_email: null, pending_email_expired: false, ...user },
    setUser: jest.fn(), loading: false,
  };
  return render(<MemoryRouter><AlphaThankYouPage /></MemoryRouter>);
};

const pendingAnswer = (address) => ({ data: {
  email: null, pending_email: address, pending_email_expired: false,
} });

beforeEach(() => mockPost.mockReset());

test('no address yet: the form posts to the verified flow', async () => {
  mockPost.mockResolvedValue(pendingAnswer('me@example.com'));
  renderPage();
  fireEvent.change(screen.getByPlaceholderText('your@email.com'),
    { target: { value: 'me@example.com' } });
  fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
  await screen.findByRole('button', { name: 'Submit' });
  expect(mockPost).toHaveBeenCalledTimes(1);
  expect(mockPost).toHaveBeenCalledWith('/dashboard/email', { email: 'me@example.com' });
  const update = mockUserCtx.setUser.mock.calls[0][0];
  expect(update({ username: 'waiting' }).pending_email).toBe('me@example.com');
});

test('pending: says where the link went and can send it again', async () => {
  mockPost.mockResolvedValue(pendingAnswer('me@example.com'));
  renderPage({ pending_email: 'me@example.com' });
  expect(screen.getByText(/We sent a confirmation link to/)).toBeTruthy();
  expect(screen.queryByPlaceholderText('your@email.com')).toBeNull();

  fireEvent.click(screen.getByRole('button', { name: 'Send it again' }));

  await screen.findByText(/New link sent/);
  expect(mockPost).toHaveBeenCalledWith('/dashboard/email', { email: 'me@example.com' });
});

test('expired: says so and offers a new link instead of "open it"', () => {
  renderPage({ pending_email: 'me@example.com', pending_email_expired: true });
  expect(screen.getByText(/has expired/)).toBeTruthy();
  expect(screen.queryByText(/Open it to finish/)).toBeNull();
  expect(screen.getByRole('button', { name: 'Send a new link' })).toBeTruthy();
});

test('a mistyped pending address can be replaced, or kept', () => {
  renderPage({ pending_email: 'mistpyed@example.com' });
  fireEvent.click(screen.getByRole('button', { name: 'Use a different address' }));
  const input = screen.getByPlaceholderText('your@email.com');
  expect(input.value).toBe('mistpyed@example.com');

  fireEvent.click(screen.getByRole('button', { name: /Keep mistpyed@example.com/ }));
  expect(screen.queryByPlaceholderText('your@email.com')).toBeNull();
  expect(screen.getByText(/We sent a confirmation link to/)).toBeTruthy();
  expect(mockPost).not.toHaveBeenCalled();
});

test('"Use a different address" shows the form for an account that already has an email', () => {
  // Both cards used to disappear: the form was tied to "has no email".
  renderPage({ email: 'old@example.com', pending_email: 'new@example.com' });
  fireEvent.click(screen.getByRole('button', { name: 'Use a different address' }));
  expect(screen.getByPlaceholderText('your@email.com').value).toBe('new@example.com');
  expect(screen.getByRole('button', { name: 'Submit' })).toBeTruthy();
});

test('pending: hints at the two reasons a link never arrives', () => {
  renderPage({ pending_email: 'me@example.com' });
  expect(screen.getByText(/Check the spelling.*already signs in to Loore/)).toBeTruthy();
});

test('a confirmed address needs nothing more from this page', () => {
  renderPage({ email: 'me@example.com' });
  expect(screen.queryByPlaceholderText('your@email.com')).toBeNull();
  expect(screen.queryByText(/confirmation link/)).toBeNull();
});

// "Delete my account" (#269): every account can delete itself, and this is
// the only page a waitlisted account reaches.
const deletionInfo = {
  grace_days: 30, username_reserve_days: 365, confirm_by_email: true,
  link_expires_in: 3600, refusal: null,
};

const openDeleteDialog = () => {
  fireEvent.click(screen.getByRole('button', { name: /delete my account…/i }));
  return screen.getByRole('dialog');
};

test('a waitlisted email account asks for the deletion link', async () => {
  mockPost.mockResolvedValue({ data: { status: 'confirm_email', expires_in: 3600 } });
  renderPage({ email: 'me@example.com', account_deletion: deletionInfo });
  openDeleteDialog();
  const confirm = screen.getByRole('button', { name: /email me the confirmation link/i });
  expect(confirm.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText(/type your username/i), { target: { value: 'waiting' } });
  fireEvent.click(confirm);
  await waitFor(() => expect(
    screen.getByText(/Check your email: Loore sent a confirmation link to me@example.com/)).toBeTruthy());
  expect(mockPost).toHaveBeenCalledWith('/account/delete', { confirm: 'waiting' });
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('a waitlisted X account is scheduled and goes to the deleted page', async () => {
  const assign = jest.fn();
  const saved = window.location;
  delete window.location;
  window.location = { assign };
  try {
    mockPost.mockResolvedValue({ data: { status: 'scheduled', delete_on: '2026-11-08T12:00:00Z' } });
    renderPage({ account_deletion: { ...deletionInfo, confirm_by_email: false } });
    const dialog = openDeleteDialog();
    fireEvent.change(screen.getByLabelText(/type your username/i), { target: { value: 'waiting' } });
    const buttons = dialog.querySelectorAll('button');
    fireEvent.click(buttons[0]);
    await waitFor(() => expect(assign).toHaveBeenCalledWith(
      `/account-deleted?on=${encodeURIComponent('2026-11-08T12:00:00Z')}`));
    expect(mockPost).toHaveBeenCalledWith('/account/delete', { confirm: 'waiting' });
  } finally {
    window.location = saved;
  }
});

test("the waitlist page's deletion sentence follows the account's case", () => {
  renderPage({ email: 'me@example.com', account_deletion: deletionInfo });
  expect(screen.getByText(/^Deletes your account once you confirm from the link Loore emails you/)).toBeTruthy();
  expect(screen.queryByText(/Deletes your account at once/)).toBeNull();
});

test('without account deletion on the server the page offers none', () => {
  renderPage();
  expect(screen.queryByRole('button', { name: /delete my account/i })).toBeNull();
});

// Peter's words (2026-12-14): every person without a letter waits here
// while the server's switch is off. Nothing about Alpha, an opening date,
// how long it takes, or a trial.
test('the waiting list: its heading and body, with an address', () => {
  renderPage({ email: 'me@example.com' });
  expect(screen.getByRole('heading', { level: 1 }).textContent)
    .toBe('You are on the waiting list');
  expect(screen.getByText(
    'Loore is open by invitation for now. We will write to you when a place opens.',
  )).toBeTruthy();
  expect(screen.queryByText(/opens on/i)).toBeNull();
  expect(screen.queryByText(/December/)).toBeNull();
  expect(screen.queryByText(/Alpha/)).toBeNull();
  expect(screen.queryByText(/shouldn't be long/)).toBeNull();
  expect(screen.queryByText(/trial/i)).toBeNull();
  expect(screen.queryByText(/You're part of this now/)).toBeNull();
});

test('the waiting list without an address: sign in again later', () => {
  renderPage({ email: null });
  expect(screen.getByText(
    'Loore is open by invitation for now. Sign in again later to see whether a place has opened.',
  )).toBeTruthy();
  // The form to leave one stays.
  expect(screen.getByPlaceholderText('your@email.com')).toBeTruthy();
  // A pending address is no address yet.
  renderPage({ email: '', pending_email: 'me@example.com' });
  expect(screen.getAllByText(/Sign in again later to see whether a place has opened\./)).toHaveLength(2);
});

test('an email account Loore may have prepared one for: the way to it', () => {
  renderPage({ email: 'me@example.com', prepared_account_question: true });
  expect(screen.getByText(
    'Did someone prepare a Loore account for you? Sign in with X to open it.',
  )).toBeTruthy();
  expect(screen.getByText('Sign in with X').closest('a').getAttribute('href'))
    .toMatch(/\/auth\/x\/connect$/);
});

test('without the server asking it, no such line', () => {
  renderPage({ email: 'me@example.com' });
  expect(screen.queryByText(/Did someone prepare/)).toBeNull();
});
