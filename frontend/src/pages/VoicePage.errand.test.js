// An offer of an errand after a spoken reply (A.240): its sentence and its
// two buttons stand on the Voice screen; the session goes on, so the note
// is a link and not the next page.
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { username: 'ines', default_ai_usage: 'chat' }, markHasOwnEntries: jest.fn() }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: jest.fn() }),
}));
const mockPost = jest.fn();
const mockMeta = [{ name: 'propose_errand', status: 'success', apply_status: 'pending_approval' }];
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (url) => Promise.resolve({ data: url.endsWith('/llm-status') ? { tool_calls_meta: mockMeta }
      : url === '/drafts/interrupted' ? [] : url === '/tool-approvals' ? { pending: [] } : { allowed: true } }),
    post: (...args) => mockPost(...args),
  },
}));
let mockSession;
jest.mock('../hooks/useVoiceSession', () => ({
  useVoiceSession: (options) => {
    mockSession = options;
    return {
      phase: 'playback', isStopping: false, hasError: false, isOnline: true,
      streaming: { isPaused: false, isInterrupted: false, duration: 0 },
      audio: {
        isPlaying: false, generatingTTS: false, cumulativeTime: 10, totalDuration: 10,
        queueFinishedCount: 1, pause: jest.fn(), play: jest.fn(), stop: jest.fn(),
        skipBackward: jest.fn(), skipForward: jest.fn(), seekToCumulativeTime: jest.fn(),
        chapterStartTime: () => 0, currentAudio: { title: 'Voice', chapters: [] },
      },
      handleStart: jest.fn(), handleStop: jest.fn(), handleContinue: jest.fn(),
      handleResumeSession: jest.fn(), handleCancelProcessing: jest.fn(),
      setThreadParentId: jest.fn(), handleResumeRecording: jest.fn(),
      getThreadParentId: () => null,
    };
  },
}));
jest.mock('../hooks/useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: () => ({ status: null, data: null, error: null }),
}));
jest.mock('../components/OfflineBanner', () => () => null);
jest.mock('../components/MarkdownBody', () => ({ children }) => <div>{children}</div>);

import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import VoicePage from './VoicePage';

test('the offer after a spoken reply', async () => {
  render(
    <MemoryRouter initialEntries={['/voice']}>
      <Routes><Route path="/voice" element={<VoicePage />} /></Routes>
    </MemoryRouter>,
  );
  await act(async () => {
    mockSession.onLLMComplete(41, 'Back under the magnet.\n\n### Errand\nI could find out what you would be liable for.');
  });
  expect(await screen.findByText('I could find out what you would be liable for.')).toBeInTheDocument();
  mockPost.mockResolvedValue({ data: { id: 7 } });
  fireEvent.click(screen.getByRole('button', { name: 'Write the note' }));
  expect(await screen.findByRole('link', { name: 'Open the errand' })).toHaveAttribute('href', '/errands/7');
  expect(mockPost).toHaveBeenCalledWith('/errands', { node_id: 41 });
});
