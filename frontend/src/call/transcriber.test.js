import {
  NO_ANSWER_MS, OPEN_TIMEOUT_MS, RENEW_AFTER_MS, SECRET_LASTS_MS, SECRET_TRIES, createTranscriber,
} from './transcriber';

const RATE = 24000;
const seconds = (s) => new Int16Array(RATE * s).fill(5);

class FakeSocket {
  static all = [];

  constructor(url, protocols) {
    Object.assign(this, { url, protocols, readyState: 0, sent: [] });
    FakeSocket.all.push(this);
  }

  open() {
    this.readyState = 1;
    this.say({ type: 'session.created', session: {} });
  }

  send(text) {
    const message = JSON.parse(text);
    this.sent.push(message);
  }

  close() { this.readyState = 3; this.closed = true; }

  // The other side goes.
  break() { this.readyState = 3; if (this.onclose) this.onclose({ code: 1006 }); }

  say(message) { if (this.onmessage) this.onmessage({ data: JSON.stringify(message) }); }

  delta(item, delta) {
    this.say({ type: 'conversation.item.input_audio_transcription.delta', item_id: item, delta });
  }

  completed(item, transcript) {
    this.say({
      type: 'conversation.item.input_audio_transcription.completed', item_id: item, transcript,
    });
  }

  get kinds() { return this.sent.map((m) => m.type.replace('input_audio_buffer.', '')); }

  get samples() {
    return this.sent.filter((m) => m.audio)
      .reduce((n, m) => n + window.atob(m.audio).length / 2, 0);
  }
}

const secret = (value) => ({ value, url: 'wss://x/v1' });
const flush = async () => { for (let i = 0; i < 5; i += 1) await Promise.resolve(); }; // eslint-disable-line no-await-in-loop

let words;
let log;
let getSecret;
let transcriber;

async function start(options = {}) {
  words = [];
  log = [];
  let n = 0;
  getSecret = jest.fn(() => {
    n += 1;
    return Promise.resolve(secret(n > 1 ? `fresh${n - 1}` : 'first'));
  });
  transcriber = createTranscriber({
    getSecret,
    onWords: (w) => words.push(w),
    onOffline: () => log.push('offline'),
    onOnline: () => log.push('online'),
    Socket: FakeSocket,
    ...options,
  });
  await flush();
}

beforeEach(() => {
  jest.useFakeTimers('modern');
  FakeSocket.all = [];
});
afterEach(() => {
  if (transcriber) transcriber.close();
  jest.useRealTimers();
});

const latest = () => FakeSocket.all[FakeSocket.all.length - 1];

test('opens with the secret as a protocol, never in the address', async () => {
  await start();
  expect(latest().url).toBe('wss://x/v1');
  expect(latest().protocols).toEqual(['realtime', 'openai-insecure-api-key.first']);
  expect(getSecret).toHaveBeenCalledTimes(1);
});

test('a secret is used again for a new connection until it is old: there are few of them', async () => {
  await start();
  latest().open();
  jest.advanceTimersByTime(SECRET_LASTS_MS - 1000);
  latest().break();
  jest.advanceTimersByTime(0);
  await flush();
  expect(FakeSocket.all).toHaveLength(2);
  expect(getSecret).toHaveBeenCalledTimes(1);
  latest().open();
  jest.advanceTimersByTime(2000);
  latest().break();
  jest.advanceTimersByTime(1000);
  await flush();
  expect(FakeSocket.all).toHaveLength(3);
  expect(latest().protocols[1]).toBe('openai-insecure-api-key.fresh1');
});

test('a secret with which no connection opens is replaced', async () => {
  await start();
  for (let i = 0; i < SECRET_TRIES; i += 1) {
    expect(latest().protocols[1]).toBe('openai-insecure-api-key.first');
    latest().break();
    jest.advanceTimersByTime(4000);
    await flush(); // eslint-disable-line no-await-in-loop
  }
  expect(latest().protocols[1]).toBe('openai-insecure-api-key.fresh1');
  expect(getSecret).toHaveBeenCalledTimes(2);
});

test('sound before the connection is open is sent once it is', async () => {
  await start();
  transcriber.append(seconds(0.5));
  transcriber.append(seconds(0.5));
  transcriber.commit(1);
  expect(latest().sent).toEqual([]);
  latest().open();
  expect(latest().kinds).toEqual(['append', 'commit']);
  expect(latest().samples).toBe(RATE);
});

test('before it is ready nothing is opened or given up, however long that takes', async () => {
  let ready;
  FakeSocket.all = [];
  await start({ ready: new Promise((resolve) => { ready = resolve; }) });
  transcriber.append(seconds(12));
  window.dispatchEvent(new Event('online'));
  jest.advanceTimersByTime(18000);
  await flush();
  expect([FakeSocket.all.length, getSecret.mock.calls.length, log]).toEqual([0, 0, []]);
  ready();
  await flush();
  latest().open();
  expect(log).toEqual(['online']);
  expect(latest().samples).toBe(12 * RATE);
  expect(getSecret).toHaveBeenCalledTimes(1);
});

test('much sound at once is understood for a while: it is not late while words come', async () => {
  await start();
  const socket = latest();
  transcriber.append(seconds(20));
  transcriber.commit(1);
  transcriber.append(seconds(1));
  transcriber.commit(2);
  socket.open();
  for (let i = 0; i < 3; i += 1) {
    jest.advanceTimersByTime(NO_ANSWER_MS - 500);
    socket.delta('a', ' and');
    transcriber.tick();
  }
  expect(socket.closed).toBeFalsy();
  socket.completed('a', 'and and and');
  jest.advanceTimersByTime(NO_ANSWER_MS - 500);
  transcriber.tick();
  expect(socket.closed).toBeFalsy();
  // The second one is never answered: noticed after as long as ever.
  jest.advanceTimersByTime(600);
  transcriber.tick();
  expect(socket.closed).toBe(true);
});

test('words come by segment, also when two are on their way', async () => {
  await start();
  const socket = latest();
  socket.open();
  transcriber.append(seconds(1));
  socket.delta('a', ' I');
  socket.delta('a', ' had');
  transcriber.commit(1);
  transcriber.append(seconds(1));
  transcriber.commit(2);
  socket.say({ type: 'input_audio_buffer.committed', item_id: 'a' });
  socket.say({ type: 'input_audio_buffer.committed', item_id: 'b' });
  socket.delta('b', ' Yes');
  socket.completed('a', 'I had it.');
  socket.completed('b', 'Yes.');
  expect(words.map((w) => [w.segment, w.text, w.final])).toEqual([
    [1, 'I', false], [1, 'I had', false], [2, 'Yes', false],
    [1, 'I had it.', true], [2, 'Yes.', true],
  ]);
});

test('a sound sent again goes before the segment\'s own, and with it over a new connection', async () => {
  await start();
  latest().open();
  transcriber.append(seconds(1));
  transcriber.commit(1);
  latest().say({ type: 'input_audio_buffer.committed', item_id: 'a' });
  latest().completed('a', 'The water was so low.');
  const before = latest().samples;
  transcriber.again(2, seconds(1));
  transcriber.append(seconds(2));
  // 0.1 s of silence stands between them.
  expect(latest().samples - before).toBe(3.1 * RATE);
  // Too late for a segment that has begun, or is over.
  transcriber.again(2, seconds(1));
  transcriber.again(1, seconds(1));
  expect(latest().samples - before).toBe(3.1 * RATE);
  expect(transcriber.takeSeconds()).toBeCloseTo(4.1);
  latest().break();
  jest.advanceTimersByTime(30000);
  await flush();
  latest().open();
  expect(latest().samples).toBe(3.1 * RATE);
});

test('a segment without sound is answered here; one too short is filled up', async () => {
  await start();
  latest().open();
  transcriber.commit(1);
  expect(words).toEqual([{ segment: 1, text: '', final: true, lost: false }]);
  expect(latest().sent).toEqual([]);
  transcriber.append(seconds(0.02));
  transcriber.commit(2);
  expect(latest().samples).toBe(RATE / 10);
  latest().say({ type: 'error', error: { code: 'input_audio_buffer_commit_empty' } });
  expect(words[1]).toMatchObject({ segment: 2, text: '', final: true });
});

test('broken in the middle: the sound goes again over a new connection, the words stay', async () => {
  await start();
  const first = latest();
  first.open();
  transcriber.append(seconds(1));
  transcriber.commit(1);
  transcriber.append(seconds(2));
  first.delta('a', ' I had');
  first.delta('b', ' and then');
  first.break();
  expect(log).toEqual(['online', 'offline']);
  transcriber.append(seconds(1));
  jest.advanceTimersByTime(0);
  await flush();
  const second = latest();
  expect(second).not.toBe(first);
  second.open();
  expect(log).toEqual(['online', 'offline', 'online']);
  expect(second.kinds).toEqual(['append', 'commit', 'append', 'append', 'append']);
  expect(second.samples).toBe(4 * RATE);
  const before = words.length;
  second.delta('c', ' I');
  expect(words).toHaveLength(before);
  second.delta('c', ' had it');
  expect(words[before]).toMatchObject({ segment: 1, text: 'I had it' });
  second.completed('c', 'I had it.');
  second.delta('d', ' and then we left');
  expect(words[words.length - 1]).toMatchObject({ segment: 2, text: 'and then we left' });
  // What the old one still says is not listened to.
  first.delta('b', ' old');
  expect(words[words.length - 1].text).toBe('and then we left');
  // Sound that was sent twice is counted twice: it is charged twice.
  expect(transcriber.takeSeconds()).toBe(7);
  expect(transcriber.takeSeconds()).toBe(0);
});

test('it is tried again and again, with longer waits', async () => {
  await start();
  getSecret.mockRejectedValue(new Error('offline'));
  jest.advanceTimersByTime(OPEN_TIMEOUT_MS + SECRET_LASTS_MS);
  await flush();
  for (let i = 0; i < 60; i += 1) {
    jest.advanceTimersByTime(1000);
    await flush(); // eslint-disable-line no-await-in-loop
  }
  expect(log).toEqual(['offline']);
  expect(getSecret.mock.calls.length).toBeGreaterThan(3);
  expect(getSecret.mock.calls.length).toBeLessThan(10);
  getSecret.mockResolvedValue(secret('late'));
  window.dispatchEvent(new Event('online'));
  await flush();
  latest().open();
  expect(log).toEqual(['offline', 'online']);
});

test('a connection that opens and is refused was never one: no sound is sent to it', async () => {
  await start();
  transcriber.append(seconds(1));
  latest().readyState = 1;
  latest().say({ type: 'error', error: { code: 'insufficient_quota' } });
  expect(log).toEqual(['offline']);
  jest.advanceTimersByTime(0);
  await flush();
  latest().readyState = 1;
  latest().break();
  jest.advanceTimersByTime(500);
  await flush();
  expect(FakeSocket.all).toHaveLength(3);
  expect(log).toEqual(['offline']);
  expect(transcriber.takeSeconds()).toBe(0);
  latest().open();
  expect(log).toEqual(['offline', 'online']);
  expect(transcriber.takeSeconds()).toBe(1);
});

test('a connection that never opens is given up', async () => {
  await start();
  const first = latest();
  jest.advanceTimersByTime(OPEN_TIMEOUT_MS + 1);
  await flush();
  expect(first.closed).toBe(true);
  expect(latest()).not.toBe(first);
});

test('no answer for too long: the connection counts as broken', async () => {
  await start();
  const first = latest();
  first.open();
  transcriber.append(seconds(1));
  transcriber.commit(1);
  jest.advanceTimersByTime(NO_ANSWER_MS + 100);
  transcriber.tick();
  expect(log).toEqual(['online', 'offline']);
  jest.advanceTimersByTime(0);
  await flush();
  latest().open();
  expect(latest().samples).toBe(RATE);
  transcriber.tick();
  expect(log).toEqual(['online', 'offline', 'online']);
});

test('taken twice and never answered: the words have to come from the recording', async () => {
  await start();
  latest().open();
  transcriber.append(seconds(1));
  transcriber.commit(1);
  jest.advanceTimersByTime(NO_ANSWER_MS + 100);
  transcriber.tick();
  jest.advanceTimersByTime(0);
  await flush();
  latest().open();
  expect(words).toEqual([]);
  jest.advanceTimersByTime(NO_ANSWER_MS + 100);
  transcriber.tick();
  expect(words).toEqual([{ segment: 1, text: '', final: true, lost: true }]);
  jest.advanceTimersByTime(500);
  await flush();
  latest().open();
  expect(latest().samples).toBe(0);
});

test('before the session’s hour is over a new one is opened, in silence', async () => {
  await start();
  const first = latest();
  first.open();
  transcriber.append(seconds(1));
  jest.advanceTimersByTime(RENEW_AFTER_MS + 1);
  transcriber.tick();
  await flush();
  expect(FakeSocket.all).toHaveLength(1); // not in the middle of a sentence
  transcriber.commit(1);
  first.completed('a', 'Yes.');
  transcriber.tick();
  await flush();
  expect(FakeSocket.all).toHaveLength(2);
  expect(first.closed).toBeUndefined();
  latest().open();
  expect(first.closed).toBe(true);
  expect(log).toEqual(['online']);
});

test('the service gives up on a segment: its words so far, marked', async () => {
  await start();
  latest().open();
  transcriber.append(seconds(1));
  transcriber.commit(1);
  latest().delta('a', ' I had');
  latest().say({ type: 'conversation.item.input_audio_transcription.failed', item_id: 'a' });
  expect(words[words.length - 1]).toEqual({ segment: 1, text: 'I had', final: true, lost: true });
});

test('closed: nothing more is opened or said', async () => {
  await start();
  const socket = latest();
  socket.open();
  transcriber.append(seconds(1));
  transcriber.close();
  expect(socket.closed).toBe(true);
  socket.break();
  jest.advanceTimersByTime(60000);
  await flush();
  expect(FakeSocket.all).toHaveLength(1);
  expect(log).toEqual(['online']);
});
