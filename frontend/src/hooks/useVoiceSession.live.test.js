// The Voice page's session with the live conversation (docs/LIVE-CALL.md):
// one press on Record starts both, one Stop ends both, and whatever happens
// to the conversation the recording goes on as today's. The conversation
// itself (call/session.js) and the recording are played by the test.
let mockStreaming;
let mockStreamingOptions;
jest.mock('./useStreamingTranscription', () => ({
  useStreamingTranscription: (options) => { mockStreamingOptions = options; return mockStreaming; },
}));
jest.mock('./useLongRecordingWarning', () => {
  const armAlertContext = jest.fn();
  return { useLongRecordingWarning: () => ({ armAlertContext }) };
});
let mockPolled;
let mockReply;
jest.mock('./useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: (url) => { mockPolled = url; return mockReply; },
}));
jest.mock('./useLlmTaskWarnings', () => ({ useLlmTaskWarnings: () => {} }));
let mockSpeech;
jest.mock('./useSSE', () => {
  const sse = { reset: jest.fn(), disconnect: jest.fn() };
  return { useTTSStreamSSE: (id, options) => { mockSpeech = options; return sse; } };
});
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
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args), get: jest.fn(), delete: jest.fn() },
}));
const mockSay = jest.fn();
jest.mock('../utils/threadLength', () => ({
  ...jest.requireActual('../utils/threadLength'),
  soundThenSay: (...args) => mockSay(...args), primeSpeech: jest.fn(), stopSpeaking: jest.fn(),
}));
let mockSession;
jest.mock('../call/session', () => ({
  createSession: (options) => {
    mockSession = {
      options, wave: {}, open: jest.fn(), mute: jest.fn(), stop: jest.fn(), leave: jest.fn(),
      askAgain: jest.fn(),
    };
    return mockSession;
  },
}));

import { act, renderHook } from '@testing-library/react';
import { NOBODY_SPOKE_TEXT, useVoiceSession } from './useVoiceSession';
import { AI_USAGE_REFUSAL, REFUSAL_SENTENCES } from '../utils/spokenRefusal';

const STARTED = {
  data: { call_id: 'c', parent_id: null, transcription: { value: 's', url: 'wss://x' } },
};
let given;
let records;

const flush = () => act(async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); }); // eslint-disable-line no-await-in-loop
const hook = (options = {}) => renderHook(() => useVoiceSession({
  apiEndpoint: '/voice', aiUsage: 'chat', live: true, model: 'gpt-5', ...given, ...options,
}));
const page = (options) => hook(options).result;
const recordingHook = async (options) => {
  const all = hook(options);
  act(() => all.result.current.handleStart());
  await flush();
  return all;
};
const recording = async (options) => (await recordingHook(options)).result;
const view = (now) => act(() => mockSession.options.onView({
  state: 'listening', words: null, loore: null, note: null, node: null, ...now,
}));
const isOver = (how) => act(() => mockSession.options.onOver({ node: null, ...how }));

beforeEach(() => {
  records = true;
  mockSession = null;
  mockPolled = null;
  mockReply = { data: null, status: 'idle', error: null };
  [mockPost, mockAddToast, mockSay, mockAudio.stop, mockAudio.loadAudioQueue,
    mockAudio.appendChunkToQueue].forEach((mock) => mock.mockReset());
  mockPost.mockResolvedValue(STARTED);
  given = {
    onAiUsageRefused: jest.fn(), onEntrySaved: jest.fn(), onApprovalPending: jest.fn(),
    onLiveNode: jest.fn(), onLiveOver: jest.fn(), onInterruptedLeft: jest.fn(),
  };
  mockStreaming = {
    duration: 0, isPaused: false, isInterrupted: false,
    startStreaming: jest.fn(async () => records),
    stopStreaming: jest.fn(() => Promise.resolve()),
    cancelStreaming: jest.fn(), resumeStreaming: jest.fn(),
    pauseRecording: jest.fn(), resumeRecording: jest.fn(),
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
afterEach(() => { delete window.AudioContext; });

test('one press starts the recording and asks for the conversation; nothing waits for it', async () => {
  mockPost.mockReturnValue(new Promise(() => {}));
  const result = await recording({ initialParentId: 7 });
  expect(mockPost).toHaveBeenCalledWith('/call/start', { node_id: 7 });
  expect(mockStreaming.startStreaming).toHaveBeenCalledWith(
    7, { audio: expect.objectContaining({ echoCancellation: true }), live: true });
  expect(mockSession.options).toMatchObject({ nodeId: 7, entry: null });
  expect(mockSession.open).toHaveBeenCalled();
  expect(result.current.phase).toBe('recording');
  expect(result.current.liveCall.phase).toBe('starting');
});

test('without the switch the recording is asked for as ever, and nothing else', async () => {
  const result = await recording({ live: false, initialParentId: 7 });
  expect(mockStreaming.startStreaming.mock.calls).toEqual([[7]]);
  expect(mockPost).not.toHaveBeenCalled();
  expect(mockSession).toBe(null);
  act(() => result.current.handleStop());
  expect(mockStreaming.stopStreaming).toHaveBeenCalledWith(
    { model: 'gpt-5', parent_id: 7 });
  expect(mockStreaming.along.goOn).not.toHaveBeenCalled();
});

test('a browser that can\'t listen live records', async () => {
  delete window.AudioContext;
  const result = await recording();
  expect(mockStreaming.startStreaming.mock.calls).toEqual([[null]]);
  expect(result.current.liveCall).toMatchObject({ phase: null, alone: 'refused' });
  act(() => result.current.handleStop());
  expect(mockStreaming.stopStreaming).toHaveBeenCalled();
});

test('refused by the server (spending, AI usage, a waiting change): no conversation is left open', async () => {
  records = false;
  const result = await recording();
  expect(mockSession).toBe(null);
  expect(result.current.liveCall.phase).toBe(null);
  // The refusal itself is the recording's, as ever.
  act(() => mockStreamingOptions.onError({ startup: true, aiUsageRefused: true }));
  expect(result.current.phase).toBe('ready');
});

test('the thread grows while they talk: a reload, and the next turn, go on at its end', async () => {
  const result = await recording();
  view({ node: 11 });
  view({ node: 12, state: 'speaking' });
  expect(window.location.search).toBe('?parent=12');
  expect(result.current.getThreadParentId()).toBe(12);
  expect(given.onEntrySaved).toHaveBeenCalledTimes(1);
  expect(given.onLiveNode.mock.calls).toEqual([[11], [12]]);
});

test('Stop goes to the conversation; its answer is followed as the one after a recording', async () => {
  const result = await recording();
  act(() => result.current.handleStop());
  expect(mockSession.stop).toHaveBeenCalled();
  expect(result.current.isStopping).toBe(true);
  expect(mockStreaming.stopStreaming).not.toHaveBeenCalled();
  isOver({ reason: 'answered', replyId: 14, entryId: 13, node: 13 });
  expect(mockStreaming.along.over).toHaveBeenCalled();
  expect(result.current.phase).toBe('processing');
  expect(result.current.isStopping).toBe(false);
  expect(mockPolled).toBe('/nodes/14/llm-status');
  // Asked for once: no second reply for the same words.
  expect(mockPost.mock.calls.map(([url]) => url)).toEqual(['/call/start']);
  expect(mockStreaming.stopStreaming).not.toHaveBeenCalled();
});

test('Stop while Loore thinks on: what it had said aloud is not played again', async () => {
  const result = await recording();
  act(() => result.current.handleStop());
  isOver({
    reason: 'answered', replyId: 14, entryId: 13, node: 14, heard: [{ node: 14, url: '/moment.mp3' }],
  });
  await act(() => mockSpeech.onChunkReady({ audio_url: '/moment.mp3', chunk_index: 0, duration: 1 }));
  expect(mockAudio.loadAudioQueue).not.toHaveBeenCalled();
  expect(result.current.phase).toBe('processing');
  await act(() => mockSpeech.onChunkReady({ audio_url: '/answer.mp3', chunk_index: 1, duration: 4 }));
  expect(mockAudio.loadAudioQueue.mock.calls.map(([urls]) => urls)).toEqual([['/answer.mp3']]);
  expect(result.current.phase).toBe('playback');
});

test('and the step it said is written already: its speech is not asked for as a whole', async () => {
  const { result, rerender } = await recordingHook();
  mockReply = {
    data: { node_id: 14, content: 'Give me a moment.', continuation_node_id: 15 }, status: 'completed', error: null,
  };
  act(() => result.current.handleStop());
  isOver({
    reason: 'answered', replyId: 14, entryId: 13, node: 14, heard: [{ node: 14, url: '/moment.mp3' }],
  });
  await flush();
  expect(mockPost.mock.calls.map(([url]) => url)).toEqual(['/call/start']);
  await act(() => mockSpeech.onChunkReady({ audio_url: '/moment.mp3', chunk_index: 0, duration: 1 }));
  act(() => mockSpeech.onAllComplete({ continuation_node_id: 15 }));
  expect(mockPolled).toBe('/nodes/15/llm-status');
  expect(mockAudio.loadAudioQueue).not.toHaveBeenCalled();
  expect(result.current.phase).toBe('processing');
  // The next step begins the playing: nothing is in the queue to go on from.
  mockReply = { data: { node_id: 15, tts_streaming: true }, status: 'processing', error: null };
  rerender();
  await act(() => mockSpeech.onChunkReady({ audio_url: '/answer.mp3', chunk_index: 0, duration: 4 }));
  expect(mockAudio.loadAudioQueue.mock.calls.map(([urls]) => urls)).toEqual([['/answer.mp3']]);
  expect(mockAudio.appendChunkToQueue).not.toHaveBeenCalled();
  expect(result.current.phase).toBe('playback');
});

test.each([['stopped'], ['close']])('nothing unanswered (%s): the screen for another recording', async (reason) => {
  const result = await recording();
  isOver({ reason, node: 12 });
  expect(result.current.phase).toBe('ready');
  expect(result.current.isStopping).toBe(false);
  expect(result.current.getThreadParentId()).toBe(12);
  expect(mockAddToast).not.toHaveBeenCalled();
  expect(given.onLiveOver).toHaveBeenCalledWith({ reason, node: 12 });
  // And Record is a conversation again, in the same thread.
  act(() => result.current.handleStart());
  await flush();
  expect(mockPost).toHaveBeenLastCalledWith('/call/start', expect.objectContaining({ node_id: 12 }));
});

test('nobody spoke for three minutes: that is said', async () => {
  const result = await recording();
  isOver({ reason: 'quiet' });
  expect(result.current.phase).toBe('ready');
  expect(mockAddToast).toHaveBeenCalledWith(NOBODY_SPOKE_TEXT, 8000);
});

test('asked only to listen: the recording goes on; Stop is today\'s, under the last answer', async () => {
  const result = await recording();
  isOver({ reason: 'recording', why: 'until-stop', parentId: 12, node: 13 });
  expect(result.current.phase).toBe('recording');
  expect(result.current.liveCall).toMatchObject({ phase: null, alone: 'until-stop' });
  expect(mockStreaming.along.goOn).toHaveBeenLastCalledWith({ stopped: false });
  act(() => result.current.liveCall.mute(true));
  expect(mockStreaming.along.mute).toHaveBeenCalledWith(true);
  act(() => result.current.handleStop());
  expect(mockSession.stop).not.toHaveBeenCalled();
  expect(mockStreaming.stopStreaming).toHaveBeenCalledWith(
    { model: 'gpt-5', parent_id: 12 });
});

test('Stop while the conversation can\'t send it: the recording has the words', async () => {
  const result = await recording({ entry: 'glean' });
  expect(mockSession.options.entry).toBe('glean');
  act(() => result.current.handleStop());
  isOver({ reason: 'recording', why: 'finalize', parentId: null });
  expect(result.current.phase).toBe('recording');
  expect(mockStreaming.along.goOn).toHaveBeenLastCalledWith({ stopped: true });
  expect(mockStreaming.stopStreaming).toHaveBeenCalledTimes(1);
  expect(mockStreaming.stopStreaming).toHaveBeenCalledWith(
    { model: 'gpt-5', entry: 'glean' });
  // The answer comes as after any recording, also when nothing new was said.
  await act(async () => {
    await mockStreamingOptions.onComplete({ content: '', llmNodeId: 14, userNodeId: 13 });
  });
  expect(result.current.phase).toBe('processing');
  expect(mockPolled).toBe('/nodes/14/llm-status');
});

test('Stop refused, and only the recording could say so: shown all the same', async () => {
  const result = await recording();
  act(() => result.current.handleStop());
  isOver({ reason: 'recording', why: 'finalize', parentId: 12 });
  expect(result.current.isStopping).toBe(true);
  await act(async () => {
    await mockStreamingOptions.onComplete({
      content: '', llmNodeId: null, userNodeId: 13, warning: 'x', warningCode: AI_USAGE_REFUSAL,
    });
  });
  expect(result.current.phase).toBe('ready');
  expect(given.onEntrySaved).toHaveBeenLastCalledWith({ noText: false, warning: true });
  expect(mockAddToast).toHaveBeenCalledWith('x', 8000);
  expect(mockSay.mock.calls[0][0]).toBe(REFUSAL_SENTENCES[AI_USAGE_REFUSAL]);
});

test('Stop refused: said aloud and shown as after a recording; the entry is saved', async () => {
  const result = await recording();
  isOver({
    reason: 'refused', code: AI_USAGE_REFUSAL, message: 'x', entryId: 13, node: 13,
  });
  expect(result.current.phase).toBe('ready');
  expect(given.onEntrySaved).toHaveBeenLastCalledWith({ warning: true });
  expect(given.onAiUsageRefused).toHaveBeenCalledWith('thread');
  expect(mockSay.mock.calls[0][0]).toBe(REFUSAL_SENTENCES[AI_USAGE_REFUSAL]);
});

test('the page closes: what was not sent goes with it; brought back, it says what is left', async () => {
  const result = await recording();
  act(() => { window.dispatchEvent(new Event('pagehide')); });
  expect(mockSession.leave).toHaveBeenCalled();
  act(() => { window.dispatchEvent(new Event('pageshow')); });
  expect(result.current.phase).toBe('ready');
  expect(mockStreaming.cancelStreaming).toHaveBeenCalled();
  expect(given.onInterruptedLeft).toHaveBeenCalled();
});

test('another page of Loore opens: the conversation ends with this one', async () => {
  const hook = renderHook(() => useVoiceSession({
    apiEndpoint: '/voice', aiUsage: 'chat', live: true, ...given,
  }));
  act(() => hook.result.current.handleStart());
  await flush();
  hook.unmount();
  expect(mockSession.leave).toHaveBeenCalled();
});
