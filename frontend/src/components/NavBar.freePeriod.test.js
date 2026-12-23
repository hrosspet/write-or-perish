// Before the free period starts (first letters, #849), the navigation bar
// shows only what is open: the first reflection, Account, the theme, the
// about pages and signing out. Once it runs, the bar is the usual one.
let mockUser = null;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, setUser: jest.fn() }),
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
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NavBar from './NavBar';

const user = (fp) => ({
  id: 5, username: 'mara', approved: true, share_v1_enabled: true,
  free_period: fp,
});
const NOT_STARTED = {
  state: 'not_started', days: 14,
  paths: { letter: '/invitation/abc', reflection: '/node/12' },
};

const renderBar = () => render(
  <MemoryRouter initialEntries={['/node/12']}><NavBar /></MemoryRouter>);

test('before the start: the usual links and the first reflection; the menu holds what is open', () => {
  mockUser = user(NOT_STARTED);
  renderBar();
  for (const name of ['Home', 'Artifacts', 'Log', 'Commons']) {
    expect(screen.getByRole('link', { name })).toBeInTheDocument();
  }
  expect(screen.getByRole('link', { name: 'First reflection' })).toHaveAttribute('href', '/node/12');
  // Signed in, the ⋮ button is the bar's only button.
  fireEvent.click(screen.getByRole('button'));
  expect(screen.getByRole('link', { name: 'Account' })).toHaveAttribute('href', '/account');
  for (const name of ['References', 'Import data', 'My public page']) {
    expect(screen.queryByRole('link', { name })).toBeNull();
  }
  expect(screen.queryByText('Craft mode')).toBeNull();
  expect(screen.getByRole('link', { name: 'Logout' })).toBeInTheDocument();
  // The wordmark leads to the first reflection, not the home page.
  expect(screen.getByRole('link', { name: 'Loore' })).toHaveAttribute('href', '/node/12');
});

test('an uninvited person before the start: no letter, no first reflection', () => {
  mockUser = user({
    state: 'not_started', days: 14, source: 'signup',
    paths: { letter: null, start: null, reflection: null },
  });
  renderBar();
  expect(screen.queryByRole('link', { name: 'First reflection' })).toBeNull();
  for (const name of ['Home', 'Artifacts', 'Log']) {
    expect(screen.getByRole('link', { name })).toBeInTheDocument();
  }
  fireEvent.click(screen.getByRole('button'));
  expect(screen.getByRole('link', { name: 'Account' })).toHaveAttribute('href', '/account');
});

test('once the period runs, the usual bar', () => {
  mockUser = user({ ...NOT_STARTED, state: 'running', paths: undefined });
  renderBar();
  expect(screen.getByRole('link', { name: 'Home' })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Log' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'First reflection' })).toBeNull();
});
