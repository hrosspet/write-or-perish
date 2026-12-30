import api from '../api';
import { RULES } from './engine';
import {
  SECRET_KEPT_MS, askToStart, discardRecording, endCall, endCallNow, followReply, freshSecret, letGo,
  sendTurn, startCall, stopReply, uploadRecording,
} from './server';
import {
  LARGE, RETRY_MS, createRecordings, fileOf, sendRecording, transcribeRecording,
} from './recordings';
import { opusOf } from './webm';

jest.mock('../api', () => ({ __esModule: true, default: { post: jest.fn(), delete: jest.fn() } }));
jest.mock('./webm', () => ({ opusOf: jest.fn(async () => null) }));

const { START_AGAIN_MS, START_WITHIN_MS } = RULES;

const refusal = (status, data = {}) => Object.assign(new Error('no'), { response: { status, data } });
const flush = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); };
const pass = async (ms) => { jest.advanceTimersByTime(ms); await flush(); };

beforeEach(() => {
  jest.useFakeTimers();
  api.post.mockReset();
  api.post.mockResolvedValue({ data: {} });
});
afterEach(() => { jest.useRealTimers(); });

test('a call starts in a thread or without one, and takes the last secret while it is good', async () => {
  api.post.mockResolvedValue({ data: { call_id: 'a', transcription: { value: 's' } } });
  expect((await startCall(5)).transcription).toMatchObject({ value: 's' });
  expect(api.post).toHaveBeenLastCalledWith('/call/start', { node_id: 5 });
  api.post.mockResolvedValue({ data: { call_id: 'b', transcription: null } });
  const again = await startCall(null);
  expect(api.post).toHaveBeenLastCalledWith('/call/start', { have_secret: true, secret_of: 'a' });
  expect(again).toMatchObject({ call_id: 'b', transcription: { value: 's' } });
  // A connection can't be opened with an old one, and a fresh one replaces it.
  jest.advanceTimersByTime(SECRET_KEPT_MS);
  await startCall(null);
  expect(api.post).toHaveBeenLastCalledWith('/call/start', {});
  api.post.mockResolvedValue({ data: { value: 'new' } });
  expect(await freshSecret('b')).toMatchObject({ value: 'new', since: Date.now() });
  api.post.mockResolvedValue({ data: { call_id: 'c', transcription: null } });
  expect((await startCall(null)).transcription.value).toBe('new');
  expect(api.post).toHaveBeenLastCalledWith('/call/start', { have_secret: true, secret_of: 'b' });
});

test('a secret that comes for somebody who has signed out meanwhile is not the next account\'s', async () => {
  // The press of one account; its answer is still on the way when another
  // tab signs out and in again.
  let answer;
  api.post.mockReturnValueOnce(new Promise((resolve) => { answer = resolve; }));
  const theirs = startCall(null);
  jest.advanceTimersByTime(SECRET_KEPT_MS); // nothing of another test is kept
  answer({ data: { call_id: 'theirs', transcription: { value: 'their secret' } } });
  await theirs;
  // The server is told whose it is, and gives this account its own.
  api.post.mockResolvedValueOnce({ data: { call_id: 'mine', transcription: { value: 'my secret' } } });
  expect((await startCall(null)).transcription.value).toBe('my secret');
  expect(api.post).toHaveBeenLastCalledWith('/call/start', { have_secret: true, secret_of: 'theirs' });
  // A late one doesn't take the place of the one the server was told of.
  let late;
  api.post.mockReturnValueOnce(new Promise((resolve) => { late = resolve; }));
  const mine = startCall(null);
  api.post.mockResolvedValueOnce({ data: { value: 'their secret' } });
  await freshSecret('theirs');
  late({ data: { call_id: 'mine again', transcription: null } });
  expect((await mine).transcription.value).toBe('my secret');
});

describe('the start', () => {
  const asks = (isWanted) => {
    const got = {};
    askToStart(5, isWanted).then((a) => { got.id = a.call_id; }, (e) => { got.error = e; });
    return got;
  };
  const answer = { data: { call_id: 'a', transcription: { value: 's' } } };

  test('its answer may take 20 s; one that comes later changes nothing', async () => {
    let come;
    api.post.mockImplementation(() => new Promise((resolve) => { come = resolve; }));
    const got = asks();
    await pass(START_WITHIN_MS - 100);
    expect(got).toEqual({});
    come(answer);
    await flush();
    expect(got).toEqual({ id: 'a' });
    const late = asks();
    await pass(START_WITHIN_MS);
    expect(late.error.response).toBe(undefined);
    come(answer);
    await flush();
    expect(late.id).toBe(undefined);
    expect(api.post).toHaveBeenCalledTimes(2);
  });

  test('without an answer it is asked for once more, not after a refusal', async () => {
    api.post.mockRejectedValueOnce(new Error('Network Error')).mockResolvedValueOnce(answer);
    const got = asks();
    await flush();
    await pass(START_AGAIN_MS);
    expect(got).toEqual({ id: 'a' });
    api.post.mockClear();
    api.post.mockRejectedValue(new Error('Network Error'));
    const twice = asks();
    await flush();
    await pass(START_AGAIN_MS);
    expect(twice.error.message).toBe('Network Error');
    await pass(START_WITHIN_MS);
    expect(api.post).toHaveBeenCalledTimes(2);
    api.post.mockClear();
    api.post.mockRejectedValue(refusal(429, { code: 'too_many_starts' }));
    const refused = asks();
    await flush();
    expect(refused.error.response.status).toBe(429);
    await pass(START_WITHIN_MS);
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  test('nor when it is over meanwhile, or the time is', async () => {
    let isWanted = true;
    api.post.mockRejectedValueOnce(new Error('Network Error'));
    asks(() => isWanted);
    await flush();
    isWanted = false;
    await pass(START_AGAIN_MS);
    let fail;
    api.post.mockImplementationOnce(() => new Promise((_, reject) => { fail = reject; }));
    asks();
    await pass(START_WITHIN_MS - 100);
    fail(new Error('Network Error'));
    await flush();
    await pass(START_AGAIN_MS);
    expect(api.post).toHaveBeenCalledTimes(2);
  });
});

test('the running recording lets go of what was answered; that may fail', async () => {
  api.post.mockRejectedValueOnce(new Error('Network Error'));
  const done = letGo({
    callId: 'c', session: 'rec', before: 3, entryId: 11, parentId: 12,
  });
  await flush();
  await pass(1000);
  await done;
  expect(api.post.mock.calls).toEqual(Array(2).fill(['/call/recording', {
    call_id: 'c', session: 'rec', before: 3, entry_id: 11, parent_id: 12,
  }]));
  api.post.mockRejectedValue(refusal(404));
  expect(await letGo({ callId: 'c' })).toBe(null);
});

test('the end tells whether the recording has the last words; without a call it is thrown away', async () => {
  api.post.mockResolvedValue({ data: { entry_id: null, recording: true } });
  expect(await endCall({ callId: 'c', key: 'e', text: 'And', session: 'rec' }))
    .toEqual({ entry_id: null, recording: true });
  expect(api.post.mock.calls[0][1]).toEqual({
    call_id: 'c', key: 'e', text: 'And', session: 'rec',
  });
  await endCall({ callId: 'c', key: 'e', text: null, unheard: true, session: 'rec' });
  expect(api.post.mock.calls[1][1]).toEqual({
    call_id: 'c', key: 'e', unheard: true, session: 'rec',
  });
  api.delete.mockResolvedValue({});
  await discardRecording('rec');
  expect(api.delete).toHaveBeenCalledWith('/drafts/streaming/rec/discard');
});

describe('a turn', () => {
  const turn = { call_id: 'c', key: 'k1', text: 'Hello' };

  test('is sent so that it outlives the page', async () => {
    api.post.mockResolvedValue({ data: { entry_id: 11, reply_id: 12 } });
    expect(await sendTurn(turn)).toEqual({ entryId: 11, replyId: 12, then: null });
    expect(api.post.mock.calls[0]).toEqual(['/call/turn', turn, expect.objectContaining({
      adapter: 'fetch', fetchOptions: { keepalive: true },
    })]);
  });

  test('is tried again with the same key until the server answers', async () => {
    api.post.mockRejectedValueOnce(new Error('Network Error'))
      .mockRejectedValueOnce(refusal(503, { error: 'Still saving.', code: 'call_busy' }))
      .mockResolvedValue({ data: { entry_id: 11, reply_id: 12 } });
    const onTrouble = jest.fn();
    const answer = sendTurn(turn, { onTrouble });
    await flush();
    await pass(400);
    await pass(1000);
    expect(await answer).toEqual({ entryId: 11, replyId: 12, then: null });
    expect(onTrouble).toHaveBeenCalledTimes(2);
    expect(new Set(api.post.mock.calls.map(([, body]) => body.key))).toEqual(new Set(['k1']));
  });

  test('without a network it is tried on and on, also after the call; not when its words '
    + 'went with the end', async () => {
    api.post.mockRejectedValue(new Error('Network Error'));
    let taken = false;
    let answer = null;
    sendTurn(turn, { isTaken: () => taken }).then((a) => { answer = a; });
    await flush();
    for (let i = 0; i < 20; i += 1) await pass(8000);
    expect(answer).toBe(null);
    expect(api.post.mock.calls.length).toBeGreaterThan(15);
    taken = true;
    await pass(8000);
    expect(answer).toMatchObject({ refused: true, ends: false });
  });

  test('a refusal is final, and tells which entry it kept', async () => {
    api.post.mockRejectedValue(refusal(402, {
      error: 'subscription_required', message: 'Your entry is saved.', entry_id: 11, reply_id: null,
    }));
    expect(await sendTurn(turn)).toEqual({
      refused: true, entryId: 11, message: 'Your entry is saved.', ends: true,
      code: 'subscription_required',
    });
    api.post.mockRejectedValue(refusal(429, { error: 'Too many replies now.', entry_id: 11 }));
    expect(await sendTurn(turn)).toEqual({
      refused: true, entryId: 11, message: 'Too many replies now.', ends: false, code: null,
    });
    expect(api.post).toHaveBeenCalledTimes(2);
  });

  test('a server that only fails is given up after four times', async () => {
    api.post.mockRejectedValue(refusal(500, 'oops'));
    const answer = sendTurn(turn);
    await flush();
    for (let i = 0; i < 5; i += 1) await pass(8000);
    expect(await answer).toMatchObject({ refused: true, ends: false, message: null });
    expect(api.post).toHaveBeenCalledTimes(4);
  });
});

test('what follows the last live answer comes with it', async () => {
  api.post.mockResolvedValue({ data: { entry_id: 11, reply_id: 12, then: 'record' } });
  expect(await sendTurn({ key: 'k1', text: 'Hello' }))
    .toEqual({ entryId: 11, replyId: 12, then: 'record' });
});

test('the closing turn, and whether Loore has tools there', async () => {
  const closes = { entry_id: 13, reply_id: 14, closing: true, aloud: true };
  const answer = {
    entryId: 13, replyId: 14, then: null, closing: true, aloud: true,
  };
  api.post.mockResolvedValueOnce({ data: closes });
  expect(await sendTurn({ key: 'k1', text: '' })).toEqual(answer);
  api.post.mockResolvedValueOnce({ data: { ...closes, tools: false } });
  expect(await sendTurn({ key: 'k2', text: '' })).toEqual({ ...answer, tools: false });
});

test('an entry the browser would not send with a closing page is sent as usual', async () => {
  // 64 KB is the most, and a Cyrillic letter is two bytes.
  await sendTurn({ key: 'k1', text: 'слово '.repeat(6500) }).catch(() => {});
  expect(api.post.mock.calls[0][2]).not.toHaveProperty('fetchOptions');
});

test('a stop that did not arrive is sent once more', async () => {
  api.post.mockRejectedValueOnce(new Error('Network Error'));
  stopReply(12, 40);
  await flush();
  await pass(1000);
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(api.post.mock.calls[1].slice(0, 2)).toEqual(['/call/stop', { reply_id: 12, heard: 40 }]);
  // Stopped by something else than the person's voice.
  stopReply(12, 40, true);
  expect(api.post.mock.calls[2][1]).toEqual({ reply_id: 12, heard: 40, ended: true });
});

test('the page closes: the words go with a beacon, or a request that outlives it', async () => {
  const sendBeacon = jest.fn(() => true);
  Object.defineProperty(navigator, 'sendBeacon', { value: sendBeacon, configurable: true });
  endCallNow({ callId: 'c', key: 'e', text: 'And then', parentId: 12, seconds: 1.5 });
  const [url, blob] = sendBeacon.mock.calls[0];
  expect(url).toMatch(/\/api\/call\/end$/);
  expect(blob.type).toBe('application/json');
  expect(api.post).not.toHaveBeenCalled();
  sendBeacon.mockReturnValue(false);
  endCallNow({ callId: 'c', key: 'e', text: 'And then', parentId: 12, seconds: 1.5 });
  expect(api.post.mock.calls[0]).toEqual(['/call/end', {
    call_id: 'c', key: 'e', text: 'And then', parent_id: 12, seconds: 1.5,
  }, expect.objectContaining({ fetchOptions: { keepalive: true } })]);
});

describe('following a reply', () => {
  let sources;
  class Source {
    constructor(url) {
      this.url = url;
      this.on = {};
      this.readyState = 1;
      sources.push(this);
    }

    addEventListener(type, listener) { this.on[type] = listener; }

    close() { this.readyState = 2; this.closed = true; }

    say(type, data) { this.on[type]({ data: JSON.stringify(data) }); }
  }
  beforeEach(() => { sources = []; });

  test('its events come with the reply they belong to, and the last one ends it', () => {
    const events = [];
    followReply(12, (event) => events.push(event), { Source });
    expect(sources[0].url).toMatch(/\/api\/call\/reply\/12$/);
    sources[0].say('text', { text: 'And' });
    sources[0].say('part', { index: 0, url: '/a', seconds: 1, text: 'And' });
    sources[0].say('done', { text: 'And', speech: true });
    expect(events.map((e) => [e.type, e.replyId])).toEqual([['text', 12], ['part', 12], ['done', 12]]);
    expect(sources[0].closed).toBe(true);
  });

  test('stopped, nothing more comes', () => {
    const onEvent = jest.fn();
    followReply(12, onEvent, { Source })();
    sources[0].say('part', { index: 0 });
    expect(onEvent).not.toHaveBeenCalled();
    jest.advanceTimersByTime(60000);
    expect(sources).toHaveLength(1);
  });

  test('a reply that stops in the middle is given up, though its stream tells the start again', () => {
    const events = [];
    followReply(12, (event) => events.push(event.type), { Source });
    for (let i = 0; i < 4; i += 1) {
      sources[sources.length - 1].say('text', { text: 'And' });
      jest.advanceTimersByTime(46000);
    }
    expect(sources.length).toBeGreaterThan(2);
    expect(events[events.length - 1]).toBe('failed');
  });

  test('a refused or silent stream is opened again; in the end the reply is given up', () => {
    const onEvent = jest.fn();
    followReply(12, onEvent, { Source });
    sources[0].readyState = 2;
    jest.advanceTimersByTime(2000);
    expect(sources).toHaveLength(2);
    sources[1].onopen();
    jest.advanceTimersByTime(46000);
    expect(sources).toHaveLength(3);
    expect(onEvent).not.toHaveBeenCalled();
    jest.advanceTimersByTime(110000);
    expect(onEvent).toHaveBeenCalledWith({ type: 'failed', replyId: 12, error: null });
    const opened = sources.length;
    jest.advanceTimersByTime(60000);
    expect(sources).toHaveLength(opened);
  });
});

describe('recordings', () => {
  const file = new Blob(['RIFF']);
  const kept = { callId: 'c', entryId: 11, sound: new Int16Array(480) };

  test('a sound holds the segments asked for; what came before is let go with them', () => {
    const recordings = createRecordings();
    recordings.append(1, new Int16Array(480)); // a cough
    recordings.append(2, new Int16Array(480));
    recordings.append(3, new Int16Array(960));
    recordings.append(4, new Int16Array(480));
    expect(recordings.soundOf([2, 3])).toHaveLength(1440);
    recordings.forget([2, 3]);
    expect(recordings.soundOf([1, 2, 3])).toBe(null);
    expect(recordings.soundOf([4])).toHaveLength(480);
    expect(recordings.soundOf([])).toBe(null);
  });

  test('its file is a small one where the browser can make it, else a WAV', async () => {
    expect(await fileOf(new Int16Array(480))).toMatchObject({ size: 44 + 960, type: 'audio/wav' });
    // Half the rate when it is very long, or the line is slow.
    expect((await fileOf(new Int16Array(LARGE + 2))).size).toBe(44 + LARGE + 2);
    expect((await fileOf(new Int16Array(480), { isSlow: true })).size).toBe(44 + 480);
    const small = new Blob(['webm'], { type: 'audio/webm' });
    opusOf.mockResolvedValueOnce(small);
    expect(await fileOf(new Int16Array(480))).toBe(small);
  });

  test('it goes only when nothing more urgent is on its way', async () => {
    let through;
    const sending = sendRecording(kept, {
      isThrough: () => new Promise((resolve) => { through = resolve; }),
    });
    await flush();
    expect(api.post).not.toHaveBeenCalled();
    through(true);
    await sending;
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(api.post.mock.calls[0][1].get('audio_file').size).toBe(44 + 480);
  });

  test('is sent with the call it is from', async () => {
    await uploadRecording({ ...kept, file });
    const [url, form] = api.post.mock.calls[0];
    expect(url).toBe('/call/entry/11/audio');
    expect(form.get('call_id')).toBe('c');
    expect(form.get('audio_file').name).toBe('entry.wav');
    await uploadRecording({
      ...kept, file: new Blob(['x'], { type: 'audio/webm' }), transcribe: true, reply: false, silent: true,
    });
    expect(api.post.mock.calls[1][1].get('audio_file').name).toBe('entry.webm');
    expect(api.post.mock.calls[1][0]).toBe('/call/entry/11/audio?transcribe=1');
    expect(api.post.mock.calls[1][1].get('reply')).toBe('0');
    expect(api.post.mock.calls[1][1].get('silent')).toBe('1');
  });

  test('one after the other; retried, then given up quietly', async () => {
    const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});
    api.post.mockRejectedValue(new Error('Network Error'));
    const first = sendRecording(kept);
    const second = sendRecording({ ...kept, entryId: 13 });
    await flush();
    for (let i = 0; i < RETRY_MS.length; i += 1) await pass(RETRY_MS[i]);
    expect(await first).toBe(null);
    expect(api.post.mock.calls.map(([url]) => url))
      .toEqual([...new Array(RETRY_MS.length + 1).fill('/call/entry/11/audio'), '/call/entry/13/audio']);
    api.post.mockRejectedValue(refusal(413));
    await pass(RETRY_MS[0]);
    expect(await second).toBe(null);
    warn.mockRestore();
  });

  test('the words from a recording: waited for, with the reply unless the call is over', async () => {
    api.post.mockResolvedValueOnce({ data: { entry_id: 11, reply_id: null, code: 'still_transcribing' } })
      .mockResolvedValue({ data: { entry_id: 11, reply_id: 12, text: 'Hello' } });
    expect(await transcribeRecording(kept)).toEqual({
      replyId: 12, text: 'Hello', error: null, then: null,
    });
    expect(api.post).toHaveBeenCalledTimes(2);
    await transcribeRecording(kept, { wantsReply: () => false });
    expect(api.post.mock.calls[2][1].get('reply')).toBe('0');
    const noWords = refusal(422, { error: "Loore couldn't hear any words in this.", entry_id: 11 });
    api.post.mockRejectedValue(noWords);
    expect(await transcribeRecording(kept)).toEqual({ error: noWords });
    expect(await transcribeRecording({ ...kept, sound: null })).toEqual({ error: null });
  });
});
