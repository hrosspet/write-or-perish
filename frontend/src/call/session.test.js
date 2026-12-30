// The parts of a call put together, with the browser's and the server's
// side played by the test. The rules themselves: engine.test.js.
import { listenTo } from './microphone';
import { createPlayer } from './player';
import { sendRecording, transcribeRecording } from './recordings';
import {
  discardRecording, endCall, endCallNow, followReply, freshSecret, letGo, sendTurn, stopReply,
} from './server';
import { NOT_UNDERSTOOD_TEXT, createSession } from './session';
import { createTranscriber } from './transcriber';
import { inRoom, whisper } from './conformance/sounds';
import { FRAME, RATE } from './voice';

jest.mock('./microphone', () => ({ ...jest.requireActual('./microphone'), listenTo: jest.fn() }));
jest.mock('./player', () => ({ createPlayer: jest.fn() }));
jest.mock('./transcriber', () => ({ createTranscriber: jest.fn() }));
jest.mock('./timing', () => ({
  createTiming: () => ({ start() {}, answered() {}, mark() {} }),
}));
jest.mock('./recordings', () => ({
  ...jest.requireActual('./recordings'), sendRecording: jest.fn(), transcribeRecording: jest.fn(),
}));
jest.mock('./server', () => ({
  ...jest.requireActual('./server'),
  endCall: jest.fn(), endCallNow: jest.fn(), fetchSound: jest.fn(), followReply: jest.fn(),
  freshSecret: jest.fn(), sendTurn: jest.fn(), stopReply: jest.fn(), letGo: jest.fn(),
  discardRecording: jest.fn(),
}));
jest.mock('../api', () => ({ __esModule: true, default: {} }));
let mockIsIOS = false;
jest.mock('../utils/isIOS', () => ({ __esModule: true, get default() { return mockIsIOS; } }));

const flush = async () => { for (let i = 0; i < 30; i += 1) await Promise.resolve(); }; // eslint-disable-line no-await-in-loop
const refusal = (status, data) => Object.assign(new Error('no'), { response: { status, data } });

let heard; // what the session gave to the transcription
let microphone;
let transcription;
let voice;
let reply;
let views;
let over;
let session;
let context;
let recorder; // the recording that runs along
let recorded; // the number of its next chunk
let left;
let behind; // how far the live sound is behind

const ON = { call_id: 'c', parent_id: 5, transcription: { value: 's', url: 'wss://x' } };
const begin = (more = {}) => {
  session = createSession({
    context, recorder, nodeId: 5, starting: Promise.resolve(ON),
    onView: (view) => views.push(view), onOver: (o) => over.push(o),
    onLeft: () => { left += 1; },
    ...more,
  });
  return session.open();
};

const loud = Int16Array.from({ length: FRAME }, (_, i) => 9000 * Math.sin(i / 4));
const quiet = new Int16Array(FRAME);
const frames = async (samples, ms) => {
  for (let t = 0; t < ms; t += 20) {
    jest.advanceTimersByTime(20);
    // Speech is not even: a steady sound is taken for a machine.
    const level = samples !== quiet ? 0.5 + 0.5 * Math.abs(Math.sin(t / 90)) : 1;
    microphone.onFrame(samples.map((s) => s * level));
    await flush(); // eslint-disable-line no-await-in-loop
  }
};
const say = async (text, { segment = 1 } = {}) => {
  await frames(loud, 800);
  await frames(quiet, 700);
  transcription.onWords({ segment, text, final: true, lost: false });
  await frames(quiet, 300);
};
const state = () => views[views.length - 1].state;

beforeEach(async () => {
  jest.useFakeTimers('modern');
  heard = { commits: [], samples: 0, again: [] };
  views = [];
  over = [];
  left = 0;
  behind = 0;
  recorded = 0;
  [sendTurn, stopReply, endCall, endCallNow, sendRecording, transcribeRecording, followReply,
    letGo, freshSecret, discardRecording].forEach((f) => f.mockReset());
  sendRecording.mockResolvedValue({ ok: true });
  letGo.mockResolvedValue({});
  recorder = {
    session: () => 'rec', stream: () => ({ getTracks: () => [] }),
    next: jest.fn(() => { recorded += 1; return Promise.resolve(recorded); }),
    mute: jest.fn(), again: jest.fn(() => Promise.resolve({ getTracks: () => [] })),
    stop: jest.fn(() => Promise.resolve()), saved: jest.fn(() => Promise.resolve()),
  };
  sendTurn.mockResolvedValue({ entryId: 11, replyId: 12 });
  stopReply.mockResolvedValue();
  endCall.mockResolvedValue({ entry_id: null });
  followReply.mockImplementation((id, onEvent) => { reply = onEvent; return jest.fn(); });
  createPlayer.mockImplementation((options) => {
    voice = {
      ...options, analyser: null, load: jest.fn(), begin: jest.fn(), quieter: jest.fn(),
      louder: jest.fn(), silence: jest.fn(), position: () => ({ part: 0, share: 0.5 }),
      isSounding: () => false, close: jest.fn(),
    };
    return voice;
  });
  createTranscriber.mockImplementation((options) => {
    transcription = options;
    return {
      append: (s) => { heard.samples += s.length; }, commit: (n) => heard.commits.push(n),
      again: (n, s) => heard.again.push([n, s.length]),
      tick() {}, behind: () => behind, takeSeconds: () => 1.5, close: jest.fn(),
    };
  });
  listenTo.mockImplementation((_, stream, options) => {
    microphone = { ...options, close: jest.fn() };
    return Promise.resolve(microphone);
  });
  context = {
    state: 'running', addEventListener() {}, removeEventListener() {}, resume: jest.fn(),
    close: jest.fn(() => Promise.resolve()),
  };
  Object.defineProperty(window, 'crypto', {
    value: { getRandomValues: (a) => a.fill(7) }, configurable: true,
  });
  await begin();
  await frames(quiet, 400);
});
afterEach(() => { session.leave(); jest.useRealTimers(); });

test('a pause sends the words, the reply is played, and the recording follows it', async () => {
  await say('I had a free evening.');
  expect(heard.commits).toEqual([1]);
  expect(heard.samples).toBeGreaterThan(24000 * 0.8);
  expect(heard.samples).toBeLessThan(24000 * 1.7);
  expect(sendTurn.mock.calls[0][0]).toEqual({
    call_id: 'c', key: `${'07'.repeat(9)}-1`, text: 'I had a free evening.', parent_id: 5,
    seconds: 1.5, session: 'rec',
  });
  expect(followReply).toHaveBeenCalledWith(12, expect.any(Function));
  reply({ type: 'text', replyId: 12, text: 'And then?' });
  reply({ type: 'part', replyId: 12, index: 0, url: '/a', seconds: 1, text: 'And then?' });
  expect(voice.load).toHaveBeenCalledWith(expect.objectContaining({ replyId: 12, index: 0, url: '/a' }));
  expect(voice.begin).toHaveBeenCalledWith(12);
  voice.onSounding(12);
  expect(sendRecording).not.toHaveBeenCalled();
  reply({ type: 'done', replyId: 12, text: 'And then?', speech: true });
  voice.onHeard(12, 0);
  expect(sendRecording).toHaveBeenCalledTimes(1);
  expect(sendRecording.mock.calls[0][0]).toMatchObject({ callId: 'c', entryId: 11 });
  expect(sendRecording.mock.calls[0][0].sound.length).toBeGreaterThan(0);
  // And once that is saved, the running one lets go of it.
  await flush();
  expect(letGo).toHaveBeenCalledWith({
    callId: 'c', session: 'rec', before: 2, entryId: 11, parentId: 12,
  });
  expect(state()).toBe('listening');
});

test('a whisper over Loore: it goes on at its level until there is a word, and that stops it', async () => {
  await say('I had a free evening.');
  reply({ type: 'text', replyId: 12, text: 'And the kitchen got it.' });
  reply({ type: 'part', replyId: 12, index: 0, url: '/p0', seconds: 3, text: 'And the kitchen got it.' });
  await frames(quiet, 200);
  voice.onSounding(12);
  voice.isSounding = () => true;
  const before = heard.samples;
  const sound = inRoom(whisper(), { before: 200, after: 500 });
  for (let at = 0; at + FRAME <= sound.length; at += FRAME) {
    jest.advanceTimersByTime(20);
    microphone.onFrame(sound.slice(at, at + FRAME));
    await flush(); // eslint-disable-line no-await-in-loop
  }
  // All of it was sent: 2.5 s and what is around it.
  expect(heard.samples - before).toBeGreaterThan(2.5 * RATE);
  expect(voice.quieter).not.toHaveBeenCalled();
  expect(stopReply).not.toHaveBeenCalled();
  transcription.onWords({ segment: 2, text: 'Wait', final: false, lost: false });
  await flush();
  expect(voice.silence).toHaveBeenCalled();
  expect(stopReply).toHaveBeenCalledWith(12, expect.any(Number), undefined);
});

test('the transcription is gone: the words come from the recording, and only once', async () => {
  let transcribed;
  transcribeRecording.mockReturnValue(new Promise((resolve) => { transcribed = resolve; }));
  sendTurn.mockResolvedValue({ entryId: 11, replyId: null });
  transcription.onOffline();
  await frames(loud, 1000);
  await frames(quiet, 9000);
  expect(sendTurn).toHaveBeenCalledTimes(1);
  expect(sendTurn.mock.calls[0][0]).toMatchObject({ text: '', recording: true });
  expect(transcribeRecording.mock.calls[0][0]).toMatchObject({ callId: 'c', entryId: 11 });
  expect(transcribeRecording.mock.calls[0][1].wantsReply()).toBe(true);
  expect(followReply).not.toHaveBeenCalled();
  transcribed({ replyId: 12, text: 'I had a free evening.', error: null });
  await flush();
  expect(followReply).toHaveBeenCalledWith(12, expect.any(Function));
  reply({ type: 'part', replyId: 12, index: 0, url: '/a', seconds: 1, text: 'And then?' });
  voice.onSounding(12);
  reply({ type: 'done', replyId: 12, text: 'And then?' });
  voice.onHeard(12, 0);
  expect(sendRecording).not.toHaveBeenCalled(); // it has it already
});

test('no words in the recording: said so, and the call goes on', async () => {
  transcribeRecording.mockResolvedValue({ error: refusal(409, { error: 'x', entry_id: 11 }) });
  transcription.onOffline();
  await frames(loud, 1000);
  await frames(quiet, 9000);
  expect(views[views.length - 1]).toMatchObject({ note: NOT_UNDERSTOOD_TEXT, node: 11 });
  expect(over).toEqual([]);
});

// What comes back of Loore's voice from an iPhone's loudspeaker is as loud as
// this; on a computer nothing came back, so there it is somebody.
test.each([[true, 0], [false, 1]])('a sound of -40 dB over Loore (on an iPhone: %s) makes it quieter %s times', async (isIPhone, times) => {
  mockIsIOS = isIPhone;
  session.leave();
  await begin();
  await flush();
  await frames(quiet, 1000);
  await say('I had a free evening.');
  reply({ type: 'text', replyId: 12, text: 'And then?' });
  reply({ type: 'part', replyId: 12, index: 0, url: '/a', seconds: 9, text: 'And then?' });
  voice.onSounding(12);
  voice.isSounding = () => true;
  await frames(quiet, 1000);
  const before = heard.samples;
  await frames(loud.map((x) => x / 20), 600);
  expect(voice.quieter).toHaveBeenCalledTimes(times);
  // It is sent for its words all the same.
  expect(heard.samples - before).toBeGreaterThan(0.6 * RATE);
  mockIsIOS = false;
});

const answered = async () => {
  await say('I had a free evening.');
  reply({ type: 'text', replyId: 12, text: 'And then?' });
  reply({ type: 'part', replyId: 12, index: 0, url: '/a', seconds: 1, text: 'And then?' });
  voice.onSounding(12);
  reply({ type: 'done', replyId: 12, text: 'And then?', speech: true });
  voice.onHeard(12, 0);
  await flush();
};

test('Stop in the middle of a sentence: one request with all of it, and its answer is handed over', async () => {
  await answered();
  sendTurn.mockResolvedValue({ entryId: 13, replyId: 14, then: null });
  await frames(loud, 800);
  transcription.onWords({ segment: 2, text: 'And tomorrow', final: false, lost: false });
  session.stop();
  expect(state()).toBe('ending');
  expect(microphone.close).toHaveBeenCalled();
  expect(recorder.stop).toHaveBeenCalledTimes(1);
  transcription.onWords({ segment: 2, text: 'And tomorrow I', final: true, lost: false });
  await flush();
  expect(sendTurn).toHaveBeenCalledTimes(2);
  expect(sendTurn.mock.calls[1][0]).toEqual({
    call_id: 'c', key: `${'07'.repeat(9)}-2`, text: 'And tomorrow I', parent_id: 12, seconds: 1.5,
    session: 'rec', final: true,
  });
  expect(over).toEqual([{
    reason: 'answered', replyId: 14, entryId: 13, node: 13,
  }]);
  expect(endCall).not.toHaveBeenCalled();
  expect(voice.close).toHaveBeenCalled();
  // Its own recording follows.
  expect(sendRecording.mock.calls.pop()[0]).toMatchObject({ entryId: 13 });
});

test('on a slow line an entry\'s own recording waits for the live sound', async () => {
  await answered();
  const [, { isThrough }] = sendRecording.mock.calls[0];
  expect(await isThrough()).toBe(false);
  behind = 3000;
  let isSlow = null;
  isThrough().then((slow) => { isSlow = slow; });
  await frames(quiet, 1000);
  expect(isSlow).toBe(null);
  behind = 200;
  await frames(quiet, 600);
  expect(isSlow).toBe(true);
  // Nor is it kept back when the conversation is over.
  behind = 3000;
  isSlow = null;
  isThrough().then((slow) => { isSlow = slow; });
  session.stop();
  await frames(quiet, 600);
  expect(isSlow).toBe(true);
});

test('Stop with nothing new: Loore is asked to close the conversation', async () => {
  await answered();
  sendTurn.mockResolvedValue({
    entryId: null, replyId: 13, then: null, closing: true, aloud: true,
  });
  session.stop();
  await flush();
  expect(sendTurn).toHaveBeenCalledTimes(2);
  expect(sendTurn.mock.calls[1][0]).toMatchObject({
    call_id: 'c', text: '', parent_id: 12, final: true, session: 'rec',
  });
  expect(over).toEqual([{
    reason: 'answered', replyId: 13, entryId: null, closing: true, aloud: true, why: 'stopped', node: 12,
  }]);
  // The server has ended the recording with it.
  expect(endCall).not.toHaveBeenCalled();
});

test('and it does not get through: the recording is closed, and nobody waits', async () => {
  await answered();
  sendTurn.mockReturnValue(new Promise(() => {}));
  session.stop();
  await flush();
  expect(over).toEqual([]);
  jest.advanceTimersByTime(2500);
  await flush();
  expect(over).toEqual([{
    reason: 'stopped', message: null, code: null, node: 12,
  }]);
  expect(endCall).toHaveBeenCalledTimes(1);
  expect(endCall.mock.calls[0][0]).toMatchObject({
    callId: 'c', session: 'rec', text: null, recording: false,
  });
  expect(left).toBe(0);
});

test('Stop as Loore begins to speak: the microphone goes off, and the answer is heard to its end', async () => {
  await say('I had a free evening.');
  reply({ type: 'text', replyId: 12, text: 'And then?' });
  reply({ type: 'part', replyId: 12, index: 0, url: '/a', seconds: 1, text: 'And then?' });
  voice.onSounding(12);
  jest.advanceTimersByTime(300);
  session.stop();
  await flush();
  expect(microphone.close).toHaveBeenCalled();
  expect(recorder.stop).toHaveBeenCalledTimes(1);
  expect(voice.silence).not.toHaveBeenCalled();
  expect(views[views.length - 1]).toMatchObject({ state: 'speaking', last: true });
  jest.advanceTimersByTime(5000);
  await flush();
  expect(over).toEqual([]);
  reply({ type: 'done', replyId: 12, text: 'And then?', speech: true });
  voice.onHeard(12, 0);
  await flush();
  expect(sendTurn).toHaveBeenCalledTimes(2);
  expect(sendTurn.mock.calls[1][0]).toMatchObject({ text: '', final: true });
  expect(recorder.stop).toHaveBeenCalledTimes(1);
  expect(over).toHaveLength(1);
});

test('Stop, and its turn does not get through: the recording takes over, once', async () => {
  sendTurn.mockImplementation((turn, { onTrouble, isTaken }) => {
    onTrouble();
    return new Promise((resolve) => {
      const look = () => {
        if (isTaken()) resolve({ refused: true, message: null, ends: false });
        else setTimeout(look, 1000);
      };
      look();
    });
  });
  await frames(loud, 800);
  transcription.onWords({ segment: 1, text: 'And tomorrow I', final: true, lost: false });
  session.stop();
  await flush();
  expect(over).toEqual([]);
  jest.advanceTimersByTime(9000);
  await flush();
  expect(over).toEqual([{
    reason: 'recording', why: 'finalize', parentId: 5, node: null,
  }]);
  jest.advanceTimersByTime(5000);
  await flush();
  expect(over).toHaveLength(1);
});

test('without the words Stop is the recording\'s: first the answered part is let go of', async () => {
  let isLetGo;
  letGo.mockReturnValue(new Promise((resolve) => { isLetGo = resolve; }));
  await answered();
  expect(letGo).toHaveBeenCalledTimes(1);
  transcription.onOffline();
  await frames(loud, 1000);
  session.stop();
  jest.advanceTimersByTime(300);
  await flush();
  jest.advanceTimersByTime(1000);
  await flush();
  jest.advanceTimersByTime(800);
  await flush();
  expect(over).toEqual([]);
  isLetGo({});
  await flush();
  expect(over).toEqual([{
    reason: 'recording', why: 'finalize', parentId: 12, node: 12,
  }]);
  expect(sendTurn).toHaveBeenCalledTimes(1);
});

test('its own recording is still on the way when Stop is the recording\'s: it is let go of all the same', async () => {
  sendRecording.mockReturnValue(new Promise(() => {}));
  await answered();
  expect(letGo).not.toHaveBeenCalled();
  transcription.onOffline();
  await frames(loud, 1000);
  session.stop();
  jest.advanceTimersByTime(2100);
  await flush();
  // Else the words of the answered entry would be in the next one too.
  expect(letGo).toHaveBeenCalledTimes(1);
  expect(letGo).toHaveBeenCalledWith(expect.objectContaining({ entryId: 11, parentId: 12 }));
  expect(over).toEqual([{
    reason: 'recording', why: 'finalize', parentId: 12, node: 12,
  }]);
});

test('the call does not start: the recording goes on alone, and nothing is asked again', async () => {
  session.leave();
  over = [];
  await begin({ starting: Promise.reject(refusal(429, { code: 'too_many_secrets' })) });
  await flush();
  expect(over).toEqual([{
    reason: 'recording', why: 'refused', parentId: 5, gaveWay: true, node: null,
  }]);
  expect(recorder.stop).not.toHaveBeenCalled();
  expect(endCall).not.toHaveBeenCalled();
});

test('the start got no answer: the recording goes on alone, because the connection is slow', async () => {
  session.leave();
  over = [];
  await begin({ starting: Promise.reject(new Error('Network Error')) });
  await flush();
  expect(over).toEqual([expect.objectContaining({ reason: 'recording', why: 'slow' })]);
  expect(recorder.stop).not.toHaveBeenCalled();
});

test('a browser that cannot listen: the recording goes on alone', async () => {
  session.leave();
  over = [];
  listenTo.mockRejectedValue(new Error('no worklet'));
  await begin();
  expect(over).toEqual([expect.objectContaining({ reason: 'recording', why: 'refused' })]);
});

test('what is said before the server has answered the start goes out with its answer', async () => {
  session.leave();
  over = [];
  sendTurn.mockClear();
  let start;
  heard = { commits: [], samples: 0, again: [] };
  await begin({ starting: new Promise((resolve) => { start = resolve; }) });
  await frames(quiet, 400);
  await frames(loud, 6000);
  await frames(quiet, 6000);
  // All of it is given to the transcription, which keeps it.
  expect(heard.samples).toBeGreaterThan(24000 * 6);
  expect(heard.commits).toEqual([]);
  expect(state()).toBe('listening');
  start(ON);
  await flush();
  transcription.onOnline();
  await frames(quiet, 1500);
  expect(heard.commits).toEqual([1]);
  expect(sendTurn).not.toHaveBeenCalled();
  transcription.onWords({ segment: 1, text: 'I had a free evening.', final: true, lost: false });
  await flush();
  expect(sendTurn).toHaveBeenCalledWith(
    expect.objectContaining({ call_id: 'c', text: 'I had a free evening.' }), expect.anything());
});

test('the secret of the start is used first, and a refused new one ends the live part', async () => {
  await expect(transcription.getSecret()).resolves.toEqual(ON.transcription);
  freshSecret.mockResolvedValueOnce({ value: 'n' });
  await expect(transcription.getSecret()).resolves.toEqual({ value: 'n' });
  freshSecret.mockRejectedValueOnce(new Error('Network Error'));
  await expect(transcription.getSecret()).rejects.toThrow();
  await flush();
  expect(over).toEqual([]);
  freshSecret.mockRejectedValueOnce(refusal(429, { code: 'too_many_secrets' }));
  await expect(transcription.getSecret()).rejects.toThrow();
  await frames(quiet, 100);
  expect(over).toEqual([expect.objectContaining({ reason: 'recording', why: 'lost' })]);
});

test('a new thread from the Glean card: its first turn says so', async () => {
  session.leave();
  await begin({ nodeId: null, entry: 'glean' });
  await frames(quiet, 400);
  await answered();
  expect(sendTurn.mock.calls[0][0]).toMatchObject({ entry: 'glean' });
  await say('And I slept.', { segment: 2 });
  expect(sendTurn.mock.calls[1][0]).not.toHaveProperty('entry');
});

test('"just listen": the recording goes on, and the call is over at once', async () => {
  await say('Please only listen now.');
  reply({ type: 'listening', replyId: 12, until_stop: true });
  await flush();
  expect(over).toEqual([{
    reason: 'recording', why: 'until-stop', parentId: 5, gaveWay: true, node: 11,
  }]);
  expect(recorder.stop).not.toHaveBeenCalled();
  expect(microphone.close).toHaveBeenCalled();
  expect(endCall).not.toHaveBeenCalled();
});

test('the live time is used up: Loore ends its sentence, then the recording goes on alone', async () => {
  sendTurn.mockResolvedValue({ entryId: 11, replyId: 12, then: 'record' });
  await say('I had a free evening.');
  reply({ type: 'part', replyId: 12, index: 0, url: '/a', seconds: 1, text: 'And then?' });
  voice.onSounding(12);
  reply({ type: 'done', replyId: 12, text: 'And then?' });
  await frames(quiet, 500);
  expect(over).toEqual([]);
  voice.onHeard(12, 0);
  await flush();
  expect(over).toEqual([{
    reason: 'recording', why: 'limit', parentId: 12, gaveWay: true, node: 12,
  }]);
});

test('refused in the middle: said, and what is only in the recording is offered', async () => {
  sendTurn.mockResolvedValue({
    refused: true, entryId: 11, ends: true, message: 'Your limit.', code: 'monthly_spend_limit_reached',
  });
  endCall.mockResolvedValue({ recording: true });
  await say('I had a free evening.');
  jest.advanceTimersByTime(3000);
  await flush();
  expect(over).toEqual([{
    reason: 'refused', message: 'Your limit.', code: 'monthly_spend_limit_reached', node: 11,
  }]);
  expect(left).toBe(1);
});

test('Stop, and live has not heard a word: the recording has it, and nothing is thrown away', async () => {
  session.stop();
  await flush();
  expect(over).toEqual([{
    reason: 'recording', why: 'finalize', parentId: 5, node: null,
  }]);
  expect(sendTurn).not.toHaveBeenCalled();
  expect(endCall).not.toHaveBeenCalled();
  expect(discardRecording).not.toHaveBeenCalled();
});

test('the page closes before a word was heard: the server is told, and keeps the recording', async () => {
  session.leave();
  expect(endCallNow).toHaveBeenCalledWith(expect.objectContaining({
    text: null, recording: false, unheard: true, session: 'rec',
  }));
});

test('the end is told until the server has it', async () => {
  await answered();
  endCall.mockRejectedValueOnce(new Error('Network Error'));
  sendTurn.mockResolvedValue({ refused: true, ends: true });
  session.stop();
  await flush();
  expect(over).toHaveLength(1);
  jest.advanceTimersByTime(1000);
  await flush();
  expect(endCall).toHaveBeenCalledTimes(2);
  expect(discardRecording).not.toHaveBeenCalled();
});

test('a page in the background that hears nothing any more: the recording has it from there', async () => {
  const hide = (value) => {
    Object.defineProperty(document, 'visibilityState', { value, configurable: true });
    document.dispatchEvent(new Event('visibilitychange'));
  };
  hide('hidden');
  await frames(quiet, 200);
  expect(over).toEqual([]);
  microphone.onLost('muted');
  await flush();
  expect(over).toEqual([expect.objectContaining({ reason: 'recording', why: 'hidden' })]);
  hide('visible');
});

test('the page closes in the middle of a sentence: a beacon with the words so far', async () => {
  await frames(loud, 800);
  transcription.onWords({ segment: 1, text: 'And tomorrow', final: false, lost: false });
  session.leave();
  expect(endCallNow).toHaveBeenCalledTimes(1);
  expect(endCallNow).toHaveBeenCalledWith(expect.objectContaining({
    text: 'And tomorrow', parentId: 5, session: 'rec',
  }));
  expect(endCall).not.toHaveBeenCalled();
  expect(over).toEqual([]);
  expect(microphone.close).toHaveBeenCalled();
});

test('the page closes while Stop\'s turn is on its way: nothing is sent twice', async () => {
  sendTurn.mockReturnValue(new Promise(() => {}));
  await frames(loud, 800);
  transcription.onWords({ segment: 1, text: 'And tomorrow', final: true, lost: false });
  session.stop();
  await flush();
  expect(sendTurn).toHaveBeenCalledTimes(1);
  session.leave();
  expect(endCallNow).not.toHaveBeenCalled();
  expect(endCall).not.toHaveBeenCalled();
});

test('muted: nothing of the sound goes out', async () => {
  session.mute(true);
  expect(recorder.mute).toHaveBeenLastCalledWith(true);
  await frames(loud, 1000);
  expect(heard.samples).toBe(0);
  expect(state()).toBe('muted');
  session.mute(false);
  await frames(loud, 1000);
  expect(heard.samples).toBeGreaterThan(0);
});

test('muted in the middle of a word, and speaking again at once: the first word is heard', async () => {
  await frames(loud, 600);
  session.mute(true);
  await frames(loud, 1000);
  expect(heard.commits).toEqual([1]);
  const before = heard.samples;
  session.mute(false);
  await frames(loud, 440);
  await frames(quiet, 700);
  expect(heard.samples - before).toBeGreaterThanOrEqual(24000 * 0.44);
  expect(heard.commits).toEqual([1, 2]);
});

test('the headset is gone: another microphone is asked for', async () => {
  const another = { getTracks: () => [] };
  recorder.again.mockResolvedValue(another);
  const first = microphone;
  microphone.onLost('ended');
  expect(state()).toBe('no-microphone');
  await flush();
  expect(listenTo.mock.calls[listenTo.mock.calls.length - 1][1]).toBe(another);
  expect(microphone).not.toBe(first);
  expect(first.close).toHaveBeenCalled();
  expect(state()).toBe('listening');
});

test('the browser\'s recorder gave up: heard is the stream it goes on with, or another microphone is asked for', async () => {
  session.leave();
  let tell;
  recorder.listen = (listener) => { tell = listener; };
  await begin();
  await frames(quiet, 400);
  const first = microphone;
  const next = { getTracks: () => [] };
  tell(next);
  await flush();
  expect(listenTo.mock.calls[listenTo.mock.calls.length - 1][1]).toBe(next);
  expect(first.close).toHaveBeenCalled();
  expect(recorder.again).not.toHaveBeenCalled();
  expect(state()).toBe('listening');

  let give;
  recorder.again.mockReturnValue(new Promise((resolve) => { give = resolve; }));
  tell(null);
  expect(state()).toBe('no-microphone');
  // It got one by itself meanwhile.
  tell(next);
  await flush();
  expect(state()).toBe('listening');
  give(next);
  await flush();
  expect(state()).toBe('listening');
  session.stop();
  const before = listenTo.mock.calls.length;
  tell(next);
  await flush();
  expect(listenTo).toHaveBeenCalledTimes(before);
});

test('Stop in the middle of a word: nothing more is heard, though its words are waited for', async () => {
  await frames(loud, 800);
  session.stop();
  expect(state()).toBe('ending');
  expect(microphone.close).toHaveBeenCalled();
  const before = heard.samples;
  await frames(loud, 600);
  expect(heard.samples).toBe(before);
});

test('the person goes on: the sound of the sentence so far is sent again', async () => {
  await say('The water was so low.');
  const before = heard.samples;
  await frames(loud, 800);
  expect(heard.again).toEqual([[2, expect.any(Number)]]);
  expect(heard.again[0][1]).toBe(before);
});

test('Stop while a turn is on its way: that one\'s entry goes on, and it is not tried again', async () => {
  const turns = [];
  sendTurn.mockImplementation((turn, { isTaken }) => {
    turns.push({ turn, isTaken });
    return new Promise(() => {});
  });
  await say('I had a free evening.');
  await frames(loud, 800);
  transcription.onWords({ segment: 2, text: 'I had a free evening. And I slept.', final: true, lost: false });
  expect(turns[0].isTaken()).toBe(false);
  session.stop();
  await flush();
  jest.advanceTimersByTime(1000);
  await flush();
  expect(turns[1].turn).toMatchObject({
    final: true, text: 'I had a free evening. And I slept.', after: turns[0].turn.key,
  });
  expect(turns[0].isTaken()).toBe(true);
  expect(turns[1].isTaken()).toBe(false);
});

test('the microphone is blocked during the call: said so, and asked for when it may be allowed', async () => {
  recorder.again.mockRejectedValue(Object.assign(new Error('no'), { name: 'NotAllowedError' }));
  microphone.onLost('ended');
  await flush();
  expect(views[views.length - 1]).toMatchObject({
    state: 'no-microphone', blocked: expect.stringMatching(/blocked for this page.*press Try again/),
  });
  jest.advanceTimersByTime(30000);
  await flush();
  expect(recorder.again).toHaveBeenCalledTimes(1);
  session.askAgain();
  await flush();
  expect(recorder.again).toHaveBeenCalledTimes(2);
  document.dispatchEvent(new Event('visibilitychange'));
  await flush();
  expect(recorder.again).toHaveBeenCalledTimes(3);
  recorder.again.mockResolvedValue({ getTracks: () => [] });
  session.askAgain();
  await flush();
  expect(views[views.length - 1]).toMatchObject({ state: 'listening', blocked: null });
});

test('a new microphone that comes after Stop is not listened to', async () => {
  let give;
  recorder.again.mockReturnValue(new Promise((resolve) => { give = resolve; }));
  microphone.onLost('ended');
  session.stop();
  listenTo.mockClear();
  give({ getTracks: () => [] });
  await flush();
  expect(listenTo).not.toHaveBeenCalled();
});

test('the sound never started: said so, and started again', async () => {
  context.state = 'suspended';
  context.resume.mockReturnValue(Promise.resolve());
  await frames(quiet, 1000);
  expect(state()).toBe('no-microphone');
  expect(context.resume).toHaveBeenCalled();
});
