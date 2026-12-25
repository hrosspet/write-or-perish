// Audio on its way to Loore is kept in the browser and sent by a later page
// once the same account is signed in. IndexedDB is a stand-in: jsdom has
// none.
import { fakeIndexedDB, fakeLocks } from '../testing/fakeBrowserStore';

const mockServer = { answer: null, asked: [] };
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: (url, body) => {
      mockServer.asked.push({ url, body });
      return mockServer.answer(url, body);
    },
  },
}));

let store;
let disk;
// What a new page load finds: a fresh module over the same storage.
const newPage = () => {
  jest.resetModules();
  mockServer.asked = [];
  // eslint-disable-next-line global-require
  store = require('./unsentAudio');
};

const refuse = (status, data = {}) => {
  const err = new Error(`Request failed with status code ${status}`);
  if (status) err.response = { status, data };
  return Promise.reject(err);
};
const isChunk = (url) => url.endsWith('/audio-chunk');
const stored = (url, body) => Promise.resolve({
  status: 202,
  data: isChunk(url) ? { sha256: body.get('sha256'), session_id: url.split('/')[3], recording: 'open' } : {},
});
const chunk = (sessionId, chunkIndex, over = {}) => ({
  userId: 7, sessionId, chunkIndex, sha256: `digest-${sessionId}-${chunkIndex}`, deviceKey: 'key-1',
  blob: new Blob([`audio ${sessionId} ${chunkIndex}`], { type: 'audio/webm;codecs=opus' }), ...over,
});
const asked = () => mockServer.asked.map(({ url, body }) => (
  isChunk(url) ? `${url.split('/')[3]} ${body.get('chunk_index')}` : url.split('/').slice(3).join('/')));
const kept = () => disk.rows('chunks').map((row) => row.key);

beforeEach(() => {
  disk = fakeIndexedDB();
  window.indexedDB = disk;
  Object.defineProperty(navigator, 'locks', { configurable: true, value: fakeLocks() });
  mockServer.answer = stored;
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  newPage();
});
afterEach(() => { console.warn.mockRestore(); delete window.indexedDB; });

test('kept audio outlives the page and is sent in order by the next one', async () => {
  expect(await store.keepChunk(chunk('s1', 9))).toBe(true);
  expect(await store.keepChunk(chunk('s1', 10))).toBe(true);
  expect(await store.keepChunk(chunk('s1', 10000))).toBe(true);

  newPage();
  const arrived = jest.fn();
  window.addEventListener(store.AUDIO_ARRIVED, arrived);
  expect(await store.holdsUnsentAudio(7)).toBe(true);
  expect(await store.sendKept(7)).toEqual({ arrived: [null], unreadable: [], waits: null });

  expect(asked()).toEqual(['s1 9', 's1 10', 's1 10000', 's1/release?device_key=key-1']);
  const sent = mockServer.asked[0].body;
  expect(sent.get('sha256')).toBe('digest-s1-9');
  expect(sent.get('recorded_by')).toBe('7');
  expect(sent.get('device_key')).toBe('key-1');
  expect(sent.get('mime_type')).toBe('audio/webm;codecs=opus');
  expect(sent.get('chunk').size).toBe('audio s1 9'.length);
  expect(arrived).toHaveBeenCalledTimes(1);
  expect(await store.holdsUnsentAudio(7)).toBe(false);
  expect(disk.rows('audio')).toEqual([]);
  expect(await store.sendKept(7)).toEqual({ arrived: [], unreadable: [], waits: null });
});

test('a chunk the server had already goes without a word', async () => {
  await store.keepChunk(chunk('s1', 3));
  newPage();
  mockServer.answer = (url, body) => stored(url, body).then((answer) => ({ ...answer, status: 200 }));
  expect(await store.sendKept(7)).toEqual({ arrived: [], unreadable: [], waits: null });
  expect(asked()).toEqual(['s1 3']);
  expect(kept()).toEqual([]);
});

test('another account sends nothing of it, and it stays', async () => {
  await store.keepChunk(chunk('s1', 0));
  newPage();
  expect(await store.sendKept(8)).toEqual({ arrived: [], unreadable: [], waits: null });
  expect(mockServer.asked).toEqual([]);
  expect(await store.holdsUnsentAudio(8)).toBe(false);
  expect(await store.holdsUnsentAudio(7)).toBe(true);
});

test.each([
  ['nothing answers', () => refuse()],
  ['the server is down', () => refuse(502, '<html>')],
])('%s: everything stays, and one request was enough to learn it', async (_, answer) => {
  await store.keepChunk(chunk('s1', 0));
  await store.keepChunk(chunk('s1', 1));
  await store.keepChunk(chunk('s2', 0));
  newPage();
  mockServer.answer = answer;
  expect(await store.sendKept(7)).toEqual({ arrived: [], unreadable: [], waits: { reason: 'no_answer', message: null } });
  expect(mockServer.asked).toHaveLength(1);
  expect(kept()).toHaveLength(3);

  mockServer.answer = stored;
  expect(await store.sendKept(7)).toEqual({ arrived: [null, null], unreadable: [], waits: null });
  expect(kept()).toEqual([]);
});

test('the sign-in ended: everything stays, and the clock need not ask again', async () => {
  await store.keepChunk(chunk('s1', 0));
  await store.keepChunk(chunk('s1', 1));
  newPage();
  mockServer.answer = () => refuse(401);
  expect(await store.sendKept(7)).toEqual({ arrived: [], unreadable: [], waits: { reason: 'signed_out', message: null } });
  expect(asked()).toEqual(['s1 0']);
  expect(kept()).toHaveLength(2);
});

test('a recording the server does not take now waits, and the next one goes', async () => {
  await store.keepChunk(chunk('s1', 0));
  await store.keepChunk(chunk('s1', 1));
  await store.keepChunk(chunk('s2', 0));
  newPage();
  mockServer.answer = (url, body) => (url.includes('/s1/')
    ? refuse(402, { error: 'monthly_spend_limit_reached', message: 'You have reached the limit.' })
    : stored(url, body));
  expect(await store.sendKept(7)).toEqual({ arrived: [null], unreadable: [], waits: null });
  expect(asked()).toEqual(['s1 0', 's2 0', 's2/release?device_key=key-1']);
  expect(kept()).toEqual(['s1/0', 's1/1']);
});

test('the rest of one recording: another one that is older does not hold it up', async () => {
  await store.keepChunk(chunk('s0', 0));
  await store.keepChunk(chunk('s1', 0));
  await store.keepChunk(chunk('s1', 1));
  newPage();
  mockServer.answer = (url, body) => (body?.get('chunk_index') === '1' ? refuse() : stored(url, body));
  expect(await store.sendRestOf('s1', 7)).toEqual({ reason: 'no_answer', message: null });
  mockServer.answer = () => refuse(402, { message: 'You have reached the limit.' });
  expect(await store.sendRestOf('s1', 7)).toEqual({ reason: 'refused', message: 'You have reached the limit.' });
  mockServer.answer = stored;
  expect(await store.sendRestOf('s1', 7)).toBeNull();
  expect(asked().filter((what) => !what.includes('release'))).toEqual(['s1 0', 's1 1', 's1 1', 's1 1']);
  expect(kept()).toEqual(['s0/0']);
  // Nothing there, or a browser that keeps nothing.
  expect(await store.sendRestOf('s1', 7)).toBeNull();
  disk.dead = true;
  jest.useFakeTimers();
  const waiting = store.sendRestOf('s1', 7);
  for (let i = 0; i < 10; i += 1) await Promise.resolve();
  jest.advanceTimersByTime(5000);
  expect(await waiting).toBeNull();
  jest.useRealTimers();
});

test('the server put it into a recording of its own: its sentence, and that one is offered', async () => {
  await store.keepChunk(chunk('s1', 9));
  newPage();
  mockServer.answer = (url, body) => (isChunk(url)
    ? Promise.resolve({ status: 202, data: { sha256: body.get('sha256'), session_id: 's9', recording: 'ended', message: 'Kept as a draft of its own.' } })
    : stored(url, body));
  expect((await store.sendKept(7)).arrived).toEqual(['Kept as a draft of its own.']);
  expect(asked()).toEqual(['s1 9', 's9/release?device_key=key-1']);
});

test('a confirmation of other audio deletes nothing', async () => {
  await store.keepChunk(chunk('s1', 0));
  newPage();
  mockServer.answer = () => Promise.resolve({ status: 200, data: { sha256: 'somebody else' } });
  expect(await store.sendKept(7)).toEqual({ arrived: [], unreadable: [], waits: { reason: 'no_answer', message: null } });
  expect(kept()).toEqual(['s1/0']);
});

test('a chunk the server can’t read stays with what follows, and can be saved', async () => {
  await store.keepChunk(chunk('s1', 0));
  await store.keepChunk(chunk('s1', 1));
  newPage();
  mockServer.answer = () => refuse(400, { code: 'init_parse_failed' });
  expect(await store.sendKept(7)).toEqual({ arrived: [], unreadable: ['s1'], waits: null });
  expect(await store.sendKept(7)).toEqual({ arrived: [], unreadable: ['s1'], waits: null });
  expect(asked()).toEqual(['s1 0']);
  expect(kept()).toEqual(['s1/0', 's1/1']);

  newPage();  // tries once more
  expect(await store.sendKept(7)).toEqual({ arrived: [], unreadable: ['s1'], waits: null });
  expect(asked()).toEqual(['s1 0']);
  const { blob, forget } = await store.unreadableAudio('s1');
  expect(blob.size).toBe('audio s1 0audio s1 1'.length);
  await forget();
  expect(kept()).toEqual([]);
});

test('the page that records sends its audio itself; what it leaves goes once it is gone', async () => {
  const letGo = store.holdRecording('s1');
  // eslint-disable-next-line global-require
  const { RECORDING_DEVICE_KEY } = require('./recordingDevice');
  await store.keepChunk(chunk('s1', 10000, { deviceKey: RECORDING_DEVICE_KEY }));
  expect((await store.sendKept(7)).arrived).toEqual([]);
  newPage();  // another tab; the first one still lives
  expect((await store.sendKept(7)).arrived).toEqual([]);
  expect(mockServer.asked).toEqual([]);

  // Said once the lock is free, so that who hears it finds it free.
  const left = new Promise((resolve) => {
    window.addEventListener(store.AUDIO_LEFT, resolve, { once: true });
  });
  letGo();
  await left;
  expect((await store.sendKept(7)).arrived).toHaveLength(1);
});

test('continued here: what the earlier page left of it is sent; not announced, and not released', async () => {
  await store.keepChunk(chunk('s1', 5));
  newPage();
  store.holdRecording('s1');
  expect((await store.sendKept(7)).arrived).toEqual([]);
  expect(asked()).toEqual(['s1 5']);
});

test('discarded here: the page that still sends it is told', async () => {
  const drop = jest.fn();
  store.holdRecording('s1', drop);
  await store.forgetRecording('s1');
  expect(drop).toHaveBeenCalledTimes(1);
});

test('without Web Locks nothing is released: the recording may still run in another tab', async () => {
  Object.defineProperty(navigator, 'locks', { configurable: true, value: undefined });
  await store.keepChunk(chunk('s1', 0));
  newPage();
  expect((await store.sendKept(7)).arrived).toHaveLength(1);
  expect(asked()).toEqual(['s1 0']);
});

test('one tab at a time sends, and two calls in one tab send once', async () => {
  await store.keepChunk(chunk('s1', 0));
  let answerNow;
  mockServer.answer = (url, body) => (isChunk(url)
    ? new Promise((resolve) => { answerNow = () => resolve(stored(url, body)); }) : stored(url, body));
  newPage();
  const first = store.sendKept(7);
  const second = store.sendKept(7);
  for (let i = 0; i < 30; i += 1) await Promise.resolve();
  const tabOne = mockServer.asked;
  expect(tabOne).toHaveLength(1);

  newPage();  // the other tab
  expect(await store.sendKept(7)).toEqual({ arrived: [], unreadable: [], waits: null });
  expect(mockServer.asked).toEqual([]);

  answerNow();
  expect((await first).arrived).toHaveLength(1);
  expect(await second).toEqual(await first);
});

test('a browser that keeps nothing says so', async () => {
  disk.full = true;
  expect(await store.keepChunk(chunk('s1', 0))).toBe(false);
  delete window.indexedDB;
  expect(await store.keepChunk(chunk('s1', 0))).toBe(false);
  expect(await store.holdsUnsentAudio(7)).toBe(false);
  expect(await store.sendKept(7)).toEqual({ arrived: [], unreadable: [], waits: null });
  await store.forgetChunk('s1', 0);
  await store.forgetRecording('s1');
});

test('a database that never opens holds nothing up', async () => {
  jest.useFakeTimers();
  try {
    disk.dead = true;
    // (jsdom's own Blob is read with timers.)
    const blob = { type: 'audio/webm', arrayBuffer: () => Promise.resolve(new ArrayBuffer(4)) };
    const answer = store.keepChunk(chunk('s1', 0, { blob }));
    for (let i = 0; i < 10; i += 1) await Promise.resolve();
    jest.advanceTimersByTime(5000);
    expect(await answer).toBe(false);
  } finally {
    jest.useRealTimers();
  }
});

test('confirmed, discarded and signed-out audio goes', async () => {
  await store.keepChunk(chunk('s1', 0));
  await store.keepChunk(chunk('s1', 1));
  await store.keepChunk(chunk('s2', 0));
  await store.forgetChunk('s1', 0);
  expect(kept()).toEqual(['s1/1', 's2/0']);
  await store.forgetRecording('s1');
  expect(kept()).toEqual(['s2/0']);

  await store.keepChunk(chunk('s3', 0, { userId: 8 }));
  await store.deleteUnsentAudio(7);
  expect(kept()).toEqual(['s3/0']);
  expect(disk.rows('audio').map((row) => row.key)).toEqual(['s3/0']);
});

test('discarded while it is being sent: the rest is not sent', async () => {
  await store.keepChunk(chunk('s1', 0));
  await store.keepChunk(chunk('s1', 1));
  newPage();
  mockServer.answer = async (url, body) => {
    if (isChunk(url)) await store.forgetRecording('s1');
    return stored(url, body);
  };
  await store.sendKept(7);
  expect(asked()).toEqual(['s1 0', 's1/release?device_key=key-1']);
});

describe('the account is deleted', () => {
  const start = Date.parse('2026-12-25T10:00:00Z');
  const deletion = { user_id: 7, delete_on: '2027-01-24T10:00:00Z', restorable: true };
  const after = (days) => Date.now.mockReturnValue(start + days * 24 * 3600 * 1000);
  beforeEach(async () => {
    jest.spyOn(Date, 'now').mockReturnValue(start);
    await store.keepChunk(chunk('s1', 0));
    await store.keepChunk(chunk('s2', 0, { userId: 8 }));
  });
  afterEach(() => Date.now.mockRestore());

  test('its audio goes when it can’t be restored any more, and no other', async () => {
    await store.accountDeleted(deletion);
    after(29);
    await store.dropEnded(8);
    expect(kept()).toEqual(['s1/0', 's2/0']);
    after(31);
    await store.dropEnded(null);
    expect(kept()).toEqual(['s2/0']);
    expect(disk.rows('audio').map((row) => row.key)).toEqual(['s2/0']);
  });

  test('restored: it stays, and is sent', async () => {
    await store.accountDeleted(deletion);
    after(29);
    await store.dropEnded(7);       // signed in again; its session ends
    after(31);
    await store.dropEnded(undefined);
    expect(kept()).toEqual(['s1/0', 's2/0']);
    await store.sendKept(7);
    expect(kept()).toEqual(['s2/0']);
  });

  test('nothing can restore it: its audio goes at once; without a date it stays', async () => {
    await store.accountDeleted({ user_id: 8, delete_on: null });
    expect(kept()).toEqual(['s1/0', 's2/0']);
    await store.accountDeleted({ user_id: 7, delete_on: null, restorable: false });
    expect(kept()).toEqual(['s2/0']);
  });
});

test('a visitor gets no database', async () => {
  await store.dropEnded(undefined);
  await store.accountDeleted({ user_id: 7, restorable: false });
  expect(disk.isThere()).toBe(false);
});
