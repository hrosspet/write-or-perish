// The frame of a person's Home page: what is written down in more than one
// place agrees, and nothing of the person's goes into the document. That
// the locks hold is shown in a browser (docs/OWN-HOME.md, "The proof").
import fs from 'fs';
import path from 'path';
import { frameDocument, policy, SANDBOX } from './frameDoc';
import { setOwnHomePolicy } from '../utils/framePolicy';

const root = path.join(__dirname, '..', '..');
const program = fs.readFileSync(path.join(root, 'public', 'own-home', 'frame.js'), 'utf8');

test('the frame may run scripts and nothing else', () => {
  expect(SANDBOX).toBe('allow-scripts');
  const rules = Object.fromEntries(policy('n').split('; ').map((r) => [r.split(' ')[0], r]));
  expect(rules['default-src']).toBe("default-src 'none'");
  expect(rules['script-src']).toBe("script-src 'nonce-n' blob:");
  expect(rules['form-action']).toBe("form-action 'none'");
  expect(rules['base-uri']).toBe("base-uri 'none'");
  expect(policy('n')).not.toMatch(/https?:|\*|unsafe-eval|connect-src|frame-src/);
});

test('the policy stands before everything else in the document, and the program after it', () => {
  const doc = frameDocument('PROGRAM', 'n');
  expect(doc.indexOf('Content-Security-Policy')).toBeLessThan(doc.indexOf('<style'));
  expect(doc).toContain('<script nonce="n">PROGRAM</script>');
});

test("Loore's program can stand inside a script element", () => {
  expect(program.startsWith("/* Loore's own program inside the frame")).toBe(true);
  expect(program).not.toMatch(/<\/script|<!--/i);
});

test("the page around it lets a frame load nothing but the video player of the Commons", () => {
  setOwnHomePolicy();
  setOwnHomePolicy();
  const rules = [...document.querySelectorAll('meta[http-equiv="Content-Security-Policy"]')];
  expect(rules.map((m) => m.content)).toEqual(['frame-src https://www.youtube-nocookie.com']);
  // Not in index.html: that would hold for the page of a private copy too.
  const html = fs.readFileSync(path.join(root, 'public', 'index.html'), 'utf8');
  expect(/Content-Security-Policy" content="([^"]+)"/.exec(html)[1]).toBe("img-src 'self' data:");
});

test('a script that imports is not run', () => {
  const rule = new Function(`return ${/var IMPORT = (\/.*\/);/.exec(program)[1]}`)(); // eslint-disable-line no-new-func
  ['import("x")', 'await import ( x )', 'import/* a */("x")', 'import // a\n ("x")', 'import.meta.url']
    .forEach((code) => expect(rule.test(code)).toBe(true));
  ['loore.show("Nothing to import. Really")', 'important(1)', 'reimport(1)', 'const imports = 1']
    .forEach((code) => expect(rule.test(code)).toBe(false));
});
