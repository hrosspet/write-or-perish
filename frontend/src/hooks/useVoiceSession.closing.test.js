// The Voice page after Stop of a live conversation in which Loore has answered
// (docs/LIVE-CALL.md, "The closing turn"): it is ready again at once, plays
// Loore's closing words when they come, and never says "Thinking". The
// conversation, the recording, the polling and the speech are the test's.
let mockStreaming;
let mockStreamingOptions;
jest.mock('./useStreamingTranscription', () => ({
  useStreamingTranscription: (options) => { mockStreamingOptions = options; return mockStreaming; },
}));
jest.mock('./useLongRecordingWarning', () => {
  const armAlertContext = jest.fn();
  return { useLongRecordingWarning: () => ({ armAlertContext }) };
});
let mockPoll; // {url, options, answer}
jest.mock('./useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: (url, options) => {
    mockPoll.url = url;
    mockPoll.options = options;
    const { answer } = mockPoll;
    const isIts = url && answer && url === `/nodes/${answer.node_id}/llm-status`;
    return { data: isIts ? answer : null, status: isIts ? answer.status : null, error: null };
  },
}));
jest.mock('./useLlmTaskWarnings', () => ({ useLlmTaskWarnings: () => {} }));
let mockSpeech; // {node, options}
const mockSse = { reset: jest.fn(), disconnect: jest.fn(), reconnect: jest.fn() };
jest.mock('./useSSE', () => ({
  useTTSStreamSSE: (node, options) => { mockSpeech = { node, ...options }; return mockSse; },
}));
jest.mock('./useMediaSession', () => ({ useMediaSession: () => {} }));
jest.mock('./useOnlineStatus', () => ({ useOnlineStatus: () => true }));
const mockAudio = {
  isPlaying: false, waitingForChunks: false,
  stop: jest.fn(), pause: jest.fn(), warmup: jest.fn(), setGeneratingTTS: jest.fn(),
  loadAudioQueue: jest.fn(), appendChunkToQueue: jest.fn(), renameChapter: jest.fn(),
};
jest.mock('../contexts/AudioContext', () => ({ useAudio: () => mockAudio }));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast, removeToast: jest.fn() }),
}));
const mockPost = jest.fn();
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: (...args) => mockPost(...args), get: (...args) => mockGet(...args), delete: jest.fn(),
  },
}));
const mockErrorSound = jest.fn();
jest.mock('../utils/errorSound', () => ({ playErrorSound: () => mockErrorSound() }));
let mockSession;
jest.mock('../call/session', () => ({
  createSession: (options) => {
    mockSession = {
      options, wave: {}, open: jest.fn(), mute: jest.fn(), stop: jest.fn(), leave: jest.fn(),
    };
    return mockSession;
  },
}));

import { act, renderHook } from '@testing-library/react';
import { NOBODY_SPOKE_TEXT, useVoiceSession } from './useVoiceSession';

const WORDS = 'Then sleep on it tonight.';
const CLOSED = {
  reason: 'answered', closing: true, aloud: true, why: 'stopped', replyId: 14, entryId: 13, node: 13,
};
let given;
let hook;
let phases;
let now;

const flush = () => act(async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); }); // eslint-disable-line no-await-in-loop
const page = (options = {}) => {
  hook = renderHook(() => {
    const session = useVoiceSession({
      apiEndpoint: '/voice', aiUsage: 'chat', live: true, ...given, ...options,
    });
    phases.push(session.phase);
    return session;
  });
};
const recording = async (options) => {
  page(options);
  act(() => hook.result.current.handleStart());
  await flush();
};
const session = () => hook.result.current;
const isOver = (how) => act(() => mockSession.options.onOver({ node: null, ...how }));
const answers = (answer) => {
  mockPoll.answer = { node_id: 14, closing: true, aloud: true, ...answer };
  act(() => hook.rerender());
};
const sound = (index = 0) => act(async () => {
  await mockSpeech.onChunkReady({ audio_url: `/a${index}`, chunk_index: index, duration: 2 });
});
const urls = () => mockPost.mock.calls.map(([url]) => url);

beforeEach(() => {
  now = 1000000;
  jest.spyOn(Date, 'now').mockImplementation(() => now);
  phases = [];
  mockSession = null;
  mockPoll = {};
  mockSpeech = null;
  [mockPost, mockGet, mockAddToast, mockErrorSound, ...Object.values(mockSse), mockAudio.stop,
    mockAudio.setGeneratingTTS, mockAudio.loadAudioQueue].forEach((mock) => mock.mockReset());
  mockPost.mockResolvedValue({
    data: { call_id: 'c', parent_id: null, transcription: { value: 's', url: 'wss://x' } },
  });
  mockGet.mockResolvedValue({ data: {} });
  given = {
    onLLMComplete: jest.fn(), onLLMFailed: jest.fn(), onEntrySaved: jest.fn(),
    onApprovalPending: jest.fn(), onLiveNode: jest.fn(), onLiveOver: jest.fn(),
  };
  mockStreaming = {
    duration: 0, isPaused: false, isInterrupted: false,
    startStreaming: jest.fn(async () => true),
    stopStreaming: jest.fn(() => Promise.resolve()),
    cancelStreaming: jest.fn(), resumeStreaming: jest.fn(),
    along: {
      session: () => 's1', stream: () => ({}), mute: jest.fn(), goOn: jest.fn(), over: jest.fn(),
    },
  };
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true, value: { getUserMedia: jest.fn() },
  });
  window.AudioWorkletNode = window.AudioWorkletNode || function AudioWorkletNode() {};
  window.WebSocket = window.WebSocket || function WebSocket() {};
  window.EventSource = window.EventSource || function EventSource() {};
  window.AudioContext = function AudioContext() {
    Object.assign(this, {
      state: 'running', audioWorklet: {}, resume() {}, close: () => Promise.resolve(),
      createBufferSource: () => ({ connect() {}, start() {} }), createBuffer: () => ({}),
    });
  };
  window.history.replaceState(null, '', '/voice');
});
afterEach(() => {
  // Whatever happens to it, nobody waits, and nothing is said about it.
  expect(phases).not.toContain('processing');
  expect(mockErrorSound).not.toHaveBeenCalled();
  delete window.AudioContext;
  Date.now.mockRestore();
});

test('the page is ready at once, and says what Loore does; a reload goes on under it', async () => {
  await recording();
  isOver(CLOSED);
  expect(session().phase).toBe('ready');
  expect(session().isStopping).toBe(false);
  expect(session().closing).toMatchObject({ line: true, text: null });
  expect(mockPoll.url).toBe('/nodes/14/llm-status');
  expect(window.location.search).toBe('?parent=14');
  expect(mockStreaming.along.over).toHaveBeenCalled();
  // Text Mode doesn't open a node that may go away.
  expect(session().replyNodeId).toBe(null);
});

test('its words are played as they come, then its tools go on in silence', async () => {
  await recording();
  isOver(CLOSED);
  expect(mockSpeech.enabled).toBe(false);
  answers({ status: 'processing', tts_streaming: true });
  expect(mockSpeech).toMatchObject({ node: 14, enabled: true });
  await sound();
  expect(session().phase).toBe('playback');
  answers({ status: 'processing', tts_streaming: true, content: WORDS });
  expect(session().closing).toMatchObject({ line: true, text: WORDS });
  expect(session().replyNodeId).toBe(14);
  mockAudio.setGeneratingTTS.mockClear();
  act(() => mockSpeech.onAllComplete({ continuation_node_id: null, preview: WORDS }));
  expect(mockAudio.setGeneratingTTS.mock.calls).toEqual([[false]]);
  expect(given.onLLMComplete).not.toHaveBeenCalled();
  answers({ status: 'completed', content: WORDS });
  expect(session().closing).toMatchObject({ line: false, text: WORDS });
  // Its cards; and nothing more is read aloud, no waiting change either.
  expect(given.onLLMComplete).toHaveBeenCalledWith(14, WORDS, false);
  expect(mockGet).not.toHaveBeenCalled();
  expect(urls()).toEqual(['/call/start']);
  expect(session().phase).toBe('playback');
});

test('its speech is made after it: asked for as that of any reply', async () => {
  await recording();
  isOver(CLOSED);
  mockPost.mockResolvedValue({ status: 200, data: { tts_url: '/whole' } });
  answers({ status: 'completed', content: WORDS });
  await flush();
  expect(mockPost).toHaveBeenLastCalledWith('/nodes/14/tts');
  expect(mockAudio.loadAudioQueue.mock.calls[0][0][0]).toMatch(/\/whole$/);
  expect(session().phase).toBe('playback');
  expect(mockGet).not.toHaveBeenCalled();
});

test('its speech can\'t be made: its words are there', async () => {
  await recording();
  isOver(CLOSED);
  mockPost.mockRejectedValue({ response: { status: 500 } });
  answers({ status: 'completed', content: WORDS });
  await flush();
  expect(session()).toMatchObject({ phase: 'ready', hasError: false });
  expect(session().closing.text).toBe(WORDS);
});

test.each([
  ['not aloud', { ...CLOSED, aloud: false }, {}],
  ['no words, but something was done', CLOSED, { content: '(updating your memory…)' }],
])('%s: it is only shown', async (name, how, more) => {
  await recording();
  isOver(how);
  answers({ status: 'completed', content: WORDS, aloud: false, ...more });
  await flush();
  expect(urls()).toEqual(['/call/start']);
  expect(session().phase).toBe('ready');
  expect(session().closing).toMatchObject({ line: false, text: more.content || WORDS });
  expect(given.onLLMComplete).toHaveBeenCalledTimes(1);
});

test('the page listens for its speech, and there are no words after all', async () => {
  await recording();
  isOver(CLOSED);
  answers({ status: 'processing', tts_streaming: true });
  expect(mockSpeech.enabled).toBe(true);
  answers({ status: 'completed', aloud: false, content: '(updating your memory…)' });
  await flush();
  expect(mockSpeech.enabled).toBe(false);
  expect(mockAudio.setGeneratingTTS).toHaveBeenLastCalledWith(false);
});

test('Record before its voice has begun: it stays silent, and the conversation goes under it', async () => {
  await recording();
  isOver(CLOSED);
  answers({ status: 'processing', tts_streaming: true });
  await act(async () => { session().handleContinue(); });
  await flush();
  expect(session()).toMatchObject({ phase: 'recording', closing: null });
  expect(mockSse.disconnect).toHaveBeenCalled();
  expect(mockSpeech.enabled).toBe(false);
  expect(mockStreaming.startStreaming.mock.calls[1][0]).toBe(14);
  expect(mockPost).toHaveBeenLastCalledWith('/call/start', expect.objectContaining({ node_id: 14 }));
  expect(mockPoll.url).toBe(null);
  // An answer that was on its way.
  answers({ status: 'completed', content: WORDS });
  await flush();
  expect(session().phase).toBe('recording');
  expect(given.onLLMComplete).not.toHaveBeenCalled();
});

test('a usual reply after it is waited for as ever', async () => {
  await recording();
  isOver(CLOSED);
  answers({ status: 'completed', content: WORDS, aloud: false });
  act(() => session().handleStart());
  await flush();
  isOver({ reason: 'answered', replyId: 24, entryId: 23, node: 23 });
  expect(session()).toMatchObject({ phase: 'processing', closing: null });
  phases = [];
});

test('nothing to say: the thread goes on where it stood', async () => {
  await recording();
  isOver(CLOSED);
  act(() => mockPoll.options.onGone());
  expect(session()).toMatchObject({ phase: 'ready', replyNodeId: null });
  expect(session().closing).toBe(null);
  expect(window.location.search).toBe('?parent=13');
  expect(given.onLiveOver).toHaveBeenLastCalledWith({ reason: 'closed', node: 13 });
  await act(async () => { session().handleStart(); });
  await flush();
  expect(mockPost).toHaveBeenLastCalledWith('/call/start', expect.objectContaining({ node_id: 13 }));
});

test('it fails: nothing is said, the entry is saved', async () => {
  await recording();
  isOver(CLOSED);
  answers({ status: 'failed', error: 'down' });
  expect(session()).toMatchObject({ phase: 'ready', hasError: false });
  expect(session().closing).toBe(null);
  expect(session().getThreadParentId()).toBe(13);
  expect(mockAddToast).not.toHaveBeenCalled();
  expect(given.onLLMFailed).not.toHaveBeenCalled();
});

test('left out: ready again; a change that waits is shown', async () => {
  await recording();
  isOver({ reason: 'stopped', code: 'monthly_spend_limit_reached', node: 13 });
  expect(session()).toMatchObject({ phase: 'ready', closing: null });
  expect(mockAddToast).not.toHaveBeenCalled();
  expect(given.onApprovalPending).not.toHaveBeenCalled();
  act(() => session().handleStart());
  await flush();
  isOver({ reason: 'stopped', code: 'approval_pending', node: 13 });
  expect(given.onApprovalPending).toHaveBeenCalledTimes(1);
});

test('nobody spoke for three minutes: said, and Loore closes', async () => {
  await recording();
  isOver({ ...CLOSED, why: 'quiet', entryId: null, node: 12 });
  expect(mockAddToast).toHaveBeenCalledWith(NOBODY_SPOKE_TEXT, 8000);
  expect(session().closing.line).toBe(true);
});

test.each([[{ tools: false }, false], [{}, undefined]])(
  'whether Loore has tools there, from either way of Stop: %j', async (more, tools) => {
    await recording();
    isOver({ ...CLOSED, ...more });
    expect(session().closing).toMatchObject({ line: true });
    expect(session().closing.tools).toBe(tools);
    act(() => mockPoll.options.onGone());
    act(() => session().handleStart());
    await flush();
    isOver({ reason: 'recording', why: 'finalize', parentId: 12 });
    await act(async () => {
      await mockStreamingOptions.onComplete({
        content: 'And then', llmNodeId: 14, userNodeId: 13, closing: true, aloud: true, ...more,
      });
    });
    expect(session().closing).toMatchObject({ line: true });
    expect(session().closing.tools).toBe(tools);
  });

test('the recording supplied missing words: never "Thinking", and live ran until Stop', async () => {
  await recording();
  act(() => session().handleStop());
  isOver({ reason: 'recording', why: 'finalize', parentId: 12 });
  expect(mockStreaming.stopStreaming).toHaveBeenCalledWith({ parent_id: 12 });
  await act(async () => {
    await mockStreamingOptions.onComplete({
      content: 'And then', llmNodeId: 14, userNodeId: 13, closing: true, aloud: true,
    });
  });
  expect(session().phase).toBe('ready');
  expect(session().closing.line).toBe(true);
  expect(mockPoll.url).toBe('/nodes/14/llm-status');
  expect(given.onEntrySaved).toHaveBeenLastCalledWith(undefined);
  act(() => mockPoll.options.onGone());
  expect(session().getThreadParentId()).toBe(13);
});

test('the same, left out, and a sound without words is said', async () => {
  await recording();
  act(() => session().handleStop());
  isOver({ reason: 'recording', why: 'finalize', parentId: 12 });
  await act(async () => {
    await mockStreamingOptions.onComplete({
      content: '*Note: No words were transcribed*', llmNodeId: null, userNodeId: 13, closing: true,
      aloud: false, warning: 'No words.',
    });
  });
  expect(session()).toMatchObject({ phase: 'ready', closing: null });
  expect(session().getThreadParentId()).toBe(13);
  expect(mockAddToast).toHaveBeenCalledWith('No words.', 8000);
  expect(given.onEntrySaved).toHaveBeenLastCalledWith({ noText: true, warning: true });
  // Then Glean is offered again.
  expect(given.onLiveOver).toHaveBeenLastCalledWith({ reason: 'closed', node: 13 });
  expect(given.onLiveOver.mock.invocationCallOrder[0])
    .toBeGreaterThan(given.onEntrySaved.mock.invocationCallOrder[0]);
  expect(urls()).toEqual(['/call/start']);
});

test('a promised change is refused, and there is no entry: it is said', async () => {
  await recording();
  act(() => session().handleStop());
  isOver({ reason: 'recording', why: 'finalize', parentId: 12 });
  given.onEntrySaved.mockClear();
  await act(async () => {
    await mockStreamingOptions.onComplete({
      content: '', llmNodeId: null, userNodeId: null, warning: 'The limit.',
    });
  });
  expect(session()).toMatchObject({ phase: 'ready', closing: null });
  expect(mockAddToast).toHaveBeenCalledWith('The limit.', 8000);
  expect(given.onEntrySaved).not.toHaveBeenCalled();
  expect(urls()).toEqual(['/call/start']);
  phases = [];
});

test('live gave way before Stop: the server is told that Loore has to answer', async () => {
  await recording();
  isOver({ reason: 'recording', why: 'slow', parentId: 12, gaveWay: true });
  act(() => session().handleStop());
  expect(mockStreaming.stopStreaming).toHaveBeenCalledWith({ parent_id: 12, gave_way: true });
});

test('a recording that is gone on with after a reload: the same', async () => {
  page();
  act(() => session().handleResumeSession({
    sessionId: 's1', draftId: 5, chunkCount: 4, parentId: 12, mimeType: 'audio/webm',
  }));
  act(() => session().handleStop());
  expect(mockSession).toBe(null);
  expect(mockStreaming.stopStreaming).toHaveBeenCalledWith({ parent_id: 12, gave_way: true });
});

test('the second tap of a double tap on Stop is no Record', async () => {
  await recording();
  act(() => session().handleStop());
  now += 150;
  isOver(CLOSED);
  now += 150;
  act(() => session().handleStart());
  act(() => session().handleContinue());
  expect(session().phase).toBe('ready');
  now += 400;
  act(() => session().handleContinue());
  expect(session().phase).toBe('recording');
});
