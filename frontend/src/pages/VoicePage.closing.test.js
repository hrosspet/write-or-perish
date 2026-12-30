// The Voice page while Loore closes a live conversation (docs/LIVE-CALL.md,
// "The closing turn"): Record is there, one quiet line beside it, then its
// words and cards. How it gets there: useVoiceSession.closing.test.js.
let mockSession;
let mockOptions;
jest.mock('../hooks/useVoiceSession', () => ({
  useVoiceSession: (options) => {
    mockOptions = options;
    return {
      isStopping: false, hasError: false, isOnline: true,
      streaming: { isPaused: false, isInterrupted: false, duration: 0 },
      audio: {
        isPlaying: false, pause: jest.fn(), play: jest.fn(), chapterStartTime: () => 0,
      },
      handleStop: jest.fn(), handleResumeSession: jest.fn(), handleCancelProcessing: jest.fn(),
      setThreadParentId: jest.fn(), handleResumeRecording: jest.fn(), liveCall: {}, ...mockSession,
    };
  },
}));
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({
    user: { username: 'alice', default_ai_usage: 'chat', live_call: true }, markHasOwnEntries() {},
  }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: jest.fn() }),
}));
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: (...args) => mockGet(...args), post: jest.fn(), delete: jest.fn() },
}));
jest.mock('../components/OfflineBanner', () => () => null);

import React from 'react';
import {
  act, fireEvent, render, screen,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import VoicePage from './VoicePage';
import { CLOSING_TEXT, NOTING_TEXT, createClosing } from '../call/closing';

const TEXT = 'Then sleep on it tonight.\n\n### New Tasks\n- Post the letter';
let rerender;
const page = () => <MemoryRouter initialEntries={['/voice']}><VoicePage /></MemoryRouter>;
const show = async (session) => {
  mockSession = {
    phase: 'ready', handleStart: jest.fn(), handleContinue: jest.fn(), closing: null, ...session,
  };
  if (rerender) rerender(page());
  else ({ rerender } = render(page()));
  return screen.findByRole('button', { name: /Record|Continue/ });
};

beforeEach(() => {
  rerender = null;
  mockGet.mockReset();
  mockGet.mockImplementation((url) => Promise.resolve({
    data: url === '/drafts/interrupted' ? [] : { allowed: true },
  }));
});

test('Record is there at once, with one quiet line in place of the question', async () => {
  const record = await show({ closing: { line: true, text: null } });
  expect(record).toBeEnabled();
  expect(screen.getByRole('status')).toHaveTextContent(NOTING_TEXT);
  expect(screen.queryByText(/Thinking/)).toBeNull();
  expect(screen.queryByText("What's on your mind?")).toBeNull();
  // Record leaves the turn to itself.
  fireEvent.click(record);
  expect(mockSession.handleContinue).toHaveBeenCalled();
  expect(mockSession.handleStart).not.toHaveBeenCalled();
});

test('the line says what is true: without tools nothing is noted down', async () => {
  const start = { replyId: 14, aloud: true };
  await show({ closing: createClosing(start).view() });
  expect(screen.getByRole('status')).toHaveTextContent('Loore is noting this down.');
  await show({ closing: createClosing({ ...start, tools: false }).view() });
  expect(screen.getByRole('status')).toHaveTextContent('Loore is closing the reflection.');
  expect(screen.queryByText(NOTING_TEXT)).toBeNull();
  await show({ closing: { ...createClosing({ ...start, tools: false }).view(), line: false, text: 'Good.' } });
  expect(screen.queryByText(CLOSING_TEXT)).toBeNull();
});

test('its words, and its proposal as a card, also while they are read aloud', async () => {
  await show({ closing: { line: true, text: null } });
  await act(async () => mockOptions.onLLMComplete(14, TEXT));
  for (const phase of ['ready', 'playback']) {
    // eslint-disable-next-line no-await-in-loop
    await show({ phase, closing: { line: false, text: TEXT } });
    expect(screen.getByText('Then sleep on it tonight.')).toBeInTheDocument();
    expect(screen.queryByText(NOTING_TEXT)).toBeNull();
    // Once: in the card, not in the words.
    expect(screen.getAllByText('Post the letter')).toHaveLength(1);
  }
});

test('there was nothing to say: the page asks its question again', async () => {
  await show({ closing: { line: false, text: null } });
  expect(screen.getByText("What's on your mind?")).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Record' }));
  expect(mockSession.handleStart).toHaveBeenCalled();
});

test('while they play, one place holds the sound, above the player', async () => {
  mockSession = {
    phase: 'playback', handleStart: jest.fn(), handleContinue: jest.fn(),
    closing: { line: false, text: 'Good.' },
    audio: {
      isPlaying: true, pause: jest.fn(), play: jest.fn(), chapterStartTime: () => 0, totalDuration: 5,
      whatPlays: () => ({
        urls: [], url: null, index: 0, time: 0, rate: 1, ahead: null,
      }),
    },
  };
  const { container } = render(page());
  await screen.findByRole('button', { name: 'Continue' });
  const sound = container.querySelector('.call-played');
  expect(sound.nextElementSibling).toContainElement(screen.getByTitle('Skip back 10s'));
  expect(sound.previousElementSibling).toHaveTextContent('Good.');
});
