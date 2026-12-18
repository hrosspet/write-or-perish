// The review sign-in lands on References (Peter, 2026-12-17: "navigate
// right to /references ... So that the review of the chrome extension
// goes smoother"). The server's answer names /references
// (backend/utils/review_account.LANDING_PATH) and the page loads it in
// full; here the app, opened there by a review account just signed in
// (level "test", let in without a subscription or a free period, terms
// not accepted yet), shows References with the terms dialog over it, and
// stays on References once the terms are accepted, with the Beta's rules
// on or off.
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
jest.mock('./hooks/useSessionUpdates', () => ({
  ...jest.requireActual('./hooks/useSessionUpdates'),
  useSessionUpdates: () => [null, () => {}],
}));
jest.mock('./hooks/useBothProvidersQuestion', () => ({
  useBothProvidersQuestion: () => [false, () => {}],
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
jest.mock('./components/TermsModal', () => ({ onAccepted }) => (
  <div role="dialog" aria-label="Terms">
    <button type="button" onClick={onAccepted}>I agree</button>
  </div>
));
jest.mock('./pages/ReferencesPage', () => () => <div>references-page</div>);
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/Log', () => () => <div>log-page</div>);
jest.mock('./pages/HomePage', () => () => <div>home-page</div>);
jest.mock('./pages/ProfilePage', () => () => <div>profile-page</div>);
jest.mock('./pages/SubscribePage', () => () => <div>subscribe-page</div>);
jest.mock('./components/NavBar', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/UpdatesModal', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);

import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import App from './App';

// A review account as GET /api/dashboard describes it right after the
// review sign-in (backend/tests/test_review_account.py): approved, no free
// period, the subscription "set_by_hand" while the Beta's rules apply.
const reviewer = (betaRules) => ({
  id: 9, username: 'reviewer', plan: 'test', approved: true,
  terms_up_to_date: false, default_ai_usage: 'none', free_period: null,
  ...(betaRules ? {
    payments_enabled: true, payments_open: false,
    subscription: { state: 'set_by_hand', ai_replies: false },
  } : {}),
});

function Where() {
  return <div data-testid="where">{useLocation().pathname}</div>;
}

const renderAt = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <App />
    <Where />
  </MemoryRouter>,
);

beforeEach(() => {
  window.sessionStorage.clear();
  window.localStorage.clear();
});

test.each([[true], [false]])(
  'a review account opened at /references stays there, the terms first (Beta rules %s)',
  (betaRules) => {
    mockUser = reviewer(betaRules);
    renderAt('/references');
    expect(screen.getByText('references-page')).toBeInTheDocument();
    expect(screen.getByRole('dialog', { name: 'Terms' })).toBeInTheDocument();
    expect(screen.queryByText('subscribe-page')).toBeNull();
    expect(screen.queryByRole('dialog', { name: /free days/ })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'I agree' }));
    expect(screen.queryByRole('dialog', { name: 'Terms' })).toBeNull();
    expect(screen.getByText('references-page')).toBeInTheDocument();
    expect(screen.getByTestId('where')).toHaveTextContent('/references');
  },
);
