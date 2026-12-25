// A whole recording of hours on the web (#127, #243, #274): the recorder, the
// sender and the kept audio together, with a turned clock. Each piece is a
// quarter of a minute, and says when it was recorded.
import { renderHook, act } from '@testing-library/react';
import { useStreamingTranscription } from './useStreamingTranscription';
import { fakeIndexedDB, fakeLocks } from '../testing/fakeBrowserStore';
import { audio, fakeCrypto, fakeRecordingServer, lost } from '../testing/fakeRecordingServer';

jest.mock('./useSSE', () => ({
  useDraftTranscriptionSSE: () => ({
    isConnected: true, isComplete: false, finalContent: null, draftContent: '',
    disconnect: () => {}, reset: () => {},
  }),
}));
const mockSaid = [];
jest.mock('../contexts/ToastContext', () => {
  const toast = { addToast: (message) => { mockSaid.push(message); return 1; }, removeToast: () => {} };
  return { useToast: () => toast };
});
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: { id: 7 } }) }));
let mockServer;
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: (...args) => mockServer.api.post(...args),
    get: (...args) => mockServer.api.get(...args),
    delete: (...args) => mockServer.api.delete(...args),
  },
}));

class FakeRecorder {
  static isTypeSupported(mime) { return mime.startsWith('audio/webm'); }
  constructor(stream, options) { this.state = 'inactive'; this.mimeType = options.mimeType; }
  start(slice) {
    this.state = 'recording'; this.from = Date.now();
    this.timer = setInterval(() => this.hand(), slice);
  }
  hand() {
    if (Date.now() === this.from) return;
    this.from = Date.now();
    this.ondataavailable?.({ data: audio(`${this.from} `.padEnd(1000, '.'), this.mimeType) });
  }
  requestData() { this.hand(); }
  pause() { this.state = 'paused'; clearInterval(this.timer); }
  stop() {
    clearInterval(this.timer);
    if (this.state === 'recording') this.hand();
    this.state = 'inactive';
    this.onstop?.();
  }
}

let hook;
const step = async (seconds) => {
  await act(async () => { jest.advanceTimersByTime(seconds * 1000); });
  await act(async () => { for (let i = 0; i < 40; i += 1) await Promise.resolve(); });
};
const speak = async (minutes) => { for (let i = 0; i < minutes * 4; i += 1) await step(15); };
const pause = async (minutes) => {
  await act(async () => { hook.result.current.pauseRecording(); });
  for (let past = 0; past < minutes; past += 10) await step(600);
  await act(async () => { await hook.result.current.resumeRecording(); });
};
const numbers = (count) => Array.from({ length: count }, (_, i) => i);

beforeEach(async () => {
  jest.useFakeTimers();
  mockSaid.length = 0;
  mockServer = fakeRecordingServer();
  window.indexedDB = fakeIndexedDB();
  Object.defineProperty(window, 'crypto', { configurable: true, value: fakeCrypto });
  Object.defineProperty(navigator, 'locks', { configurable: true, value: fakeLocks() });
  global.MediaRecorder = FakeRecorder;
  const track = { readyState: 'live', stop() {}, addEventListener() {}, removeEventListener() {} };
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia: async () => stream } });
  URL.createObjectURL = () => 'blob:x';
  URL.revokeObjectURL = () => {};
  ['log', 'warn', 'error'].forEach((kind) => jest.spyOn(console, kind).mockImplementation(() => {}));
  hook = renderHook(() => useStreamingTranscription({ onError: (err) => mockSaid.push(err.message) }));
  await act(async () => { await hook.result.current.startStreaming(); });
});
afterEach(async () => {
  hook.unmount();
  await step(5);
  jest.restoreAllMocks();
  jest.useRealTimers();
  delete window.indexedDB;
});

test('three hours with pauses of ten minutes, seventy minutes and a day: everything is there', async () => {
  await speak(60);
  await pause(10);
  await speak(60);
  await pause(70);
  await speak(30);
  await pause(26 * 60);
  await speak(30);
  await act(async () => { hook.result.current.stopStreaming(); });
  await step(5);
  expect(mockServer.held()).toEqual(numbers(720));
  expect(mockServer.of('finalize').map(({ body }) => body.total_chunks)).toEqual([720]);
  expect(mockSaid).toEqual([]);
});

test('the connection is gone for twenty minutes in the second hour: said once, and everything is there', async () => {
  await speak(70);
  mockServer.refuse = () => lost();
  await speak(20);
  expect(mockServer.held()).toHaveLength(280);
  expect(hook.result.current.notice.text).toBe(
    "Loore isn't answering — recording continues, uploads will retry");
  mockServer.refuse = () => undefined;
  await speak(30);
  expect(hook.result.current.notice).toBeNull();
  await act(async () => { hook.result.current.stopStreaming(); });
  await step(5);
  expect(mockServer.held()).toEqual(numbers(480));
  expect(mockServer.of('finalize').map(({ body }) => body.total_chunks)).toEqual([480]);
  expect(mockSaid).toEqual([]);
});
