// Connect to Loore (connect.js). Run from the repo root (jsdom comes from
// the frontend's node_modules):
//   NODE_PATH=frontend/node_modules node --test extension/test/connect.test.js
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const Connect = require('../connect.js');
const Instances = require('../instances.js');

const root = path.join(__dirname, '..');
const LOORE = Instances.find('https://loore.org');
const STAGING = Instances.find('https://staging.loore.org');

// RFC 7636, appendix B: the same pair the backend's test checks.
const RFC_VERIFIER = 'dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk';
const RFC_CHALLENGE = 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM';

test('the challenge is RFC 7636 S256, as the server computes it', async () => {
  assert.strictEqual(await Connect.challengeFor(RFC_VERIFIER), RFC_CHALLENGE);
});

test('a verifier is 32 random bytes in base64url, new each time', () => {
  const a = Connect.newVerifier();
  const b = Connect.newVerifier();
  assert.match(a, Connect.TOKEN43);
  assert.notStrictEqual(a, b);
});

test('only the Connect page of the chosen Loore counts', () => {
  const yes = ['https://loore.org/clipper/connect', 'https://loore.org/clipper/connect/',
    'https://loore.org/clipper/connect?from=x', 'https://loore.org/clipper/connect#top'];
  for (const url of yes) assert.ok(Connect.isConnectPage(url, LOORE), url);
  const no = ['https://loore.org.evil.example/clipper/connect', 'http://loore.org/clipper/connect',
    'https://staging.loore.org/clipper/connect', 'https://loore.org/clipper/connect/more',
    'https://loore.org/clipper', 'https://loore.org/import', 'https://evil.example/https://loore.org/clipper/connect',
    'https://loore.org@evil.example/clipper/connect', 'not a url', undefined];
  for (const url of no) assert.ok(!Connect.isConnectPage(url, LOORE), String(url));
  assert.ok(Connect.isConnectPage('https://staging.loore.org/clipper/connect', STAGING));
  assert.ok(!Connect.isConnectPage('https://loore.org/clipper/connect', null));
  assert.strictEqual(Connect.connectUrl(STAGING), 'https://staging.loore.org/clipper/connect');
});

// The bridge in a page of `url`, with chrome.runtime.sendMessage recorded.
function page(url = 'https://loore.org/clipper/connect', answer = { ok: true, username: 'ana' }) {
  const dom = new JSDOM('<!doctype html><html><body></body></html>', { url, runScripts: 'outside-only' });
  const { window } = dom;
  const sent = [];
  const posted = [];
  // Objects made in the page's realm are compared as JSON.
  const plain = (v) => JSON.parse(JSON.stringify(v));
  window.chrome = { runtime: { lastError: undefined, sendMessage: (msg, cb) => { sent.push(plain(msg)); cb(answer); } } };
  window.postMessage = (data, origin) => posted.push({ data: plain(data), origin });
  const run = (challenge) => window.eval(`(${Connect.bridge.toString()})(${JSON.stringify(challenge)})`);
  const fromPage = (data, { origin = new URL(url).origin, source = window } = {}) => {
    window.dispatchEvent(new window.MessageEvent('message', { data, origin, source }));
  };
  return { window, sent, posted, run, fromPage };
}

const CODE = 'c'.repeat(43);

test('the bridge puts the challenge on the page and passes the code for it', () => {
  const p = page();
  assert.strictEqual(p.run('CH1'), 'installed');
  assert.strictEqual(p.window.document.documentElement.getAttribute('data-loore-clipper-challenge'), 'CH1');
  p.fromPage({ type: 'loore-clipper-code', code: CODE, challenge: 'CH1' });
  assert.deepStrictEqual(p.sent, [{ type: 'connect-code', code: CODE, challenge: 'CH1' }]);
  assert.deepStrictEqual(p.posted, [{
    data: { type: 'loore-clipper-result', challenge: 'CH1', ok: true, username: 'ana', message: '' },
    origin: 'https://loore.org',
  }]);
});

test('the bridge ignores messages from frames, other origins and other challenges', () => {
  const p = page();
  p.run('CH1');
  const other = new JSDOM('', { url: 'https://evil.example/' }).window;
  p.fromPage({ type: 'loore-clipper-code', code: CODE, challenge: 'CH1' }, { source: other });
  p.fromPage({ type: 'loore-clipper-code', code: CODE, challenge: 'CH1' }, { origin: 'https://evil.example' });
  p.fromPage({ type: 'loore-clipper-code', code: CODE, challenge: 'CH2' });
  p.fromPage({ type: 'something-else', code: CODE, challenge: 'CH1' });
  p.fromPage({ type: 'loore-clipper-code', code: 42, challenge: 'CH1' });
  p.fromPage(null);
  assert.deepStrictEqual(p.sent, []);
});

test('running the bridge again only updates the challenge', () => {
  const p = page();
  p.run('CH1');
  assert.strictEqual(p.run('CH2'), 'updated');
  assert.strictEqual(p.window.document.documentElement.getAttribute('data-loore-clipper-challenge'), 'CH2');
  p.fromPage({ type: 'loore-clipper-code', code: CODE, challenge: 'CH1' });
  p.fromPage({ type: 'loore-clipper-code', code: CODE, challenge: 'CH2' });
  assert.strictEqual(p.sent.length, 1);
  assert.strictEqual(p.sent[0].challenge, 'CH2');
});

test('a failure comes back to the page with the extension\'s words', () => {
  const p = page(undefined, { ok: false, message: 'This connect request has expired.' });
  p.run('CH1');
  p.fromPage({ type: 'loore-clipper-code', code: CODE, challenge: 'CH1' });
  assert.strictEqual(p.posted[0].data.ok, false);
  assert.strictEqual(p.posted[0].data.message, 'This connect request has expired.');
});

test('the bridge uses nothing from connect.js (it runs serialised in the page)', () => {
  const src = Connect.bridge.toString();
  assert.doesNotMatch(src, /LooreConnect|LooreInstances|TOKEN43|PATH\b/);
});

test('the service worker passes the code on only for the Connect it started', () => {
  const src = fs.readFileSync(path.join(root, 'background.js'), 'utf8');
  const finish = src.slice(src.indexOf('async function finishConnect'));
  for (const check of ['sender.id !== chrome.runtime.id', '!sender.tab', 'sender.frameId !== 0',
    'senderOrigin(sender) !== instance.url', 'msg.challenge !== pending.challenge',
    'LooreConnect.TOKEN43.test(msg.code)']) {
    assert.ok(finish.slice(0, 900).includes(check), check);
  }
  // The verifier lives in session storage (memory, not readable by the
  // script in Loore's page) and is sent only in the exchange's body.
  assert.match(src, /chrome\.storage\.session\.set\(\{\s*pending:/);
  assert.doesNotMatch(src, /chrome\.storage\.local\.set\([^)]*verifier/);
  // Connect starts only from the extension's own pages.
  assert.match(src, /msg\.type === 'connect-start' && fromExtensionPage\(sender\)/);
});
