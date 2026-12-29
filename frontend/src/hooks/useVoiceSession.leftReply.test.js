// A press that leaves a reply (Continue, Cancel) while the page is still
// busy with it: nothing of that reply may come back over the new recording.
// What the page did then: it played the old reply from its beginning and
// showed its player, while the new recording ran unseen.
jest.mock('./useStreamingTranscription', () => ({ useStreamingTranscription: () => mockStreaming }));
let mockStreaming;
jest.mock('./useLongRecordingWarning', () => {
  const armAlertContext = jest.fn();
  return { useLongRecordingWarning: () => ({ armAlertContext }) };
});
let mockReply;
const mockNone = { data: null, status: 'idle', error: null };
jest.mock('./useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: (url) => (url ? mockReply : mockNone),
}));
jest.mock('./useLlmTaskWarnings', () => ({ useLlmTaskWarnings: () => {} }));
let mockSpeech;
jest.mock('./useSSE', () => {
  const sse = { reset: jest.fn(), disconnect: jest.fn(), reconnect: jest.fn() };
  return { useTTSStreamSSE: (id, options) => { mockSpeech = options; return sse; } };
});
jest.mock('./useMediaSession', () => ({ useMediaSession: () => {} }));
jest.mock('./useOnlineStatus', () => ({ useOnlineStatus: () => true }));
let mockAudio;
jest.mock('../contexts/AudioContext', () => ({ useAudio: () => mockAudio }));
jest.mock('../contexts/ToastContext', () => {
  const toast = { addToast: jest.fn(), removeToast: jest.fn() };
  return { useToast: () => toast };
});
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args), get: jest.fn(() => new Promise(() => {})), delete: jest.fn() },
}));

import { useLayoutEffect } from 'react';
import { act, renderHook } from '@testing-library/react';
import { useVoiceSession } from './useVoiceSession';

const audio = () => ({
  isPlaying: false, waitingForChunks: false, queueFinishedCount: 0,
  stop: jest.fn(), pause: jest.fn(), warmup: jest.fn(), setGeneratingTTS: jest.fn(),
  loadAudioQueue: jest.fn(() => Promise.resolve()), appendChunkToQueue: jest.fn(() => Promise.resolve()),
  renameChapter: jest.fn(),
});
const WHOLE = { status: 200, data: { tts_url: '/media/whole.mp3' } };
const speechAsked = () => mockPost.mock.calls.filter(([url]) => url === '/nodes/7/tts').length;
const flush = () => act(async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); }); // eslint-disable-line no-await-in-loop

// The press comes between a drawing of the page and what the page does after
// it (its effects), as a press now and then does.
let pressNow;
const open = () => renderHook(() => {
  const session = useVoiceSession({ apiEndpoint: '/voice', aiUsage: 'chat', initialLlmNodeId: 7 });
  useLayoutEffect(() => {
    if (!pressNow) return;
    const press = pressNow;
    pressNow = null;
    press(session);
  });
  return session;
});

beforeEach(() => {
  pressNow = null;
  mockAudio = audio();
  mockPost.mockReset();
  mockPost.mockResolvedValue(WHOLE);
  mockReply = {
    data: { node_id: 7, content: 'You say yes too fast.' }, status: 'completed', error: null,
  };
  mockStreaming = {
    duration: 0, isPaused: false, isInterrupted: false, startStreaming: jest.fn(() => Promise.resolve(true)),
    stopStreaming: jest.fn(), cancelStreaming: jest.fn(), resumeStreaming: jest.fn(),
    along: { session: () => 's1', stream: () => ({}), mute: jest.fn(), goOn: jest.fn(), over: jest.fn() },
  };
});

test('Continue just as the page was drawn: the old reply does not begin again', async () => {
  const { result, rerender } = open();
  await flush();
  expect(result.current.phase).toBe('playback');
  expect(speechAsked()).toBe(1);
  // The player tells its time several times a second.
  mockAudio = { ...mockAudio, currentTime: 1 };
  pressNow = (session) => session.handleContinue();
  rerender();
  await flush();
  expect(speechAsked()).toBe(1);
  expect(result.current.phase).toBe('recording');
});

test('Cancel just as the reply was written: its speech is not asked for', async () => {
  const written = mockReply;
  mockReply = { data: null, status: 'processing', error: null };
  const { result, rerender } = open();
  await flush();
  expect(result.current.phase).toBe('processing');
  mockReply = written;
  pressNow = (session) => session.handleCancelProcessing();
  rerender();
  await flush();
  expect(speechAsked()).toBe(0);
  expect(result.current.phase).toBe('ready');
});

test('Cancel while the speech is asked for: the answer changes nothing', async () => {
  let answer;
  mockPost.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
  const { result } = open();
  await flush();
  expect(speechAsked()).toBe(1);
  act(() => result.current.handleCancelProcessing());
  answer(WHOLE);
  await flush();
  expect(mockAudio.loadAudioQueue).not.toHaveBeenCalled();
  expect(result.current.phase).toBe('ready');
});

test('Cancel while the first part of the speech is loading: the player is not shown', async () => {
  mockPost.mockResolvedValue({ status: 202, data: {} });
  let load;
  mockAudio.loadAudioQueue.mockReturnValue(new Promise((resolve) => { load = resolve; }));
  const { result } = open();
  await flush();
  act(() => { mockSpeech.onChunkReady({ audio_url: '/a.mp3', chunk_index: 0, duration: 2 }); });
  expect(mockAudio.loadAudioQueue).toHaveBeenCalledTimes(1);
  act(() => result.current.handleCancelProcessing());
  mockAudio.setGeneratingTTS.mockClear();
  load();
  await flush();
  expect(result.current.phase).toBe('ready');
  expect(mockAudio.setGeneratingTTS).not.toHaveBeenCalledWith(true);
});
