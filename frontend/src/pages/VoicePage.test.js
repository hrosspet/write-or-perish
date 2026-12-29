// Voice mode records only where a reply may follow (2026-10-01). When AI
// usage keeps the account (a fresh thread) or the thread Voice continues
// away from AI, the Voice screen explains instead of offering the record
// button, and says where to change it.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: jest.fn() }),
}));
const mockGet = jest.fn();
const mockDelete = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: jest.fn(),
    delete: (...args) => mockDelete(...args),
  },
}));
let mockSessionOptions;
let mockPhase;
let mockLiveCall;
const mockUseVoiceSession = jest.fn();
const mockHandleStart = jest.fn();
const mockHandleResumeSession = jest.fn();
const mockPlay = jest.fn();
jest.mock('../hooks/useVoiceSession', () => ({
  useVoiceSession: (options) => {
    mockSessionOptions = options;
    mockUseVoiceSession(options);
    return {
      phase: mockPhase, isStopping: false, hasError: false, isOnline: true,
      streaming: { isPaused: false, isInterrupted: false, duration: 0 },
      audio: { isPlaying: false, pause: jest.fn(), play: mockPlay },
      handleStart: mockHandleStart, handleStop: jest.fn(),
      handleContinue: jest.fn(), handleResumeSession: mockHandleResumeSession,
      handleCancelProcessing: jest.fn(), setThreadParentId: jest.fn(),
      handleResumeRecording: jest.fn(), liveCall: mockLiveCall,
    };
  },
}));
jest.mock('../components/OfflineBanner', () => () => null);
jest.mock('../components/ProposalInline', () => () => null);

import React from 'react';
import { render, screen, act, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import VoicePage, { VOICE_NEEDS_AI_TEXT, FINISH_WITHOUT_REPLY_TEXT } from './VoicePage';
import { WELCOME_QUESTION } from '../utils/entryPrompt';
import { RECORDING_DEVICE_KEY } from '../utils/recordingDevice';
import { AUDIO_ARRIVED, holdRecording } from '../utils/unsentAudio';

const byThisPage = { params: { device_key: RECORDING_DEVICE_KEY } };

// GET answers by URL: the interrupted-recording check (useInterruptedRecovery)
// and /voice/availability (keyed by its parent param, '' for none).
const answerGets = ({ interrupted = [], availability = {} } = {}) => {
  mockGet.mockImplementation((url, config) => {
    if (url === '/drafts/interrupted') {
      return Promise.resolve({ data: interrupted });
    }
    if (url === '/voice/availability') {
      const parent = config?.params?.parent;
      const key = parent == null ? '' : String(parent);
      return Promise.resolve({ data: availability[key] || { allowed: true } });
    }
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
};

const mockMarkHasOwnEntries = jest.fn();
const renderAt = (path, user) => {
  mockUserCtx = {
    user: { username: 'alice', ...user },
    markHasOwnEntries: mockMarkHasOwnEntries,
  };
  return render(
    <MemoryRouter initialEntries={[path]}>
      <VoicePage />
    </MemoryRouter>,
  );
};

beforeEach(() => {
  mockGet.mockReset();
  mockDelete.mockReset();
  mockDelete.mockResolvedValue({ data: {} });
  mockUseVoiceSession.mockReset();
  mockMarkHasOwnEntries.mockReset();
  mockHandleStart.mockReset();
  mockHandleResumeSession.mockReset();
  mockPlay.mockReset();
  mockSessionOptions = null;
  mockPhase = 'ready';
  answerGets();
});

test('a fresh thread on an account set to None explains instead of recording', async () => {
  renderAt('/voice', { default_ai_usage: 'none' });

  expect(await screen.findByText('Voice mode needs AI')).toBeInTheDocument();
  expect(screen.getByText(VOICE_NEEDS_AI_TEXT.account)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Account settings' }))
    .toHaveAttribute('href', '/account#ai-usage');
  expect(screen.queryByText("What's on your mind?")).not.toBeInTheDocument();
  expect(mockUseVoiceSession).not.toHaveBeenCalled();
  // Only the interrupted-recording check: the account decides here.
  expect(mockGet).toHaveBeenCalledTimes(1);
  expect(mockGet).toHaveBeenCalledWith('/drafts/interrupted', byThisPage);
});

test('a fresh thread on a chat account records', async () => {
  renderAt('/voice', { default_ai_usage: 'chat' });

  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(screen.queryByText('Voice mode needs AI')).not.toBeInTheDocument();
});

test('one way to speak: Record is the same for those who have live calls', async () => {
  const { container, unmount } = renderAt('/voice', { default_ai_usage: 'chat' });
  await screen.findByRole('button', { name: 'Record' });
  const { innerHTML } = container;
  expect(mockSessionOptions.live).toBe(false);
  unmount();

  const live = renderAt('/voice', { default_ai_usage: 'chat', live_call: true, craft_mode: true });
  fireEvent.click(await screen.findByRole('button', { name: 'Record' }));
  expect(mockHandleStart).toHaveBeenCalled();
  expect(live.container.innerHTML).toBe(innerHTML);
  expect(mockSessionOptions).toMatchObject({ live: true, craftMode: true });
});

test('while it records, they see the conversation; everybody else the page as it was', async () => {
  // The line is drawn on a canvas, which jsdom doesn't have.
  jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  mockPhase = 'recording';
  mockLiveCall = {
    phase: 'live', wave: null, alone: null, muted: false, mute: jest.fn(),
    view: { state: 'speaking', loore: 'What did you do with it?' },
  };
  const { unmount } = renderAt('/voice', { default_ai_usage: 'chat', live_call: true });
  expect(await screen.findByText('What did you do with it?')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Mute' })).toBeInTheDocument();
  expect(screen.getByText('Text Mode')).toBeInTheDocument();
  unmount();

  renderAt('/voice', { default_ai_usage: 'chat' });
  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Mute' })).not.toBeInTheDocument();
});

test('what a conversation leaves in an interrupted recording is offered at once', async () => {
  renderAt('/voice', { default_ai_usage: 'chat', live_call: true });
  await screen.findByRole('button', { name: 'Record' });
  const asked = () => mockGet.mock.calls.filter(([url]) => url === '/drafts/interrupted').length;
  expect(asked()).toBe(1);
  await act(async () => { await mockSessionOptions.onInterruptedLeft(); });
  expect(asked()).toBe(2);
});

// A.254: the account is read again when a new conversation opens, and when
// the page comes back to the front.
test('a fresh thread reads the account again, a thread\'s own does not', async () => {
  const refreshAccountDefaults = jest.fn();
  mockUserCtx = { user: { username: 'alice', default_ai_usage: 'chat' }, refreshAccountDefaults };
  const at = (path) => (
    <MemoryRouter key={path} initialEntries={[path]}><VoicePage /></MemoryRouter>
  );
  const { rerender } = render(at('/voice?parent=42'));
  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(refreshAccountDefaults).not.toHaveBeenCalled();
  rerender(at('/voice'));
  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(refreshAccountDefaults).toHaveBeenCalledTimes(1);
});

test('the account set to None elsewhere does not take a running recording away', async () => {
  let ends = 0;
  mockUseVoiceSession.mockImplementation(() => {
    // eslint-disable-next-line react-hooks/rules-of-hooks
    React.useEffect(() => () => { ends += 1; }, []);
  });
  mockPhase = 'recording';
  const page = () => <MemoryRouter initialEntries={['/voice']}><VoicePage /></MemoryRouter>;
  mockUserCtx = { user: { username: 'alice', default_ai_usage: 'chat' } };
  const { rerender } = render(page());
  await waitFor(() => expect(mockUseVoiceSession).toHaveBeenCalled());

  mockUserCtx = { user: { username: 'alice', default_ai_usage: 'none' } };
  rerender(page());
  expect(ends).toBe(0);
  expect(screen.queryByText('Voice mode needs AI')).not.toBeInTheDocument();
  // Nothing runs any more: Voice says why it can't record now.
  mockPhase = 'ready';
  rerender(page());
  expect(await screen.findByText(VOICE_NEEDS_AI_TEXT.account)).toBeInTheDocument();
  expect(ends).toBe(0);
});

test('a thread set to None explains, with the way back to it', async () => {
  answerGets({ availability: { 42: {
    allowed: false, code: 'ai_usage_none', scope: 'thread', error: 'x',
  } } });
  renderAt('/voice?parent=42', { default_ai_usage: 'chat' });

  expect(await screen.findByText(VOICE_NEEDS_AI_TEXT.thread)).toBeInTheDocument();
  expect(mockGet).toHaveBeenCalledWith('/voice/availability',
    { params: { parent: '42' } });
  expect(screen.getByRole('link', { name: 'Back to the thread' }))
    .toHaveAttribute('href', '/node/42');
  expect(screen.getByRole('link', { name: 'Account settings' }))
    .toHaveAttribute('href', '/account#ai-usage');
  expect(mockUseVoiceSession).not.toHaveBeenCalled();
});

test('the thread decides when continuing, not the account', async () => {
  answerGets({ availability: { 7: { allowed: true } } });
  renderAt('/voice?resume=7&parent=7', { default_ai_usage: 'none' });

  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(mockGet).toHaveBeenCalledWith('/voice/availability',
    { params: { parent: '7' } });
});

test('nothing is recorded or offered while the server is asked', () => {
  mockGet.mockReturnValue(new Promise(() => {}));
  renderAt('/voice?parent=42', { default_ai_usage: 'chat' });

  expect(screen.queryByText("What's on your mind?")).not.toBeInTheDocument();
  expect(screen.queryByText('Voice mode needs AI')).not.toBeInTheDocument();
  expect(mockUseVoiceSession).not.toHaveBeenCalled();
});

test('when the server cannot be asked, recording is offered', async () => {
  // The server still refuses a turn it may not reply to (init's 403).
  mockGet.mockRejectedValue(new Error('Network Error'));
  renderAt('/voice?parent=42', { default_ai_usage: 'chat' });

  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
});

test("a refusal when recording starts brings the explanation", async () => {
  renderAt('/voice', { default_ai_usage: 'chat' });
  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();

  act(() => { mockSessionOptions.onAiUsageRefused('account'); });

  expect(screen.getByText(VOICE_NEEDS_AI_TEXT.account)).toBeInTheDocument();
  expect(screen.queryByText("What's on your mind?")).not.toBeInTheDocument();
});

// An interrupted recording (a reload or a closed tab mid-recording, in Voice
// or Write-page dictation) can be finished or discarded only on this page,
// so it is offered where Voice mode is blocked too, before the block.
const INTERRUPTED = {
  id: 5, session_id: 'sess-1', parent_id: null, label: 'Voice',
  content: '', chunk_count: 3, has_stored_chunks: true,
  streaming_mime_type: 'audio/webm',
};

test('where Voice mode is blocked, an interrupted recording is offered first', async () => {
  answerGets({
    interrupted: [INTERRUPTED],
    availability: { '': { allowed: false, scope: 'account', code: 'ai_usage_none' } },
  });
  renderAt('/voice', { default_ai_usage: 'none' });

  expect(await screen.findByText('Unfinished Voice recording')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Continue recording' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Discard' })).toBeInTheDocument();
  // What Continue leads to, asked for the thread the recording continues
  // (none here: the account decides).
  expect(await screen.findByText(FINISH_WITHOUT_REPLY_TEXT)).toBeInTheDocument();
  expect(mockGet).toHaveBeenCalledWith('/voice/availability', {});
  expect(screen.queryByText('Voice mode needs AI')).not.toBeInTheDocument();
  // No ?resume= reply is played, nothing records.
  expect(mockSessionOptions.initialLlmNodeId).toBeNull();
  expect(mockHandleStart).not.toHaveBeenCalled();
  expect(mockHandleResumeSession).not.toHaveBeenCalled();
});

test('discarding it deletes the recording and leaves the explanation', async () => {
  answerGets({
    interrupted: [INTERRUPTED],
    availability: { '': { allowed: false, scope: 'account', code: 'ai_usage_none' } },
  });
  renderAt('/voice', { default_ai_usage: 'none' });

  fireEvent.click(await screen.findByRole('button', { name: 'Discard' }));

  expect(await screen.findByText(VOICE_NEEDS_AI_TEXT.account)).toBeInTheDocument();
  expect(mockDelete).toHaveBeenCalledWith('/drafts/streaming/sess-1/discard', byThisPage);
  expect(screen.queryByText('Unfinished Voice recording')).not.toBeInTheDocument();
  expect(mockHandleResumeSession).not.toHaveBeenCalled();
  expect(mockHandleStart).not.toHaveBeenCalled();
});

test('continuing finishes that recording; then the page explains, with no record button', async () => {
  answerGets({
    interrupted: [{ ...INTERRUPTED, parent_id: 42 }],
    availability: { 42: { allowed: false, scope: 'thread', code: 'ai_usage_none' } },
  });
  mockHandleResumeSession.mockImplementation(() => { mockPhase = 'recording'; });
  const { rerender } = renderAt('/voice?parent=42', { default_ai_usage: 'chat' });

  expect(await screen.findByText(FINISH_WITHOUT_REPLY_TEXT)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Continue recording' }));

  // The interrupted session is resumed: no fresh turn is started.
  expect(mockHandleResumeSession).toHaveBeenCalledWith({
    sessionId: 'sess-1', draftId: 5, chunkCount: 3, parentId: 42,
    mimeType: 'audio/webm',
  });
  expect(mockHandleStart).not.toHaveBeenCalled();
  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();

  // Finalize saved it as an entry without a reply: back to ready, where
  // the block stands instead of the record button.
  mockPhase = 'ready';
  rerender(
    <MemoryRouter initialEntries={['/voice?parent=42']}>
      <VoicePage />
    </MemoryRouter>,
  );
  expect(await screen.findByText(VOICE_NEEDS_AI_TEXT.thread)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Back to the thread' }))
    .toHaveAttribute('href', '/node/42');
  expect(screen.queryByText("What's on your mind?")).not.toBeInTheDocument();
  expect(mockHandleStart).not.toHaveBeenCalled();
});

test('where the recording continues a thread that lets AI reply, no note is added', async () => {
  answerGets({
    interrupted: [{ ...INTERRUPTED, parent_id: 9 }],
    availability: { 9: { allowed: true } },
  });
  renderAt('/voice', { default_ai_usage: 'none' });

  expect(await screen.findByText('Unfinished Voice recording')).toBeInTheDocument();
  await waitFor(() => expect(mockGet).toHaveBeenCalledWith(
    '/voice/availability', { params: { parent: 9 } }));
  expect(screen.queryByText(FINISH_WITHOUT_REPLY_TEXT)).not.toBeInTheDocument();
});

// A.247: all of the list is offered, one after the other, also what another
// tab or device holds, and parts that reached Loore late.
const OFFERED = 'Unfinished Voice recording';
const NOTE = 'This part of a recording reached Loore after it had ended.';
const ELSEWHERE = {
  ...INTERRUPTED, id: 6, session_id: 'sess-6', live_elsewhere: true,
};
const ELSEWHERE_TITLE = 'You have a recording open in another tab or on another device.';
const recordsOnly = (family) => {
  window.MediaRecorder = { isTypeSupported: (type) => type === family };
};
afterEach(() => { delete window.MediaRecorder; });

test('after Discard and "Leave it there" the next recording is offered', async () => {
  recordsOnly('audio/webm');
  answerGets({ interrupted: [{ ...INTERRUPTED, recovered: true, note: NOTE }, ELSEWHERE] });
  renderAt('/voice', { default_ai_usage: 'chat' });

  expect(await screen.findByText(OFFERED)).toBeInTheDocument();
  expect(screen.getByText(NOTE)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Discard' }));

  expect(await screen.findByText(ELSEWHERE_TITLE)).toBeInTheDocument();
  expect(screen.getByText('Continue it here, and it stops there.')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Discard' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Leave it there' }));

  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(mockDelete).toHaveBeenCalledTimes(1);
  expect(mockHandleResumeSession).not.toHaveBeenCalled();
});

test('"Continue here" takes the recording from the other device', async () => {
  recordsOnly('audio/webm');
  answerGets({ interrupted: [ELSEWHERE] });
  renderAt('/voice', { default_ai_usage: 'chat' });

  fireEvent.click(await screen.findByRole('button', { name: 'Continue here' }));

  expect(mockHandleResumeSession).toHaveBeenCalledWith({
    sessionId: 'sess-6', draftId: 6, chunkCount: 3, parentId: null,
    mimeType: 'audio/webm', takeOver: true,
  });
});

test('one held elsewhere in a format this browser does not record is left out', async () => {
  recordsOnly('audio/webm');
  answerGets({ interrupted: [{ ...ELSEWHERE, streaming_mime_type: 'audio/mp4' }] });
  renderAt('/voice', { default_ai_usage: 'chat' });

  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
});

test('one that was left behind is offered in any format: it can be discarded', async () => {
  recordsOnly('audio/webm');
  answerGets({ interrupted: [{ ...INTERRUPTED, streaming_mime_type: 'audio/mp4' }] });
  renderAt('/voice', { default_ai_usage: 'chat' });

  expect(await screen.findByText(OFFERED)).toBeInTheDocument();
});

test('a Discard that fails says so, and the recording stays on offer', async () => {
  answerGets({ interrupted: [INTERRUPTED] });
  mockDelete.mockRejectedValueOnce(new Error('Network Error'));
  renderAt('/voice', { default_ai_usage: 'chat' });

  fireEvent.click(await screen.findByRole('button', { name: 'Discard' }));

  expect(await screen.findByText("The recording couldn't be discarded. Please try again."))
    .toBeInTheDocument();
  expect(screen.getByText(OFFERED)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
});

test('the reply plays on once nothing is offered any more, not into a recording', async () => {
  mockPhase = 'playback';
  answerGets({ interrupted: [INTERRUPTED, { ...INTERRUPTED, id: 6, session_id: 'sess-6' }] });
  const { unmount } = renderAt('/voice', { default_ai_usage: 'chat' });
  fireEvent.click(await screen.findByRole('button', { name: 'Discard' }));
  await waitFor(() => expect(mockDelete).toHaveBeenCalledTimes(1));
  expect(mockPlay).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole('button', { name: 'Discard' }));
  await waitFor(() => expect(mockPlay).toHaveBeenCalledTimes(1));
  unmount();

  mockDelete.mockRejectedValueOnce(new Error('Network Error'));
  renderAt('/voice', { default_ai_usage: 'chat' });
  fireEvent.click(await screen.findByRole('button', { name: 'Discard' }));
  await screen.findByText("The recording couldn't be discarded. Please try again.");
  fireEvent.click(screen.getByRole('button', { name: 'Continue recording' }));
  await waitFor(() => expect(screen.queryByText(OFFERED)).not.toBeInTheDocument());
  expect(mockPlay).toHaveBeenCalledTimes(1);
});

// #127: what this browser kept of a recording reaches Loore while Voice is
// open: the recording is offered then too.
test('a recording whose last audio has just arrived is offered, and none twice', async () => {
  answerGets({ interrupted: [INTERRUPTED] });
  renderAt('/voice', { default_ai_usage: 'chat' });
  fireEvent.click(await screen.findByRole('button', { name: 'Discard' }));
  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();

  answerGets({ interrupted: [INTERRUPTED, { ...INTERRUPTED, id: 6, session_id: 'sess-6' }] });
  await act(async () => { window.dispatchEvent(new Event(AUDIO_ARRIVED)); });
  fireEvent.click(await screen.findByRole('button', { name: 'Discard' }));
  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(mockDelete.mock.calls.map(([url]) => url)).toEqual([
    '/drafts/streaming/sess-1/discard', '/drafts/streaming/sess-6/discard']);
});

test('one that this page still sends is offered once it has arrived', async () => {
  const letGo = holdRecording('sess-1');
  answerGets({ interrupted: [INTERRUPTED] });
  renderAt('/voice', { default_ai_usage: 'chat' });
  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(screen.queryByText(OFFERED)).not.toBeInTheDocument();
  letGo();
  await act(async () => { window.dispatchEvent(new Event(AUDIO_ARRIVED)); });
  expect(await screen.findByText(OFFERED)).toBeInTheDocument();
});

test('one that arrives in the middle of a conversation is offered after it', async () => {
  mockPhase = 'playback';
  renderAt('/voice', { default_ai_usage: 'chat' });
  await waitFor(() => expect(mockUseVoiceSession).toHaveBeenCalled());
  answerGets({ interrupted: [INTERRUPTED] });
  await act(async () => { window.dispatchEvent(new Event(AUDIO_ARRIVED)); });
  expect(screen.queryByText(OFFERED)).not.toBeInTheDocument();

  mockPhase = 'ready';
  await act(async () => { mockSessionOptions.onEntrySaved({}); });
  expect(await screen.findByText(OFFERED)).toBeInTheDocument();
});

// #391: a fresh Voice session asks the welcome page's question until the
// user has written an entry in Loore; the first reply ends that.
test("a newcomer's fresh session asks the welcome question", async () => {
  renderAt('/voice', { default_ai_usage: 'chat', has_own_entries: false });

  expect(await screen.findByText(WELCOME_QUESTION)).toBeInTheDocument();
  expect(screen.queryByText("What's on your mind?")).not.toBeInTheDocument();
});

test('once they have written, a fresh session asks the everyday question', async () => {
  renderAt('/voice', { default_ai_usage: 'chat', has_own_entries: true });

  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(screen.queryByText(WELCOME_QUESTION)).not.toBeInTheDocument();
});

test('continuing a thread keeps the everyday question', async () => {
  answerGets({ availability: { 7: { allowed: true } } });
  renderAt('/voice?parent=7', { default_ai_usage: 'chat', has_own_entries: false });

  expect(await screen.findByText("What's on your mind?")).toBeInTheDocument();
  expect(screen.queryByText(WELCOME_QUESTION)).not.toBeInTheDocument();
});

test('the server saving the recording marks the user as having written, reply or not', async () => {
  renderAt('/voice', { default_ai_usage: 'chat', has_own_entries: false });
  await screen.findByText(WELCOME_QUESTION);
  expect(mockMarkHasOwnEntries).not.toHaveBeenCalled();

  // The session reports a saved entry before any reply exists; the reply
  // can fail or be skipped afterwards without taking the entry back.
  act(() => { mockSessionOptions.onEntrySaved(); });
  expect(mockMarkHasOwnEntries).toHaveBeenCalledTimes(1);
});
