// The terms dialog after the first-visit stories (2026-12-14): never over
// a letter's page (nor the public terms, privacy and pricing pages); on
// every other page as before, also for someone who read the letter and
// went elsewhere without reflecting, and before the free period's dialog.
// When the letter's cards agree to the terms and open the thread at once,
// the dialog does not show there for a moment.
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
      loading: false, setUser, markHasOwnEntries: () => {},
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
// Every render of the dialog is counted: a dialog shown for one render
// before an effect hides it is a flash.
let mockTermsRenders = 0;
jest.mock('./components/TermsModal', () => () => {
  mockTermsRenders += 1;
  return <div role="dialog" aria-label="Terms">terms</div>;
});
// The letter's page: its cards agree to the terms (the app's user then
// says so) and open the thread at once, in one go.
jest.mock('./pages/InvitationPage', () => {
  const { useNavigate } = jest.requireActual('react-router-dom');
  return function MockLetter() {
    // The mocked context above, as App reads it.
    const { useUser } = require('./contexts/UserContext');
    const navigate = useNavigate();
    const { setUser } = useUser();
    return (
      <button type="button" onClick={() => {
        setUser((prev) => ({ ...prev, terms_up_to_date: true }));
        navigate('/node/12');
      }}>continue-reflection</button>
    );
  };
});
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/NodeDetailWrapper', () => () => <div>thread-page</div>);
jest.mock('./components/Log', () => () => <div>log-page</div>);
jest.mock('./pages/HomePage', () => () => <div>home-page</div>);
jest.mock('./pages/VoicePage', () => () => <div>voice-page</div>);
jest.mock('./pages/SubscribePage', () => () => <div>subscribe-page</div>);
jest.mock('./pages/PricingPage', () => () => <div>pricing-page</div>);
jest.mock('./components/NavBar', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/UpdatesModal', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);

import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from './App';

const NOT_STARTED = {
  state: 'not_started', days: 14, started_at: null, ends_at: null,
  ending_soon: false, price: null,
  paths: { letter: '/invitation/abc', reflection: '/node/12' },
};
// An invited person back from X: the letter accepted, terms not yet.
const invited = (extra = {}) => ({
  id: 5, username: 'mara', approved: true, terms_up_to_date: false,
  payments_enabled: true, subscription: { state: 'none', ai_replies: false },
  cohort: { role: 'invited', code: 'abc', profile_seen: true, profile_banner: false },
  free_period: NOT_STARTED,
  ...extra,
});

const renderAt = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <App />
  </MemoryRouter>,
);
const termsDialog = () => screen.queryByRole('dialog', { name: 'Terms' });

beforeEach(() => {
  mockTermsRenders = 0;
  window.sessionStorage.clear();
  window.localStorage.clear();
});

test('no terms dialog on a letter\'s page', () => {
  mockUser = invited();
  renderAt('/invitation/abc');
  expect(screen.getByRole('button', { name: 'continue-reflection' })).toBeInTheDocument();
  expect(termsDialog()).toBeNull();
  expect(mockTermsRenders).toBe(0);
});

test.each(['/terms', '/privacy'])('no terms dialog on %s', (path) => {
  mockUser = invited();
  renderAt(path);
  expect(termsDialog()).toBeNull();
});

test('no terms dialog on the prices', () => {
  mockUser = invited();
  renderAt('/pricing');
  expect(screen.getByText('pricing-page')).toBeInTheDocument();
  expect(termsDialog()).toBeNull();
});

test.each(['/node/12', '/voice?parent=12', '/log', '/account'])(
  'read the letter, did not reflect, went to %s: the terms dialog, before the free period\'s',
  (path) => {
    mockUser = invited();
    renderAt(path);
    expect(termsDialog()).toBeInTheDocument();
    // Terms first: the free period's dialog waits for them.
    expect(screen.queryByRole('dialog', { name: 'Start your 14 free days' })).toBeNull();
  },
);

test('an account let in, terms out of date: the dialog as before', () => {
  mockUser = invited({ free_period: null, subscription: { state: 'active', ai_replies: true } });
  renderAt('/log');
  expect(termsDialog()).toBeInTheDocument();
});

test('a blocked account gets no terms dialog', () => {
  mockUser = invited({ account_blocked: true, free_period: null,
    subscription: { state: 'active', ai_replies: true } });
  renderAt('/log');
  expect(termsDialog()).toBeNull();
});

test('the cards agree to the terms and open the thread: no dialog there, not even for a moment', () => {
  mockUser = invited();
  renderAt('/invitation/abc');
  act(() => {
    fireEvent.click(screen.getByRole('button', { name: 'continue-reflection' }));
  });
  expect(screen.getByText('thread-page')).toBeInTheDocument();
  expect(termsDialog()).toBeNull();
  expect(mockTermsRenders).toBe(0);
});
