// The parts of a call put together, with the browser's and the server's
// side played by the test. The rules themselves: engine.test.js.
import { askForMicrophone, listenTo } from './microphone';
import { createPlayer } from './player';
import { sendRecording, transcribeRecording } from './recordings';
import {
  endCall, endCallNow, followReply, sendTurn, stopReply,
} from './server';
import { NOT_UNDERSTOOD_TEXT, createSession } from './session';
import { createTranscriber } from './transcriber';
import { inRoom, whisper } from './conformance/sounds';
import { FRAME, RATE } from './voice';

jest.mock('./microphone', () => ({ ...jest.requireActual('./microphone'), askForMicrophone: jest.fn(), listenTo: jest.fn() }));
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
  freshSecret: jest.fn(), sendTurn: jest.fn(), stopReply: jest.fn(),
}));
jest.mock('../api', () => ({ __esModule: true, default: {} }));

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

const loud = Int16Array.from({ length: FRAME }, (_, i) => 9000 * Math.sin(i / 4));
const quiet = new Int16Array(FRAME);
const frames = async (samples, ms) => {
  for (let t = 0; t < ms; t += 20) {
    jest.advanceTimersByTime(20);
    // Speech is not even: a steady sound is taken for a machine.
    const level = samples === loud ? 0.5 + 0.5 * Math.abs(Math.sin(t / 90)) : 1;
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
  [sendTurn, stopReply, endCall, endCallNow, sendRecording, transcribeRecording, followReply]
    .forEach((f) => f.mockReset());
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
      tick() {}, takeSeconds: () => 1.5, close: jest.fn(),
    };
  });
  listenTo.mockImplementation((_, stream, options) => {
    microphone = { ...options, mute: jest.fn(), close: jest.fn() };
    return Promise.resolve(microphone);
  });
  context = {
    state: 'running', addEventListener() {}, removeEventListener() {}, resume: jest.fn(),
    close: jest.fn(() => Promise.resolve()),
  };
  Object.defineProperty(window, 'crypto', {
    value: { getRandomValues: (a) => a.fill(7) }, configurable: true,
  });
  session = createSession({
    context, stream: { getTracks: () => [] }, nodeId: 5,
    started: { call_id: 'c', parent_id: 5, transcription: { value: 's', url: 'wss://x' } },
    onView: (view) => views.push(view), onOver: (o) => over.push(o),
  });
  await session.open();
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
    seconds: 1.5,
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
  expect(sendRecording.mock.calls[0][0].file.size).toBeGreaterThan(44);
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
  expect(stopReply).toHaveBeenCalledWith(12, expect.any(Number));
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

test('End: the words not yet sent are saved, everything is closed, then it is said', async () => {
  endCall.mockResolvedValue({ entry_id: 21 });
  await frames(loud, 800);
  transcription.onWords({ segment: 1, text: 'And tomorrow', final: false, lost: false });
  session.end();
  transcription.onWords({ segment: 1, text: 'And tomorrow I', final: true, lost: false });
  await flush();
  expect(endCall).toHaveBeenCalledWith(expect.objectContaining({
    callId: 'c', text: 'And tomorrow I', parentId: 5, seconds: 1.5, recording: false,
  }));
  expect(microphone.close).toHaveBeenCalled();
  expect(voice.close).toHaveBeenCalled();
  expect(sendRecording).toHaveBeenCalledWith(expect.objectContaining({ entryId: 21 }));
  expect(over).toEqual([{
    reason: 'person', message: null, node: 21, unsaved: null, trying: false,
  }]);
});

test('End without a network: the words are shown and tried on, until they are saved', async () => {
  endCall.mockRejectedValue(new Error('Network Error'));
  await say('hmm');
  await frames(loud, 800);
  transcription.onWords({ segment: 2, text: 'And tomorrow', final: true, lost: false });
  session.end();
  await flush();
  expect(over).toHaveLength(1);
  expect(over[0]).toMatchObject({ unsaved: expect.stringContaining('And tomorrow'), trying: true });
  // The page closes meanwhile: a last try with a beacon.
  session.leave({ now: true });
  expect(endCallNow).toHaveBeenCalledWith(expect.objectContaining({
    text: expect.stringContaining('And tomorrow'),
  }));
  endCall.mockResolvedValue({ entry_id: 21 });
  jest.advanceTimersByTime(60000);
  await flush();
  expect(over[over.length - 1]).toMatchObject({ node: 21, unsaved: null, trying: false });
});

test('the page closes in the middle of a sentence: a beacon with the words so far', async () => {
  await frames(loud, 800);
  transcription.onWords({ segment: 1, text: 'And tomorrow', final: false, lost: false });
  session.leave({ now: true });
  expect(endCallNow).toHaveBeenCalledTimes(1);
  expect(endCallNow).toHaveBeenCalledWith(expect.objectContaining({
    text: 'And tomorrow', parentId: 5,
  }));
  expect(endCall).not.toHaveBeenCalled();
  expect(microphone.close).toHaveBeenCalled();
});

test('muted: nothing of the sound goes out', async () => {
  session.mute(true);
  expect(microphone.mute).toHaveBeenLastCalledWith(true);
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
  askForMicrophone.mockResolvedValue({ getTracks: () => [] });
  const first = microphone;
  microphone.onLost('ended');
  expect(state()).toBe('no-microphone');
  await flush();
  expect(listenTo).toHaveBeenCalled();
  expect(microphone).not.toBe(first);
  expect(first.close).toHaveBeenCalled();
  expect(state()).toBe('listening');
});

test('End in the middle of a word: nothing more is heard, though its words are waited for', async () => {
  await frames(loud, 800);
  session.end();
  expect(state()).toBe('ending');
  expect(microphone.close).toHaveBeenCalled();
  const before = heard.samples;
  await frames(loud, 600);
  expect(heard.samples).toBe(before);
});

test('another page of Loore opens: the last words are waited for', async () => {
  await frames(loud, 800);
  transcription.onWords({ segment: 1, text: 'And', final: false, lost: false });
  session.leave();
  expect(microphone.close).toHaveBeenCalled();
  expect(endCall).not.toHaveBeenCalled();
  transcription.onWords({ segment: 1, text: 'And tomorrow', final: true, lost: false });
  await flush();
  expect(endCall).toHaveBeenCalledWith(expect.objectContaining({ text: 'And tomorrow' }));
});

test('the person goes on: the sound of the sentence so far is sent again', async () => {
  await say('The water was so low.');
  const before = heard.samples;
  await frames(loud, 800);
  expect(heard.again).toEqual([[2, expect.any(Number)]]);
  expect(heard.again[0][1]).toBe(before);
});

test('End while the server hangs: the last words come under the entry of the turn before', async () => {
  let answer;
  sendTurn.mockImplementation((turn, { onTrouble }) => {
    onTrouble();
    return new Promise((resolve) => { answer = resolve; });
  });
  endCall.mockResolvedValue({ entry_id: 21 });
  await say('I had a free evening.');
  await frames(loud, 800);
  transcription.onWords({ segment: 2, text: 'I had a free evening. And I slept.', final: true, lost: false });
  session.end();
  await flush();
  jest.advanceTimersByTime(2000);
  await flush();
  expect(endCall).not.toHaveBeenCalled();
  expect(over).toEqual([expect.objectContaining({
    unsaved: 'I had a free evening. And I slept.', trying: true,
  })]);
  answer({ entryId: 11, replyId: 12 });
  await flush();
  expect(endCall).toHaveBeenCalledWith(expect.objectContaining({ text: 'And I slept.', parentId: 11 }));
  expect(over[over.length - 1]).toMatchObject({ node: 21, unsaved: null, trying: false });
});

test('the turn before the end is refused: all of its words go with the end', async () => {
  let answer;
  sendTurn.mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
  endCall.mockResolvedValue({ entry_id: 21 });
  await say('I had a free evening.');
  session.end();
  await flush();
  answer({ refused: true, message: 'No.', ends: false });
  await flush();
  expect(endCall).toHaveBeenCalledWith(expect.objectContaining({
    text: 'I had a free evening.', parentId: 5,
  }));
});

test('closing the page is asked about while words are only here', async () => {
  const closes = () => {
    const event = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };
  await say('I had a free evening.');
  expect(closes()).toBe(false);
  transcription.onOffline();
  await frames(loud, 800);
  expect(closes()).toBe(true);
  transcription.onOnline();
  transcription.onWords({ segment: 2, text: 'I had a free evening. And I slept.', final: true, lost: false });
  expect(closes()).toBe(false);
  // The end cannot be saved yet.
  endCall.mockRejectedValue(new Error('Network Error'));
  session.end();
  await flush();
  expect(closes()).toBe(true);
  endCall.mockResolvedValue({ entry_id: 21 });
  jest.advanceTimersByTime(60000);
  await flush();
  expect(closes()).toBe(false);
});

test('the microphone is blocked during the call: said so, and asked for when it may be allowed', async () => {
  askForMicrophone.mockReset();
  askForMicrophone.mockRejectedValue(Object.assign(new Error('no'), { name: 'NotAllowedError' }));
  microphone.onLost('ended');
  await flush();
  expect(views[views.length - 1]).toMatchObject({
    state: 'no-microphone', blocked: expect.stringMatching(/blocked for this page.*press Try again/),
  });
  jest.advanceTimersByTime(30000);
  await flush();
  expect(askForMicrophone).toHaveBeenCalledTimes(1);
  session.askAgain();
  await flush();
  expect(askForMicrophone).toHaveBeenCalledTimes(2);
  document.dispatchEvent(new Event('visibilitychange'));
  await flush();
  expect(askForMicrophone).toHaveBeenCalledTimes(3);
  askForMicrophone.mockResolvedValue({ getTracks: () => [] });
  session.askAgain();
  await flush();
  expect(views[views.length - 1]).toMatchObject({ state: 'listening', blocked: null });
});

test('a new microphone that cannot be listened to, or comes after the end, is let go', async () => {
  const track = () => { const stop = jest.fn(); return { stop, getTracks: () => [{ stop }] }; };
  const broken = track();
  askForMicrophone.mockResolvedValue(broken);
  listenTo.mockRejectedValue(new Error('another sample rate'));
  microphone.onLost('ended');
  await flush();
  expect(broken.stop).toHaveBeenCalled();
  let give;
  askForMicrophone.mockReturnValue(new Promise((resolve) => { give = resolve; }));
  jest.advanceTimersByTime(3000);
  session.end();
  const late = track();
  give(late);
  await flush();
  expect(late.stop).toHaveBeenCalled();
});

test('the sound never started: said so, and started again', async () => {
  context.state = 'suspended';
  context.resume.mockReturnValue(Promise.resolve());
  await frames(quiet, 1000);
  expect(state()).toBe('no-microphone');
  expect(context.resume).toHaveBeenCalled();
});
