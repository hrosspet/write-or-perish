// /pricing, /terms and /privacy stand under the navigation bar, as the about
// pages do (Peter, 2026-12-22), still without the terms dialog; a person the
// subscribe page stands for has no bar, there or here.
let mockUser = null;
jest.mock('./contexts/UserContext', () => ({
  useUser: () => ({
    user: mockUser, loading: false, setUser: () => {},
    markHasOwnEntries: () => {}, reloadUser: () => {},
  }),
}));
jest.mock('./contexts/AudioContext', () => ({
  AudioProvider: ({ children }) => children,
  useAudio: () => ({}),
}));
jest.mock('./hooks/useSessionUpdates', () => ({
  ...jest.requireActual('./hooks/useSessionUpdates'),
  useSessionUpdates: () => [null, () => {}],
}));
jest.mock('./hooks/useNodePrefetch', () => ({
  __esModule: true,
  default: () => ({ pending: null, openNode: () => {}, cancel: () => {} }),
  peekPrefetchedNode: () => null,
  prefetchNode: () => () => {},
  takePrefetchedNode: () => null,
}));
jest.mock('./api', () => ({
  __esModule: true,
  default: {
    get: (path) => (path === '/pricing' ? Promise.resolve({ data: {
      currency: 'usd', levels: [{ level: 'standard', amount_cents: 3000 }],
      free_days: 14, contact_email: 'info@loore.org',
    } }) : new Promise(() => {})),
    post: () => new Promise(() => {}),
  },
}));
jest.mock('./components/NavBar', () => () => <nav>nav-bar</nav>);
jest.mock('./components/TermsModal', () => () => (
  <div role="dialog" aria-label="Terms">terms</div>));
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/UpdatesModal', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);
jest.mock('./components/LandingPage', () => () => <div>landing-page</div>);
jest.mock('./components/LoginPage', () => () => <div>login-page</div>);

import React from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from './App';

const open = async (path, title) => {
  render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
  expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
};
const PAGES = [['/pricing', 'Pricing'], ['/terms', 'Terms of Service'], ['/privacy', 'Privacy Policy']];
const newTerms = { id: 1, username: 'ana', approved: true, terms_up_to_date: false };
const ended = {
  id: 2, username: 'ben', approved: true, terms_up_to_date: true,
  payments_enabled: true, subscription: { state: 'none' },
};

beforeEach(() => {
  mockUser = null;
  window.scrollTo = jest.fn();
});

test.each(PAGES)('%s stands under the navigation bar, with no bar or name of its own', async (path, title) => {
  await open(path, title);
  expect(screen.getAllByText('nav-bar')).toHaveLength(1);
  expect(screen.queryByRole('link', { name: 'Loore' })).toBeNull();
});

test.each(PAGES)('%s before the terms are accepted: the bar, and no dialog over the page', async (path, title) => {
  mockUser = newTerms;
  await open(path, title);
  expect(screen.getByText('nav-bar')).toBeInTheDocument();
  expect(screen.queryByRole('dialog', { name: 'Terms' })).toBeNull();
});

test.each(PAGES)('%s for a person the subscribe page stands for: no bar, the name leads back', async (path, title) => {
  mockUser = ended;
  await open(path, title);
  expect(screen.queryByText('nav-bar')).toBeNull();
  expect(screen.getByRole('link', { name: 'Loore' })).toHaveAttribute('href', '/');
});

// The floating audio player covers the bottom of a phone's screen: every
// page under the bar ends with as much room, or its last buttons could not
// be reached (a thread's Send and Record).
test('a public page and a page of the app end with room for the floating player', async () => {
  mockUser = { ...newTerms, terms_up_to_date: true };
  const last = () => {
    const room = screen.getByTestId('player-room');
    expect(room.style.minHeight).toBe('var(--floating-player-offset, 0px)');
    expect(room.nextElementSibling).toBeNull();
  };
  await open('/pricing', 'Pricing');
  last();
  cleanup();
  render(<MemoryRouter initialEntries={['/landing']}><App /></MemoryRouter>);
  expect(await screen.findByText('landing-page')).toBeInTheDocument();
  last();
});
