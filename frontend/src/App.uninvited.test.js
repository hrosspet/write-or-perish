// A person who signed up uninvited (Peter, 2026-12-11: "uninvited users
// should get the decision to start free period right after they sign up").
// Before the start, every page outside Account's and the about pages shows
// the same dialog as for an invited person, in words without a letter or a
// first reflection, and "Not now" goes to Account. After "Start" they land
// on the usual Home page (Peter, 2026-12-22), whose heading is the first
// sentence of the question Loore prepares for everyone; its Voice and Text
// open the thread that holds the question until they have written something.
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
      // The who-am-I read again: the user the server answers now.
      reloadUser: () => {
        mockCalls.push(['GET', '/dashboard']);
        if (mockReloaded) setUser(mockReloaded);
        return Promise.resolve();
      },
    }),
  };
});
// The user the server answers when the app reads it again.
let mockReloaded = null;
jest.mock('./contexts/ThemeContext', () => ({
  useTheme: () => ({ theme: 'dark', toggleTheme: () => {} }),
}));
const mockWarmup = jest.fn();
jest.mock('./contexts/AudioContext', () => ({
  AudioProvider: ({ children }) => children,
  useAudio: () => ({ warmup: mockWarmup }),
}));
jest.mock('./hooks/useSessionUpdates', () => ({
  ...jest.requireActual('./hooks/useSessionUpdates'),
  useSessionUpdates: () => [null, () => {}],
}));
jest.mock('./hooks/useBothProvidersQuestion', () => ({
  useBothProvidersQuestion: () => [false, () => {}],
}));
jest.mock('./hooks/useNodePrefetch', () => () => ({ pending: null, openNode: () => {}, cancel: () => {} }));
const mockCalls = [];
const mockAnswers = {};
jest.mock('./api', () => ({
  __esModule: true,
  default: {
    get: (path) => {
      mockCalls.push(['GET', path]);
      if (mockAnswers[`GET ${path}`]) return mockAnswers[`GET ${path}`]();
      return new Promise(() => {});
    },
    post: (path, body) => {
      mockCalls.push(['POST', path, body]);
      if (mockAnswers[`POST ${path}`]) return mockAnswers[`POST ${path}`]();
      return new Promise(() => {});
    },
  },
}));
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/NodeDetailWrapper', () => () => <div>thread-page</div>);
jest.mock('./components/Log', () => () => <div>log-page</div>);
jest.mock('./pages/VoicePage', () => () => <div>voice-page</div>);
jest.mock('./pages/SubscribePage', () => () => <div>subscribe-page</div>);
jest.mock('./pages/AccountPage', () => () => <div>full-account-page</div>);
jest.mock('./pages/ClipperConnectPage', () => () => <div>clipper-connect-page</div>);
jest.mock('./components/TermsModal', () => ({ onAccepted }) => (
  <button type="button" onClick={onAccepted}>accept-terms</button>
));
jest.mock('./components/NavBar', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/UpdatesModal', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);

import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import App from './App';
import { notLetIn } from './utils/subscription';

const QUESTION = 'What brought you here, at this point in your life? Take a '
  + 'moment to look back at the choices you made, and at the lucky and '
  + 'unlucky events without which you would not be here now.';
const LEAD = 'What brought you here, at this point in your life?';
const AUDIO = '/api/free-period/question.mp3?v=k';
const NOT_STARTED = {
  state: 'not_started', days: 14, started_at: null, ends_at: null,
  ending_soon: false, price: { cents: 3000, currency: 'usd' },
  source: 'signup',
  question: { text: QUESTION, lead: LEAD, audio: AUDIO, node_id: null, pending: false },
  paths: { letter: null, start: null, reflection: null },
};
const RUNNING = {
  ...NOT_STARTED, state: 'running', paths: undefined,
  started_at: '2026-12-11T10:00:00Z', ends_at: '2026-12-25T10:00:00Z',
  question: { ...NOT_STARTED.question, pending: true },
};
const ANSWERED = {
  ...RUNNING, question: { ...RUNNING.question, pending: false, node_id: 12 },
};
const SKIPPED = { ...RUNNING, question: { ...RUNNING.question, pending: false } };
const sam = (fp = NOT_STARTED) => ({
  id: 7, username: 'sam', approved: true, terms_up_to_date: true,
  voice_mode_enabled: true, has_own_entries: false,
  payments_enabled: true,
  subscription: fp.state === 'running'
    ? { state: 'set_by_hand', ai_replies: true }
    : { state: 'none', ai_replies: false },
  cohort: null, free_period: fp,
});

function Where() {
  const loc = useLocation();
  return <div data-testid="where">{loc.pathname + loc.search}</div>;
}

const renderAt = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <App />
    <Where />
  </MemoryRouter>,
);
const where = () => screen.getByTestId('where').textContent;
const dialog = () => screen.queryByRole('dialog', { name: 'Start your 14 free days' });
const heading = () => screen.getByRole('heading', { level: 1 }).textContent;
const card = (name) => screen.getByRole('heading', { name });
const opened = (fp) => () => Promise.resolve({ data: {
  created: true, reflection_node_id: 11, question_node_id: 12,
  open: { text: '/node/12', voice: '/voice?resume=12&parent=12' }, free_period: fp,
} });

beforeEach(() => {
  window.IntersectionObserver = class {
    observe() {}

    unobserve() {}
  };
  mockCalls.length = 0;
  mockWarmup.mockClear();
  mockReloaded = null;
  Object.keys(mockAnswers).forEach((k) => delete mockAnswers[k]);
  window.sessionStorage.clear();
  window.localStorage.clear();
});

test('not sent to the subscribe page', () => {
  expect(notLetIn(sam())).toBe(false);
});

test('a new account: the terms, then the dialog, not the card trial', () => {
  // The first who-am-I: the terms not accepted, so the server has offered
  // nothing yet (no free_period): the subscribe page under the terms.
  mockUser = { ...sam(), terms_up_to_date: false };
  delete mockUser.free_period;
  renderAt('/');
  expect(screen.getByText('accept-terms')).toBeInTheDocument();
  expect(screen.getByText('subscribe-page')).toBeInTheDocument();
  // Accepted: the user is read again, and the server now offers the period.
  mockReloaded = sam();
  fireEvent.click(screen.getByText('accept-terms'));
  expect(mockCalls).toContainEqual(['GET', '/dashboard']);
  expect(screen.queryByText('subscribe-page')).toBeNull();
  expect(screen.queryByText('accept-terms')).toBeNull();
  expect(dialog()).toBeInTheDocument();
  expect(dialog()).toHaveTextContent('Your account is ready. Loore opens when you start your free period');
});

test('before the start, every page shows the dialog, with no letter and no first reflection', () => {
  for (const path of ['/', '/log', '/welcome', '/first-reflection']) {
    mockUser = sam();
    const { unmount } = renderAt(path);
    expect(where()).toBe(path);
    expect(dialog()).toBeInTheDocument();
    expect(dialog()).toHaveTextContent('Your account is ready. Loore opens when you start your free period');
    expect(dialog()).not.toHaveTextContent('letter');
    expect(dialog()).not.toHaveTextContent('first reflection');
    expect(screen.queryByTestId('first-question')).toBeNull();
    unmount();
  }
});

test('Not now goes to Account, which names no letter', () => {
  mockUser = sam();
  renderAt('/log');
  // One sentence for every "Not now" that leads to Account (train 4's).
  expect(dialog()).toHaveTextContent(
    '"Not now" takes you to your Account page. Loore asks again the next time you open another part.');
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  expect(where()).toBe('/account');
  expect(screen.getByText(/Your 14 free days have not started. Loore opens when you start them./))
    .toBeInTheDocument();
});

const starts = () => {
  mockAnswers['POST /free-period/start'] = () => Promise.resolve({ data: {
    free_period: RUNNING, started: true } });
};

test.each(['/log', '/account'])('after Start on %s, the person lands on the usual Home, which asks the first sentence', async (path) => {
  mockUser = sam();
  starts();
  // The account is empty: its notice waits for the next visit to Home.
  const started = { ...sam(RUNNING), empty_account_notice: true };
  mockAnswers['GET /dashboard'] = () => Promise.resolve({ data: { user: started } });
  renderAt(path);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /Start/ }));
  });
  expect(mockCalls).toContainEqual(['POST', '/free-period/start', {}]);
  expect(where()).toBe('/');
  expect(heading()).toBe(LEAD);
  expect(card('Voice')).toBeInTheDocument();
  expect(card('Text')).toBeInTheDocument();
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('after Start, the question about the tweets comes before Home', async () => {
  mockUser = sam();
  starts();
  mockAnswers['GET /dashboard'] = () => Promise.resolve({ data: { user: {
    ...sam(RUNNING), prefill_offer: { state: 'ask', kind: 'tweets' } } } });
  renderAt('/log');
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /Start/ }));
  });
  expect(where()).toBe('/first-reflection');
  expect(screen.getByRole('button', { name: 'Yes, fill my account' })).toBeInTheDocument();
});

test('until that question is answered every page leads to it; Account stays open', () => {
  const asked = { ...sam(RUNNING), prefill_offer: { state: 'ask', kind: 'tweets' } };
  for (const path of ['/', '/log', '/node/5']) {
    mockUser = asked;
    const { unmount } = renderAt(path);
    expect(where()).toBe('/first-reflection');
    unmount();
  }
  mockUser = asked;
  renderAt('/account');
  expect(where()).toBe('/account');
});

test('a Yes to the tweets on Account, after something was written, holds nobody up', () => {
  mockUser = { ...sam(RUNNING), has_own_entries: true, prefill_consent: 'yes',
    starting_point: { status: 'preparing', kind: 'tweets' } };
  renderAt('/log');
  expect(where()).toBe('/log');
});

test('with nothing to ask before Home, every page is open', () => {
  for (const [path, text] of [['/log', 'log-page'], ['/node/5', 'thread-page']]) {
    mockUser = sam(RUNNING);
    const { unmount } = renderAt(path);
    expect(where()).toBe(path);
    expect(screen.getByText(text)).toBeInTheDocument();
    unmount();
  }
});

test.each([
  ['Text', 'text', '/node/12'],
  ['Voice', 'voice', '/voice?resume=12&parent=12'],
])('%s on Home opens the thread that holds the question', async (name, mode, address) => {
  mockUser = sam(RUNNING);
  mockAnswers['POST /free-period/reflection'] = opened(ANSWERED);
  renderAt('/');
  await act(async () => { fireEvent.click(card(name)); });
  expect(mockCalls).toContainEqual(['POST', '/free-period/reflection', { mode }]);
  expect(where()).toBe(address);
  expect(mockUser.free_period.question.pending).toBe(false);
  // Safari plays the question by itself only when the click unlocked sound.
  expect(mockWarmup).toHaveBeenCalledTimes(mode === 'voice' ? 1 : 0);
});

test('for a person who gleans, Reflect opens it in the chosen way, and Glean stays Glean', async () => {
  mockUser = { ...sam(RUNNING), glean_enabled: true };
  mockAnswers['POST /free-period/reflection'] = opened(ANSWERED);
  const { unmount } = renderAt('/');
  expect(heading()).toBe(LEAD);
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Reflect by voice' })); });
  expect(where()).toBe('/voice?resume=12&parent=12');
  unmount();
  mockCalls.length = 0;
  mockUser = { ...sam(RUNNING), glean_enabled: true };
  renderAt('/');
  fireEvent.click(screen.getByRole('button', { name: 'Glean by voice' }));
  expect(where()).toBe('/voice?glean=1');
  expect(mockCalls.filter((c) => c[0] === 'POST')).toEqual([]);
});

test('a refusal says why and stays on Home', async () => {
  mockUser = sam(RUNNING);
  mockAnswers['POST /free-period/reflection'] = () => Promise.reject({ response: {
    status: 403, data: {
      error: "Your account is set to No AI, so Loore can't hold this conversation.",
      code: 'ai_usage_none' } } });
  renderAt('/');
  await act(async () => { fireEvent.click(card('Text')); });
  expect(screen.getByRole('alert')).toHaveTextContent('set to No AI');
  expect(where()).toBe('/');
});

test('opened and left unanswered, Home opens the same thread; after an entry it is the everyday Home', async () => {
  mockUser = sam(ANSWERED);
  mockAnswers['POST /free-period/reflection'] = opened(ANSWERED);
  const { unmount } = renderAt('/');
  expect(heading()).toBe(LEAD);
  await act(async () => { fireEvent.click(card('Text')); });
  expect(where()).toBe('/node/12');
  unmount();
  mockCalls.length = 0;
  mockUser = { ...sam(ANSWERED), has_own_entries: true };
  renderAt('/');
  expect(heading()).toBe("What's on your mind?");
  fireEvent.click(card('Voice'));
  expect(where()).toBe('/voice');
  expect(mockCalls.filter((c) => c[0] === 'POST')).toEqual([]);
});

test('the old address of the question leads home', () => {
  for (const fp of [RUNNING, ANSWERED, SKIPPED]) {
    mockUser = sam(fp);
    const { unmount } = renderAt('/first-reflection');
    expect(where()).toBe('/');
    expect(heading()).toBe(LEAD);
    unmount();
  }
});
