// What a live conversation proposed and is changing stays on the Voice page
// after Stop: while Loore thinks about the last answer, beside its playback,
// and in the next conversation (docs/LIVE-CALL.md, "Changes during the
// conversation").
let mockUser;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, markHasOwnEntries: jest.fn() }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: jest.fn() }),
}));
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args), put: jest.fn(() => Promise.resolve({ data: {} })),
    post: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));
let mockOptions;
let mockPhase;
jest.mock('../hooks/useVoiceSession', () => ({
  useVoiceSession: (options) => {
    mockOptions = options;
    return {
      phase: mockPhase, isStopping: false, hasError: false, isOnline: true,
      streaming: { isPaused: false, isInterrupted: false, duration: 0 },
      audio: {
        isPlaying: true, generatingTTS: false, cumulativeTime: 1, totalDuration: 4,
        queueFinishedCount: 0, currentAudio: { title: 'Voice', chapters: [] },
        chapterStartTime: () => 0,
      },
      liveCall: { phase: 'live', view: { state: 'listening' }, wave: null },
      handleStart: jest.fn(), handleStop: jest.fn(), handleContinue: jest.fn(),
      handleResumeSession: jest.fn(), handleCancelProcessing: jest.fn(),
      setThreadParentId: jest.fn(), handleResumeRecording: jest.fn(), getThreadParentId: () => 14,
    };
  },
}));
jest.mock('../hooks/useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: () => ({ status: null, data: null, error: null }),
}));
jest.mock('../components/OfflineBanner', () => () => null);
jest.mock('../call/CallScreen', () => ({ changes }) => <div>{changes}</div>);

import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import VoicePage from './VoicePage';

const todo = (nodeId, task) => ({
  node_id: nodeId, kinds: ['propose_todo'], content: `### New Tasks\n- ${task}`,
  tool_calls_meta: [{ name: 'propose_todo', apply_status: 'pending_approval' }],
});
let changes;
const asked = () => mockGet.mock.calls.filter(([url]) => url === '/call/changes')
  .map(([, { params }]) => params.node_id);
const flush = () => act(async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); }); // eslint-disable-line no-await-in-loop

// A new element each time: React would skip the one it has.
const page = () => (
  <MemoryRouter initialEntries={['/voice?parent=12']}><VoicePage /></MemoryRouter>
);
let view;
const show = async (phase) => {
  mockPhase = phase;
  view.rerender(page());
  await flush();
};

beforeEach(async () => {
  mockUser = { username: 'ben', default_ai_usage: 'chat', live_call: true };
  changes = { proposals: [todo(12, 'Call the mill')], changes: [], busy: false };
  mockGet.mockReset();
  mockGet.mockImplementation((url) => {
    if (url === '/drafts/interrupted') return Promise.resolve({ data: [] });
    if (url === '/voice/availability') return Promise.resolve({ data: { allowed: true } });
    if (url === '/tool-approvals') return Promise.resolve({ data: { pending: [] } });
    return Promise.resolve({ data: url === '/call/changes' ? changes : {} });
  });
  mockPhase = 'recording';
  view = render(page());
  await flush();
  await act(() => mockOptions.onLiveChanges(12, 'c'));
  await flush();
});

test('after Stop the proposal stays while Loore thinks and while the answer is played', async () => {
  expect(screen.getByText('Call the mill')).toBeInTheDocument();
  await show('processing');
  expect(screen.getByText('Thinking...')).toBeInTheDocument();
  expect(screen.getByText('Call the mill')).toBeInTheDocument();
  act(() => { mockOptions.onLLMComplete(14, 'You say yes too fast.'); });
  await show('playback');
  expect(screen.getAllByText('Call the mill')).toHaveLength(1);
  expect(asked().pop()).toBe(14);
});

test('the answer to Stop proposes anew: once on the screen, and in the next conversation too', async () => {
  await show('processing');
  changes = { ...changes, proposals: [todo(14, 'Buy rye flour')] };
  act(() => { mockOptions.onLLMComplete(14, changes.proposals[0].content); });
  await show('playback');
  expect(screen.getAllByText('Buy rye flour')).toHaveLength(1);
  expect(screen.queryByText('Call the mill')).toBeNull();
  await show('recording');
  expect(screen.getAllByText('Buy rye flour')).toHaveLength(1);
  expect(screen.queryByText('Call the mill')).toBeNull();
});
