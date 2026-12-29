// What becomes of recorded audio when the connection, the sign-in, the
// server or the page fails: every piece is sent until Loore has confirmed it,
// kept in the browser until then, and what waits is said once.
import { createSender, unsentMessage } from './recordingSender';
import { NO_ANSWER, REFUSED, SIGNED_OUT } from './recordingPiece';
import {
  AUDIO_ARRIVED, forgetRecording, isRecordedHere, keepChunk, sendKept,
} from './unsentAudio';
import { RECORDING_DEVICE_KEY } from './recordingDevice';
import { fakeIndexedDB, fakeLocks } from '../testing/fakeBrowserStore';
import {
  audio, fakeCrypto, fakeRecordingServer, lost, refusal,
} from '../testing/fakeRecordingServer';

let mockServer;
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: (...args) => mockServer.api.post(...args),
    delete: (...args) => mockServer.api.delete(...args),
  },
}));

let disk;
let said;
let sender;
const settle = async () => { for (let i = 0; i < 60; i += 1) await Promise.resolve(); };
const pass = async (seconds) => {
  for (let i = 0; i < seconds; i += 1) {
    jest.advanceTimersByTime(1000);
    await settle();
  }
};
const open = (over = {}) => {
  sender = createSender({
    sessionId: 's1',
    userId: 7,
    onUnsent: (unsent) => { said.push(unsent && `${unsent.reason}, ${unsent.stage}, ${unsent.kept ? 'kept' : 'not kept'}`); },
    onRecording: (state, message) => { said.push(`${state}: ${message}`); },
    onMessage: (message) => { said.push(message); },
    ...over,
  });
  return sender;
};
// A quarter of a minute of speech, as the recorder hands it over.
const speak = async (pieces, from = 0) => {
  for (let i = 0; i < pieces; i += 1) {
    sender.add(audio(`words ${from + i}`));
    await pass(15);
  }
};
const kept = () => disk.rows('chunks').map((row) => row.chunkIndex);
// This page records it, or still sends it.
const isHere = async () => (await navigator.locks.query()).held.length > 0;
const numbers = (first, count) => Array.from({ length: count }, (_, i) => first + i);
const comeBack = async () => { window.dispatchEvent(new Event('online')); await settle(); };

beforeEach(async () => {
  jest.useFakeTimers();
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  jest.spyOn(console, 'error').mockImplementation(() => {});
  disk = fakeIndexedDB();
  window.indexedDB = disk;
  Object.defineProperty(window, 'crypto', { configurable: true, value: fakeCrypto });
  Object.defineProperty(navigator, 'locks', { configurable: true, value: fakeLocks() });
  navigator.sendBeacon = jest.fn(() => true);
  mockServer = fakeRecordingServer();
  said = [];
});
afterEach(async () => {
  sender?.drop();
  await settle();
  jest.useRealTimers();
  jest.restoreAllMocks();
  delete window.indexedDB;
});

test('three hours: every piece once, in order, finalized with the last one’s number', async () => {
  open().begin(0);
  await speak(720);
  const done = jest.fn();
  sender.finish({ label: 'Voice' }).then(done);
  await settle();
  expect(mockServer.held()).toEqual(numbers(0, 720));
  expect(mockServer.of('audio-chunk')).toHaveLength(720);
  expect(mockServer.of('alive')).toHaveLength(0);
  expect(mockServer.asked.at(-1)).toMatchObject({
    what: 'finalize', body: { label: 'Voice', total_chunks: 720, device_key: RECORDING_DEVICE_KEY },
  });
  expect(done).toHaveBeenCalledTimes(1);
  expect(said).toEqual([]);
  expect(kept()).toEqual([]);
  expect(await isHere()).toBe(false);
});

test('a piece carries its digest, its account and its device', async () => {
  open().begin(0);
  sender.add(audio('hello', 'audio/mp4;codecs=mp4a.40.2'));
  await settle();
  const { body } = mockServer.of('audio-chunk')[0];
  expect(body.get('sha256')).toMatch(/^[0-9a-f]{8}$/);
  expect(body.get('recorded_by')).toBe('7');
  expect(body.get('device_key')).toBe(RECORDING_DEVICE_KEY);
  expect(body.get('mime_type')).toBe('audio/mp4;codecs=mp4a.40.2');
  expect(body.get('chunk').name).toBe('chunk_0.mp4');
});

test('twenty minutes without an answer: said once, asked at most twice a minute, and nothing is missing', async () => {
  open().begin(0);
  await speak(4);
  mockServer.refuse = lost;
  await speak(80, 4);
  expect(said).toEqual([`${NO_ANSWER}, recording, kept`]);
  expect(kept()).toEqual(numbers(4, 80));
  // One piece at a time, not all eighty again and again.
  expect(new Set(mockServer.of('audio-chunk').slice(4).map(({ body }) => body.get('chunk_index')))).toEqual(new Set(['4']));
  expect(mockServer.of('audio-chunk').length - 4).toBeLessThan(140);

  mockServer.refuse = () => undefined;
  await comeBack();
  await speak(1, 84);
  expect(mockServer.held()).toEqual(numbers(0, 85));
  expect(said).toEqual([`${NO_ANSWER}, recording, kept`, null]);
  expect(kept()).toEqual([]);
});

test('a gap of ten seconds is not worth a word', async () => {
  open().begin(0);
  await speak(1);
  mockServer.refuse = lost;
  sender.add(audio('words 1'));
  await settle();
  await pass(10);
  mockServer.refuse = () => undefined;
  await pass(10);
  expect(mockServer.held()).toEqual([0, 1]);
  expect(said).toEqual([]);
});

test('the sign-in ends: said at once, the audio waits, and it is not sent in vain', async () => {
  open().begin(0);
  await speak(2);
  mockServer.refuse = () => refusal(401);
  await speak(40, 2);
  expect(said).toEqual([`${SIGNED_OUT}, recording, kept`]);
  expect(mockServer.of('audio-chunk')).toHaveLength(3);
  expect(kept()).toEqual(numbers(2, 40));
  // Signed in again in another tab.
  mockServer.refuse = () => undefined;
  await pass(30);
  expect(mockServer.held()).toEqual(numbers(0, 42));
  expect(said).toEqual([`${SIGNED_OUT}, recording, kept`, null]);
});

test('Stop while signed out: it is finalized once the person is back', async () => {
  open().begin(0);
  await speak(2);
  mockServer.refuse = () => refusal(401);
  await speak(2, 2);
  const done = jest.fn();
  sender.finish({}).then(done);
  await pass(600);
  expect(said).toEqual([`${SIGNED_OUT}, recording, kept`, `${SIGNED_OUT}, stopped, kept`]);
  expect(done).not.toHaveBeenCalled();
  mockServer.refuse = () => undefined;
  await comeBack();
  expect(mockServer.held()).toEqual([0, 1, 2, 3]);
  expect(mockServer.asked.at(-1)).toMatchObject({ what: 'finalize', body: { total_chunks: 4 } });
  expect(done).toHaveBeenCalledTimes(1);
  expect(said.at(-1)).toBeNull();
});

test('Stop without a connection: said at once when it was gone before, else after 15 seconds', async () => {
  open().begin(0);
  await speak(1);
  mockServer.refuse = lost;
  await speak(3, 1);
  sender.finish({});
  await settle();
  await pass(1);
  expect(said).toEqual([`${NO_ANSWER}, recording, kept`, `${NO_ANSWER}, stopped, kept`]);
  sender.drop();

  said = [];
  mockServer.refuse = () => undefined;
  open({ sessionId: 's2' }).begin(0);
  await speak(1);
  mockServer.refuse = lost;
  sender.finish({});
  await pass(14);
  expect(said).toEqual([]);
  await pass(2);
  expect(said).toEqual([`${NO_ANSWER}, stopped, kept`]);
});

test('on its way again after Stop: the line stays until everything is there', async () => {
  open().begin(0);
  mockServer.refuse = lost;
  await speak(3);
  sender.finish({});
  await pass(1);
  const before = said.length;
  // One piece in five seconds.
  let next = Date.now();
  mockServer.refuse = () => {
    if (Date.now() < next) return lost();
    next = Date.now() + 5000;
    return undefined;
  };
  await pass(3);
  expect(said).toHaveLength(before);
  mockServer.refuse = () => undefined;
  await pass(40);
  expect(said.slice(before)).toEqual([null]);
  expect(mockServer.of('finalize')).toHaveLength(1);
});

test('the finalize’s answer is lost: asked again', async () => {
  open().begin(0);
  await speak(1);
  mockServer.refuse = ({ what }) => (what === 'finalize' ? lost() : undefined);
  const done = jest.fn();
  sender.finish({}).then(done);
  await pass(1);
  mockServer.refuse = () => undefined;
  await pass(3);
  expect(mockServer.of('finalize')).toHaveLength(2);
  expect(done).toHaveBeenCalledTimes(1);
});

test('the usage limit: its words once, and not asked again by the clock', async () => {
  open().begin(0);
  await speak(1);
  const words = 'You have reached the usage limit.';
  mockServer.refuse = () => refusal(402, { error: 'monthly_spend_limit_reached', message: words });
  await speak(1, 1);
  await pass(300);
  expect(said).toEqual([`${REFUSED}, recording, kept`]);
  expect(mockServer.of('audio-chunk')).toHaveLength(2);
  sender.leave();
  mockServer.refuse = () => undefined;
  await comeBack();
  await pass(2);
  expect(mockServer.held()).toEqual([0, 1]);
  expect(mockServer.asked.at(-1).what).toBe('release');
});

test('Loore still transcribes earlier audio (503): not an end, asked again', async () => {
  open().begin(0);
  mockServer.refuse = () => refusal(503, { code: 'usage_catching_up', error: 'Loore is still transcribing.' });
  await speak(2);
  mockServer.refuse = () => undefined;
  await pass(20);
  expect(mockServer.held()).toEqual([0, 1]);
});

test('the recording is full: its words, what was on its way still goes, and it is finalized', async () => {
  open().begin(0);
  await speak(2);
  mockServer.more = ({ what }) => (what === 'audio-chunk' ? { recording: 'full', message: 'Four hours.' } : {});
  await speak(1, 2);
  expect(said).toEqual(['full: Four hours.']);
  sender.add(audio('the last words'));
  sender.finish({});
  await settle();
  expect(mockServer.held()).toEqual([0, 1, 2, 3]);
  expect(mockServer.asked.at(-1)).toMatchObject({ what: 'finalize', body: { total_chunks: 4 } });
  expect(said).toHaveLength(1);
});

test('an older server refuses what is past the bound: it stays here, the rest is finalized', async () => {
  open().begin(0);
  await speak(2);
  mockServer.refuse = ({ what }) => (what === 'audio-chunk'
    ? refusal(400, { code: 'chunk_index_out_of_range', error: 'Four hours.' }) : undefined);
  await speak(2, 2);
  sender.finish({});
  await settle();
  expect(said).toEqual(['full: Four hours.']);
  expect(mockServer.asked.at(-1)).toMatchObject({ what: 'finalize', body: { total_chunks: 2 } });
  expect(kept()).toEqual([2, 3]);
});

test('continued on another device: what was said here is still sent, and not finalized', async () => {
  open().begin(0);
  await speak(2);
  mockServer.more = ({ what }) => (what === 'audio-chunk'
    ? { recording: 'continued_elsewhere', message: 'Continued elsewhere.' } : {});
  await speak(1, 2);
  expect(said).toEqual(['continued_elsewhere: Continued elsewhere.']);
  sender.add(audio('the last words'));
  sender.leave();
  await pass(2);
  expect(mockServer.held()).toEqual([0, 1, 2, 3]);
  expect(mockServer.of('finalize')).toEqual([]);
});

test('ended elsewhere: the pieces get a recording of their own, which is offered at once', async () => {
  open().begin(0);
  await speak(1);
  mockServer.more = ({ what }) => (what === 'audio-chunk'
    ? { recording: 'ended', session_id: 's9', message: 'Kept as a draft.' } : {});
  const arrived = jest.fn();
  window.addEventListener(AUDIO_ARRIVED, arrived);
  sender.add(audio('late'));
  sender.finish({});
  await settle();
  expect(said).toEqual(['ended: Kept as a draft.']);
  expect(mockServer.of('finalize')).toEqual([]);
  expect(mockServer.of('release').map(({ id }) => id)).toEqual(['s9', 's1']);
  expect(arrived).toHaveBeenCalledTimes(1);
});

test('Stop, but it had ended elsewhere: the server’s sentence, and that is the end', async () => {
  open().begin(0);
  await speak(1);
  mockServer.refuse = ({ what }) => (what === 'finalize'
    ? refusal(409, { code: 'session_ended', error: 'Ended elsewhere.' }) : undefined);
  const done = jest.fn();
  sender.finish({}).then(done);
  await settle();
  expect(said).toEqual(['ended: Ended elsewhere.']);
  expect(done).toHaveBeenCalledTimes(1);
});

test('the finalize is refused for good: that is said, and the recording offered', async () => {
  open().begin(0);
  await speak(1);
  mockServer.refuse = ({ what }) => (what === 'finalize' ? refusal(400, { error: 'no' }) : undefined);
  sender.finish({});
  await settle();
  expect(said).toEqual(['ended: What you said is kept on Loore: open Voice to continue or discard it.']);
  expect(mockServer.asked.at(-1).what).toBe('release');
});

describe('audio the server can’t read', () => {
  const unreadable = ({ what }) => (what === 'audio-chunk'
    ? refusal(400, { code: 'init_parse_failed', detail: 'no header' }) : undefined);

  test('from the first piece on: nothing is there, so the empty recording goes; the audio stays here', async () => {
    mockServer.refuse = unreadable;
    open().begin(0);
    await speak(1);
    sender.add(audio('more'));
    sender.leave();
    await pass(2);
    expect(said).toHaveLength(1);
    expect(said[0]).toMatch(/^unusable: Your audio recording could not be processed/);
    expect(mockServer.asked.at(-1)).toMatchObject({ method: 'delete', what: 'discard' });
    expect(kept()).toEqual([0, 1]);
    // Offered as a file, not sent again by this page.
    expect(await sendKept(7)).toMatchObject({ unreadable: ['s1'] });
    expect(mockServer.of('audio-chunk')).toHaveLength(1);
  });

  test('later on: what came before is kept and offered', async () => {
    open().begin(0);
    await speak(3);
    mockServer.refuse = unreadable;
    await speak(1, 3);
    sender.leave();
    await pass(2);
    expect(said).toEqual([expect.stringMatching(/^unusable: .*What you recorded before is kept on Loore/)]);
    expect(mockServer.of('discard')).toEqual([]);
    expect(mockServer.asked.at(-1).what).toBe('release');
  });
});

test('an answer about other audio is no confirmation', async () => {
  open().begin(0);
  mockServer.more = ({ what }) => (what === 'audio-chunk' ? { sha256: 'other' } : {});
  sender.add(audio('mine'));
  await pass(1);
  expect(kept()).toEqual([0]);
  mockServer.more = () => ({});
  await pass(3);
  expect(kept()).toEqual([]);
});

test('discarded here: nothing more is sent, and what is kept goes', async () => {
  open().begin(0);
  mockServer.refuse = lost;
  await speak(3);
  const before = mockServer.asked.length;
  await forgetRecording('s1');
  mockServer.refuse = () => undefined;
  await pass(60);
  expect(mockServer.asked).toHaveLength(before);
  expect(kept()).toEqual([]);
  expect(said.at(-1)).toBeNull();
});

describe('the screen is left without a Stop', () => {
  test('the last piece still goes, then the recording is offered', async () => {
    open().begin(0);
    await speak(2);
    sender.leave();
    await pass(0);
    sender.add(audio('the last words'));
    await pass(2);
    expect(mockServer.held()).toEqual([0, 1, 2]);
    expect(mockServer.asked.at(-1)).toMatchObject({
      what: 'release', url: `/drafts/streaming/s1/release?device_key=${RECORDING_DEVICE_KEY}`,
    });
    expect(mockServer.of('finalize')).toEqual([]);
    expect(said).toEqual([]);
  });

  test('without a connection: said once, sent when it is back', async () => {
    open().begin(0);
    await speak(1);
    mockServer.refuse = lost;
    sender.add(audio('words 1'));
    sender.leave();
    await pass(120);
    expect(said).toEqual([`${NO_ANSWER}, left, kept`]);
    mockServer.refuse = () => undefined;
    await comeBack();
    expect(mockServer.held()).toEqual([0, 1]);
    expect(mockServer.asked.at(-1).what).toBe('release');
  });

});

// What is still being sent would be finalized, or offered to other devices,
// while the person goes on recording it.
test.each([
  ['stopped', () => { sender.finish({ label: 'Voice' }); }, 'finalize', []],
  ['left', () => { sender.leave(); }, 'release', ['to offer']],
])('%s, and not all there yet: neither offered nor continued on this page before', async (_, end, last, looked) => {
  open().begin(0);
  await speak(1);
  mockServer.refuse = lost;
  sender.add(audio('words 1'));
  end();
  await pass(20);
  expect(isRecordedHere('s1')).toBe(true);
  expect(() => open()).toThrow('still on its way');

  const seen = [];
  const onArrived = () => { seen.push(isRecordedHere('s1') ? 'still sent' : 'to offer'); };
  window.addEventListener(AUDIO_ARRIVED, onArrived);
  mockServer.refuse = () => undefined;
  await comeBack();
  window.removeEventListener(AUDIO_ARRIVED, onArrived);
  expect(mockServer.held()).toEqual([0, 1]);
  expect(mockServer.asked.at(-1).what).toBe(last);
  expect(isRecordedHere('s1')).toBe(false);
  expect(seen).toEqual(looked);
});

describe('continued here, with audio that an earlier page left', () => {
  const goOn = () => open({ sessionId: 's2' }).begin(10000);
  const leave = (number) => keepChunk({
    userId: 7, sessionId: 's2', chunkIndex: number, blob: audio(`before ${number}`), sha256: null, deviceKey: 'the page before',
  });

  test('finalized only once that is there too', async () => {
    await Promise.all([leave(1), leave(2)]);
    goOn();
    await speak(1);
    mockServer.refuse = ({ what, body }) => (what === 'audio-chunk' && Number(body.get('chunk_index')) < 10000
      ? lost() : undefined);
    const done = jest.fn();
    sender.finish({ label: 'Voice' }).then(done);
    await pass(120);
    expect(said).toEqual([`${NO_ANSWER}, stopped, kept`]);
    expect(mockServer.of('finalize')).toEqual([]);

    mockServer.refuse = () => undefined;
    await comeBack();
    expect(mockServer.held('s2')).toEqual([10000, 1, 2]);   // as they came
    expect(mockServer.asked.at(-1)).toMatchObject({ what: 'finalize', body: { total_chunks: 10001 } });
    expect(done).toHaveBeenCalledTimes(1);
    expect(said.at(-1)).toBeNull();
    expect(kept()).toEqual([]);
  });

  test('Stop while that is on its way already: each piece goes out once, and nobody hears that it stopped here', async () => {
    await Promise.all([leave(1), leave(2)]);
    // A slow connection. The server's sentence is for the page before.
    mockServer.refuse = ({ what, body }) => {
      const number = what === 'audio-chunk' ? Number(body.get('chunk_index')) : 10000;
      return number >= 10000 ? undefined : new Promise((resolve) => {
        setTimeout(() => resolve({
          status: 202, data: { session_id: 's2', recording: 'continued_elsewhere', message: 'Recording stopped here.' },
        }), 12000);
      });
    };
    const sending = sendKept(7);
    await pass(5);
    goOn();
    await speak(1);
    sender.finish({});
    await pass(10);
    expect(mockServer.of('audio-chunk').map(({ body }) => body.get('chunk_index'))).toEqual(['1', '10000', '2']);
    expect(mockServer.asked.at(-1).what).toBe('finalize');
    expect((await sending).arrived).toEqual([]);
    expect(said).toEqual([]);
  });

  test('taken over while that is being sent: the server says so, nothing is finalized twice', async () => {
    await leave(1);
    goOn();
    await speak(1);
    mockServer.refuse = ({ what }) => (what === 'finalize'
      ? refusal(409, { code: 'session_taken_over', error: 'Continued elsewhere.' }) : undefined);
    sender.finish({});
    await settle();
    expect(said).toEqual(['continued_elsewhere: Continued elsewhere.']);
    expect(mockServer.of('finalize')).toHaveLength(1);
  });
});

describe('a pause', () => {
  test('tells Loore at once, then as often as it asks, and at Resume', async () => {
    open().begin(0);
    await speak(1);
    sender.setPaused(true);
    await pass(600);
    expect(mockServer.of('alive').length).toBeGreaterThanOrEqual(10);
    expect(mockServer.of('alive').length).toBeLessThanOrEqual(12);
    mockServer.more = () => ({ again_in: null });
    await pass(120);
    const before = mockServer.of('alive').length;
    await pass(26 * 60);
    expect(mockServer.of('alive')).toHaveLength(before);
    sender.setPaused(false);
    expect(mockServer.asked.at(-1)).toMatchObject({ what: 'alive', body: { resumed: true, device_key: RECORDING_DEVICE_KEY } });
    await speak(1, 1);
    expect(mockServer.held()).toEqual([0, 1]);
    expect(said).toEqual([]);
  });

  test('continued elsewhere meanwhile: said before anything more is recorded', async () => {
    open().begin(0);
    await speak(1);
    sender.setPaused(true);
    await settle();
    mockServer.more = () => ({ recording: 'continued_elsewhere', message: 'Continued elsewhere.' });
    sender.setPaused(false);
    await settle();
    expect(said).toEqual(['continued_elsewhere: Continued elsewhere.']);
  });
});

test('a recording whose number is not known yet waits, and is numbered then', async () => {
  open();
  sender.add(audio('while it was claimed'));
  await pass(5);
  expect(mockServer.asked).toEqual([]);
  sender.begin(20000);
  await settle();
  expect(mockServer.held()).toEqual([20000]);
});

describe('the page goes', () => {
  const goes = () => { window.dispatchEvent(new Event('pagehide')); };
  const release = expect.stringContaining('/api/drafts/streaming/s1/release?device_key=');

  test('everything there: offered at once', async () => {
    open().begin(0);
    await speak(1);
    goes();
    expect(navigator.sendBeacon.mock.calls).toEqual([[release]]);
  });

  test('something left here: not offered before a later page has sent it', async () => {
    open().begin(0);
    mockServer.refuse = lost;
    await speak(1);
    goes();
    expect(navigator.sendBeacon).not.toHaveBeenCalled();
  });

  test('a hidden page also sends a new piece in a way that outlives it', async () => {
    const hidden = jest.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    open().begin(0);
    await speak(1);
    expect(navigator.sendBeacon.mock.calls[0][0]).toContain('/api/drafts/streaming/s1/audio-chunk');
    hidden.mockRestore();
  });
});

test('a browser that keeps nothing: said so, and it asks before the page is closed', async () => {
  disk.full = true;
  open().begin(0);
  mockServer.refuse = lost;
  await speak(2);
  expect(said).toEqual([`${NO_ANSWER}, recording, not kept`]);
  const leaving = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(leaving);
  expect(leaving.defaultPrevented).toBe(true);
  mockServer.refuse = () => undefined;
  await comeBack();
  const after = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(after);
  expect(after.defaultPrevented).toBe(false);
});

describe('beside a live conversation (docs/LIVE-CALL.md)', () => {
  test('what it has the words of is only stored, also when a later try sends it', async () => {
    open().begin(0);
    mockServer.refuse = lost;
    sender.add(audio('one'), { storeOnly: true });
    sender.add(audio('two'));
    await settle();
    expect(disk.rows('chunks').map((row) => row.storeOnly)).toEqual([true, undefined]);
    mockServer.refuse = () => undefined;
    await comeBack();
    expect(mockServer.of('audio-chunk').map(({ body }) => [body.get('chunk_index'), body.get('store_only')]))
      .toEqual([['0', '1'], ['0', '1'], ['1', null]]);
  });

  test('sent: once everything so far is there, and at once when nothing waits', async () => {
    open().begin(0);
    const done = jest.fn();
    sender.sent().then(done);
    await settle();
    expect(done).toHaveBeenCalledTimes(1);
    mockServer.refuse = lost;
    sender.add(audio('one'));
    sender.sent().then(done);
    await pass(20);
    expect(done).toHaveBeenCalledTimes(1);
    mockServer.refuse = () => undefined;
    await comeBack();
    expect(done).toHaveBeenCalledTimes(2);
    // Nothing is sent any more: nobody waits for it.
    mockServer.refuse = lost;
    sender.add(audio('two'));
    sender.sent().then(done);
    sender.drop();
    await settle();
    expect(done).toHaveBeenCalledTimes(3);
  });

  test('settle: the rest goes out, and nothing is finalized, offered or kept', async () => {
    open().begin(0);
    mockServer.refuse = lost;
    sender.add(audio('one'), { storeOnly: true });
    const done = jest.fn();
    sender.settle().then(done);
    await pass(20);
    expect(done).not.toHaveBeenCalled();
    mockServer.refuse = () => undefined;
    await comeBack();
    expect(done).toHaveBeenCalledTimes(1);
    expect(mockServer.held()).toEqual([0]);
    expect([...mockServer.of('finalize'), ...mockServer.of('release')]).toEqual([]);
    expect(kept()).toEqual([]);
    expect(await isHere()).toBe(false);
  });

  test('a finalize that is refused: no recording is offered when the conversation has its answer', async () => {
    const statuses = [];
    for (const answered of [true, false]) {
      mockServer = fakeRecordingServer();
      said = [];
      open().begin(0);
      await speak(1);
      mockServer.refuse = ({ what }) => (what === 'finalize' ? refusal(404, { error: 'gone' }) : undefined);
      await sender.finish({}, { isAnswered: async (status) => { statuses.push(status); return answered; } });
      expect(mockServer.of('release')).toHaveLength(answered ? 0 : 1);
      expect(said).toHaveLength(answered ? 0 : 1);
    }
    expect(statuses).toEqual([404, 404]);
  });
});

test('the sentences', () => {
  const words = (reason, stage, isKept = true) => unsentMessage({ reason, stage, kept: isKept, message: 'You have reached the usage limit.' });
  expect(words(NO_ANSWER, 'recording')).toBe("Loore isn't answering — recording continues, uploads will retry");
  jest.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
  expect(words(NO_ANSWER, 'recording')).toBe('Offline — recording continues, uploads will retry when connection returns');
  expect(words(NO_ANSWER, 'stopped')).toBe("Part of your recording hasn't reached Loore yet (no connection?). It is kept in this browser and uploads when you're back online.");
  expect(words(NO_ANSWER, 'left')).toMatch(/back online: then open Voice to continue or discard it\.$/);
  expect(words(SIGNED_OUT, 'recording')).toMatch(/^You’ve been signed out\. Recording goes on and is kept in this browser; sign in again/);
  expect(words(SIGNED_OUT, 'stopped')).toMatch(/kept in this browser; sign in again to send it to Loore\.$/);
  expect(words(REFUSED, 'recording')).toBe('You have reached the usage limit. What you recorded is kept in this browser, and Loore tries again later.');
  [[NO_ANSWER, 'stopped'], [SIGNED_OUT, 'recording'], [SIGNED_OUT, 'left'], [REFUSED, 'left']].forEach(([reason, stage]) => {
    expect(words(reason, stage, false)).toMatch(/[Kk]eep this page open/);
    expect(words(reason, stage, false)).not.toMatch(/kept in this browser/);
  });
});
