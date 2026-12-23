// At a full page load the session is asked for first, and until the answer
// is in, a signed-in person has no user yet: the bar showed them "Login"
// for a moment. It says nothing about signing in until it knows.
let mockSession;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ ...mockSession, setUser: jest.fn() }),
}));
jest.mock('../contexts/ThemeContext', () => ({
  useTheme: () => ({ theme: 'dark', toggleTheme: jest.fn() }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn() }),
}));
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(() => new Promise(() => {})), post: jest.fn(), put: jest.fn() },
}));
jest.mock('./GlobalAudioPlayer', () => () => null);
jest.mock('./CraftModeDialog', () => () => null);

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NavBar from './NavBar';

const bar = () => (
  <MemoryRouter initialEntries={['/log']}><NavBar /></MemoryRouter>
);
const login = () => screen.queryByRole('link', { name: 'Login' });
const log = () => screen.queryByRole('link', { name: 'Log' });

test('no Login while the session is loading, nor for the person signed in', () => {
  mockSession = { user: null, loading: true };
  const { rerender } = render(bar());
  expect(log()).toBeInTheDocument();
  expect(login()).toBeNull();
  mockSession = { user: { id: 1, username: 'ana', approved: true }, loading: false };
  rerender(bar());
  expect(log()).toBeInTheDocument();
  expect(login()).toBeNull();
});

test('Login once it is known that nobody is signed in', () => {
  mockSession = { user: null, loading: false };
  render(bar());
  expect(login()).toHaveAttribute('href', '/login?returnUrl=%2Flog');
});
