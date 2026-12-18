// The Chrome clipper's Connect step (A.175): the page offers its button
// only when the extension's script has put a challenge on it, says what
// connecting does by the account's settings, and gives the one-time code
// only to its own window.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args) },
}));
let mockFramed = false;
jest.mock('../utils/clipperConnect', () => ({
  ...jest.requireActual('../utils/clipperConnect'),
  framed: () => mockFramed,
}));

import React from 'react';
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import ClipperConnectPage from './ClipperConnectPage';
import {
  CHALLENGE_ATTRIBUTE, WAIT_FOR_ANSWER_MS, WAIT_FOR_EXTENSION_MS, tokenNameFor,
} from '../utils/clipperConnect';

const CHALLENGE = 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM';
const CODE = 'c'.repeat(43);
const ORIGIN = window.location.origin;

const baseUser = {
  username: 'ana', approved: true, default_ai_usage: 'chat',
  external_content_enabled: false, search_kept_to_provider: null,
};

let posted;
beforeEach(() => {
  mockFramed = false;
  mockPost.mockReset();
  posted = [];
  jest.spyOn(window, 'postMessage').mockImplementation((data, origin) => posted.push({ data, origin }));
  document.documentElement.removeAttribute(CHALLENGE_ATTRIBUTE);
});
afterEach(() => {
  window.postMessage.mockRestore();
  jest.useRealTimers();
});

const renderPage = (user, { path = '/clipper/connect', challenge = CHALLENGE } = {}) => {
  if (challenge) document.documentElement.setAttribute(CHALLENGE_ATTRIBUTE, challenge);
  mockUserCtx = { user: user && { ...baseUser, ...user }, loading: false, setUser: jest.fn() };
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/clipper/connect" element={<ClipperConnectPage />} />
        <Route path="/login" element={<div>login page</div>} />
        <Route path="/beta-thank-you" element={<div>waiting page</div>} />
        <Route path="/" element={<div>home page</div>} />
      </Routes>
    </MemoryRouter>,
  );
};

const fromExtension = (data, { origin = ORIGIN, source = window } = {}) => act(() => {
  window.dispatchEvent(new MessageEvent('message', { data, origin, source }));
});

test('signed out: asks to sign in and comes back here', () => {
  renderPage(null);
  const link = screen.getByText('Sign in');
  expect(link.getAttribute('href')).toBe('/login?returnUrl=%2Fclipper%2Fconnect');
  expect(screen.queryByRole('button', { name: /connect/i })).toBeNull();
});

test('an account not let in yet goes to the waiting page', () => {
  renderPage({ approved: false });
  expect(screen.getByText('waiting page')).toBeInTheDocument();
});

test('without the extension\'s challenge there is nothing to press', () => {
  jest.useFakeTimers();
  renderPage({}, { challenge: null });
  expect(screen.getByText('Waiting for the Loore Clipper…')).toBeInTheDocument();
  act(() => { jest.advanceTimersByTime(WAIT_FOR_EXTENSION_MS); });
  expect(screen.getByText(/Start from the extension/)).toBeInTheDocument();
  expect(screen.queryByRole('button')).toBeNull();
});

test('a challenge in the address is not read', () => {
  renderPage({}, { path: `/clipper/connect?challenge=${CHALLENGE}`, challenge: null });
  expect(screen.queryByRole('button')).toBeNull();
});

test('a malformed challenge on the page is not used', () => {
  renderPage({}, { challenge: 'not-a-challenge' });
  expect(screen.queryByRole('button')).toBeNull();
});

test('the challenge set after the page shows brings the button', async () => {
  renderPage({ external_content_enabled: true }, { challenge: null });
  expect(screen.queryByRole('button', { name: 'Connect' })).toBeNull();
  act(() => { document.documentElement.setAttribute(CHALLENGE_ATTRIBUTE, CHALLENGE); });
  expect(await screen.findByRole('button', { name: 'Connect' })).toBeInTheDocument();
});

test('inside a frame: no button, only a link to open the page itself', () => {
  mockFramed = true;
  renderPage({});
  expect(screen.queryByRole('button')).toBeNull();
  expect(screen.getByText('Open this page in its own tab')).toBeInTheDocument();
});

test('names the account and the token, and says to close the page if not expected', () => {
  renderPage({});
  expect(screen.getByText('ana')).toBeInTheDocument();
  expect(screen.getByText(new RegExp(`listed on the References page as “${tokenNameFor()}”`))).toBeInTheDocument();
  expect(screen.getByText(/It cannot read your entries or your saved pages/)).toBeInTheDocument();
  expect(screen.getByText(/If you did not just press Connect to Loore in the extension, close this page/))
    .toBeInTheDocument();
});

test('says in plain words that the AI provider reads saved pages', () => {
  renderPage({});
  expect(screen.getByText(/your AI provider reads the start of each saved page every night/)).toBeInTheDocument();
  expect(screen.getByText(/reads in full the pages it finds and quotes in a conversation/)).toBeInTheDocument();
  expect(screen.getByText(/OpenAI's embedding model indexes their text/)).toBeInTheDocument();
});

test('Default AI usage None: says that no AI reads them while it stays None', () => {
  renderPage({ default_ai_usage: 'none' });
  expect(screen.getByText(/Your Default AI usage is None, so no AI reads them while it stays None/))
    .toBeInTheDocument();
  expect(screen.queryByText(/Loore's AI reads them:/)).toBeNull();
  // The switch is the same switch: connecting still turns it on.
  expect(screen.getByRole('button', { name: 'Turn on External references and connect' })).toBeInTheDocument();
});

test('an account kept to one provider: no OpenAI indexing is promised', () => {
  renderPage({ search_kept_to_provider: 'anthropic' });
  expect(screen.getByText(/Search by meaning is off for this account, so OpenAI does not index them/))
    .toBeInTheDocument();
  expect(screen.queryByText(/OpenAI's embedding model indexes/)).toBeNull();
});

test('External references off: the button says it turns them on, and the press does', async () => {
  mockPost.mockResolvedValue({ data: { code: CODE } });
  renderPage({});
  expect(screen.getByText(/Connecting also turns on External references/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Turn on External references and connect' }));
  await waitFor(() => expect(posted).toHaveLength(1));
  expect(mockPost).toHaveBeenCalledWith('/external/clipper/connect',
    { challenge: CHALLENGE, turn_on_external_references: true });
  expect(mockUserCtx.setUser).toHaveBeenCalled();
  // The code goes to this window only, for this challenge.
  expect(posted[0]).toEqual({ data: { type: 'loore-clipper-code', code: CODE, challenge: CHALLENGE }, origin: ORIGIN });
  expect(screen.getByRole('button', { name: 'Connecting…' })).toBeDisabled();

  fromExtension({ type: 'loore-clipper-result', challenge: CHALLENGE, ok: true, username: 'ana' });
  expect(await screen.findByText('The Loore Clipper is connected')).toBeInTheDocument();
  expect(screen.getByText(/It now saves to your account \(ana\)/)).toBeInTheDocument();
});

test('External references on: a plain Connect that turns nothing on', async () => {
  mockPost.mockResolvedValue({ data: { code: CODE } });
  renderPage({ external_content_enabled: true });
  expect(screen.queryByText(/Connecting also turns on External references/)).toBeNull();
  // It saves only while the switch is on: the page says so.
  expect(screen.getByText(/save the pages you choose to your references while External references are on/))
    .toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }));
  await waitFor(() => expect(mockPost).toHaveBeenCalledWith('/external/clipper/connect',
    { challenge: CHALLENGE, turn_on_external_references: false }));
  expect(mockUserCtx.setUser).not.toHaveBeenCalled();
});

test('answers from frames, other origins or for another challenge are ignored', async () => {
  mockPost.mockResolvedValue({ data: { code: CODE } });
  renderPage({ external_content_enabled: true });
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }));
  await waitFor(() => expect(posted).toHaveLength(1));
  const ok = { type: 'loore-clipper-result', challenge: CHALLENGE, ok: true, username: 'ana' };
  fromExtension(ok, { origin: 'https://evil.example' });
  fromExtension(ok, { source: null });
  fromExtension({ ...ok, challenge: 'x'.repeat(43) });
  fromExtension({ ...ok, type: 'other' });
  expect(screen.queryByText('The Loore Clipper is connected')).toBeNull();
});

test('the extension\'s failure is shown and the button works again', async () => {
  mockPost.mockResolvedValue({ data: { code: CODE } });
  renderPage({ external_content_enabled: true });
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }));
  await waitFor(() => expect(posted).toHaveLength(1));
  fromExtension({ type: 'loore-clipper-result', challenge: CHALLENGE, ok: false, message: 'Loore answered 500.' });
  expect(await screen.findByText('Loore answered 500.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Connect' })).not.toBeDisabled();
});

test('the server\'s refusal is shown and no code goes anywhere', async () => {
  mockPost.mockRejectedValue({ response: { data: { error: 'You already have 10 active tokens; revoke one on the References page first.' } } });
  renderPage({ external_content_enabled: true });
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }));
  expect(await screen.findByText(/You already have 10 active tokens/)).toBeInTheDocument();
  expect(posted).toHaveLength(0);
});

test('no answer from the extension: says where to look', async () => {
  jest.useFakeTimers();
  mockPost.mockResolvedValue({ data: { code: CODE } });
  renderPage({ external_content_enabled: true });
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }));
  await act(async () => { await Promise.resolve(); });
  expect(posted).toHaveLength(1);
  act(() => { jest.advanceTimersByTime(WAIT_FOR_ANSWER_MS); });
  expect(screen.getByText(/The extension did not answer/)).toBeInTheDocument();
});

test('Cancel goes home', () => {
  renderPage({ external_content_enabled: true });
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(screen.getByText('home page')).toBeInTheDocument();
});

test('the token name matches the server\'s (Python %b months)', () => {
  expect(tokenNameFor(new Date(Date.UTC(2026, 8, 3, 23, 0)))).toBe('Chrome clipper, connected Sep 3, 2026');
  expect(tokenNameFor(new Date(Date.UTC(2026, 11, 10)))).toBe('Chrome clipper, connected Dec 10, 2026');
});
