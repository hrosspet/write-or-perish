// A person who signed up uninvited (Peter, 2026-12-11: "An uninvited
// person gets the prepared first question, then the same dialog, then 14
// days with no card"). Before their first reflection is opened, every page
// outside brings them to its page, which shows the server's question; its
// cards make the thread and open it. Once it is opened, a page outside
// shows the same dialog as for an invited person, in words without a
// letter, and "Not now" goes back to the first reflection.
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
jest.mock('./hooks/useNodePrefetch', () => () => ({ pending: null, openNode: () => {}, cancel: () => {} }));
const mockCalls = [];
let mockOpenAnswer = null;
jest.mock('./api', () => ({
  __esModule: true,
  default: {
    get: (path) => {
      mockCalls.push(['GET', path]);
      return new Promise(() => {});
    },
    post: (path, body) => {
      mockCalls.push(['POST', path, body]);
      if (path === '/free-period/reflection' && mockOpenAnswer) return mockOpenAnswer();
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
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import App from './App';
import { notLetIn } from './utils/subscription';

const QUESTION = 'What brought you here, at this point in your life? Take a '
  + 'moment to look back at the choices you made, and at the lucky and '
  + 'unlucky events without which you would not be here now.';
const NOT_OPENED = {
  state: 'not_started', days: 14, started_at: null, ends_at: null,
  ending_soon: false, price: { cents: 3000, currency: 'usd' },
  source: 'signup', question: { text: QUESTION, audio: null },
  paths: { letter: null, start: '/first-reflection', reflection: null },
};
const OPENED = {
  ...NOT_OPENED,
  paths: { letter: null, start: '/first-reflection', reflection: '/node/12' },
};
const sam = (fp = NOT_OPENED) => ({
  id: 7, username: 'sam', approved: true, terms_up_to_date: true,
  voice_mode_enabled: true, has_own_entries: false,
  payments_enabled: true, subscription: { state: 'none', ai_replies: false },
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

beforeEach(() => {
  mockCalls.length = 0;
  mockOpenAnswer = null;
  window.sessionStorage.clear();
  window.localStorage.clear();
});

test('not sent to the subscribe page', () => {
  expect(notLetIn(sam())).toBe(false);
});

test('before the first reflection is opened, every page leads to its question, not to the dialog', () => {
  for (const path of ['/', '/log', '/welcome']) {
    mockUser = sam();
    const { unmount } = renderAt(path);
    expect(where()).toBe('/first-reflection');
    expect(dialog()).toBeNull();
    expect(screen.getByTestId('first-question')).toHaveTextContent(QUESTION);
    expect(screen.queryByTestId('first-question-listen')).toBeNull();
    unmount();
  }
});

test('the question has a Listen button when its audio file is there', () => {
  mockUser = sam({ ...NOT_OPENED, question: { text: QUESTION, audio: '/api/free-period/question.mp3?v=k' } });
  renderAt('/first-reflection');
  expect(screen.getByTestId('first-question-listen')).toHaveTextContent('Listen to the question');
});

test('answering in text makes the thread and opens it', async () => {
  mockUser = sam();
  mockOpenAnswer = () => Promise.resolve({ data: {
    created: true, reflection_node_id: 11, question_node_id: 12,
    open: { text: '/node/12', voice: '/voice?parent=12' }, free_period: OPENED,
  } });
  renderAt('/first-reflection');
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Answer in text' }));
  });
  expect(mockCalls).toContainEqual(['POST', '/free-period/reflection', { mode: 'text' }]);
  expect(where()).toBe('/node/12');
  expect(screen.getByText('thread-page')).toBeInTheDocument();
  expect(mockUser.free_period.paths.reflection).toBe('/node/12');
});

test('answering by voice opens Voice at the record button under the question', async () => {
  mockUser = sam();
  mockOpenAnswer = () => Promise.resolve({ data: {
    created: true, reflection_node_id: 11, question_node_id: 12,
    open: { text: '/node/12', voice: '/voice?parent=12' }, free_period: OPENED,
  } });
  renderAt('/first-reflection');
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Answer by voice' }));
  });
  expect(where()).toBe('/voice?parent=12');
});

test('a refusal says why and stays on the page', async () => {
  mockUser = sam();
  mockOpenAnswer = () => Promise.reject({ response: { status: 403, data: {
    error: "Your account is set to No AI, so Loore can't hold this conversation.",
    code: 'ai_usage_none' } } });
  renderAt('/first-reflection');
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Answer in text' }));
  });
  expect(screen.getByRole('alert')).toHaveTextContent('set to No AI');
  expect(where()).toBe('/first-reflection');
});

test('once opened, a page outside shows the same dialog without a letter; Not now goes back', () => {
  mockUser = sam(OPENED);
  renderAt('/log');
  expect(dialog()).toBeInTheDocument();
  expect(dialog()).toHaveTextContent('Your first reflection is yours either way.');
  expect(dialog()).not.toHaveTextContent('letter');
  expect(dialog()).toHaveTextContent('"Not now" takes you back to your first reflection.');
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  expect(where()).toBe('/node/12');
});

test('an account set to No AI goes straight to the dialog, which says why', () => {
  mockUser = sam({
    ...NOT_OPENED, ai_off: true,
    paths: { letter: null, start: null, reflection: null },
  });
  renderAt('/log');
  expect(where()).toBe('/log');
  expect(dialog()).toBeInTheDocument();
  expect(dialog()).toHaveTextContent('Your account is set to No AI, so there is no first reflection');
  expect(dialog()).toHaveTextContent('"Not now" takes you to your account.');
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  expect(where()).toBe('/account');
  expect(screen.getByText(/Your 14 free days have not started. Loore opens when you start them./))
    .toBeInTheDocument();
});

test('the Account page names no letter', () => {
  mockUser = sam(OPENED);
  renderAt('/account');
  expect(screen.getByText(/Your 14 free days have not started. Your first reflection is open/))
    .toBeInTheDocument();
});

test('once the period runs, the first reflection page leads home', () => {
  mockUser = sam({ ...OPENED, state: 'running', paths: undefined,
    started_at: '2026-12-11T10:00:00Z', ends_at: '2026-12-25T10:00:00Z' });
  mockUser.subscription = { state: 'set_by_hand', ai_replies: true };
  renderAt('/first-reflection');
  expect(where()).toBe('/');
  expect(screen.getByText('home-page')).toBeInTheDocument();
});
