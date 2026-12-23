// The sign-in card for a newcomer (the first-visit stories, 2026-12-14):
// a heading that is not "Welcome back", a line that names both ways in;
// and on the way back to a letter (a cancelled X sign-in from it), X only,
// with the letter's own parameters, so the letter accepts the invitation
// when the person is back.
let mockUser = null;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, loading: false, setUser: jest.fn() }),
}));

import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import LoginPage, { LOGIN_TEXT } from './LoginPage';
import { PREVIEW_HOVER_DELAY_MS } from './cohort/LinkPreviews';
import { pendingCohortCode } from '../utils/cohort';

const CODE = 'Q2xvY2tfY29kZV9mb3JfdGVzdGluZzEy';
const realLocation = window.location;
const NOTE = 'Sign in with X makes a new account unless your X is already connected to one. '
  + 'To add X to an email account, sign in with email, then use Connect X under Account.';

// jsdom has no PointerEvent: one that carries pointerType (as LinkPreviews.test.js).
beforeAll(() => {
  if (!window.PointerEvent) {
    window.PointerEvent = class PointerEvent extends MouseEvent {
      constructor(type, init = {}) {
        super(type, init);
        this.pointerType = init.pointerType || '';
      }
    };
  }
});

beforeEach(() => {
  mockUser = null;
  window.localStorage.clear();
  delete window.location;
  window.location = { href: '' };
});

afterEach(() => {
  window.location = realLocation;
});

const renderAt = (url) => render(
  <MemoryRouter initialEntries={[url]}>
    <Routes>
      <Route path="/login" element={<LoginPage />} />
    </Routes>
  </MemoryRouter>,
);

test('the card names Loore and both ways in', () => {
  renderAt('/login');
  expect(screen.getByRole('heading', { name: 'Sign in to Loore' })).toBeInTheDocument();
  expect(screen.queryByText('Welcome back')).toBeNull();
  expect(screen.getByText('With X, or with a link sent to your email.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /sign in with email/i })).toBeInTheDocument();
  expect(screen.queryByText(LOGIN_TEXT.letterOnlyX)).toBeNull();
});

// Peter, 2026-12-15: one line under the X button instead of the note; the
// note opens in the letter's card (LinkPreviews), the same sentences.
test('under the X button, one line; a click opens the note in the letter\'s card', () => {
  renderAt('/login');
  const line = screen.getByRole('button', { name: 'Trouble signing in?' });
  expect(line).toHaveClass('loore-note');
  expect(LOGIN_TEXT.xNewAccountNote).toBe(NOTE);
  expect(screen.queryByText(/makes a new account/)).toBeNull();
  expect(screen.queryByRole('tooltip')).toBeNull();

  fireEvent.click(line, { clientX: 5, clientY: 5 });
  const card = screen.getByRole('tooltip');
  expect(card).toHaveClass('loore-link-preview');
  expect(card).toHaveTextContent(NOTE);
  // The web has no "inside the app" line: that one is the phone apps'.
  expect(card).not.toHaveTextContent(/inside the app/);
  // Read by a screen reader with the line while it shows.
  expect(line).toHaveAttribute('aria-describedby', card.id);

  // Escape closes it.
  fireEvent.keyDown(document.body, { key: 'Escape' });
  expect(screen.queryByRole('tooltip')).toBeNull();
  expect(line).not.toHaveAttribute('aria-describedby');
});

test('the help card: a resting mouse and keyboard focus open it, leaving closes it', async () => {
  jest.useFakeTimers();
  try {
    renderAt('/login');
    const line = screen.getByRole('button', { name: 'Trouble signing in?' });
    fireEvent.pointerOver(line, { pointerType: 'mouse', clientX: 10, clientY: 10 });
    // Not at once: a mouse only passing over shows nothing.
    expect(screen.queryByRole('tooltip')).toBeNull();
    await act(async () => { jest.advanceTimersByTime(PREVIEW_HOVER_DELAY_MS + 10); });
    expect(screen.getByRole('tooltip')).toHaveTextContent(NOTE);
    fireEvent.pointerOut(line, { pointerType: 'mouse', relatedTarget: document.body });
    expect(screen.queryByRole('tooltip')).toBeNull();

    // Tab to it: the card shows at once.
    fireEvent.keyDown(document.body, { key: 'Tab' });
    act(() => { line.focus(); });
    expect(screen.getByRole('tooltip')).toHaveTextContent(NOTE);
    act(() => { line.blur(); });
    expect(screen.queryByRole('tooltip')).toBeNull();
  } finally {
    jest.useRealTimers();
  }
});

test('on a touch screen: a tap opens the help card, a tap elsewhere closes it', () => {
  renderAt('/login');
  const line = screen.getByRole('button', { name: 'Trouble signing in?' });
  // A finger's pointerover opens nothing; the tap's click does.
  fireEvent.pointerOver(line, { pointerType: 'touch' });
  expect(screen.queryByRole('tooltip')).toBeNull();
  fireEvent.pointerDown(line, { pointerType: 'touch' });
  fireEvent.click(line, { clientX: 5, clientY: 5 });
  expect(screen.getByRole('tooltip')).toHaveTextContent(NOTE);
  fireEvent.pointerDown(screen.getByRole('heading', { name: 'Sign in to Loore' }), { pointerType: 'touch' });
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('on the way to confirming an email: no help line, as there was no note', () => {
  renderAt(`/login?returnUrl=${encodeURIComponent('/confirm-email?token=t')}`);
  expect(screen.queryByRole('button', { name: 'Trouble signing in?' })).toBeNull();
});

test('on the way back to a letter: X only, with the letter\'s own parameters', () => {
  renderAt(`/login?error=x_cancelled&returnUrl=${encodeURIComponent(`/invitation/${CODE}`)}`);
  expect(screen.getByText('Sign in with X was cancelled.')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Sign in to Loore' })).toBeInTheDocument();
  // No email way, no "or", no note about new accounts; the line says why.
  expect(screen.queryByRole('button', { name: /sign in with email/i })).toBeNull();
  expect(screen.queryByText('or')).toBeNull();
  expect(screen.queryByText(/makes a new account/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Trouble signing in?' })).toBeNull();
  expect(screen.queryByText(LOGIN_TEXT.subtitle)).toBeNull();
  expect(screen.getByText(
    'Your letter is tied to your X account. Sign in with X to open it.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /sign in with x/i }));
  // As the letter's own button: next is the letter, the code rides along,
  // and the code is kept for the claim on return.
  expect(window.location.href).toMatch(new RegExp(
    `/auth/login\\?next=%2Finvitation%2F${CODE}&cohort=${CODE}$`));
  expect(pendingCohortCode()).toBe(CODE);
});

test('another page as the return keeps the email way', () => {
  renderAt(`/login?returnUrl=${encodeURIComponent('/invitations/abc')}`);
  expect(screen.getByRole('button', { name: /sign in with email/i })).toBeInTheDocument();
  expect(screen.queryByText(LOGIN_TEXT.letterOnlyX)).toBeNull();
});
