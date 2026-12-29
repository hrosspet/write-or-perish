// The page of a live call (LIVE_CALL_V1). What the call does is tested in
// src/call; here the page and useCall, with the session played by the test.
let mockUser;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, markHasOwnEntries: mockMarkHasOwnEntries }),
}));
const mockMarkHasOwnEntries = jest.fn();
const mockPause = jest.fn();
jest.mock('../contexts/AudioContext', () => ({ useOptionalAudio: () => ({ pause: mockPause }) }));
const mockPost = jest.fn();
jest.mock('../api', () => ({ __esModule: true, default: { post: (...args) => mockPost(...args) } }));
let mockSession;
jest.mock('../call/session', () => ({
  createSession: (options) => {
    mockSession = {
      options, wave: null, open: jest.fn(() => Promise.resolve()), mute: jest.fn(),
      end: jest.fn(), leave: jest.fn(), askAgain: jest.fn(),
    };
    return mockSession;
  },
}));

import React from 'react';
import {
  act, fireEvent, render, screen, waitFor,
} from '@testing-library/react';
import { Link, MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import CallPage from './CallPage';
import { keepPress, noteExplained } from '../call/press';
import { isRecordingActive } from '../utils/recordingActivity';

const Elsewhere = () => {
  const { pathname, search } = useLocation();
  return <p>{`at ${pathname}${search}`}</p>;
};
const open = (path = '/call') => render(
  <React.StrictMode>
    <MemoryRouter initialEntries={[path]}>
      <Link to="/">Home</Link>
      <Routes>
        <Route path="/call" element={<CallPage />} />
        <Route path="*" element={<Elsewhere />} />
      </Routes>
    </MemoryRouter>
  </React.StrictMode>,
);
const view = (now) => act(() => {
  mockSession.options.onView({
    state: 'listening', muted: false, words: null, loore: null, note: null, over: null,
    node: null, ...now,
  });
});
const started = async () => {
  fireEvent.click(screen.getByRole('button', { name: 'Start the call' }));
  await screen.findByRole('button', { name: 'End' });
};
const refused = (name) => Object.assign(new Error(name), { name });

let getUserMedia;
beforeEach(() => {
  // The line is drawn on a canvas, which jsdom doesn't have.
  jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  mockUser = { id: 1, live_call: true, has_own_entries: true };
  mockSession = null;
  [mockPost, mockPause, mockMarkHasOwnEntries].forEach((f) => f.mockReset());
  mockPost.mockResolvedValue({
    data: { call_id: 'c', parent_id: null, transcription: { value: 's', url: 'wss://x' } },
  });
  getUserMedia = jest.fn(() => Promise.resolve({ getTracks: () => [] }));
  Object.defineProperty(navigator, 'mediaDevices', { value: { getUserMedia }, configurable: true });
  window.AudioContext = function AudioContext() {
    Object.assign(this, {
      state: 'running', resume() {}, close: () => Promise.resolve(),
      createBufferSource: () => ({ connect() {}, start() {} }), createBuffer: () => ({}),
    });
  };
  localStorage.clear();
  window.history.replaceState(null, '', '/call');
});
afterEach(() => { delete window.AudioContext; jest.restoreAllMocks(); });

test('before the call: the question and the button, and nothing is asked for yet', () => {
  open();
  expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Start the call' })).toBeInTheDocument();
  expect(screen.queryByText(/When you pause, Loore answers aloud/)).not.toBeInTheDocument();
  expect(screen.queryByText(/You can speak over it/)).not.toBeInTheDocument();
  expect(screen.queryByText(/Headphones work best/)).not.toBeInTheDocument();
  expect(getUserMedia).not.toHaveBeenCalled();
  expect(mockPost).not.toHaveBeenCalled();
});

test('without live_call the page is the Voice page, on the same thread', () => {
  mockUser.live_call = false;
  open('/call?node=7');
  expect(screen.getByText('at /voice?parent=7')).toBeInTheDocument();
});

test('the start asks for the microphone with echo cancellation and goes on in the thread', async () => {
  open('/call?node=7');
  await started();
  expect(mockPause).toHaveBeenCalled();
  expect(getUserMedia).toHaveBeenCalledWith({
    audio: expect.objectContaining({ echoCancellation: true, noiseSuppression: true }),
  });
  expect(mockPost).toHaveBeenCalledWith('/call/start', { node_id: 7 });
  expect(mockSession.options.nodeId).toBe(7);
  expect(isRecordingActive()).toBe(true);
});

test('the words as they are understood, the sentence Loore says, and the state in a word', async () => {
  open();
  await started();
  view({ words: 'I had a free evening' });
  expect(screen.getByText('I had a free evening')).toHaveAttribute('data-who', 'you');
  view({ state: 'thinking', words: 'I had a free evening', node: 12 });
  expect(screen.getByText('Thinking')).toBeInTheDocument();
  // A reload would go on in the same thread; the person has an entry now.
  expect(window.location.search).toBe('?node=12');
  expect(mockMarkHasOwnEntries).toHaveBeenCalledTimes(1);
  view({ state: 'speaking', loore: 'And then?', node: 12 });
  expect(screen.getByText('And then?')).toHaveAttribute('data-who', 'loore');
  // A screen reader is not told over Loore's voice that it speaks.
  expect(screen.getByRole('status')).toHaveTextContent('Listening');
  view({ state: 'reconnecting' });
  expect(screen.getByRole('status')).toHaveTextContent('Reconnecting');
  expect(screen.getByRole('alert')).toHaveTextContent('Go on speaking');
});

test("a sentence of Loore's that grows longer stays, a new one comes in anew", async () => {
  open();
  await started();
  view({ state: 'speaking', loore: 'You said the evening was free,' });
  const first = screen.getByText('You said the evening was free,');
  view({ state: 'speaking', loore: "You said the evening was free, so it wasn't time." });
  expect(screen.getByText("You said the evening was free, so it wasn't time.")).toBe(first);
  view({ state: 'speaking', loore: 'What was it?' });
  expect(first).not.toBeInTheDocument();
});

test('an answer without a voice can be read as a whole, also a long one', async () => {
  open();
  await started();
  const answer = `It begins here. ${'And it goes on for a while. '.repeat(40)}It ends here.`;
  view({ loore: answer, note: 'You can read the answer here, and go on speaking.' });
  expect(screen.getByText(/^It begins here.*It ends here\.$/)).toBeInTheDocument();
});

test('mute and unmute, then End opens the thread', async () => {
  open();
  await started();
  fireEvent.click(screen.getByRole('button', { name: 'Mute' }));
  expect(mockSession.mute).toHaveBeenLastCalledWith(true);
  view({ state: 'muted', muted: true });
  fireEvent.click(screen.getByRole('button', { name: 'Unmute' }));
  expect(mockSession.mute).toHaveBeenLastCalledWith(false);
  fireEvent.click(screen.getByRole('button', { name: 'End' }));
  expect(mockSession.end).toHaveBeenCalled();
  view({ state: 'ending' });
  expect(screen.getByRole('button', { name: 'End' })).toBeDisabled();
  act(() => mockSession.options.onOver({
    reason: 'person', message: null, node: 12, unsaved: null, trying: false,
  }));
  expect(screen.getByText('at /node/12')).toBeInTheDocument();
  expect(isRecordingActive()).toBe(false);
});

test('ended because nobody spoke: said on the page, with the way to the thread', async () => {
  open();
  await started();
  act(() => mockSession.options.onOver({
    reason: 'quiet', message: null, node: 12, unsaved: null, trying: false,
  }));
  expect(screen.getByText(/nobody spoke for three minutes/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Open the thread' })).toHaveAttribute('href', '/node/12');
  fireEvent.click(screen.getByRole('button', { name: 'Start again' }));
  await screen.findByRole('button', { name: 'End' });
  expect(mockPost).toHaveBeenLastCalledWith('/call/start', { node_id: 12 });
});

test('ended without a word: back to the thread it was started from', async () => {
  open('/call?node=7');
  await started();
  act(() => mockSession.options.onOver({
    reason: 'person', message: null, node: null, unsaved: null, trying: false,
  }));
  expect(screen.getByText('at /node/7')).toBeInTheDocument();
});

test('last words that are not saved yet are shown, until they are', async () => {
  open();
  await started();
  act(() => mockSession.options.onOver({
    reason: 'person', message: null, node: 12, unsaved: 'And tomorrow', trying: true,
  }));
  expect(screen.getByText('And tomorrow')).toBeInTheDocument();
  expect(screen.getByText(/keeps trying while this page is open/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Start again' })).toBe(null);
  act(() => mockSession.options.onOver({
    reason: 'person', message: null, node: 21, unsaved: null, trying: false,
  }));
  expect(screen.getByText('at /node/21')).toBeInTheDocument();
});

test.each([
  ['NotAllowedError', /microphone is blocked for this page.*to Allow/],
  ['NotFoundError', /No microphone was found/],
  ['NotReadableError', /Another app is using the microphone/],
])('no microphone (%s): why, and what to do', async (name, text) => {
  getUserMedia.mockRejectedValue(refused(name));
  open();
  fireEvent.click(screen.getByRole('button', { name: 'Start the call' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(text);
  expect(screen.getByRole('button', { name: 'Start the call' })).toBeEnabled();
  expect(mockSession).toBe(null);
});

test('a blocked microphone uses up none of the few starts an hour has', async () => {
  getUserMedia.mockRejectedValue(refused('NotAllowedError'));
  open();
  for (let i = 0; i < 5; i += 1) {
    fireEvent.click(screen.getByRole('button', { name: 'Start the call' }));
    await screen.findByRole('alert');
  }
  expect(mockPost).not.toHaveBeenCalled();
});

test('the microphone is blocked during the call: what to do, and a button to try again', async () => {
  open();
  await started();
  view({ state: 'no-microphone', blocked: 'Set the microphone to Allow. Then press Try again.' });
  expect(screen.getByText(/press Try again/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Mute' })).toBe(null);
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(mockSession.askAgain).toHaveBeenCalled();
  view({ state: 'listening', blocked: null });
  expect(screen.getByRole('button', { name: 'Mute' })).toBeInTheDocument();
});

test('the server refuses: its sentence, and the settings for AI usage None', async () => {
  const stop = jest.fn();
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop }] });
  mockPost.mockRejectedValue(Object.assign(new Error('no'), {
    response: { status: 403, data: { error: 'Your AI usage is None.', code: 'ai_usage_none' } },
  }));
  open();
  fireEvent.click(screen.getByRole('button', { name: 'Start the call' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Your AI usage is None.');
  expect(screen.getByRole('link', { name: 'Account settings' })).toBeInTheDocument();
  await waitFor(() => expect(stop).toHaveBeenCalled());
});

test('come from "Start a call": begins at once, but the first time it waits', async () => {
  keepPress();
  const first = open();
  expect(screen.getByRole('button', { name: 'Start the call' })).toBeInTheDocument();
  first.unmount();
  noteExplained();
  keepPress();
  open();
  await screen.findByRole('button', { name: 'End' });
});

test('another page of Loore opens: the call ends and its words are saved', async () => {
  open();
  await started();
  expect(mockSession.leave).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('Home'));
  await waitFor(() => expect(mockSession.leave).toHaveBeenCalledWith());
  expect(isRecordingActive()).toBe(false);
});

test('the page closes: the session is told that nothing can be waited for', async () => {
  open();
  await started();
  act(() => { window.dispatchEvent(new Event('pagehide')); });
  expect(mockSession.leave).toHaveBeenCalledWith({ now: true });
  expect(screen.getByText(/ended when you left the page/)).toBeInTheDocument();
});

test('Mute and End are icons; their names are tooltips that follow the state', async () => {
  open();
  await started();
  const mute = screen.getByRole('button', { name: 'Mute' });
  expect(screen.queryByText('Mute')).not.toBeInTheDocument();
  expect(screen.queryByText('End')).not.toBeInTheDocument();
  // The wrapper takes the hover: a disabled button gets none.
  fireEvent.mouseEnter(mute.parentElement);
  expect(await screen.findByRole('tooltip')).toHaveTextContent('Mute');
  view({ muted: true, state: 'muted' });
  expect(screen.getByRole('tooltip')).toHaveTextContent('Unmute');
  expect(screen.getByRole('button', { name: 'Unmute' })).toBe(mute);
  fireEvent.mouseLeave(mute.parentElement);
  expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
});
