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
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import LoginPage, { LOGIN_TEXT } from './LoginPage';
import { pendingCohortCode } from '../utils/cohort';

const CODE = 'Q2xvY2tfY29kZV9mb3JfdGVzdGluZzEy';
const realLocation = window.location;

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
  expect(screen.getByText(/makes a new account unless your X/)).toBeInTheDocument();
  expect(screen.queryByText(LOGIN_TEXT.letterOnlyX)).toBeNull();
});

test('on the way back to a letter: X only, with the letter\'s own parameters', () => {
  renderAt(`/login?error=x_cancelled&returnUrl=${encodeURIComponent(`/invitation/${CODE}`)}`);
  expect(screen.getByText('Sign in with X was cancelled.')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Sign in to Loore' })).toBeInTheDocument();
  // No email way, no "or", no note about new accounts; the line says why.
  expect(screen.queryByRole('button', { name: /sign in with email/i })).toBeNull();
  expect(screen.queryByText('or')).toBeNull();
  expect(screen.queryByText(/makes a new account/)).toBeNull();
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
