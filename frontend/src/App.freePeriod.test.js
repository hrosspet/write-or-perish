// The free period that starts per person (first letters, #849): App's
// routing for a person whose period has not started. A page outside the
// letter and the first reflection shows the dialog instead; "Not now" goes
// back to the first reflection; "Start" starts the period, reads the user
// again and shows the page they were going to. A call the server refuses
// with `free_period_not_started` opens the dialog where the person is. The
// Account page shows only what is open. Once the period runs, a quiet line
// says when it ends, from three days before.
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
// The node a page fetches before it opens (EndedReflectionRoute): the
// server's answer for it, 'ok' or 'refused' (402 no_subscription).
let mockNodeAnswer = null;
jest.mock('./hooks/useNodePrefetch', () => ({
  __esModule: true,
  default: () => ({ pending: null, openNode: () => {}, cancel: () => {} }),
  peekPrefetchedNode: () => null,
  prefetchNode: (id, onReady) => { onReady(); return () => {}; },
  takePrefetchedNode: () => (mockNodeAnswer === 'ok'
    ? Promise.resolve({ data: { id: 12 } })
    : Promise.reject({ response: { status: 402, data: { error: 'no_subscription' } } })),
}));
// The requests the dialog sends; every other request waits.
const mockCalls = [];
let mockStartAnswer = null;
let mockDashboardUser = null;
// The public prices (GET /api/pricing): an answer, or 404 (payments off).
let mockPricing = null;
jest.mock('./api', () => ({
  __esModule: true,
  default: {
    get: (path) => {
      mockCalls.push(['GET', path]);
      if (path === '/dashboard' && mockDashboardUser) {
        return Promise.resolve({ data: { user: mockDashboardUser } });
      }
      if (path === '/pricing' && mockPricing === 404) {
        return Promise.reject({ response: { status: 404, data: {} } });
      }
      if (path === '/pricing' && mockPricing) {
        return Promise.resolve({ data: mockPricing });
      }
      return new Promise(() => {});
    },
    post: (path) => {
      mockCalls.push(['POST', path]);
      if (path === '/free-period/start' && mockStartAnswer) return mockStartAnswer();
      return new Promise(() => {});
    },
  },
}));
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/NodeDetailWrapper', () => () => <div>thread-page</div>);
jest.mock('./components/Log', () => () => <div>log-page</div>);
jest.mock('./pages/HomePage', () => () => <div>home-page</div>);
jest.mock('./pages/VoicePage', () => () => <div>voice-page</div>);
jest.mock('./pages/SubscribePage', () => () => <div>subscribe-page</div>);
jest.mock('./pages/AccountPage', () => () => <div>full-account-page</div>);
jest.mock('./pages/ClipperConnectPage', () => () => <div>clipper-connect-page</div>);
jest.mock('./components/TermsModal', () => () => null);
jest.mock('./components/NavBar', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/UpdatesModal', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);

import React from 'react';
import { render, screen, fireEvent, act, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import App from './App';
import { FREE_PERIOD_EVENT, endDayText } from './utils/freePeriod';
import { notLetIn } from './utils/subscription';

const NOT_STARTED = {
  state: 'not_started', days: 14, started_at: null, ends_at: null,
  ending_soon: false, price: { cents: 3000, currency: 'usd' },
  paths: { letter: '/invitation/abc', reflection: '/node/12' },
};
const held = (fp = NOT_STARTED) => ({
  id: 5, username: 'mara', approved: true, terms_up_to_date: true,
  payments_enabled: true, subscription: { state: 'none', ai_replies: false },
  cohort: { role: 'invited', code: 'abc', profile_seen: true, profile_banner: false },
  free_period: fp,
});

function Where() {
  const loc = useLocation();
  return <div data-testid="where">{loc.pathname + loc.search}</div>;
}

// Moves inside the app, as a link would.
function Go() {
  const navigate = useNavigate();
  return (
    <>
      <button type="button" onClick={() => navigate('/node/99')}>go-99</button>
      <button type="button" onClick={() => navigate('/log')}>go-log</button>
    </>
  );
}

const renderAt = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <App />
    <Where />
    <Go />
  </MemoryRouter>,
);
const where = () => screen.getByTestId('where').textContent;
const dialog = () => screen.queryByRole('dialog', { name: 'Start your 14 free days' });

beforeEach(() => {
  mockCalls.length = 0;
  mockNodeAnswer = null;
  mockStartAnswer = null;
  mockDashboardUser = null;
  mockPricing = null;
  window.sessionStorage.clear();
  window.localStorage.clear();
});

test('a person whose period has not started is not sent to the subscribe page', () => {
  expect(notLetIn(held())).toBe(false);
  expect(notLetIn(held({ ...NOT_STARTED, state: 'ended' }))).toBe(true);
});

test('after the free days ended, the first reflection opens; anything else is the subscribe page', async () => {
  mockUser = held({ ...NOT_STARTED, state: 'ended', paths: undefined });
  expect(notLetIn(mockUser)).toBe(true);
  // The server lets the thread through (the first reflection's).
  mockNodeAnswer = 'ok';
  let view = renderAt('/node/12');
  expect(await screen.findByText('thread-page')).toBeInTheDocument();
  expect(screen.queryByText('subscribe-page')).toBeNull();
  view.unmount();
  // Any other node: refused with no_subscription.
  mockNodeAnswer = 'refused';
  view = renderAt('/node/99');
  expect(await screen.findByText('subscribe-page')).toBeInTheDocument();
  expect(screen.queryByText('thread-page')).toBeNull();
  view.unmount();
  // Every other page stays the subscribe page.
  renderAt('/log');
  expect(screen.getByText('subscribe-page')).toBeInTheDocument();
});

test('an account that never had a free period gets the subscribe page for a thread too', () => {
  mockUser = { ...held(null), free_period: null };
  mockNodeAnswer = 'ok';
  renderAt('/node/12');
  expect(screen.getByText('subscribe-page')).toBeInTheDocument();
});

test('a page outside: the dialog instead of the page; Not now goes back to the first reflection', () => {
  mockUser = held();
  renderAt('/log');
  expect(dialog()).toBeInTheDocument();
  expect(screen.queryByText('log-page')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  expect(where()).toBe('/node/12');
  expect(dialog()).toBeNull();
  expect(screen.getByText('thread-page')).toBeInTheDocument();
  // The next step outside asks again (D3).
  fireEvent.click(screen.getByRole('button', { name: 'go-log' }));
  expect(dialog()).toBeInTheDocument();
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(where()).toBe('/node/12');
});

test('before the reflection was opened, Not now goes to the letter', () => {
  mockUser = held({ ...NOT_STARTED, paths: { letter: '/invitation/abc', reflection: null } });
  renderAt('/profile');
  expect(dialog()).toHaveTextContent('"Not now" takes you back to your letter.');
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  expect(where()).toBe('/invitation/abc');
});

test('a call the server refuses opens the dialog where the person is; Not now goes back', () => {
  mockUser = held();
  renderAt('/node/12');
  expect(dialog()).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'go-99' }));
  expect(screen.getByText('thread-page')).toBeInTheDocument();
  act(() => {
    window.dispatchEvent(new CustomEvent(FREE_PERIOD_EVENT, { detail: { reason: null } }));
  });
  expect(dialog()).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  expect(where()).toBe('/node/12');
});

// The Beta walk of 2026-12-12: opened from the closed first reflection, the
// note said "takes you back to your letter" (the user read before the
// reflection was opened names no reflection), and Not now kept the person
// on the reflection. The note says what Not now does from where it opened.
test('opened by the closed first reflection, the note says Not now keeps you here, and it does', () => {
  mockUser = held({ ...NOT_STARTED, paths: { letter: '/invitation/abc', reflection: null } });
  renderAt('/node/12');
  act(() => {
    window.dispatchEvent(new CustomEvent(FREE_PERIOD_EVENT, {
      detail: { reason: 'first_reflection_limit' },
    }));
  });
  expect(dialog()).toHaveTextContent('"Not now" keeps you here.');
  expect(dialog()).not.toHaveTextContent('takes you back');
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  expect(where()).toBe('/node/12');
  expect(dialog()).toBeNull();
});

test('opened elsewhere after the reflection, the note names the reflection Not now goes back to', () => {
  mockUser = held({ ...NOT_STARTED, paths: { letter: '/invitation/abc', reflection: null } });
  renderAt('/node/12');
  fireEvent.click(screen.getByRole('button', { name: 'go-log' }));
  expect(dialog()).toHaveTextContent('"Not now" takes you back to your first reflection.');
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  expect(where()).toBe('/node/12');
});

test('Start starts the period, reads the user again and shows the page', async () => {
  mockUser = held();
  mockStartAnswer = () => Promise.resolve({ data: { started: true } });
  mockDashboardUser = { ...held({ ...NOT_STARTED, state: 'running', paths: undefined }),
    subscription: { state: 'set_by_hand', ai_replies: true } };
  renderAt('/log');
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Start the 14 days' }));
  });
  expect(mockCalls).toContainEqual(['POST', '/free-period/start']);
  expect(mockCalls).toContainEqual(['GET', '/dashboard']);
  expect(dialog()).toBeNull();
  expect(where()).toBe('/log');
  expect(screen.getByText('log-page')).toBeInTheDocument();
});

test('a failed start says so and keeps the dialog', async () => {
  mockUser = held();
  mockStartAnswer = () => Promise.reject({ response: { status: 500 } });
  renderAt('/log');
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Start the 14 days' }));
  });
  expect(dialog()).toBeInTheDocument();
  expect(screen.getByRole('alert')).toHaveTextContent("Couldn't start your free period.");
});

test('the Account page shows only what is open', () => {
  mockUser = held();
  renderAt('/account');
  expect(screen.queryByText('full-account-page')).toBeNull();
  expect(dialog()).toBeNull();
  expect(screen.getByText(/Your 14 free days have not started/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Sign out' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Download your data' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Delete my account' })).toBeInTheDocument();
});

test('one click on the Account page starts the days, with no dialog in between', async () => {
  mockUser = held();
  let answer;
  mockStartAnswer = () => new Promise((resolve) => { answer = resolve; });
  mockDashboardUser = { ...held({ ...NOT_STARTED, state: 'running', paths: undefined }),
    subscription: { state: 'set_by_hand', ai_replies: true } };
  renderAt('/account');
  // What the dialog would have said about the end and the money.
  expect(screen.getByText(
    `Started today, they end on ${endDayText(14)}. Nothing is charged unless you choose it then.`,
  )).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Start the 14 days' }));
  expect(dialog()).toBeNull();
  // A second click while it starts asks for nothing.
  const starting = screen.getByRole('button', { name: 'Starting…' });
  expect(starting).toBeDisabled();
  fireEvent.click(starting);
  await act(async () => { answer({ data: { started: true } }); });
  expect(mockCalls.filter((c) => c[1] === '/free-period/start')).toHaveLength(1);
  expect(dialog()).toBeNull();
  expect(where()).toBe('/account');
  expect(screen.getByText('full-account-page')).toBeInTheDocument();
});

test('a start that fails on the Account page says so there, and the message stays behind', async () => {
  mockUser = held();
  mockStartAnswer = () => Promise.reject({ response: { status: 500 } });
  renderAt('/account');
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Start the 14 days' }));
  });
  expect(dialog()).toBeNull();
  expect(screen.getByRole('alert')).toHaveTextContent("Couldn't start your free period.");
  expect(screen.getByRole('button', { name: 'Start the 14 days' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'go-log' }));
  expect(dialog()).toBeInTheDocument();
  expect(screen.queryByRole('alert')).toBeNull();
});

test('once the period runs, everything opens, and three days before its end a quiet line says when', () => {
  const ends = new Date(Date.now() + 2 * 86400000).toISOString();
  mockUser = held({ state: 'running', days: 14, started_at: '2026-12-01T10:00:00Z',
    ends_at: ends, ending_soon: true, price: null });
  mockUser.subscription = { state: 'set_by_hand', ai_replies: true };
  renderAt('/log');
  expect(dialog()).toBeNull();
  expect(screen.getByText('log-page')).toBeInTheDocument();
  const line = screen.getByRole('status');
  expect(line).toHaveTextContent(/^Your free period ends on [A-Z][a-z]+ \d{1,2}\./);
  expect(screen.getByRole('link', { name: 'Subscription' })).toHaveAttribute('href', '/account#subscription');
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  expect(screen.queryByRole('link', { name: 'Subscription' })).toBeNull();
});

test('no notice before the last three days', () => {
  mockUser = held({ state: 'running', days: 14, started_at: '2026-12-01T10:00:00Z',
    ends_at: '2026-12-15T10:00:00Z', ending_soon: false, price: null });
  mockUser.subscription = { state: 'set_by_hand', ai_replies: true };
  renderAt('/log');
  expect(screen.queryByRole('link', { name: 'Subscription' })).toBeNull();
});

test('before the start the public terms and privacy pages open; the clipper Connect page does not', () => {
  mockUser = held();
  for (const [path, heading] of [['/terms', 'Terms of Service'], ['/privacy', 'Privacy Policy']]) {
    const { unmount } = renderAt(path);
    expect(dialog()).toBeNull();
    expect(screen.getByRole('heading', { level: 1, name: heading })).toBeInTheDocument();
    unmount();
  }
  renderAt('/clipper/connect');
  expect(dialog()).toBeInTheDocument();
  expect(screen.queryByText('clipper-connect-page')).toBeNull();
});

const PRICES = {
  currency: 'usd',
  levels: [{ level: 'standard', amount_cents: 3000 }, { level: 'supporter', amount_cents: 9900 }],
  free_days: 14,
  contact_email: 'info@loore.org',
  letters: true,
  open_sign_up: false,
};

test('before the start the public prices open in their own page, without the dialog', async () => {
  mockUser = held();
  mockPricing = PRICES;
  renderAt('/pricing');
  expect(await screen.findByRole('heading', { level: 1, name: 'Pricing' })).toBeInTheDocument();
  expect(dialog()).toBeNull();
  expect(where()).toBe('/pricing');
  // Their own days, with no card: Standard's first item (A.222).
  expect(screen.getByTestId('pricing-free-days').textContent)
    .toBe('Your 14 free days need no card1');
});

test('an account not let in sees the prices there, not the subscribe page; so does someone signed out', async () => {
  mockPricing = PRICES;
  for (const user of [held({ ...NOT_STARTED, state: 'ended' }), null]) {
    mockUser = user;
    if (user) expect(notLetIn(user)).toBe(true);
    const { unmount } = renderAt('/pricing');
    expect(await screen.findByRole('heading', { level: 1, name: 'Pricing' })).toBeInTheDocument();
    expect(screen.queryByText('subscribe-page')).toBeNull();
    expect(where()).toBe('/pricing');
    unmount();
  }
});

test('with payments off /pricing is an unknown address: it goes to "/"', async () => {
  mockUser = held();
  mockPricing = 404;
  renderAt('/pricing');
  await waitFor(() => expect(where()).toBe('/'));
  expect(screen.queryByRole('heading', { name: 'Pricing' })).toBeNull();
  // "/" is outside the letter and the first reflection: the dialog, as
  // for any other unknown address.
  expect(dialog()).toBeInTheDocument();
});
