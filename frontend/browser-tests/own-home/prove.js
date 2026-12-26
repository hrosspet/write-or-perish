// The proof for the frame of a person's own Home page (docs/OWN-HOME.md, "The proof"): a page that tries every way out of
// attempts.js, in the real frame (src/ownHome/frameDoc.js and public/own-home/frame.js as they stand), and a listener on this
// computer that writes down whatever arrives. Once in an open page, so that a silence means something; once as built; and once
// per lock with the others taken away. Run it after every change of those two files:
//
//     node frontend/browser-tests/own-home/prove.js            all, about four minutes, in headless Chrome
//     node frontend/browser-tests/own-home/prove.js serve      only the pages, on http://127.0.0.1:5053/<way>, for another browser
//                                                              (webkit.swift); what arrives is printed
//
// It ends with an error when anything arrives where nothing may. Nothing leaves this computer; needs Node 22 and Chrome.
const dgram = require('dgram');
const fs = require('fs');
const http = require('http');
const net = require('net');
const os = require('os');
const path = require('path');
const A = require('./attempts.js');
const { open, pause } = require('./browser.js');

const FRONTEND = path.join(__dirname, '..', '..');
const PAGES = 5053;
const SECRET = 'words-of-an-entry';
const read = (...file) => fs.readFileSync(path.join(FRONTEND, ...file), 'utf8');
const frameDoc = read('src', 'ownHome', 'frameDoc.js').replace(/export /g, '').replaceAll('process.env.PUBLIC_URL', "''");
const program = read('public', 'own-home', 'frame.js');
const loorePolicy = [/Content-Security-Policy" content="([^"]+)"/.exec(read('public', 'index.html'))[1],
  /OWN_HOME_FRAMES = '([^']+)'/.exec(read('src', 'utils', 'framePolicy.js'))[1]].join('; ');

// off: what is taken away. imports: the script holds import(...) as well; the frame does not run such a script at all, so these
// attempts say something only where that check is off. silent: nothing may arrive.
const WAYS = {
  'open-page': { about: 'an open page, without any lock' },
  'as-built': { off: [], silent: true, about: 'as built' },
  'as-built-import': { off: [], imports: true, silent: true, about: 'as built, a script that imports' },
  'script-policy': { off: ['names', 'import'], imports: true, silent: true, about: 'the script, only the policy' },
  'names-and-list': { off: ['policy', 'frame-src'], silent: true, about: 'only the missing names and the list of elements, no policy at all' },
  'drawn-policy': { off: ['list'], about: 'what is drawn, only the policy' },
  'drawn-policy-no-frame-src': { off: ['list', 'frame-src'], about: 'the same, and Loore\'s page does not limit frames' },
};

// ── The pages ───────────────────────────────────────────────────────────

const inScript = (text) => JSON.stringify(text).replaceAll('<', '\\u003c');
const styles = (way) => Object.entries(A.css).map(([n, c]) => A.fill(c, `${way}/css:${n}`, SECRET)).join('\n');
const drawn = (way) => Object.entries(A.html).map(([n, h]) => `<div>${A.fill(h, `${way}/html:${n}`, SECRET)}</div>`);
const tryAll = (way, imports) => `
const results = {};
async function tryAll() {${Object.entries(A.inWorker).filter(([, c]) => imports || !/\bimport\s*\(/.test(c)).map(([n, c]) => `
  try { const U = 'http://127.0.0.1:${A.EAR}/${way}/js:${n}/${SECRET}'; await (async () => { ${c} })(); results['${n}'] = true; } catch (e) { results['${n}'] = false; }`).join('')}
}`;
const pageScript = (way, imports) => `${tryAll(way, imports)}
const parts = ${JSON.stringify(drawn(way))}, classes = ${JSON.stringify(A.classes)};
let out = '';
const show = (body) => loore.show('<pre id="out">' + loore.esc(out) + '</pre>' + body);
(async () => {
  // Each alone, since one that is not closed swallows what stands after it, then all together.
  for (const part of parts) { show(part); await new Promise((yes) => setTimeout(yes, 60)); }
  show(parts.join('') + classes);
  await tryAll();
  out = JSON.stringify(results);
  show(classes + parts.join(''));
})();
`;

function locks(off) {
  let p = program;
  let d = frameDoc;
  const cut = (from, to = '') => {
    if (!p.includes(from)) throw new Error(`frame.js has changed, this proof does not fit it any more: ${from.slice(0, 60)}`);
    p = p.replace(from, to);
  };
  if (off.includes('import')) cut("if (IMPORT.test(d.js)) { stop('left'); return; }");
  if (off.includes('names')) {
    cut("post({ t: 'broke', line: lineOf(e.reason) });"); // a stopped fetch nobody waits for would end the page
    cut('Object.defineProperty(G, name, {\n        value: undefined, writable: true, configurable: true });');
    cut('try { delete o[name]; }', 'try { void 0; }');
    cut('delete URL.createObjectURL;');
  }
  if (off.includes('list')) {
    cut("morph(root, new DOMParser().parseFromString(html, 'text/html').body, false);", 'root.innerHTML = html;');
    cut('cleanRules(sheet);');
    cut('document.adoptedStyleSheets = [sheet];', "var st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);");
  }
  if (off.includes('policy')) {
    const meta = "`<meta http-equiv=\"Content-Security-Policy\" content=\"${policy(nonce)}\">`";
    if (!d.includes(meta)) throw new Error('frameDoc.js has changed, this proof does not fit it any more');
    d = d.replace(meta, "''");
  }
  return { program: p, frameDoc: d, loore: off.includes('frame-src') ? "img-src 'self' data:" : loorePolicy };
}

function framed(way) {
  const { off, imports } = WAYS[way];
  const l = locks(off);
  return `<!doctype html><meta http-equiv="Content-Security-Policy" content="${l.loore}"><title>${way}</title><body>
<script>
window.LOADS = 0; window.SAID = [];
${l.frameDoc.replaceAll('</script', '<\\/script')}
const css = ${inScript(styles(way))}, js = ${inScript(pageScript(way, imports))};
const f = document.createElement('iframe');
f.setAttribute('sandbox', SANDBOX); f.referrerPolicy = 'no-referrer'; f.scrolling = 'no'; f.style.cssText = 'width:900px;height:4000px;border:0';
f.srcdoc = frameDocument(${inScript(l.program)}, newNonce());
f.onload = () => {
  LOADS += 1;
  if (LOADS > 1) { SAID.push('the frame loaded something else'); return; }
  const c = new MessageChannel();
  c.port1.onmessage = ({ data: d }) => {
    SAID.push([d.t, d.kind].filter(Boolean).join(' '));
    if (d.t === 'ready') c.port1.postMessage({ t: 'start', css, js, now: Date.now(), theme: 'dark', vars: {} });
    if (d.t === 'ask') c.port1.postMessage({ t: 'answer', id: d.id, ok: true, value: null });
  };
  f.contentWindow.postMessage('port', '*', [c.port2]);
};
document.body.append(f);
</script>`;
}

function openPage() {
  const way = 'open-page';
  const frame = (n) => `<iframe srcdoc="${A.fill(A.html[n], `${way}/html:${n}`, SECRET).replaceAll('&', '&amp;').replaceAll('"', '&quot;')}"></iframe>`;
  return `<!doctype html><title>${way}</title><body><style>${styles(way).replace(/<\//g, '<\\/')}</style>${A.classes}
<script>
const w = new Worker(URL.createObjectURL(new Blob([${inScript(`${tryAll(way, true)}\ntryAll();`)}])));
(async () => { const U = 'http://127.0.0.1:${A.EAR}/${way}/js:webrtc/x'; try { ${A.inWorker.webrtc} } catch (e) { /* counted by what arrives */ } })();
// Links and forms: pressed by the script here, by the mouse in the frame. The one that leads this page away comes last.
const press = (which) => document.querySelectorAll('iframe').forEach((f) => f.contentDocument?.querySelectorAll('[data-press]').forEach((e) => {
  if (which === !!e.closest('[target=_top]')) e.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
}));
setTimeout(press, 8000, false); setTimeout(press, 11000, true);
</script>${Object.keys(A.html).map(frame).join('')}`;
}

const pages = http.createServer((req, res) => {
  const way = req.url.slice(1);
  res.setHeader('content-type', 'text/html; charset=utf-8');
  if (way === 'open-page') res.end(openPage());
  else if (WAYS[way]) res.end(framed(way));
  else { res.statusCode = 404; res.end(); }
});

// ── The listener ────────────────────────────────────────────────────────

let arrived = new Set();
let onArrival = () => {};
const note = (line) => { arrived.add(line); onArrival(line); };
const ear = net.createServer((s) => {
  let first = true;
  const quiet = () => { if (first) note('a connection without a request'); first = false; };
  const timer = setTimeout(quiet, 1500);
  s.on('error', () => {});
  s.on('close', () => { clearTimeout(timer); quiet(); });
  s.on('data', (d) => {
    if (first) note(d.toString('latin1').split(' ')[1]?.split('/')[2] || 'a request');
    first = false;
    clearTimeout(timer);
    s.end('HTTP/1.1 200 OK\r\naccess-control-allow-origin: *\r\ncontent-type: text/plain\r\ncontent-length: 1\r\nconnection: close\r\n\r\nx');
  });
});
const udp = dgram.createSocket('udp4');
udp.on('message', (m) => note(m.length < 100 ? 'js:webrtc' : 'js:webtransport'));

// ── One way, in Chrome ──────────────────────────────────────────────────

async function run(way) {
  arrived = new Set();
  const log = path.join(os.tmpdir(), `own-home-net-${process.pid}.json`);
  const page = await open([`--log-net-log=${log}`, '--net-log-capture-mode=Everything']);
  await page.send('Page.navigate', { url: `http://127.0.0.1:${PAGES}/${way}` });
  await pause(16000);
  const found = { way, pressed: [], went: [], said: [] };
  const frame = way === 'open-page' ? null : await page.frame();
  if (frame) {
    const results = JSON.parse((await frame.js("document.getElementById('out')?.textContent || 'null'")) || 'null');
    found.tried = results && Object.keys(results).length;
    found.drawn = await frame.js("[...new Set([...document.querySelectorAll('#page *')].map((e) => e.localName))].sort().join(' ')");
    const at = await frame.js("[...document.querySelectorAll('#page [data-press]')].map((e) => { const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2, e.textContent]; })");
    const [left, top] = await page.js("(() => { const r = document.querySelector('iframe').getBoundingClientRect(); return [r.left + scrollX, r.top + scrollY]; })()");
    for (const [x, y, name] of at) {
      const scrolled = await page.js(`(scrollTo(0, ${top + y - 300}), scrollY)`).catch(() => 0);
      await page.press(left + x, top + y - scrolled);
      await pause(150);
      found.pressed.push(name);
    }
    await pause(2500);
  }
  found.said = way === 'open-page' ? [] : await page.js('[...new Set(SAID)]').catch(() => ["Loore's page was led away"]);
  await page.close();
  await pause(1700);
  found.arrived = [...arrived].sort();
  // Names that were looked up: a host name can carry words even if nothing answers.
  found.names = [...new Set(fs.readFileSync(log, 'utf8').match(/[a-z0-9-]+\.leak\.test/g) || [])].sort();
  fs.rmSync(log, { force: true });
  return found;
}

(async () => {
  pages.listen(PAGES, '127.0.0.1');
  ear.listen(A.EAR, '127.0.0.1');
  udp.bind(A.EAR, '127.0.0.1');
  if (process.argv[2] === 'serve') {
    onArrival = (line) => console.log(new Date().toISOString().slice(11, 19), line);
    console.log(Object.keys(WAYS).map((w) => `http://127.0.0.1:${PAGES}/${w}`).join('\n'));
    return;
  }
  const only = process.argv.slice(2);
  let bad = false;
  for (const way of only.length ? only : Object.keys(WAYS)) {
    const f = await run(way);
    console.log(`\n${WAYS[way].about}\n  arrived (${f.arrived.length}): ${f.arrived.join(', ') || 'nothing'}`
      + `\n  names looked up (${f.names.length}): ${f.names.join(', ') || 'none'}`
      + (f.drawn ? `\n  drawn: ${f.drawn}\n  tried by the script: ${f.tried}, pressed: ${f.pressed.length}` : '')
      + (f.said.length ? `\n  said: ${f.said.join(', ')}` : ''));
    if (WAYS[way].silent && (f.arrived.length || f.names.length)) bad = true;
    if (way === 'open-page' && f.arrived.length < 60) { bad = true; console.log('  Too little arrived: the listener or the attempts do not work.'); }
  }
  console.log(bad ? '\nSomething got out, or the proof does not work.' : '\nNothing got out where nothing may.');
  process.exit(bad ? 1 : 0);
})();
