// A meeting of Alchemical Mode by voice (A.230): the first recording starts
// the thread, so it names the walk; a recording under a thread does not,
// because the thread knows.
let mockStreamingOptions;
const mockStop = jest.fn();
const mockStart = jest.fn();
const mockResume = jest.fn();
jest.mock('./useStreamingTranscription', () => ({
  useStreamingTranscription: (options) => {
    mockStreamingOptions = options;
    return {
      duration: 0, isPaused: false, isInterrupted: false,
      startStreaming: (...args) => mockStart(...args), stopStreaming: (...args) => mockStop(...args),
      cancelStreaming: jest.fn(), resumeStreaming: (...args) => mockResume(...args),
      pauseRecording: jest.fn(), resumeRecording: jest.fn(),
    };
  },
}));
jest.mock('./useLongRecordingWarning', () => {
  const armAlertContext = jest.fn();
  return { useLongRecordingWarning: () => ({ armAlertContext }) };
});
jest.mock('./useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: () => ({ data: null, status: 'idle', error: null }),
}));
jest.mock('./useLlmTaskWarnings', () => ({ useLlmTaskWarnings: () => {} }));
jest.mock('./useSSE', () => {
  const sse = { reset: jest.fn(), disconnect: jest.fn() };
  return { useTTSStreamSSE: () => sse };
});
jest.mock('./useMediaSession', () => ({ useMediaSession: () => {} }));
jest.mock('./useOnlineStatus', () => ({ useOnlineStatus: () => true }));
jest.mock('../contexts/AudioContext', () => {
  const audio = {
    stop: jest.fn(), warmup: jest.fn(), setGeneratingTTS: jest.fn(), loadAudioQueue: jest.fn(),
    appendChunkToQueue: jest.fn(), renameChapter: jest.fn(),
    waitingForChunks: false,
  };
  return { useAudio: () => audio };
});
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast, removeToast: jest.fn() }),
}));
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args), get: jest.fn(), delete: jest.fn() },
}));
const mockPlayErrorSound = jest.fn();
jest.mock('../utils/errorSound', () => ({
  playErrorSound: (...args) => mockPlayErrorSound(...args),
}));

import { renderHook, act } from '@testing-library/react';
import { useVoiceSession } from './useVoiceSession';

const renderSession = (options) => renderHook(() => useVoiceSession({
  apiEndpoint: '/voice', aiUsage: 'chat', alchemy: 5, onEntrySaved: jest.fn(), ...options,
}));

beforeEach(() => {
  mockStart.mockReset();
  mockResume.mockReset();
  window.history.replaceState({}, '', '/voice');
  mockStop.mockReset().mockResolvedValue(undefined);
  mockPost.mockReset().mockResolvedValue({ data: { llm_node_id: 2, user_node_id: 1 } });
});

const said = () => act(async () => {
  await mockStreamingOptions.onComplete({ sessionId: 's1', content: 'my words', llmNodeId: null });
});

test('the first recording names the walk from its start, and each way the server hears of its end', async () => {
  const { result } = renderSession();
  act(() => { result.current.handleStart(); });
  expect(mockStart).toHaveBeenCalledWith(null, { alchemy: 5 });
  await act(async () => { await result.current.handleStop(); });
  expect(mockStop.mock.calls[0][0]).toEqual(expect.objectContaining({ alchemy: 5 }));
  await said();
  expect(mockPost).toHaveBeenCalledWith('/voice', expect.objectContaining({ content: 'my words', alchemy: 5 }));
});

test('under a thread the walk is not named again', async () => {
  const { result } = renderSession({ initialParentId: 42 });
  act(() => { result.current.handleStart(); });
  expect(mockStart).toHaveBeenCalledWith(42);
  await act(async () => { await result.current.handleStop(); });
  expect(mockStop.mock.calls[0][0]).toEqual(expect.objectContaining({ parent_id: 42 }));
  expect(mockStop.mock.calls[0][0]).not.toHaveProperty('alchemy');
  await said();
  expect(mockPost.mock.calls[0][1]).not.toHaveProperty('alchemy');
});

test('an ordinary session names none', async () => {
  const { result } = renderSession({ alchemy: null });
  act(() => { result.current.handleStart(); });
  expect(mockStart).toHaveBeenCalledWith(null);
  await act(async () => { await result.current.handleStop(); });
  expect(mockStop.mock.calls[0][0] || {}).not.toHaveProperty('alchemy');
});

describe('an interrupted recording that goes on', () => {
  const draft = { sessionId: 's1', draftId: 7, chunkCount: 3, parentId: null, mimeType: 'audio/webm' };

  test("started for a walk, it starts that walk's thread, whatever thread the page was opened on", async () => {
    window.history.replaceState({}, '', '/voice?parent=42');
    // The page hands over the walk of the recording.
    const { result } = renderSession({ initialParentId: 42 });
    act(() => { result.current.handleResumeSession({ ...draft, alchemy: 5 }); });
    expect(mockResume).toHaveBeenCalledWith('s1', 7, 3, 'audio/webm');
    expect(window.location.search).toBe('?alchemy=5');
    await act(async () => { await result.current.handleStop(); });
    expect(mockStop.mock.calls[0][0]).toEqual({ alchemy: 5 });
  });

  test("an ordinary one leaves the walk's address", () => {
    window.history.replaceState({}, '', '/voice?alchemy=5');
    const { result } = renderSession({ alchemy: null });
    act(() => { result.current.handleResumeSession(draft); });
    expect(window.location.search).toBe('');
  });
});
