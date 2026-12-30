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

  pause() { this.state = 'paused'; }

  give() {
    this.ondataavailable({ data: new Blob([this.held], { type: this.mimeType }) });
    this.held = 'a';
  }

  stop() {
    this.state = 'inactive';
    if (this.silent) return;
    setTimeout(() => {
      if (this.ondataavailable) this.give();
      if (this.onstop) this.onstop();
    }, 0);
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

test('it is cut where an answer was heard: a new recorder begins the chunk of that number', async () => {
  const { along } = await record();
  let next;
  await act(async () => { next = await along.next(); });
  expect(next).toBe(1);
  // On the same microphone, both for a moment; the chunk before is out.
  expect(recorders).toHaveLength(2);
  expect(recorders[1].stream).toBe(recorders[0].stream);
  expect(recorders.map((r) => r.state)).toEqual(['inactive', 'recording']);
  expect(asked).toHaveLength(1);
  await act(async () => { next = await along.next(); });
  expect(next).toBe(2);
  // Nothing was recorded since: no chunk, and the number stays.
  recorders[2].held = '';
  await act(async () => { next = await along.next(); });
  expect(next).toBe(2);
  // Two that ask at once get one cut.
  let both;
  await act(async () => { both = await Promise.all([along.next(), along.next()]); });
  expect(both).toEqual([3, 3]);
  await act(async () => { await along.saved(); });
  expect(chunks().map(([index]) => index)).toEqual(['0', '1', '2', '3']);
});

test('Stop during a cut stops the new recorder, and a recorder that says nothing holds nobody up', async () => {
  jest.useFakeTimers();
  try {
    const hook = renderHook(() => useStreamingTranscription({}));
    await act(async () => { await hook.result.current.startStreaming(5, { audio: SOUND, live: true }); });
    const { along } = hook.result.current;
    recorders[0].silent = true;
    let next = null;
    act(() => { along.next().then((n) => { next = n; }); });
    let stopped = false;
    act(() => { along.stop().then(() => { stopped = true; }); });
    await act(async () => { jest.advanceTimersByTime(1900); });
    expect([next, stopped]).toEqual([null, false]);
    await act(async () => { jest.advanceTimersByTime(200); });
    expect(next).toBe(0);
    await act(async () => { jest.advanceTimersByTime(10); });
    expect(recorders.map((r) => r.state)).toEqual(['inactive', 'inactive']);
    expect(stopped).toBe(true);
  } finally { jest.useRealTimers(); }
});

// After Stop nothing is recorded, whatever was still on its way.
describe('after Stop', () => {
  test('a cut that takes long: the new recorder keeps what it has, and takes no more', async () => {
    const { along } = await record();
    recorders[0].silent = true;
    act(() => { along.next(); });
    expect(recorders[1].state).toBe('recording');
    let stopped;
    act(() => { stopped = along.stop(); });
    expect(recorders[1].state).toBe('paused');
    recorders[0].onstop();
    await act(async () => { await stopped; });
    await flush();
    expect(recorders.map((r) => r.state)).toEqual(['inactive', 'inactive']);
    expect(tracks[0].readyState).toBe('ended');
    // What the new one had heard before Stop went out.
    expect(chunks()).toEqual([['0', '1']]);
  });

  test('another microphone was asked for: it is given back, and nothing is recorded from it', async () => {
    const { along } = await record();
    let grant;
    const other = newTrack();
    navigator.mediaDevices.getUserMedia = () => new Promise((resolve) => { grant = resolve; });
    let again;
    act(() => { again = along.again(); });
    await act(async () => { await along.stop(); });
    await flush();
    grant({ getTracks: () => [other], getAudioTracks: () => [other] });
    await act(async () => { await again; });
    expect(other.readyState).toBe('ended');
    expect(recorders).toHaveLength(1);
    expect(recorders[0].state).toBe('inactive');
    // Nor does the page's own Resume, or a cut, begin anything.
    await act(async () => { await along.next(); await along.saved(); });
    expect(recorders).toHaveLength(1);
  });

  test('its last sound never comes: the microphone goes off all the same', async () => {
    jest.useFakeTimers();
    try {
      const hook = renderHook(() => useStreamingTranscription({}));
      await act(async () => { await hook.result.current.startStreaming(5, { audio: SOUND, live: true }); });
      recorders[0].silent = true;
      act(() => { hook.result.current.along.stop(); });
      act(() => { jest.advanceTimersByTime(2100); });
      expect(tracks[0].readyState).toBe('ended');
    } finally { jest.useRealTimers(); }
  });

  test.each([
    ['the server has not opened it yet', false], ['the browser asks whether it may listen', true],
  ])('before anything is recorded (%s): nothing will be, and that is no error', async (_, isOpened) => {
    let open;
    let grant;
    const late = newTrack();
    const microphone = jest.fn(() => new Promise((resolve) => { grant = resolve; }));
    navigator.mediaDevices.getUserMedia = microphone;
    mockDelete.mockResolvedValue({});
    if (!isOpened) mockPost.mockImplementation(() => new Promise((resolve) => { open = resolve; }));
    const onError = jest.fn();
    const { result } = renderHook(() => useStreamingTranscription({ onError }));
    let records;
    act(() => { records = result.current.startStreaming(5); });
    await flush();
    await act(async () => { await result.current.stopStreaming({ parent_id: 5 }); });
    expect(onError.mock.calls.map(([error]) => [error.startup, error.stopped])).toEqual([[true, true]]);
    expect(result.current.sessionState).toBe('idle');
    if (isOpened) grant({ getTracks: () => [late], getAudioTracks: () => [late] });
    else open({ data: { draft_id: 7, session_id: 's1' } });
    await act(async () => { expect(await records).toBe(false); });
    expect(microphone).toHaveBeenCalledTimes(isOpened ? 1 : 0);
    if (isOpened) expect(late.readyState).toBe('ended');
    expect(recorders).toHaveLength(0);
    expect(mockDelete.mock.calls).toEqual([['/drafts/streaming/s1/discard']]);
    // No finalize for a recording that never was.
    expect(mockPost.mock.calls.map(([url]) => url)).toEqual(['/drafts/streaming/init']);
    expect(result.current.sessionState).toBe('idle');
  });

  // A recording that is continued: 4 chunks are listed, the claim may name more.
  const continued = async (next) => {
    let grant;
    const late = newTrack();
    navigator.mediaDevices.getUserMedia = () => new Promise((resolve) => { grant = resolve; });
    mockPost.mockImplementation((url) => Promise.resolve({
      data: /claim$/.test(url) ? { next_chunk_index: next } : {},
    }));
    const hook = renderHook(() => useStreamingTranscription({}));
    let resumed;
    act(() => { resumed = hook.result.current.resumeStreaming('s9', 9, 4, 'audio/webm'); });
    await flush();
    const granted = async () => {
      grant({ getTracks: () => [late], getAudioTracks: () => [late] });
      await act(async () => { await resumed; });
    };
    return { ...hook, granted, late };
  };

  test.each([[4], [5]])('Continue, and Stop before there is a microphone: what was recorded earlier is '
    + 'counted (%d chunks)', async (next) => {
    const { result, granted, late } = await continued(next);
    let stopped;
    act(() => { stopped = result.current.stopStreaming({ parent_id: 5 }); });
    await granted();
    await act(async () => { await stopped; });
    expect(late.readyState).toBe('ended');
    expect(recorders).toHaveLength(0);
    const [, body] = mockPost.mock.calls.find(([url]) => /finalize$/.test(url));
    expect(body.total_chunks).toBe(next);
  });

  test('Continue, and the page is left before there is a microphone: the session is not claimed', async () => {
    const { result, granted, late } = await continued(4);
    act(() => result.current.cancelStreaming());
    await granted();
    expect(late.readyState).toBe('ended');
    expect(mockPost.mock.calls.filter(([url]) => /claim$|finalize$/.test(url))).toEqual([]);
    expect(result.current.sessionState).toBe('idle');
  });

  test('who asks for the stop once more waits for the same last sound', async () => {
    const { along, result } = await record();
    recorders[0].silent = true; // its last sound takes long
    act(() => { along.stop(); });
    along.goOn({ stopped: true });
    let finalized = false;
    act(() => { result.current.stopStreaming({ parent_id: 5 }).then(() => { finalized = true; }); });
    await flush();
    expect(finalized).toBe(false);
    await act(async () => { recorders[0].give(); recorders[0].onstop(); });
    await flush();
    expect(finalized).toBe(true);
    expect(chunks()).toHaveLength(1);
    const [, body] = mockPost.mock.calls.find(([url]) => /finalize$/.test(url));
    expect(body.total_chunks).toBe(1);
  });

  test.each([['with a conversation', true], ['without one', false]])(
    'a recorder that never answers is given up after 10 s, and the chunks there are count (%s)', async (_, live) => {
      jest.useFakeTimers();
      try {
        const settled = () => act(async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); }); // eslint-disable-line no-await-in-loop
        const pass = async (ms) => { act(() => { jest.advanceTimersByTime(ms); }); await settled(); };
        const counted = () => mockPost.mock.calls.filter(([url]) => /finalize$/.test(url))
          .map(([, body]) => body.total_chunks);
        const onError = jest.fn();
        const { result } = renderHook(() => useStreamingTranscription({ onError }));
        await act(async () => { await result.current.startStreaming(5, live ? { audio: SOUND, live } : undefined); });
        act(() => recorders[0].give());
        await settled();
        recorders[0].silent = true;
        if (live) {
          act(() => { result.current.along.stop(); });
          await pass(2000);
          result.current.along.goOn({ stopped: true });
        }
        act(() => { result.current.stopStreaming({ parent_id: 5 }); });
        await pass(live ? 7500 : 9500);
        expect(counted()).toEqual([]);
        await pass(1000);
        expect(counted()).toEqual([1]);
        expect(tracks[0].readyState).toBe('ended');
        // Its last sound comes after all: the server takes none that was not
        // counted, and nothing is said.
        mockPost.mockRejectedValue(Object.assign(new Error('no'), {
          response: { status: 400, data: { code: 'chunk_not_announced' } },
        }));
        act(() => recorders[0].give());
        await pass(60000);
        expect(chunks()).toHaveLength(2);
        expect(counted()).toEqual([1]);
        expect(result.current.sessionState).toBe('finalizing');
        expect(result.current.isInterrupted).toBe(false);
        expect(onError).not.toHaveBeenCalled();
        expect(mockAddToast).not.toHaveBeenCalled();
      } finally { jest.useRealTimers(); }
    });

  test('a stop that still waits does not stop the next recording', async () => {
    const { along, result } = await record();
    recorders[0].silent = true;
    act(() => { along.stop(); });
    along.goOn({ stopped: true });
    act(() => { result.current.stopStreaming({ parent_id: 5 }); });
    await flush();
    act(() => result.current.cancelStreaming());
    await act(async () => { await result.current.startStreaming(5); });
    expect(recorders[1].state).toBe('recording');
    // Now the old one answers.
    await act(async () => { recorders[0].give(); recorders[0].onstop(); });
    await flush();
    expect(recorders[1].state).toBe('recording');
    expect(tracks[1].readyState).toBe('live');
    expect(result.current.sessionState).toBe('recording');
  });

  test('the page is left before anything is recorded: the microphone that is granted then is given back', async () => {
    let grant;
    const late = newTrack();
    navigator.mediaDevices.getUserMedia = () => new Promise((resolve) => { grant = resolve; });
    const { result, unmount } = renderHook(() => useStreamingTranscription({}));
    let records;
    act(() => { records = result.current.startStreaming(5); });
    await flush();
    act(() => result.current.cancelStreaming());
    unmount();
    grant({ getTracks: () => [late], getAudioTracks: () => [late] });
    expect(await records).toBe(false);
    expect(late.readyState).toBe('ended');
    expect(recorders).toHaveLength(0);
  });
});

test('a browser that starts no second recorder is not cut: the words stay in one piece', async () => {
  const { along } = await record();
  global.MediaRecorder = class extends FakeRecorder { start() { throw new Error('one at a time'); } };
  let next;
  await act(async () => { next = await along.next(); });
  expect(next).toBe(0);
  expect(recorders[0].state).toBe('recording');
  act(() => recorders[0].give());
  await flush();
  expect(chunks()).toEqual([['0', '1']]);
});

test('the microphone goes away during a cut: the recording waits, as at any other time', async () => {
  const { along, result } = await record();
  act(() => { along.next(); });
  tracks[0].readyState = 'ended';
  act(() => recorders[1].stop());
  await flush();
  act(() => along.goOn());
  expect(result.current.isPaused || result.current.isInterrupted).toBe(true);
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

// Stop's answer was lost, and the last chunk is still being sent again: the
// server refuses it, because that answer ended the session.
const refusing = ({ finalize, chunk = 'session_not_active' }) => (url) => {
  const refused = (status, data) => Promise.reject(
    Object.assign(new Error('refused'), { response: { status, data } }));
  if (/audio-chunk$/.test(url)) return refused(400, { code: chunk });
  if (/finalize$/.test(url)) return refused(finalize, { error: 'x' });
  return Promise.resolve({ data: { draft_id: 7, session_id: 's1' } });
};
test.each([
  ['its row is there', 400, () => Promise.resolve({
    data: { streaming_status: 'completed', content: '', llm_node_id: 12, user_node_id: 11 },
  })],
  ['its row is gone', 404, () => Promise.reject(Object.assign(new Error('gone'), {
    response: { status: 404, data: { error: 'x', user_node_id: 11, llm_node_id: 12 } },
  }))],
])('a chunk refused after Stop was given to the recording is no end elsewhere: %s', async (_, finalize, status) => {
  const onError = jest.fn();
  const onComplete = jest.fn();
  mockPost.mockImplementation(refusing({ finalize }));
  mockGet.mockImplementation(status);
  const { along, result } = await record({ onError, onComplete });
  let stopped;
  act(() => { stopped = along.stop(); });
  along.goOn({ stopped: true });
  await act(async () => { await stopped; await result.current.stopStreaming({ label: 'Voice' }); });
  expect(mockPost.mock.calls.map(([url]) => url)).toContain('/drafts/streaming/s1/finalize');
  await act(async () => { window.dispatchEvent(new Event('online')); });
  await flush();
  expect(onError).not.toHaveBeenCalled();
  expect(onComplete).toHaveBeenCalledTimes(1);
  expect(onComplete).toHaveBeenCalledWith(expect.objectContaining({ llmNodeId: 12, userNodeId: 11 }));
  expect(result.current.sessionState).toBe('complete');
});

test('a refusal that was lost is found too: the entry without a reply, and why', async () => {
  const onComplete = jest.fn();
  mockPost.mockImplementation(refusing({ finalize: 400 }));
  mockGet.mockResolvedValue({
    data: {
      streaming_status: 'completed', content: '', user_node_id: 11, warning: 'The limit.',
      warning_code: 'spend_cap',
    },
  });
  const { along, result } = await record({ onComplete });
  await act(async () => { await along.stop(); });
  along.goOn({ stopped: true });
  await act(async () => { await result.current.stopStreaming({ label: 'Voice' }); });
  await act(async () => { window.dispatchEvent(new Event('online')); });
  await flush();
  expect(onComplete).toHaveBeenCalledWith(expect.objectContaining({
    llmNodeId: null, userNodeId: 11, warning: 'The limit.', warningCode: 'spend_cap',
  }));
});

test('another device goes on with the recording: that is still said', async () => {
  const onError = jest.fn();
  const { along, result } = await record({ onError });
  await act(async () => { await along.stop(); });
  along.goOn({ stopped: true });
  mockPost.mockRejectedValue(Object.assign(new Error('taken over'), {
    response: { status: 409, data: { code: 'session_taken_over' } },
  }));
  await act(async () => { await result.current.stopStreaming({ label: 'Voice' }); });
  expect(onError).toHaveBeenCalledTimes(1);
  expect(onError.mock.calls[0][0]).toMatchObject({ sessionEnded: true });
  expect(result.current.sessionState).toBe('error');
});

test('a recording nobody knows any more is an error, and not waited for', async () => {
  const onError = jest.fn();
  mockPost.mockImplementation(refusing({ finalize: 404 }));
  mockGet.mockRejectedValue(Object.assign(new Error('gone'), {
    response: { status: 404, data: { error: 'x' } },
  }));
  const { along, result } = await record({ onError });
  await act(async () => { await along.stop(); });
  along.goOn({ stopped: true });
  await act(async () => { await result.current.stopStreaming({ label: 'Voice' }); });
  expect(onError).toHaveBeenCalledTimes(1);
});

test('offline while the reply was made: the 404 of the recording names it', async () => {
  const onComplete = jest.fn();
  const { along, result } = await record({ onComplete });
  await act(async () => { await along.stop(); });
  along.goOn({ stopped: true });
  mockGet.mockRejectedValue(Object.assign(new Error('gone'), {
    response: { status: 404, data: { error: 'x', user_node_id: 11, llm_node_id: 12 } },
  }));
  await act(async () => { await result.current.stopStreaming({ label: 'Voice' }); });
  await act(async () => { window.dispatchEvent(new Event('online')); });
  await flush();
  expect(onComplete).toHaveBeenCalledTimes(1);
  expect(onComplete).toHaveBeenCalledWith(
    expect.objectContaining({ llmNodeId: 12, userNodeId: 11, warning: null }));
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
