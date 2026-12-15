// Text Mode from the Voice screen continues the conversation on its thread
// page (2026-12-15). Text Mode right after a reply was heard opened a fresh
// Text Mode: a reply spoken while it is written (#367) plays before its
// text is done, and the button waited for the finished text.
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
    post: jest.fn(),
    delete: jest.fn(),
  },
}));
let mockSessionOptions;
let mockPhase;
let mockReplyNodeId;
let mockThreadParentId;
jest.mock('../hooks/useVoiceSession', () => ({
  useVoiceSession: (options) => {
    mockSessionOptions = options;
    return {
      phase: mockPhase, isStopping: false, hasError: false, isOnline: true,
      replyNodeId: mockReplyNodeId,
      streaming: { isPaused: false, isInterrupted: false, duration: 0 },
      audio: {
        isPlaying: mockPhase === 'playback', pause: jest.fn(), play: jest.fn(),
        stop: jest.fn(), queueFinishedCount: 0,
      },
      handleStart: jest.fn(), handleStop: jest.fn(),
      handleContinue: jest.fn(), handleResumeSession: jest.fn(),
      handleCancelProcessing: jest.fn(), setThreadParentId: jest.fn(),
      handleResumeRecording: jest.fn(),
      getThreadParentId: () => mockThreadParentId,
    };
  },
}));
jest.mock('../components/OfflineBanner', () => () => null);
jest.mock('../components/ProposalInline', () => () => null);

import React from 'react';
import { render, screen, act, fireEvent } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import VoicePage from './VoicePage';

function Where() {
  const location = useLocation();
  return <div data-testid="where">{location.pathname}</div>;
}

const renderAt = async (path) => {
  mockUserCtx = {
    user: { username: 'alice', default_ai_usage: 'chat', has_own_entries: true },
    markHasOwnEntries: jest.fn(),
  };
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/voice" element={<VoicePage />} />
        <Route path="*" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  );
  await screen.findByTitle('Continue in Text Mode');
};

const pressTextMode = () => {
  fireEvent.click(screen.getByTitle('Continue in Text Mode'));
  return screen.getByTestId('where').textContent;
};

beforeEach(() => {
  mockGet.mockReset();
  mockGet.mockImplementation((url) => {
    if (url === '/drafts/interrupted') return Promise.resolve({ data: [] });
    if (url === '/voice/availability') return Promise.resolve({ data: { allowed: true } });
    if (url === '/tool-approvals') return Promise.resolve({ data: { approvals: [] } });
    return Promise.resolve({ data: {} });
  });
  mockSessionOptions = null;
  mockPhase = 'ready';
  mockReplyNodeId = null;
  mockThreadParentId = null;
});

test('while the reply is still written, Text Mode opens it', async () => {
  // A new conversation: the server named the reply; its text is coming.
  mockPhase = 'processing';
  mockReplyNodeId = 101;
  await renderAt('/voice');
  expect(pressTextMode()).toBe('/node/101');
});

test('while the reply is spoken before its text is done, Text Mode opens it', async () => {
  mockPhase = 'playback';
  mockReplyNodeId = 101;
  await renderAt('/voice');
  expect(pressTextMode()).toBe('/node/101');
});

test('once the reply is written and heard, Text Mode opens it', async () => {
  mockPhase = 'playback';
  mockReplyNodeId = 101;
  await renderAt('/voice');
  act(() => { mockSessionOptions.onLLMComplete(101, 'Short.'); });
  expect(pressTextMode()).toBe('/node/101');
});

test('in a thread, before the first reply, Text Mode opens the thread', async () => {
  mockThreadParentId = 42;
  await renderAt('/voice?parent=42');
  expect(pressTextMode()).toBe('/node/42');
});

test("in a later turn, Text Mode opens that turn's reply, not the last one", async () => {
  mockPhase = 'playback';
  mockReplyNodeId = 101;
  await renderAt('/voice');
  act(() => { mockSessionOptions.onLLMComplete(101, 'Short.'); });
  // Continue: the next reply is named and still written.
  mockReplyNodeId = 103;
  act(() => { mockSessionOptions.onEntrySaved({}); });
  expect(pressTextMode()).toBe('/node/103');
});

test('with nothing saved yet, Text Mode is a fresh one', async () => {
  await renderAt('/voice');
  expect(pressTextMode()).toBe('/textmode');
});
