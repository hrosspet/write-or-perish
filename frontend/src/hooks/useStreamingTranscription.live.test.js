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
// Another one in every test: a page has one sender for each recording.
let session;
let sessions = 0;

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
// Of this test's recording: the last test's may still be sending its last piece.
const posts = () => mockPost.mock.calls.filter(
  ([url]) => url === '/drafts/streaming/init' || url.includes(`/${session}/`));
const chunks = () => posts().filter(([url]) => url.endsWith('/audio-chunk'))
  .map(([, form]) => [form.get('chunk_index'), form.get('store_only')]);

beforeEach(() => {
  sessions += 1;
  session = `s${sessions}`;
  recorders.length = 0;
  asked = [];
  tracks = [];
  jest.spyOn(console, 'log').mockImplementation(() => {});
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  [mockPost, mockGet, mockDelete, mockAddToast].forEach((mock) => mock.mockReset());
  mockPost.mockImplementation((url) => Promise.resolve({
    data: url === '/drafts/streaming/init' ? { draft_id: 7, session_id: session } : {},
  }));
  mockDelete.mockResolvedValue({ data: {} });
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
  expect(along.session()).toBe(session);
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

// A recorder may take long to give its last sound (a busy computer).
const stoppedTwice = async () => {
  const { along, result } = await record();
  recorders[0].silent = true;
  act(() => { along.stop(); });
  along.goOn({ stopped: true });
  const now = { finalized: false };
  act(() => {
    result.current.stopStreaming({ parent_id: 5 }).then(() => { now.finalized = true; });
  });
  await flush();
  return { along, now };
};
const counted = () => mockPost.mock.calls.filter(([url]) => /finalize$/.test(url))
  .map(([, body]) => body.total_chunks);

test('the conversation stops it, then the recording does: both wait for the same last sound', async () => {
  const { now } = await stoppedTwice();
  expect(now.finalized).toBe(false);
  expect(counted()).toEqual([]);
  await act(async () => { recorders[0].give(); recorders[0].onstop(); });
  await flush();
  expect(now.finalized).toBe(true);
  expect(counted()).toEqual([1]);
  expect(chunks()).toHaveLength(1);
});

test('another microphone comes in between: it is stopped too, and nobody waits for ever', async () => {
  const { along, now } = await stoppedTwice();
  await act(async () => { await along.again(); });
  await flush();
  expect(recorders.map((r) => r.state)).toEqual(['inactive', 'inactive']);
  expect(now.finalized).toBe(true);
  expect(counted()).toEqual([1]);
});

// Record is pressed again while the old recorder still owes its last sound.
test.each([
  ['the answer came, then the last sound', (along) => along.over({ isSaved: true }), 'old'],
  ['the answer came, the last sound never does', (along) => along.over({ isSaved: true }), 'never'],
  ['the screen was left, then the last sound comes', (along, result) => result.current.cancelStreaming(), 'old'],
])('an old Stop does not stop the next recording: %s', async (_, end, gives) => {
  const { along, result } = await record();
  recorders[0].silent = true;
  act(() => { along.stop(); });
  act(() => { end(along, result); });
  await flush();
  sessions += 1; session = `s${sessions}`;
  await act(async () => { await result.current.startStreaming(5, { audio: SOUND, live: true }); });
  await act(async () => {
    if (gives === 'never') recorders[1].give();
    else {
      if (recorders[0].ondataavailable) recorders[0].give();
      if (recorders[0].onstop) recorders[0].onstop();
    }
  });
  await flush();
  expect(recorders.map((r) => r.state)).toEqual(['inactive', 'recording']);
  expect(tracks[tracks.length - 1].readyState).toBe('live');
  expect(result.current.sessionState).toBe('recording');

  // Its own Stop stops it.
  let stopped = false;
  await act(async () => { along.stop().then(() => { stopped = true; }); });
  await flush();
  expect(recorders[1].state).toBe('inactive');
  expect(stopped).toBe(true);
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
  expect(posts().map(([url]) => url)).toEqual([
    '/drafts/streaming/init', `/drafts/streaming/${session}/audio-chunk`]);
  expect(navigator.sendBeacon).not.toHaveBeenCalled();
  expect(onError).not.toHaveBeenCalled();
  expect(onComplete).not.toHaveBeenCalled();
});

// Stop's answer ended the recording, and the last chunk arrives after it: the
// server has it (*chunk*: 'ended'), or it was there before ('open') and the
// finalize is refused, or taken as the one that ended it (200).
const answeredBefore = ({ finalize, chunk }) => (url) => {
  if (/audio-chunk$/.test(url)) {
    return Promise.resolve({
      status: 200, data: { session_id: session, status: 'received', recording: chunk },
    });
  }
  if (/finalize$/.test(url) && finalize !== 200) {
    return Promise.reject(Object.assign(new Error('refused'), {
      response: { status: finalize, data: { error: 'x' } },
    }));
  }
  return Promise.resolve({ data: url === '/drafts/streaming/init' ? { draft_id: 7, session_id: session } : {} });
};

test('a chunk that arrives after Stop, when its answer has ended the recording, is no error', async () => {
  const onError = jest.fn();
  mockPost.mockImplementation(answeredBefore({ finalize: 400, chunk: 'ended' }));
  const { along, result } = await record({ onError });
  await act(async () => { await along.stop(); });
  await flush();
  expect(chunks()).toHaveLength(1);
  expect(onError).not.toHaveBeenCalled();
  expect(result.current.sessionState).toBe('recording');
});

const ITS_ROW = {
  'is there': () => Promise.resolve({
    data: { streaming_status: 'completed', content: '', llm_node_id: 12, user_node_id: 11 },
  }),
  'is gone': () => Promise.reject(Object.assign(new Error('gone'), {
    response: { status: 404, data: { error: 'x', user_node_id: 11, llm_node_id: 12 } },
  })),
};
test.each([
  ['ended', 'is there', 400], ['ended', 'is gone', 404],
  ['open', 'is there', 400], ['open', 'is there', 200], ['open', 'is gone', 404],
])('Stop’s answer was lost, the last chunk is told "%s", the row %s (finalize %d): it is found', async (chunk, row, finalize) => {
  const onError = jest.fn();
  const onComplete = jest.fn();
  mockPost.mockImplementation(answeredBefore({ finalize, chunk }));
  mockGet.mockImplementation(ITS_ROW[row]);
  const { along, result } = await record({ onError, onComplete });
  let stopped;
  act(() => { stopped = along.stop(); });
  along.goOn({ stopped: true });
  await act(async () => { await stopped; await result.current.stopStreaming({ label: 'Voice' }); });
  expect(posts().some(([url]) => url.endsWith('/finalize'))).toBe(chunk === 'open');
  await act(async () => { window.dispatchEvent(new Event('online')); });
  await flush();
  expect(onError).not.toHaveBeenCalled();
  expect(onComplete).toHaveBeenCalledTimes(1);
  expect(onComplete).toHaveBeenCalledWith(expect.objectContaining({ llmNodeId: 12, userNodeId: 11 }));
  expect(result.current.sessionState).toBe('complete');
});

test('a refusal that was lost is found too: the entry without a reply, and why', async () => {
  const onComplete = jest.fn();
  mockPost.mockImplementation(answeredBefore({ finalize: 400, chunk: 'ended' }));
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
  mockPost.mockImplementation(answeredBefore({ finalize: 404, chunk: 'open' }));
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
