// A person without an invitation who signed in with X, right after Start
// (A.202; Peter, 2026-12-14): when Loore knows it has their public tweets,
// a step before Home first asks whether to fill the account with them. A
// Yes keeps the person on "Preparing your starting point…" until the
// material is in (or the server's wait limit passed), then Home follows
// (since 22 December the usual one, which asks the first question); "Not
// now" goes straight on to it. While Loore is still looking, a small
// progress state; when it found nothing, Home at once.
import React, { useState } from 'react';
import { render, screen, fireEvent, act, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';

let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockGet = jest.fn();
const mockPut = jest.fn();
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    put: (...args) => mockPut(...args),
    post: (...args) => mockPost(...args),
  },
}));

// eslint-disable-next-line import/first
import FirstReflectionPage, { LOOKING_POLL_MS } from './FirstReflectionPage';
// eslint-disable-next-line import/first
import { STARTING_POINT_POLL_MS } from '../components/StartingPointProgress';
// eslint-disable-next-line import/first
import { afterWaitLine } from '../utils/tweetSeed';

const QUESTION = 'What brought you here, at this point in your life?';
const RUNNING = {
  state: 'running', days: 14, source: 'signup',
  started_at: '2026-12-14T10:00:00Z', ends_at: '2026-12-28T10:00:00Z',
  question: { text: QUESTION, audio: null, node_id: null, pending: true },
};
const BUNDLE = { state: 'ask', kind: 'bundle', profile: true, intentions: true };
const TWEETS = { state: 'ask', kind: 'tweets', profile: false, intentions: false };
const sam = (over = {}) => ({
  id: 7, username: 'sam', approved: true, twitter_login: true,
  twitter_handle: 'sam', voice_mode_enabled: true, prefill_consent: null,
  prefilled_handle: null, free_period: RUNNING, starting_point: null,
  prefill_offer: null, ...over,
});

// Home, with what it says after the wait (HomePage's own line).
function Home() {
  const { state } = useLocation();
  return (
    <div data-testid="home">
      {JSON.stringify(state)}
      <p data-testid="home-after-wait">{afterWaitLine(mockUserCtx.user)}</p>
    </div>
  );
}

// The user's holder: its routes are made in its own render, so a new user
// renders the page again (as the app's context does).
function Harness({ initial }) {
  const [user, setUser] = useState(initial);
  mockUserCtx = { user, setUser };
  return (
    <Routes>
      <Route path="/first-reflection" element={<FirstReflectionPage />} />
      <Route path="/" element={<Home />} />
    </Routes>
  );
}

const renderPage = (user) => render(
  <MemoryRouter initialEntries={['/first-reflection']}>
    <Harness initial={user} />
  </MemoryRouter>,
);

const home = () => screen.queryByTestId('home');
const BODY_FULL = 'Loore can start from them. Your tweets come into your account as private entries that no other user can read, together with a profile and a list of intentions Loore has drafted from them. Should Loore fill your account with them?';
const BODY_TWEETS = 'Loore can start from them. Your tweets come into your account as private entries that no other user can read, and Loore drafts your profile from them. Should Loore fill your account with them?';

beforeEach(() => {
  mockGet.mockReset();
  mockPut.mockReset();
  mockPost.mockReset();
  jest.useRealTimers();
});

test('the question about the tweets comes before Home', () => {
  renderPage(sam({ prefill_offer: BUNDLE }));
  expect(screen.getByRole('heading', { name: 'Your public tweets are in the Community Archive' }))
    .toBeInTheDocument();
  expect(screen.getByText(BODY_FULL)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Yes, fill my account' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Not now' })).toBeInTheDocument();
  expect(home()).toBeNull();
  // No label above it on this page.
  expect(screen.queryByText('While you wait')).toBeNull();
});

test('Not now goes straight on to Home', async () => {
  mockPut.mockResolvedValue({ data: { user: sam({ prefill_consent: 'no' }) } });
  renderPage(sam({ prefill_offer: TWEETS }));
  expect(screen.getByText(BODY_TWEETS)).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  });
  expect(mockPut).toHaveBeenCalledWith('/dashboard/user', { prefill_consent: 'no' });
  expect(home()).toHaveTextContent('{"afterStart":true}');
  expect(screen.queryByText(/Preparing your starting point/)).toBeNull();
});

test('a Yes waits until the tweets are in, then Home says the profile comes later', async () => {
  jest.useFakeTimers();
  mockPut.mockResolvedValue({ data: { user: sam({
    prefill_consent: 'yes', starting_point: { status: 'preparing', kind: 'tweets' },
  }) } });
  const ready = { status: 'ready', kind: 'tweets', profile_later: true, waited_out: false };
  mockGet.mockImplementation((url) => Promise.resolve(url === '/dashboard/starting-point'
    ? { data: { starting_point: ready, approved: true } }
    : { data: { user: sam({ prefill_consent: 'yes', starting_point: ready }) } }));
  renderPage(sam({ prefill_offer: TWEETS }));
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Yes, fill my account' }));
  });
  expect(screen.getByText('Preparing your starting point…')).toBeInTheDocument();
  expect(screen.getByText('Your public tweets are on their way into your Loore. This can take a few minutes.'))
    .toBeInTheDocument();
  expect(home()).toBeNull();
  await act(async () => { jest.advanceTimersByTime(STARTING_POINT_POLL_MS); });
  jest.useRealTimers();
  await waitFor(() => expect(home()).toHaveTextContent('{"afterStart":true}'));
  expect(screen.getByTestId('home-after-wait')).toHaveTextContent(
    'Your profile is being drafted from your tweets. It will be ready later today.');
});

test('a bundle that is in leaves nothing to say on Home', async () => {
  jest.useFakeTimers();
  const ready = { status: 'ready', kind: 'bundle', profile_later: false, waited_out: false };
  mockGet.mockImplementation((url) => Promise.resolve(url === '/dashboard/starting-point'
    ? { data: { starting_point: ready, approved: true } }
    : { data: { user: sam({ prefill_consent: 'yes', starting_point: ready }) } }));
  renderPage(sam({ prefill_consent: 'yes', starting_point: { status: 'checking', kind: 'bundle' } }));
  expect(screen.getByText('Preparing your starting point…')).toBeInTheDocument();
  await act(async () => { jest.advanceTimersByTime(STARTING_POINT_POLL_MS); });
  jest.useRealTimers();
  await waitFor(() => expect(home()).toHaveTextContent('{"afterStart":true}'));
  expect(screen.getByTestId('home-after-wait')).toBeEmptyDOMElement();
});

test('past the wait limit the person goes on, and is told it is still being prepared', () => {
  renderPage(sam({ prefill_consent: 'yes',
                   starting_point: { status: 'preparing', kind: 'bundle', waited_out: true } }));
  expect(home()).toHaveTextContent('{"afterStart":true}');
  expect(screen.getByTestId('home-after-wait')).toHaveTextContent(
    'Your starting point is still being prepared. It will appear when it is ready.');
});

test('while Loore looks, a small progress state; then Home', async () => {
  jest.useFakeTimers();
  mockGet.mockResolvedValue({ data: { user: sam({ prefill_offer: null }) } });
  renderPage(sam({ prefill_offer: { state: 'checking' } }));
  expect(screen.getByTestId('prefill-looking')).toHaveTextContent('Looking for your public tweets…');
  expect(home()).toBeNull();
  await act(async () => { jest.advanceTimersByTime(LOOKING_POLL_MS); });
  jest.useRealTimers();
  expect(mockGet).toHaveBeenCalledWith('/dashboard', { params: { profile: 0 } });
  await waitFor(() => expect(home()).toHaveTextContent('{"afterStart":true}'));
});

test('nothing found: Home at once, nothing asked', () => {
  renderPage(sam());
  expect(home()).toHaveTextContent('{"afterStart":true}');
  expect(screen.queryByText('Your public tweets are in the Community Archive')).toBeNull();
});

test('a check that has not answered within the limit lets the person on', () => {
  renderPage(sam({ prefill_consent: 'yes',
                   starting_point: { status: 'checking', kind: null, waited_out: true } }));
  expect(home()).toHaveTextContent('{"afterStart":true}');
  expect(screen.getByTestId('home-after-wait')).toHaveTextContent(
    'Your starting point is still being prepared. It will appear when it is ready.');
});

test('a Yes that found nothing says so on Home', () => {
  renderPage(sam({ prefill_consent: 'yes', prefill_refused: 'nothing_found' }));
  expect(home()).toHaveTextContent('{"afterStart":true}');
  expect(screen.getByTestId('home-after-wait')).toHaveTextContent(
    'Loore did not find your tweets in the Community Archive. To bring them in, upload your X archive on the Import page.');
});
