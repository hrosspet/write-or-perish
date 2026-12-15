// The letter page's reading record: one word for the device, the host of
// the site the reader came from and nothing more of it, events in small
// batches that never break anything, and how far down the letter the
// reader got.
import {
  FLUSH_MS, MAX_BATCH, MAX_BODY_CHARS, createLetterTracker, deviceWord, readPosition,
  referrerHost, setLetterTransport,
} from './letterTracking';

afterEach(() => {
  setLetterTransport(null);
  jest.useRealTimers();
});

test('the device is one word, phone or computer', () => {
  const win = (ua, coarse, w, h) => ({
    navigator: { userAgent: ua },
    matchMedia: () => ({ matches: coarse }),
    screen: { width: w, height: h },
  });
  expect(deviceWord(win('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)', true, 390, 844))).toBe('phone');
  expect(deviceWord(win('Mozilla/5.0 (Linux; Android 15) Mobile', true, 412, 915))).toBe('phone');
  expect(deviceWord(win('Mozilla/5.0 (Macintosh)', false, 1512, 982))).toBe('computer');
  // A tablet is a computer here.
  expect(deviceWord(win('Mozilla/5.0 (iPad)', true, 820, 1180))).toBe('computer');
  expect(deviceWord({})).toBe('computer');
  expect(deviceWord(null)).toBe('computer');
});

test('the site they came from is its host only', () => {
  const win = (idx) => ({ history: { state: idx === undefined ? null : { idx } }, location: { hostname: 'loore.example' } });
  expect(referrerHost({ referrer: 'https://www.t.co/abc?x=1#y' }, win())).toBe('t.co');
  expect(referrerHost({ referrer: 'https://x.com/someone/status/1' }, win(0))).toBe('x.com');
  expect(referrerHost({ referrer: '' }, win())).toBe(null);
  expect(referrerHost({ referrer: 'not a url' }, win())).toBe(null);
  // Arriving from another page of the app: the app's own host.
  expect(referrerHost({ referrer: 'https://x.com/' }, win(3))).toBe('loore.example');
});

test('events go in batches under the server caps, with how long ago each happened', () => {
  jest.useFakeTimers();
  const sent = [];
  setLetterTransport((url, body, final) => sent.push({ url, body: JSON.parse(body), final, size: body.length }));
  let now = 1000;
  const tracker = createLetterTracker('CODE/1', () => now);
  tracker.add('visit', { device: 'phone', from: null });
  now = 3000;
  tracker.add('read_to', { part: 'opening', pct: 20 });
  expect(sent).toHaveLength(0);
  jest.advanceTimersByTime(FLUSH_MS);
  expect(sent).toHaveLength(1);
  expect(sent[0].url).toBe('/api/invitation/CODE%2F1/events');
  expect(sent[0].final).toBe(false);
  expect(sent[0].body.events).toEqual([
    { kind: 'visit', detail: { device: 'phone', from: null }, ago: 2000 },
    { kind: 'read_to', detail: { part: 'opening', pct: 20 }, ago: 0 },
  ]);
  // Many, and long: split so no request is over either cap.
  for (let i = 0; i < 60; i += 1) tracker.add('link_clicked', { link: `example.org/${'p'.repeat(180)}${i}`, where: 'letter' });
  tracker.flush(true);
  const batches = sent.slice(1);
  expect(batches.length).toBeGreaterThan(2);
  batches.forEach((b) => {
    expect(b.final).toBe(true);
    expect(b.body.events.length).toBeLessThanOrEqual(MAX_BATCH);
    expect(b.size).toBeLessThanOrEqual(MAX_BODY_CHARS);
  });
  expect(batches.reduce((n, b) => n + b.body.events.length, 0)).toBe(60);
  expect(tracker.pending()).toBe(0);
});

test('a transport that throws changes nothing', () => {
  setLetterTransport(() => { throw new Error('offline'); });
  const tracker = createLetterTracker('CODE');
  tracker.add('visit', { device: 'computer', from: null });
  expect(() => tracker.flush(true)).not.toThrow();
});

function box(top, bottom) {
  return () => ({ top, bottom, left: 0, right: 100, width: 100, height: bottom - top });
}

test('the furthest part reached and how much of the letter is above the window\'s bottom', () => {
  document.body.innerHTML = `
    <main class="loore-invitation">
      <div data-testid="letter-public" data-revealing="false">
        <div id="a"></div><div id="b" data-reveal-block=""></div><div id="c"></div>
      </div>
      <div class="loore-cover" id="d"></div>
    </main>`;
  const set = (id, top, bottom) => { document.getElementById(id).getBoundingClientRect = box(top, bottom); };
  set('a', 0, 400);
  set('b', 400, 600);
  set('c', 600, 1400);
  set('d', 1400, 2000);
  const parts = ['shared', 'quotes', 'personal'];
  expect(readPosition(document, { innerHeight: 800 }, parts)).toEqual({ part: 'personal', pct: 40 });
  // Scrolled to the end.
  set('a', -1300, -900);
  set('b', -900, -700);
  set('c', -700, 100);
  set('d', 100, 700);
  expect(readPosition(document, { innerHeight: 800 }, parts)).toEqual({ part: 'cover', pct: 100 });
  // While the letter is written out word by word, a part counts once it
  // has begun to show.
  document.querySelector('[data-testid="letter-public"]').setAttribute('data-revealing', 'true');
  document.getElementById('c').innerHTML = '<span class="loore-w" style="opacity: 0">Hi</span>';
  set('a', 0, 400);
  set('b', 400, 600);
  set('c', 600, 1400);
  set('d', 1400, 2000);
  expect(readPosition(document, { innerHeight: 800 }, parts).part).toBe('opening');
  document.body.innerHTML = '';
  expect(readPosition(document, { innerHeight: 800 }, parts)).toBe(null);
});
