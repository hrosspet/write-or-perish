// Home's empty-account dialog never opens over another dialog of the app
// (Peter, 17 December 2026: the notice as a modal): App says, through
// AppDialogContext, while the terms, the updates or the both-providers
// question are open, and Home's dialog waits for that to end.
let mockUser = null;
const mockUserReaders = new Set();
jest.mock('./contexts/UserContext', () => {
  const { useSyncExternalStore } = jest.requireActual('react');
  const subscribe = (reader) => {
    mockUserReaders.add(reader);
    return () => mockUserReaders.delete(reader);
  };
  const setUser = (next) => {
    mockUser = typeof next === 'function' ? next(mockUser) : next;
    mockUserReaders.forEach((reader) => reader());
  };
  return {
    useUser: () => ({
      user: useSyncExternalStore(subscribe, () => mockUser),
      loading: false, setUser, markHasOwnEntries: () => {}, reloadUser: () => {},
    }),
  };
});
jest.mock('./contexts/ThemeContext', () => ({
  useTheme: () => ({ theme: 'dark', toggleTheme: () => {} }),
}));
jest.mock('./contexts/AudioContext', () => ({
  AudioProvider: ({ children }) => children,
  useAudio: () => ({}),
}));
let mockUpdates = null;
jest.mock('./hooks/useSessionUpdates', () => ({
  ...jest.requireActual('./hooks/useSessionUpdates'),
  useSessionUpdates: () => [mockUpdates, () => {}],
}));
let mockAskProviders = false;
jest.mock('./hooks/useBothProvidersQuestion', () => ({
  useBothProvidersQuestion: () => [mockAskProviders, () => {}],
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
    get: () => new Promise(() => {}),
    post: () => new Promise(() => {}),
  },
}));
jest.mock('./components/TermsModal', () => () => <div role="dialog" aria-label="Terms">terms</div>);
jest.mock('./components/UpdatesModal', () => () => <div role="dialog" aria-label="Updates">updates</div>);
jest.mock('./components/BothProvidersDialog', () => () => <div role="dialog" aria-label="Providers">providers</div>);
// Home, saying what App tells it.
jest.mock('./pages/HomePage', () => {
  const { useAppDialogOpen } = jest.requireActual('./contexts/AppDialogContext');
  return function MockHome() {
    return <div>{useAppDialogOpen() ? 'home-waits' : 'home-free'}</div>;
  };
});
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/NodeDetailWrapper', () => () => <div>thread-page</div>);
jest.mock('./components/Log', () => () => <div>log-page</div>);
jest.mock('./pages/VoicePage', () => () => <div>voice-page</div>);
jest.mock('./pages/SubscribePage', () => () => <div>subscribe-page</div>);
jest.mock('./components/NavBar', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);

import React from 'react';
import { render, screen, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from './App';

const newAccount = (extra = {}) => ({
  id: 5, username: 'ana', approved: true, terms_up_to_date: true,
  empty_account_notice: true, ...extra,
});

const renderHome = () => render(
  <MemoryRouter initialEntries={['/']}>
    <App />
  </MemoryRouter>,
);

beforeEach(() => {
  mockUpdates = null;
  mockAskProviders = false;
  window.sessionStorage.clear();
  window.localStorage.clear();
});

test('nothing else open: Home may show its dialog', () => {
  mockUser = newAccount();
  renderHome();
  expect(screen.getByText('home-free')).toBeInTheDocument();
});

test('the terms are open: Home waits, and may show it once they are accepted', () => {
  mockUser = newAccount({ terms_up_to_date: false });
  renderHome();
  expect(screen.getByRole('dialog', { name: 'Terms' })).toBeInTheDocument();
  expect(screen.getByText('home-waits')).toBeInTheDocument();
  act(() => {
    // As TermsModal's acceptance does.
    mockUser = { ...mockUser, terms_up_to_date: true };
    mockUserReaders.forEach((reader) => reader());
  });
  expect(screen.queryByRole('dialog', { name: 'Terms' })).toBeNull();
  expect(screen.getByText('home-free')).toBeInTheDocument();
});

test('the updates are open: Home waits', () => {
  mockUser = newAccount();
  mockUpdates = { changelog: [{ id: 1 }] };
  renderHome();
  expect(screen.getByRole('dialog', { name: 'Updates' })).toBeInTheDocument();
  expect(screen.getByText('home-waits')).toBeInTheDocument();
});

test('the both-providers question is open: Home waits', () => {
  mockUser = newAccount();
  mockAskProviders = true;
  renderHome();
  expect(screen.getByRole('dialog', { name: 'Providers' })).toBeInTheDocument();
  expect(screen.getByText('home-waits')).toBeInTheDocument();
});
