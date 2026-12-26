// #1032: the request that starts a Voice recording gets no answer, or the
// server can't answer now. The microphone was never opened, so the screen
// goes back to ready and says why, and the next press starts a recording.
// The Voice session and the recorder's hook are the real ones.
const mockStartRecording = jest.fn();
jest.mock('./useStreamingMediaRecorder', () => ({
  useStreamingMediaRecorder: () => ({
    status: 'idle', mediaBlob: null, mediaUrl: null, duration: 0,
    chunkCount: 0, error: null, interrupted: false,
    startRecording: mockStartRecording,
    stopRecording: jest.fn(() => Promise.resolve()), pauseRecording: jest.fn(),
    resumeRecording: jest.fn(), resetRecording: jest.fn(),
    getTotalChunks: () => 0, getPartialBlob: () => null,
  }),
}));
jest.mock('./useSSE', () => {
  const sse = { reset: jest.fn(), disconnect: jest.fn() };
  return {
    useTTSStreamSSE: () => sse,
    useDraftTranscriptionSSE: () => ({
      isConnected: false, isComplete: false, finalContent: null,
      draftContent: null, disconnect: jest.fn(), reset: jest.fn(),
    }),
  };
});
jest.mock('./useLongRecordingWarning', () => {
  const armAlertContext = jest.fn();
  return { useLongRecordingWarning: () => ({ armAlertContext }) };
});
jest.mock('./useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: () => ({ data: null, status: 'idle', error: null }),
}));
jest.mock('./useLlmTaskWarnings', () => ({ useLlmTaskWarnings: () => {} }));
jest.mock('./useMediaSession', () => ({ useMediaSession: () => {} }));
jest.mock('./useOnlineStatus', () => ({ useOnlineStatus: () => true }));
jest.mock('../contexts/AudioContext', () => {
  const audio = {
    stop: jest.fn(), setGeneratingTTS: jest.fn(), loadAudioQueue: jest.fn(),
    appendChunkToQueue: jest.fn(), renameChapter: jest.fn(), waitingForChunks: false,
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

import { renderHook, act } from '@testing-library/react';
import { useVoiceSession } from './useVoiceSession';
import { resetSpeechForTests } from '../utils/spokenRefusal';
import { forgetRecording } from '../utils/unsentAudio';

let spoken;

const answered = (status, data) => Object.assign(
  new Error(`Request failed with status code ${status}`), { response: { status, data } });
const press = async (result) => {
  await act(async () => { result.current.handleStart(); });
  await act(async () => { jest.advanceTimersByTime(10); });
};
const said = () => spoken.filter(Boolean);
const session = () => renderHook(
  () => useVoiceSession({ apiEndpoint: '/voice', aiUsage: 'chat' })).result;

beforeEach(() => {
  mockStartRecording.mockReset();
  mockAddToast.mockReset();
  mockPost.mockReset();
  mockPost.mockResolvedValue({ data: {} });
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.useFakeTimers();
  resetSpeechForTests();
  spoken = [];
  window.speechSynthesis = { cancel: jest.fn(), speak: (u) => { spoken.push(u.text); } };
  window.SpeechSynthesisUtterance = function Utterance(text) { this.text = text; };
  window.Audio = jest.fn();
});
// What a test's recording still sends.
afterEach(() => forgetRecording('s'));
afterEach(() => {
  console.error.mockRestore();
  jest.useRealTimers();
  delete window.speechSynthesis;
  delete window.SpeechSynthesisUtterance;
  delete window.Audio;
});

const ALOUD = "Recording didn't start. Loore can't be reached.";
test.each([
  ['no connection', new Error('Network Error'),
    "Recording didn't start: Loore can't be reached. Check your connection and try again.", [ALOUD]],
  ['the server restarts', answered(502, '<html></html>'),
    "Recording didn't start: Loore can't be reached right now. Try again in a moment.", [ALOUD]],
  ['refused, in the server\'s words', answered(410, { error: 'Parent node has been deleted' }),
    'Parent node has been deleted', []],
  ['earlier audio is still being transcribed', answered(503, { code: 'usage_catching_up', error: 'Try later.' }),
    'Try later.', []],
])('%s: the screen is ready again and says why, and the next press records', async (_what, failure, words, aloud) => {
  mockPost.mockRejectedValueOnce(failure);
  const result = session();
  await press(result);
  // Said by the browser: a clip would have to come from Loore.
  expect(said()).toEqual(aloud);
  expect(window.Audio).not.toHaveBeenCalled();
  expect(result.current.phase).toBe('ready');
  expect(result.current.hasError).toBe(true);
  expect(mockAddToast.mock.calls).toEqual([[words, 8000]]);
  expect(mockStartRecording).not.toHaveBeenCalled();

  mockPost.mockResolvedValueOnce({ data: { draft_id: 5, session_id: 's' } });
  await press(result);
  expect(result.current.phase).toBe('recording');
  expect(result.current.hasError).toBe(false);
  expect(mockStartRecording).toHaveBeenCalledTimes(1);
  expect(mockAddToast).toHaveBeenCalledTimes(1);
});

test('a microphone that may not be used is shown and not said aloud, as before', async () => {
  mockPost.mockResolvedValue({ data: { draft_id: 5, session_id: 's' } });
  mockStartRecording.mockRejectedValueOnce(
    Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' }));
  const result = session();
  await press(result);
  expect(result.current.phase).toBe('ready');
  expect(mockAddToast.mock.calls[0][0]).toMatch(/^Microphone access is blocked/);
  expect(said()).toEqual([]);
});
