// A.226 (Peter, 2026-12-21): an account whose terms are not current and
// that has unread changelog sections sees them first; the terms dialog
// follows however the window is closed, and nothing of the app is usable
// before the terms are accepted. Without unread sections: the terms first,
// as before. Only the changelog before the terms.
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
// GET /updates answers from mockUpdates; everything else waits forever.
let mockUpdates = null;
const mockGet = jest.fn();
const mockPost = jest.fn();
jest.mock('./api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: (...args) => mockPost(...args),
  },
}));
jest.mock('./components/TermsModal', () => ({ onAccepted }) => (
  <div role="dialog" aria-label="Terms">
    <button type="button" onClick={onAccepted}>I Agree</button>
  </div>
));
jest.mock('./components/Log', () => () => <div>log-page</div>);
jest.mock('./pages/HomePage', () => () => <div>home-page</div>);
jest.mock('./pages/VisionPage', () => () => {
  const { Link } = jest.requireActual('react-router-dom');
  return <div>vision-page <Link to="/log">to the log</Link></div>;
});
jest.mock('./pages/WelcomePage', () => () => <div>welcome-page</div>);
jest.mock('./pages/AlphaThankYouPage', () => () => <div>waiting-page</div>);
jest.mock('./pages/PricingPage', () => () => <div>pricing-page</div>);
jest.mock('./components/NavBar', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/SearchModal', () => () => <div>search-window</div>);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);

import React from 'react';
import { render, screen, fireEvent, act, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from './App';
import { BEFORE_TERMS_TIMEOUT_MS } from './hooks/useSessionUpdates';
import { takeChangelogMark } from './utils/fromChangelog';

const BETA = {
  id: 'beta-starts', title: 'Loore enters its Beta', date: '2026-12-21',
  body: 'Why new terms follow. The [vision](/vision#find-your-people), the [prices](/pricing), '
    + 'the [clipper](https://chromewebstore.google.com/detail/x).',
};
const UNREAD = {
  changelog: [BETA],
  notifications: [{ id: 7, type: 'profile_ready', title: 'Profile updated', body: null, link: null }],
  polls: [{ id: 3, question: 'A question for you', draft_terms: null, response: null }],
};
const NOTHING = { changelog: [], notifications: [], polls: [] };

// An alpha account let in, the terms changed since it accepted them.
const member = (extra = {}) => ({
  id: 5, username: 'mara', approved: true, terms_up_to_date: false,
  payments_enabled: false, ...extra,
});

const renderAt = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <App />
  </MemoryRouter>,
);
const termsDialog = () => screen.queryByRole('dialog', { name: 'Terms' });
const changelogWindow = () => screen.queryByText('While you were away');
const updatesCalls = () => mockGet.mock.calls.filter(([url]) => url === '/updates');

beforeEach(() => {
  window.sessionStorage.clear();
  window.localStorage.clear();
  mockUpdates = UNREAD;
  mockGet.mockReset();
  mockGet.mockImplementation((url) => (url === '/updates'
    ? Promise.resolve({ data: mockUpdates })
    : new Promise(() => {})));
  mockPost.mockReset();
  mockPost.mockResolvedValue({ data: {} });
});

const changelogFirst = async (path = '/log') => {
  mockUser = member();
  renderAt(path);
  // While the ask runs: a cover, neither dialog.
  expect(screen.getByTestId('before-terms-cover')).toBeInTheDocument();
  expect(termsDialog()).toBeNull();
  await waitFor(() => expect(changelogWindow()).toBeInTheDocument());
  expect(termsDialog()).toBeNull();
};

test('the changelog first, only the changelog, then the terms after "Got it"', async () => {
  await changelogFirst();
  expect(screen.getByText('Loore enters its Beta')).toBeInTheDocument();
  // Notifications and polls wait for the terms.
  expect(screen.queryByText('Profile updated')).toBeNull();
  expect(screen.queryByText('A question for you')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Draft with AI' })).toBeNull();

  fireEvent.click(screen.getByRole('button', { name: 'Got it' }));
  expect(mockPost).toHaveBeenCalledWith('/updates/changelog/beta-starts/read');
  expect(changelogWindow()).toBeNull();
  expect(termsDialog()).toBeInTheDocument();
});

test('"Later" leads to the terms too', async () => {
  await changelogFirst();
  fireEvent.click(screen.getByRole('button', { name: 'Later' }));
  expect(mockPost).toHaveBeenCalledWith('/updates/changelog/beta-starts/skip');
  expect(changelogWindow()).toBeNull();
  expect(termsDialog()).toBeInTheDocument();
});

test('Escape leads to the terms', async () => {
  await changelogFirst();
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(changelogWindow()).toBeNull();
  expect(termsDialog()).toBeInTheDocument();
});

test('a click beside the window leads to the terms', async () => {
  await changelogFirst();
  // The backdrop: the card's parent.
  const card = screen.getByText('While you were away').parentElement;
  fireEvent.click(card.parentElement);
  expect(changelogWindow()).toBeNull();
  expect(termsDialog()).toBeInTheDocument();
});

test('the links inside the announcement open in a new tab; it stays open, and nothing is recorded', async () => {
  await changelogFirst();
  [
    ['vision', '/vision?from=changelog#find-your-people'],
    ['prices', '/pricing?from=changelog'],
    ['clipper', 'https://chromewebstore.google.com/detail/x'],
  ].forEach(([name, href]) => {
    const link = screen.getByRole('link', { name });
    expect(link).toHaveAttribute('href', href);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    fireEvent.click(link);
  });
  expect(mockPost).not.toHaveBeenCalled();
  expect(changelogWindow()).toBeInTheDocument();
  expect(screen.getByText('log-page')).toBeInTheDocument();
  expect(termsDialog()).toBeNull();
});

describe('the new tab', () => {
  const openTab = (address) => {
    window.history.replaceState(null, '', address);
    takeChangelogMark();
    renderAt(window.location.pathname + window.location.search + window.location.hash);
  };
  afterEach(() => {
    window.history.replaceState(null, '', '/');
    takeChangelogMark();
  });

  test('/vision before the terms: the page alone; the page after it brings the terms, not the changelog', async () => {
    mockUser = member();
    openTab('/vision?from=changelog#find-your-people');
    await act(async () => {});
    expect(screen.getByText(/vision-page/)).toBeInTheDocument();
    expect(screen.queryByTestId('before-terms-cover')).toBeNull();
    expect(changelogWindow()).toBeNull();
    expect(termsDialog()).toBeNull();
    // Search stays closed until the terms are accepted.
    fireEvent.keyDown(window, { key: 'k', metaKey: true });
    expect(screen.queryByText('search-window')).toBeNull();

    fireEvent.click(screen.getByRole('link', { name: 'to the log' }));
    expect(termsDialog()).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'I Agree' }));
    });
    expect(termsDialog()).toBeNull();
    expect(changelogWindow()).toBeNull();
    expect(updatesCalls()).toHaveLength(0);
    fireEvent.keyDown(window, { key: 'k', metaKey: true });
    expect(screen.getByText('search-window')).toBeInTheDocument();
  });

  test('/pricing before the terms: the page alone', async () => {
    mockUser = member();
    openTab('/pricing?from=changelog');
    await act(async () => {});
    expect(screen.getByText('pricing-page')).toBeInTheDocument();
    expect(changelogWindow()).toBeNull();
    expect(termsDialog()).toBeNull();
    expect(updatesCalls()).toHaveLength(0);
  });

  test('terms current: the page without the window over it', async () => {
    mockUser = member({ terms_up_to_date: true });
    openTab('/vision?from=changelog');
    await act(async () => {});
    expect(screen.getByText(/vision-page/)).toBeInTheDocument();
    expect(changelogWindow()).toBeNull();
    expect(updatesCalls()).toHaveLength(0);
  });
});

test('/vision opened any other way before the terms: the page; the changelog and the terms on the next one', async () => {
  mockUser = member();
  renderAt('/vision');
  await act(async () => {});
  expect(screen.getByText(/vision-page/)).toBeInTheDocument();
  expect(screen.queryByTestId('before-terms-cover')).toBeNull();
  expect(changelogWindow()).toBeNull();
  expect(termsDialog()).toBeNull();
  fireEvent.click(screen.getByRole('link', { name: 'to the log' }));
  expect(changelogWindow()).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Later' }));
  expect(termsDialog()).toBeInTheDocument();
});

test('not let in, at /vision: the subscribe page there keeps the terms over it', async () => {
  mockUser = member({ payments_enabled: true, subscription: { state: 'none', ai_replies: false } });
  renderAt('/vision');
  await act(async () => {});
  expect(screen.queryByText(/vision-page/)).toBeNull();
  expect(termsDialog()).toBeInTheDocument();
});

test('after the terms: the usual window, without the section already shown', async () => {
  await changelogFirst();
  fireEvent.click(screen.getByRole('button', { name: 'Later' }));
  // The server still lists the skipped section.
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'I Agree' }));
  });
  expect(termsDialog()).toBeNull();
  expect(updatesCalls()).toHaveLength(2);
  await waitFor(() => expect(screen.getByText('Profile updated')).toBeInTheDocument());
  expect(screen.getByText('A question for you')).toBeInTheDocument();
  expect(screen.queryByText('Loore enters its Beta')).toBeNull();
});

test('no changelog unread: the terms first, as before', async () => {
  mockUpdates = { ...UNREAD, changelog: [] };
  mockUser = member();
  renderAt('/log');
  await waitFor(() => expect(termsDialog()).toBeInTheDocument());
  expect(changelogWindow()).toBeNull();
  expect(screen.queryByTestId('before-terms-cover')).toBeNull();
});

test('the ask takes longer than 10 seconds: the terms, without the changelog', async () => {
  jest.useFakeTimers();
  try {
    let answer;
    mockGet.mockImplementation((url) => (url === '/updates'
      ? new Promise((resolve) => { answer = resolve; })
      : new Promise(() => {})));
    mockUser = member();
    renderAt('/log');
    expect(screen.getByTestId('before-terms-cover')).toBeInTheDocument();
    act(() => { jest.advanceTimersByTime(BEFORE_TERMS_TIMEOUT_MS); });
    expect(screen.queryByTestId('before-terms-cover')).toBeNull();
    expect(termsDialog()).toBeInTheDocument();
    // A late answer does not put the changelog over the terms.
    await act(async () => { answer({ data: UNREAD }); });
    expect(changelogWindow()).toBeNull();
    expect(termsDialog()).toBeInTheDocument();
  } finally {
    jest.useRealTimers();
  }
});

test('the ask fails: the terms', async () => {
  mockGet.mockImplementation((url) => (url === '/updates'
    ? Promise.reject(new Error('offline'))
    : new Promise(() => {})));
  mockUser = member();
  renderAt('/log');
  await waitFor(() => expect(termsDialog()).toBeInTheDocument());
  expect(changelogWindow()).toBeNull();
});

test('a session that starts on /welcome: the terms first, no changelog', async () => {
  mockUser = member();
  renderAt('/welcome');
  await waitFor(() => expect(termsDialog()).toBeInTheDocument());
  await act(async () => {});
  expect(updatesCalls()).toHaveLength(0);
  expect(changelogWindow()).toBeNull();
});

test('not approved: the terms first, no ask', async () => {
  mockUser = member({ approved: false });
  renderAt('/beta-thank-you');
  expect(termsDialog()).toBeInTheDocument();
  await act(async () => {});
  expect(updatesCalls()).toHaveLength(0);
});

test('not let in (payments on, no subscription): the terms first, no ask', async () => {
  mockUser = member({ payments_enabled: true, subscription: { state: 'none', ai_replies: false } });
  renderAt('/log');
  expect(termsDialog()).toBeInTheDocument();
  await act(async () => {});
  expect(updatesCalls()).toHaveLength(0);
});

test('terms current: the usual window with everything unread', async () => {
  mockUpdates = { ...UNREAD, changelog: [] };
  mockUser = member({ terms_up_to_date: true });
  renderAt('/log');
  expect(screen.queryByTestId('before-terms-cover')).toBeNull();
  await waitFor(() => expect(screen.getByText('Profile updated')).toBeInTheDocument());
  expect(termsDialog()).toBeNull();
});

test('nothing unread at all: terms, then no window after them', async () => {
  mockUpdates = NOTHING;
  mockUser = member();
  renderAt('/log');
  await waitFor(() => expect(termsDialog()).toBeInTheDocument());
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'I Agree' }));
  });
  expect(changelogWindow()).toBeNull();
  expect(screen.getByText('log-page')).toBeInTheDocument();
});
