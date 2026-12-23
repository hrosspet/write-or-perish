// Before a recording the Voice screen says who can read or hear it: a Voice
// turn is always saved private, whatever the account's default is (A.242).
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
  default: { get: (...args) => mockGet(...args), post: jest.fn(), delete: jest.fn() },
}));
let mockPhase = 'ready';
jest.mock('../hooks/useVoiceSession', () => ({
  useVoiceSession: () => ({
    phase: mockPhase, isStopping: false, hasError: false, isOnline: true,
    streaming: { isPaused: false, isInterrupted: false, duration: 0 },
    audio: { isPlaying: false, pause: jest.fn(), play: jest.fn() },
    handleStart: jest.fn(), handleStop: jest.fn(),
    handleContinue: jest.fn(), handleResumeSession: jest.fn(),
    handleCancelProcessing: jest.fn(), setThreadParentId: jest.fn(),
    handleResumeRecording: jest.fn(), getThreadParentId: () => 42,
  }),
}));
jest.mock('../components/OfflineBanner', () => () => null);
jest.mock('../components/ProposalInline', () => () => null);

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import VoicePage from './VoicePage';
import { AI_TRAIN, RECORDING_WILL_BE_PRIVATE } from '../utils/whoReads';

const renderAt = async (path, user, availability) => {
  mockUserCtx = {
    user: { username: 'ines', default_ai_usage: 'chat', has_own_entries: true, ...user },
    markHasOwnEntries: jest.fn(),
  };
  mockGet.mockImplementation((url) => {
    if (url === '/drafts/interrupted') return Promise.resolve({ data: [] });
    if (url === '/voice/availability' && availability) return Promise.resolve({ data: availability });
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  render(<MemoryRouter initialEntries={[path]}><VoicePage /></MemoryRouter>);
  await screen.findByText("What's on your mind?");
};
const line = () => screen.queryByTestId('entry-privacy-line');

beforeEach(() => { mockPhase = 'ready'; });

test('a new session: only you, also where new entries start public', async () => {
  await renderAt('/voice', { default_privacy_level: 'public' });
  expect(line().textContent).toBe(RECORDING_WILL_BE_PRIVATE);
  expect(RECORDING_WILL_BE_PRIVATE).toBe('This recording will be private. No other user can hear or read it.');
});

test("the account's Train is said for a new session", async () => {
  await renderAt('/voice', { default_ai_usage: 'train' });
  expect(line().textContent).toBe(`${RECORDING_WILL_BE_PRIVATE} ${AI_TRAIN}`);
});

test("in a continued thread the thread's setting counts, not the account's", async () => {
  await renderAt('/voice?parent=42', {}, { allowed: true, ai_usage: 'train' });
  expect(line().textContent).toBe(`${RECORDING_WILL_BE_PRIVATE} ${AI_TRAIN}`);
});

test('a server that does not say it: nothing about AI usage', async () => {
  await renderAt('/voice?parent=42', { default_ai_usage: 'train' }, { allowed: true });
  expect(line().textContent).toBe(RECORDING_WILL_BE_PRIVATE);
});

test('not while recording', async () => {
  mockPhase = 'recording';
  await renderAt('/voice', {});
  expect(line()).toBeNull();
});
