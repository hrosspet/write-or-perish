// A recording that a live conversation listens to (docs/LIVE-CALL.md, "The
// recording that runs along"): the real recorder and the real uploads,
// against a browser and a server played by the test.
const mockPost = jest.fn();
const mockGet = jest.fn();
const mockDelete = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: (...args) => mockPost(...args),
    get: (...args) => mockGet(...args),
    delete: (...args) => mockDelete(...args),
  },
}));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => {
  const toast = { addToast: (...args) => mockAddToast(...args), removeToast: () => {} };
  return { useToast: () => toast };
});
jest.mock('./useSSE', () => {
  const sse = { reset() {}, disconnect() {}, isConnected: true, isComplete: false };
  return { useDraftTranscriptionSSE: () => sse };
});

import { act, renderHook } from '@testing-library/react';
import { useStreamingTranscription } from './useStreamingTranscription';

const SOUND = { echoCancellation: true };
const recorders = [];
let asked;
let tracks;

class FakeRecorder {
  static isTypeSupported(type) { return type.startsWith('audio/webm'); }

  constructor(stream, options) {
    Object.assign(this, { stream, state: 'inactive', mimeType: options.mimeType, held: 'a' });
    recorders.push(this);
  }

  start() { this.state = 'recording'; }

  requestData() { setTimeout(() => this.give(), 0); }

  give() {
    this.ondataavailable({ data: new Blob([this.held], { type: this.mimeType }) });
    this.held = 'a';
  }

  stop() {
    this.state = 'inactive';
    if (this.ondataavailable) this.give();
    if (this.onstop) this.onstop();
  }
}

const newTrack = () => {
  const listeners = {};
  const track = {
    readyState: 'live', enabled: true, stop() { this.readyState = 'ended'; },
    addEventListener(type, listener) { listeners[type] = listener; },
    removeEventListener(type) { delete listeners[type]; },
    fire: (type) => listeners[type] && listeners[type]({}),
  };
  tracks.push(track);
  return track;
};
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 5)); });
const chunks = () => mockPost.mock.calls.filter(([url]) => /audio-chunk$/.test(url))
  .map(([, form]) => [form.get('chunk_index'), form.get('store_only')]);

beforeEach(() => {
  recorders.length = 0;
  asked = [];
  tracks = [];
  jest.spyOn(console, 'log').mockImplementation(() => {});
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  [mockPost, mockGet, mockDelete, mockAddToast].forEach((mock) => mock.mockReset());
  mockPost.mockImplementation((url) => Promise.resolve({
    data: url === '/drafts/streaming/init' ? { draft_id: 7, session_id: 's1' } : {},
  }));
  mockGet.mockImplementation(() => new Promise(() => {}));
  global.MediaRecorder = FakeRecorder;
  URL.createObjectURL = () => 'blob:fake';
  URL.revokeObjectURL = () => {};
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: {
      getUserMedia: async (constraints) => {
        asked.push(constraints);
        const track = newTrack();
        return { getTracks: () => [track], getAudioTracks: () => [track] };
      },
    },
  });
  navigator.sendBeacon = jest.fn(() => true);
});
afterEach(() => { jest.restoreAllMocks(); });

const record = async (options = {}, start = { audio: SOUND, live: true }) => {
  const hook = renderHook(() => useStreamingTranscription(options));
  let records;
  await act(async () => { records = await hook.result.current.startStreaming(5, ...(start ? [start] : [])); });
  return { ...hook, records, along: hook.result.current.along };
};

test('it asks for the microphone as the conversation needs it, and gives it its stream', async () => {
  const { records, along } = await record();
  expect(records).toBe(true);
  expect(asked).toEqual([{ audio: SOUND }]);
  expect(along.session()).toBe('s1');
  expect(along.stream().getTracks()).toEqual([tracks[0]]);
});

test('while live its sound is only stored; alone, it is transcribed as ever', async () => {
  const { along } = await record();
  act(() => recorders[0].give());
  await flush();
  along.goOn();
  act(() => recorders[0].give());
  await flush();
  expect(chunks()).toEqual([['0', '1'], ['1', null]]);
});

test('an ordinary recording says nothing of it', async () => {
  const { along } = await record({}, null);
  act(() => recorders[0].give());
  await flush();
  expect(asked).toEqual([{ audio: true }]);
  expect(chunks()).toEqual([['0', null]]);
  along.goOn({ stopped: true }); // changes nothing
  act(() => recorders[0].give());
  await flush();
  expect(chunks()[1]).toEqual(['1', null]);
});

test('it can be cut where an answer was heard: the number of the chunk that begins there', async () => {
  const { along } = await record();
  let next;
  await act(async () => { next = await along.next(); });
  expect(next).toBe(1);
  await act(async () => { next = await along.next(); });
  expect(next).toBe(2);
  // Nothing was recorded since: no chunk, and the number stays.
  recorders[0].held = '';
  await act(async () => { next = await along.next(); });
  expect(next).toBe(2);
  await act(async () => { await along.saved(); });
  expect(chunks().map(([index]) => index)).toEqual(['0', '1', '2']);
});

test('Mute silences the microphone for both, also a new one', async () => {
  const { along } = await record();
  along.mute(true);
  expect(tracks[0].enabled).toBe(false);
  let stream;
  await act(async () => { stream = await along.again(); });
  expect(asked).toEqual([{ audio: SOUND }, { audio: SOUND }]);
  expect(stream.getTracks()).toEqual([tracks[1]]);
  expect(tracks[0].readyState).toBe('ended');
  expect(tracks[1].enabled).toBe(false);
  along.mute(false);
  expect(tracks[1].enabled).toBe(true);
  // One recording goes on: the next chunk has the next number.
  act(() => recorders[1].give());
  await flush();
  expect(chunks()).toEqual([['0', '1']]);
});

test('a microphone taken away: the conversation deals with it while it is live', async () => {
  const { along } = await record();
  act(() => { tracks[0].fire('mute'); });
  await flush();
  expect(mockAddToast).not.toHaveBeenCalled();
  // The conversation is over: now it is the recording's to say.
  act(() => along.goOn());
  expect(mockAddToast).toHaveBeenCalledTimes(1);
});

test('Stop answered in the thread: nothing is finalized, released or reported', async () => {
  const onError = jest.fn();
  const onComplete = jest.fn();
  const { along, result, unmount } = await record({ onError, onComplete });
  await act(async () => { await along.stop(); });
  await flush();
  expect(chunks()).toEqual([['0', '1']]);
  act(() => along.over());
  expect(result.current.sessionState).toBe('idle');
  unmount();
  expect(mockPost.mock.calls.map(([url]) => url)).toEqual([
    '/drafts/streaming/init', '/drafts/streaming/s1/audio-chunk']);
  expect(navigator.sendBeacon).not.toHaveBeenCalled();
  expect(onError).not.toHaveBeenCalled();
  expect(onComplete).not.toHaveBeenCalled();
});

test('a chunk refused after Stop, because its answer ended the session, is no error', async () => {
  const onError = jest.fn();
  mockPost.mockImplementation((url) => {
    if (url === '/drafts/streaming/init') {
      return Promise.resolve({ data: { draft_id: 7, session_id: 's1' } });
    }
    return Promise.reject(Object.assign(new Error('ended'), {
      response: { status: 400, data: { code: 'session_not_recording' } },
    }));
  });
  const { along, result } = await record({ onError });
  await act(async () => { await along.stop(); });
  await flush();
  expect(onError).not.toHaveBeenCalled();
  expect(result.current.sessionState).toBe('recording');
});

test('Stop alone: finalized as ever. An answer that came to the thread meanwhile is taken', async () => {
  const onComplete = jest.fn();
  const { along, result } = await record({ onComplete });
  await act(async () => { await along.stop(); });
  along.goOn({ stopped: true });
  mockPost.mockImplementation((url) => (/finalize$/.test(url)
    ? Promise.reject(Object.assign(new Error('done'), { response: { status: 400, data: {} } }))
    : Promise.resolve({ data: {} })));
  mockGet.mockResolvedValue({
    data: { streaming_status: 'completed', content: '', llm_node_id: 12 },
  });
  await act(async () => { await result.current.stopStreaming({ label: 'Voice' }); });
  await act(async () => { window.dispatchEvent(new Event('online')); });
  await flush();
  expect(onComplete).toHaveBeenCalledWith(expect.objectContaining({ llmNodeId: 12 }));
});
