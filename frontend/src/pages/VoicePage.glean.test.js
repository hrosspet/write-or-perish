// Glean on the Voice screen (#435, Peter 2026-10-09): in a session opened
// from the Glean card (or continuing a thread started there) a labeled
// Glean button sits under the record button, shown only once the thread
// has a recorded message. Pressing it starts a live glean; the screen
// waits ("Gleaning") and then opens the gleaning in text mode, never
// reading it aloud. A Reflect session has no Glean button at any turn.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast, removeToast: jest.fn() }),
}));
const mockSayRefusal = jest.fn();
jest.mock('../utils/spokenRefusal', () => ({
  ...jest.requireActual('../utils/spokenRefusal'),
  sayRefusal: (...args) => mockSayRefusal(...args),
}));
const mockGet = jest.fn();
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: (...args) => mockPost(...args),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));
let mockSessionOptions;
let mockPhase;
const mockStop = jest.fn();
jest.mock('../hooks/useVoiceSession', () => ({
  useVoiceSession: (options) => {
    mockSessionOptions = options;
    return {
      phase: mockPhase, isStopping: false, hasError: false, isOnline: true,
      streaming: { isPaused: false, isInterrupted: false, duration: 0 },
      audio: {
        isPlaying: true, pause: jest.fn(), stop: mockStop, play: jest.fn(),
        skipBackward: jest.fn(), skipForward: jest.fn(),
        cumulativeTime: 0, totalDuration: 0, chapterStartTime: () => 0,
        currentAudio: null,
      },
      handleStart: jest.fn(), handleStop: jest.fn(),
      handleContinue: jest.fn(), handleResumeSession: jest.fn(),
      handleCancelProcessing: jest.fn(), setThreadParentId: jest.fn(),
      handleResumeRecording: jest.fn(),
      getThreadParentId: () => mockThreadParent,
    };
  },
}));
let mockThreadParent = null;
// The glean's own poll: what the provider has done so far.
let mockGleanStatus = null;
let mockGleanError = null;
let mockGleanData = null;
const mockPoll = jest.fn();
jest.mock('../hooks/useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: (endpoint, options) => {
    mockPoll(endpoint, options);
    return {
      status: endpoint ? mockGleanStatus : null,
      data: endpoint ? mockGleanData : null,
      error: endpoint ? mockGleanError : null,
    };
  },
}));
jest.mock('../components/OfflineBanner', () => () => null);
jest.mock('../components/ProposalInline', () => () => null);

import React from 'react';
import { render, screen, act, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useParams } from 'react-router-dom';
import VoicePage from './VoicePage';

function NodeStub() {
  const { id } = useParams();
  return <div>{`Thread page ${id}`}</div>;
}

const renderAt = (path, user = {}) => {
  mockUserCtx = {
    user: { username: 'ana', default_ai_usage: 'chat', glean_enabled: true, ...user },
    markHasOwnEntries: jest.fn(),
  };
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/voice" element={<VoicePage />} />
        <Route path="/node/:id" element={<NodeStub />} />
      </Routes>
    </MemoryRouter>,
  );
};

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockStop.mockReset();
  mockPoll.mockReset();
  mockSessionOptions = null;
  mockThreadParent = null;
  mockGleanStatus = null;
  mockGleanError = null;
  mockGleanData = null;
  mockAddToast.mockReset();
  mockSayRefusal.mockReset();
  mockPhase = 'ready';
  mockGet.mockImplementation((url) => {
    if (url === '/drafts/interrupted') return Promise.resolve({ data: [] });
    if (url === '/voice/availability') return Promise.resolve({ data: { allowed: true } });
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
});

const glean = () => screen.queryByRole('button', { name: /^(Glean|Gleaning)$/ });

test('a fresh Glean session: no Glean before the first recording, then under the record button', async () => {
  renderAt('/voice?glean=1');
  expect(await screen.findByText('What are you up to today?')).toBeInTheDocument();
  // The new thread is marked as started from the Glean card.
  expect(mockSessionOptions.entry).toBe('glean');
  expect(glean()).toBeNull();

  // Its own question, with what Glean does (Peter, 2026-12-22).
  expect(screen.getByText("Loore looks through today's tweets for what could help. After Loore replies, press Glean."))
    .toBeInTheDocument();

  // The first recording is saved; its reply is still coming.
  act(() => { mockSessionOptions.onEntrySaved(); });
  expect(glean()).toBeDisabled();
  expect(screen.queryByText('What are you up to today?')).toBeNull();
  expect(screen.queryByText(/After Loore replies/)).toBeNull();

  // The reply is in: Glean starts under it.
  mockThreadParent = 55;
  mockPhase = 'playback';
  act(() => { mockSessionOptions.onLLMComplete(55, 'A reply.'); });
  expect(glean()).toBeEnabled();

  mockPost.mockResolvedValue({ data: { prompt_node_id: 56, llm_node_id: 57 } });
  await act(async () => { fireEvent.click(glean()); });
  expect(mockPost).toHaveBeenCalledWith('/read/from-node/55', {});
  // The voice reply stops; the gleaning is never handed to the voice
  // session, so it is never spoken.
  expect(mockStop).toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Gleaning' })).toBeDisabled();
  expect(mockPoll).toHaveBeenLastCalledWith('/nodes/57/llm-status', expect.objectContaining({ enabled: true }));
});

test('a failed reply stops Glean waiting: the glean starts under the failed reply', async () => {
  renderAt('/voice?glean=1');
  await screen.findByText('What are you up to today?');
  act(() => { mockSessionOptions.onEntrySaved(); });
  expect(glean()).toBeDisabled();

  // The reply failed (the provider unreachable, say): no reply is coming,
  // and the screen is back at the record button.
  act(() => { mockSessionOptions.onLLMFailed(57); });
  expect(glean()).toBeEnabled();
  expect(document.getElementById(glean().getAttribute('aria-describedby')))
    .toHaveTextContent("Find today's tweets worth your time");

  // The server starts a glean asked for on a failed reply from its
  // parent: the user's message.
  mockPost.mockResolvedValue({ data: { prompt_node_id: 58, llm_node_id: 59 } });
  await act(async () => { fireEvent.click(glean()); });
  expect(mockPost).toHaveBeenCalledWith('/read/from-node/57', {});
});

test('cancelling the reply while it thinks: Glean starts under the user message (#514)', async () => {
  renderAt('/voice?glean=1');
  await screen.findByText('What are you up to today?');
  act(() => { mockSessionOptions.onEntrySaved(); });
  expect(glean()).toBeDisabled();

  // The user pressed cancel on "Thinking...": no reply is coming.
  act(() => { mockSessionOptions.onCancelled(56); });
  expect(glean()).toBeEnabled();

  mockPost.mockResolvedValue({ data: { prompt_node_id: 58, llm_node_id: 59 } });
  await act(async () => { fireEvent.click(glean()); });
  expect(mockPost).toHaveBeenCalledWith('/read/from-node/56', {});
});

test('when the gleaning is ready the view switches to text mode', async () => {
  renderAt('/voice?parent=42&glean=1');
  await screen.findByText("What's on your mind?");
  mockPost.mockResolvedValue({ data: { prompt_node_id: 56, llm_node_id: 57 } });
  await act(async () => { fireEvent.click(glean()); });
  expect(mockPost).toHaveBeenCalledWith('/read/from-node/42', {});

  mockGleanStatus = 'completed';
  // The next render picks the finished poll up (here: a state change).
  act(() => { mockSessionOptions.onLLMComplete(42, ''); });
  await waitFor(() => expect(screen.getByText('Thread page 57')).toBeInTheDocument());
});

test('a poll that gives up opens the thread page instead of staying on "Gleaning"', async () => {
  renderAt('/voice?parent=42&glean=1');
  await screen.findByText("What's on your mind?");
  mockPost.mockResolvedValue({ data: { prompt_node_id: 56, llm_node_id: 57 } });
  await act(async () => { fireEvent.click(glean()); });
  mockGleanError = 'Polling timeout - task took too long';
  act(() => { mockSessionOptions.onLLMComplete(42, ''); });
  await waitFor(() => expect(screen.getByText('Thread page 57')).toBeInTheDocument());
});

test('a thread that has gleaned all of today\'s tweets: said aloud, and the Voice screen stays (#717)', async () => {
  renderAt('/voice?parent=42&glean=1');
  await screen.findByText("What's on your mind?");
  mockPost.mockResolvedValue({ data: { llm_node_id: 57 } });
  await act(async () => { fireEvent.click(glean()); });

  const text = "You've gleaned through all of today's tweets. New ones come in once a day.";
  mockGleanStatus = 'failed';
  mockGleanError = text;
  mockGleanData = { status: 'failed', error: text, error_code: 'glean_day_done' };
  act(() => { mockSessionOptions.onLLMComplete(42, ''); });

  await waitFor(() => expect(mockSayRefusal).toHaveBeenCalledWith('glean_day_done'));
  expect(mockAddToast).toHaveBeenCalledWith(text, 8000);
  expect(screen.queryByText('Thread page 57')).toBeNull();
  // Back to Glean, no longer waiting.
  await waitFor(() => expect(glean()).toHaveTextContent(/^Glean$/));
});

test('another failed gleaning still opens in text mode, unsaid', async () => {
  renderAt('/voice?parent=42&glean=1');
  await screen.findByText("What's on your mind?");
  mockPost.mockResolvedValue({ data: { llm_node_id: 57 } });
  await act(async () => { fireEvent.click(glean()); });
  mockGleanStatus = 'failed';
  mockGleanError = 'The model refused this Glean.';
  mockGleanData = { status: 'failed', error: 'The model refused this Glean.' };
  act(() => { mockSessionOptions.onLLMComplete(42, ''); });
  await waitFor(() => expect(screen.getByText('Thread page 57')).toBeInTheDocument());
  expect(mockSayRefusal).not.toHaveBeenCalled();
});

test('a session continuing a Glean-card thread shows Glean at once', async () => {
  renderAt('/voice?parent=42&glean=1');
  await screen.findByText("What's on your mind?");
  expect(glean()).toBeEnabled();
});

test('a Reflect session has no Glean button at any turn', async () => {
  renderAt('/voice');
  await screen.findByText("What's on your mind?");
  expect(screen.queryByText(/press Glean/)).toBeNull();
  expect(mockSessionOptions.entry).toBeNull();
  act(() => { mockSessionOptions.onEntrySaved(); });
  mockThreadParent = 55;
  mockPhase = 'playback';
  act(() => { mockSessionOptions.onLLMComplete(55, 'A reply.'); });
  expect(glean()).toBeNull();
});

test('the Glean button on the voice screen has no tooltip, in any state', async () => {
  // Peter, 2026-10-14. Screen readers still name and describe it.
  renderAt('/voice?glean=1');
  await screen.findByText('What are you up to today?');
  act(() => { mockSessionOptions.onEntrySaved(); });
  // Fake timers: a tooltip that opens after a pause would open here.
  jest.useFakeTimers();
  try {
    const hoverShowsNothing = (button) => {
      expect(button).not.toHaveAttribute('title');
      fireEvent.mouseEnter(button);
      fireEvent.mouseEnter(button.parentElement);
      fireEvent.focus(button);
      act(() => { jest.advanceTimersByTime(1000); });
      expect(screen.queryByRole('tooltip')).toBeNull();
    };
    // Waiting for the reply.
    expect(glean()).toBeDisabled();
    hoverShowsNothing(glean());
    expect(document.getElementById(glean().getAttribute('aria-describedby')))
      .toHaveTextContent("Glean waits for Loore's reply to your last message");
    // Ready.
    mockThreadParent = 55;
    act(() => { mockSessionOptions.onLLMComplete(55, 'A reply.'); });
    expect(glean()).toBeEnabled();
    hoverShowsNothing(glean());
    expect(document.getElementById(glean().getAttribute('aria-describedby')))
      .toHaveTextContent("Find today's tweets worth your time");
  } finally {
    jest.useRealTimers();
  }
});

test('a user with Glean off gets no Glean button, even from a Glean link', async () => {
  renderAt('/voice?parent=42&glean=1', { glean_enabled: false });
  await screen.findByText("What's on your mind?");
  expect(mockSessionOptions.entry).toBeNull();
  expect(glean()).toBeNull();
});
