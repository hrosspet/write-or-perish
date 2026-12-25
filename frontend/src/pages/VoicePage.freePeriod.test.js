// First letters (#849): in the first reflection before the free period
// starts, Voice asks for the reflection's limit when it opens and again
// after each reply; once the reply that closed the reflection is in (and
// has played: the ready phase), the record button gives way to a button
// that opens the dialog.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: jest.fn() }),
}));
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: jest.fn(() => Promise.resolve({ data: {} })),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));
let mockSessionOptions;
jest.mock('../hooks/useVoiceSession', () => ({
  useVoiceSession: (options) => {
    mockSessionOptions = options;
    return {
      phase: 'ready', isStopping: false, hasError: false, isOnline: true,
      streaming: { isPaused: false, isInterrupted: false, duration: 0 },
      audio: { isPlaying: false, pause: jest.fn(), play: jest.fn(), queueFinishedCount: 0 },
      handleStart: jest.fn(), handleStop: jest.fn(),
      handleContinue: jest.fn(), handleResumeSession: jest.fn(),
      handleCancelProcessing: jest.fn(), setThreadParentId: jest.fn(),
      handleResumeRecording: jest.fn(), getThreadParentId: () => 42,
    };
  },
}));
jest.mock('../components/OfflineBanner', () => () => null);
jest.mock('../components/ProposalInline', () => () => null);

import React from 'react';
import { render, screen, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import VoicePage from './VoicePage';
import { LIMIT_BUTTON } from '../utils/freePeriod';

let limitReached = false;
let freePeriodAsks = 0;
beforeEach(() => {
  limitReached = false;
  freePeriodAsks = 0;
  mockSessionOptions = null;
  mockGet.mockReset();
  mockGet.mockImplementation((url) => {
    if (url === '/drafts/interrupted') return Promise.resolve({ data: [] });
    if (url === '/voice/availability') return Promise.resolve({ data: { allowed: true } });
    if (url === '/free-period') {
      freePeriodAsks += 1;
      return Promise.resolve({ data: { reflection: { usage: { limit_reached: limitReached } } } });
    }
    if (url.endsWith('/llm-status')) return Promise.resolve({ data: {} });
    return Promise.resolve({ data: {} });
  });
  mockUserCtx = {
    user: {
      username: 'mara', default_ai_usage: 'chat', has_own_entries: true,
      free_period: { state: 'not_started', days: 14 },
    },
    markHasOwnEntries: jest.fn(),
  };
});

test('after the reply that closes the reflection, the record button gives way', async () => {
  await act(async () => {
    render(<MemoryRouter initialEntries={['/voice?parent=42']}><VoicePage /></MemoryRouter>);
  });
  expect(freePeriodAsks).toBe(1);
  expect(screen.queryByRole('button', { name: LIMIT_BUTTON })).toBeNull();
  // The closing reply arrives: the limit is asked again.
  limitReached = true;
  await act(async () => { mockSessionOptions.onLLMComplete(77, 'Thank you.'); });
  expect(freePeriodAsks).toBe(2);
  expect(screen.getByRole('button', { name: LIMIT_BUTTON })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Read the conversation' }))
    .toHaveAttribute('href', '/node/42');
});

test('once the period runs, Voice never asks', async () => {
  mockUserCtx.user.free_period = { state: 'running', days: 14 };
  await act(async () => {
    render(<MemoryRouter initialEntries={['/voice?parent=42']}><VoicePage /></MemoryRouter>);
  });
  expect(freePeriodAsks).toBe(0);
});

const FIRST = {
  text: 'What brought you here, at this point in your life? Take a moment to look back.',
  lead: 'What brought you here, at this point in your life?',
  audio: '/api/free-period/question.mp3?v=k', node_id: 42, pending: false,
};
const firstQuestionUser = (over = {}) => {
  mockUserCtx.user.has_own_entries = false;
  mockUserCtx.user.free_period = { state: 'running', days: 14, source: 'signup',
    question: { ...FIRST, ...over } };
};

test('under the first question, which Loore says aloud, the screen writes nothing', async () => {
  firstQuestionUser();
  await act(async () => {
    render(<MemoryRouter initialEntries={['/voice?resume=42&parent=42']}><VoicePage /></MemoryRouter>);
  });
  // Played as any reply Voice opens on.
  expect(mockSessionOptions.initialLlmNodeId).toBe(42);
  expect(screen.queryByText(/What brought you here/)).toBeNull();
  expect(screen.queryByText("What's on your mind?")).toBeNull();
});

test('opened from the thread, where nothing is played, the question is written', async () => {
  firstQuestionUser();
  await act(async () => {
    render(<MemoryRouter initialEntries={['/voice?parent=42']}><VoicePage /></MemoryRouter>);
  });
  expect(mockSessionOptions.initialLlmNodeId).toBeNull();
  expect(screen.getByText(FIRST.text)).toBeInTheDocument();
});

test('without its audio, the question is written there', async () => {
  firstQuestionUser({ audio: null });
  await act(async () => {
    render(<MemoryRouter initialEntries={['/voice?parent=42']}><VoicePage /></MemoryRouter>);
  });
  expect(screen.getByText(FIRST.text)).toBeInTheDocument();
});
