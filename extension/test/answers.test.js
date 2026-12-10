// External references off: the popup (after a clip) and Options' "Test
// connection" show the extension's sentence. Run from the repo root (jsdom
// comes from the frontend's node_modules):
//   NODE_PATH=frontend/node_modules node --test extension/test/answers.test.js
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const { JSDOM } = require('jsdom');

const Answers = require('../answers.js');

const root = path.join(__dirname, '..');
const read = (f) => fs.readFileSync(path.join(root, f), 'utf8');
const SENTENCE = 'External references are switched off in your Loore account. '
  + 'Turn them on in Account to save pages.';
const OFF = { code: 'external_references_off', error: SENTENCE };

// A fetch answer of `status` with a JSON `body` (or a body that is not JSON).
function answer(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => {
      if (body === undefined) throw new SyntaxError('not JSON');
      return body;
    },
  };
}

test('the sentence is Loore\'s, for its code and a 403 only', () => {
  assert.strictEqual(Answers.REFERENCES_OFF, SENTENCE);
  assert.strictEqual(Answers.REFERENCES_OFF_CODE, 'external_references_off');
  assert.strictEqual(Answers.refusal(403, OFF), SENTENCE);
  assert.strictEqual(Answers.refusal(403, { code: 'something_else' }), null);
  assert.strictEqual(Answers.refusal(400, OFF), null);
  assert.strictEqual(Answers.refusal(403, null), null);
  assert.strictEqual(Answers.refusal(403, undefined), null);
});

// The service worker in a context of its own, with a stand-in `chrome`
// holding a token for loore.org and a page to read, and `fetch` answering
// `res`. Returns what it stored, the badges and the requests it made.
function serviceWorker(res) {
  const local = { baseUrl: 'https://loore.org', token: 'loore_' + 't'.repeat(43) };
  const badges = [];
  const requests = [];
  const removed = [];
  const listeners = {};
  const chrome = {
    storage: {
      local: {
        get: async (defaults) => ({ ...(typeof defaults === 'object' ? defaults : {}), ...local }),
        set: async (o) => { Object.assign(local, o); },
      },
      session: { get: async () => ({}), set: async () => {}, remove: async () => {} },
    },
    action: {
      setBadgeBackgroundColor: async () => {},
      setBadgeText: async ({ text }) => { if (text) badges.push(text); },
    },
    scripting: {
      executeScript: async () => [{
        result: { url: 'https://example.com/a', title: 'A page', content: 'The page text.' },
      }],
    },
    runtime: {
      id: 'ext', getURL: (p) => `chrome-extension://ext/${p}`, openOptionsPage: () => {},
      onMessage: { addListener: (fn) => { listeners.message = fn; } },
    },
    commands: { onCommand: { addListener: (fn) => { listeners.command = fn; } } },
    tabs: {
      onUpdated: { addListener: () => {} },
      query: async () => [],
      remove: async (id) => { removed.push(id); },
      create: async () => {},
    },
    permissions: { contains: async () => true },
  };
  const context = vm.createContext({
    chrome, console, URL, TextEncoder, crypto: globalThis.crypto, btoa,
    setTimeout: () => 0,
    fetch: async (url, init) => { requests.push({ url, init }); return res; },
  });
  context.importScripts = (...files) => files.forEach((f) => vm.runInContext(read(f), context));
  vm.runInContext(read('background.js'), context);
  const clip = (command) => listeners.command(command, { id: 7, url: 'https://example.com/a', title: 'A page' });
  return { local, badges, requests, removed, clip };
}

test('a clip refused for External references off: the popup shows the sentence, the badge !', async () => {
  const sw = serviceWorker(answer(403, OFF));
  await sw.clip('clip-and-close');
  assert.strictEqual(sw.requests.length, 1);
  assert.strictEqual(sw.requests[0].url, 'https://loore.org/api/external/clip');
  assert.strictEqual(sw.local.last.ok, false);
  assert.strictEqual(sw.local.last.message, SENTENCE);
  assert.strictEqual(sw.local.last.code, 'external_references_off');
  assert.deepStrictEqual(sw.badges, ['!']);
  // Nothing was saved, so the tab stays open.
  assert.deepStrictEqual(sw.removed, []);
});

test('the popup shows the stored message as it is', () => {
  // popup.js renders `last.message` for a failed press (and the time).
  const src = read('popup.js');
  assert.match(src, /el\.textContent = `\$\{last\.message\} \(\$\{ago\(last\.at\)\}\)`/);
});

test('other refusals keep their words, and a saved page its check mark', async () => {
  const other = serviceWorker(answer(429, { code: 'too_many_clips', error: 'You saved many pages today' }));
  await other.clip('clip-and-keep');
  assert.strictEqual(other.local.last.message, 'Loore answered 429: You saved many pages today.');

  const broken = serviceWorker(answer(502));
  await broken.clip('clip-and-keep');
  assert.strictEqual(broken.local.last.message, 'Loore answered 502.');

  const saved = serviceWorker(answer(201, { created: true, source: 'web_clip', truncated: false }));
  await saved.clip('clip-and-close');
  assert.strictEqual(saved.local.last.ok, true);
  assert.deepStrictEqual(saved.badges, ['✓']);
  assert.deepStrictEqual(saved.removed, [7]);
});

// The Options page with its scripts, `chrome` holding a pasted token and
// `fetch` answering `res`.
function optionsPage(res) {
  const html = read('options.html').replace(/<script[^>]*><\/script>/g, '');
  const dom = new JSDOM(html, { url: 'chrome-extension://ext/options.html', runScripts: 'outside-only' });
  const { window } = dom;
  const local = { baseUrl: 'https://loore.org', token: 'loore_' + 't'.repeat(43), account: null };
  window.chrome = {
    storage: {
      local: {
        get: async (defaults) => ({ ...defaults, ...local }),
        set: async (o) => { Object.assign(local, o); },
      },
      onChanged: { addListener: () => {} },
    },
    permissions: { request: async () => true },
    runtime: { sendMessage: () => {} },
  };
  window.fetch = async () => res;
  for (const f of ['instances.js', 'answers.js', 'options.js']) window.eval(read(f));
  return { window, local };
}

async function settled(done) {
  for (let i = 0; i < 50 && !done(); i++) await new Promise((r) => setTimeout(r, 0));
}

// Press Test connection once the page has shown the stored token.
async function pressTest(window) {
  const token = window.document.getElementById('token');
  await settled(() => token.value !== '');
  window.document.getElementById('test').click();
}

test('Options: Test connection says the same sentence', async () => {
  const { window, local } = optionsPage(answer(403, OFF));
  const status = window.document.getElementById('status');
  await pressTest(window);
  await settled(() => status.className === 'err');
  assert.strictEqual(status.textContent, SENTENCE);
  assert.strictEqual(status.className, 'err');
  // No account is recorded for a refused check.
  assert.strictEqual(local.account, null);
});

test('Options: other answers keep their words', async () => {
  const { window } = optionsPage(answer(500));
  const status = window.document.getElementById('status');
  await pressTest(window);
  await settled(() => status.className === 'err');
  assert.strictEqual(status.textContent, 'Loore answered 500.');
});

test('the service worker and Options load answers.js', () => {
  assert.match(read('background.js'), /importScripts\([^)]*'answers\.js'/);
  assert.match(read('options.html'), /<script src="answers\.js"><\/script>\s*<script src="options\.js">/);
});
