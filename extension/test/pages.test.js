// The Options and popup pages load their script against their own HTML and
// a stub chrome.storage, without an error, and show what is stored. A
// renamed function or element id that a page still uses fails here (the
// Options page once threw on load after a rename, and Save then stored an
// empty token over the real one).
// Run from the repo root (jsdom comes from the frontend's node_modules):
//   NODE_PATH=frontend/node_modules node --test extension/test/*.test.js
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const dir = path.join(__dirname, '..');
const read = (name) => fs.readFileSync(path.join(dir, name), 'utf8');

const STORED = { baseUrl: 'https://staging.loore.org', token: 'loore_abc123' };

// Loads a page's HTML, then runs its script in it (the page's own <script>
// tag is not run by jsdom here). Returns the window, the storage writes and
// any error the script raised, at once or in a promise.
async function openPage(html, script, stored = STORED) {
  const dom = new JSDOM(read(html), { runScripts: 'outside-only', url: 'chrome-extension://x/' + html });
  const { window } = dom;
  const writes = [];
  const errors = [];
  window.addEventListener('error', (e) => errors.push(e.error || e.message));
  const onRejection = (reason) => errors.push(reason);
  process.on('unhandledRejection', onRejection);
  window.chrome = {
    storage: {
      local: {
        get: async (defaults) => ({ ...defaults, ...stored }),
        set: async (values) => { writes.push(values); },
      },
      onChanged: { addListener: () => {} },
    },
    runtime: { sendMessage: () => {}, openOptionsPage: () => {} },
  };
  try {
    window.eval(read(script));
  } catch (e) {
    errors.push(e);
  }
  // Let the async load() run
  await new Promise((resolve) => setTimeout(resolve, 20));
  process.off('unhandledRejection', onRejection);
  return { window, writes, errors };
}

test('Options loads without an error and shows the stored instance and token', async () => {
  const { window, errors } = await openPage('options.html', 'options.js');
  assert.deepStrictEqual(errors, []);
  const $ = (id) => window.document.getElementById(id);
  assert.strictEqual($('baseUrl').value, STORED.baseUrl);
  assert.strictEqual($('token').value, STORED.token);
  assert.strictEqual($('referencesLink').href, 'https://staging.loore.org/references#clipper');
});

test('Options: another instance moves the References link with it', async () => {
  const { window, errors } = await openPage('options.html', 'options.js');
  const $ = (id) => window.document.getElementById(id);
  $('baseUrl').value = 'https://loore.org';
  $('baseUrl').dispatchEvent(new window.Event('change'));
  assert.deepStrictEqual(errors, []);
  assert.strictEqual($('referencesLink').href, 'https://loore.org/references#clipper');
});

test('Options: Save keeps the stored token', async () => {
  const { window, writes, errors } = await openPage('options.html', 'options.js');
  window.document.getElementById('save').click();
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.deepStrictEqual(errors, []);
  // The page's objects come from the jsdom window: compare as JSON
  assert.strictEqual(JSON.stringify(writes), JSON.stringify([STORED]));
});

test('the popup loads without an error and links References on the stored instance', async () => {
  const { window, errors } = await openPage('popup.html', 'popup.js', { ...STORED, last: null });
  assert.deepStrictEqual(errors, []);
  const $ = (id) => window.document.getElementById(id);
  assert.strictEqual($('import').textContent, 'References in Loore');
  assert.strictEqual($('import').href, 'https://staging.loore.org/references');
  assert.strictEqual($('last').textContent, 'Nothing clipped yet.');
});
