// "Record" on a person's own Home page (OWN_HOME_V1, A.234) opens Voice
// with the page's question and starts recording by itself, once: Back and
// a reload never switch the microphone on.
let mockUserCtx;
let mockPhase = 'ready';
const mockStart = jest.fn();
jest.mock('../contexts/UserContext', () => ({ useUser: () => mockUserCtx }));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: jest.fn() }),
}));
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), delete: jest.fn() },
}));
jest.mock('../hooks/useVoiceSession', () => ({
  useVoiceSession: () => ({
    phase: mockPhase, isStopping: false, hasError: false, isOnline: true,
    streaming: { isPaused: false, isInterrupted: false, duration: 0 },
    audio: {
      isPlaying: false, cumulativeTime: 0, totalDuration: 0, queueFinishedCount: 0,
      pause: jest.fn(), play: jest.fn(), stop: jest.fn(), chapterStartTime: () => 0, currentAudio: null,
    },
    handleStart: mockStart, handleStop: jest.fn(), handleContinue: jest.fn(), handleResumeSession: jest.fn(),
    handleCancelProcessing: jest.fn(), setThreadParentId: jest.fn(), handleResumeRecording: jest.fn(),
    getThreadParentId: () => 9,
  }),
}));
jest.mock('../hooks/useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: () => ({ status: null, data: null, error: null }),
}));
jest.mock('../components/OfflineBanner', () => () => null);
jest.mock('../components/ProposalInline', () => () => null);

import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import api from '../api';
import VoicePage from './VoicePage';

const seen = [];
const Where = () => { seen.push(useLocation()); return null; };
const open = async (state) => {
  mockUserCtx = {
    user: { username: 'ana', default_ai_usage: 'chat', has_own_entries: true }, markHasOwnEntries: jest.fn(),
  };
  const view = render(
    <MemoryRouter initialEntries={[{ pathname: '/voice', search: '?parent=9', state }]}>
      <Where />
      <Routes><Route path="/voice" element={<VoicePage />} /></Routes>
    </MemoryRouter>);
  await act(async () => {});
  return view;
};

beforeEach(() => {
  ['get', 'post', 'delete'].forEach((m) => api[m].mockResolvedValue({ data: {} }));
  mockStart.mockReset();
  seen.length = 0;
});

test('it starts once, under the question, and the address keeps nothing of it', async () => {
  await open({ record: true, question: 'What did you hear today?' });
  expect(screen.getByText('What did you hear today?')).toBeInTheDocument();
  expect(mockStart).toHaveBeenCalledTimes(1);
  expect(seen[seen.length - 1].state).toBeNull();
  await act(async () => {});
  expect(mockStart).toHaveBeenCalledTimes(1);
});

test('opened any other way, Voice waits for the press', async () => {
  await open(null);
  expect(mockStart).not.toHaveBeenCalled();
});
