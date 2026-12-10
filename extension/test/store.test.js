// Run from the repo root:
//   node --test extension/test/store.test.js
// Needs no dependencies: it checks the manifest against the Chrome Web
// Store's rules and the instance list the extension may talk to.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
const manifest = JSON.parse(fs.readFileSync(path.join(root, 'manifest.json'), 'utf8'));
const Instances = require('../instances.js');

test('manifest is Manifest V3 with a store-legal version and description', () => {
  assert.strictEqual(manifest.manifest_version, 3);
  assert.match(manifest.version, /^\d+(\.\d+){0,3}$/);
  assert.ok(manifest.description.length > 0 && manifest.description.length <= 132);
  assert.ok(manifest.name.length <= 75);
});

test('icons exist at 16, 48 and 128', () => {
  for (const size of ['16', '48', '128']) {
    assert.ok(fs.existsSync(path.join(root, manifest.icons[size])), size);
  }
});

test('only loore.org is a required host; no broad patterns anywhere', () => {
  assert.deepStrictEqual(manifest.host_permissions, ['https://loore.org/*']);
  const all = [...manifest.host_permissions, ...(manifest.optional_host_permissions || []),
    ...manifest.permissions];
  for (const p of all) assert.doesNotMatch(p, /<all_urls>|\*:\/\/\*|https?:\/\/\*\//);
  assert.deepStrictEqual([...manifest.permissions].sort(), ['activeTab', 'scripting', 'storage']);
});

test('every host the manifest names is an instance the code allows, and back', () => {
  const named = [...manifest.host_permissions, ...manifest.optional_host_permissions].sort();
  const known = Instances.LIST.map((i) => Instances.originPattern(i)).sort();
  assert.deepStrictEqual(named, known);
  const required = Instances.LIST.filter((i) => !i.optional).map(Instances.originPattern);
  assert.deepStrictEqual(required, manifest.host_permissions);
});

test('find accepts a known address (trailing slash too) and nothing else', () => {
  assert.strictEqual(Instances.find('https://loore.org').url, 'https://loore.org');
  assert.strictEqual(Instances.find('https://loore.org/').url, 'https://loore.org');
  assert.strictEqual(Instances.find('https://loore.org.evil.example'), null);
  assert.strictEqual(Instances.find('http://loore.org'), null);
  assert.strictEqual(Instances.find(''), null);
  assert.strictEqual(Instances.find(undefined), null);
});

test('every request to Loore refuses redirects, uses an allowed instance url and no sign-in cookie', () => {
  for (const f of ['background.js', 'options.js']) {
    const src = fs.readFileSync(path.join(root, f), 'utf8');
    const calls = src.split('fetch(').slice(1);
    assert.ok(calls.length >= 1, f);
    for (const c of calls) {
      assert.match(c.slice(0, 200), /^`\$\{instance\.url\}\//, f);
      assert.match(c.slice(0, 400), /redirect: 'error'/, f);
      // The extension never rides the browser's Loore session (A.175).
      assert.match(c.slice(0, 400), /credentials: 'omit'/, f);
    }
  }
});

test('Connect needs no new permission: no content script, no page may message the extension', () => {
  for (const key of ['content_scripts', 'externally_connectable', 'web_accessible_resources']) {
    assert.ok(!(key in manifest), key);
  }
  for (const p of ['tabs', 'cookies', 'webNavigation', 'webRequest']) {
    assert.ok(!manifest.permissions.includes(p), p);
  }
  // Nothing listens to other extensions or to web pages.
  for (const f of fs.readdirSync(root).filter((n) => n.endsWith('.js'))) {
    const src = fs.readFileSync(path.join(root, f), 'utf8');
    assert.doesNotMatch(src, /onMessageExternal|onConnectExternal/, f);
  }
});

test('no extension page loads a script from another origin', () => {
  for (const f of fs.readdirSync(root).filter((n) => n.endsWith('.html'))) {
    const html = fs.readFileSync(path.join(root, f), 'utf8');
    assert.doesNotMatch(html, /<script[^>]+src=["']?(https?:)?\/\//i, f);
  }
});
