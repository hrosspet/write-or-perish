// Loore's own program in the frame of a person's Home page (public/own-home/frame.js), run with a stand-in for the worker and
// for time: when a page is stopped, and what counts as its mistake. That nothing gets out is shown in a browser
// (docs/OWN-HOME.md, "The proof").
import fs from 'fs';
import path from 'path';

const PROGRAM = fs.readFileSync(path.join(__dirname, '..', '..', 'public', 'own-home', 'frame.js'), 'utf8');

// The frame with *js* on it. `said` is what it told Loore's page. `second()` is one tick of its clock: a browser gives a tab
// behind another one far fewer of them, so time and ticks go on separately here.
function openFrame(js) {
  document.body.innerHTML = '<main id="page"></main>';
  const root = document.getElementById('page');
  Object.defineProperty(root, 'scrollHeight', { get: () => (root.firstChild ? 100 : 0) });
  Object.defineProperty(root, 'innerText', { get: () => root.textContent });
  const hands = {}; // only what a person does counts (isTrusted), which a test can't make
  root.addEventListener = (name, fn) => { hands[name] = fn; };
  const said = [];
  let now = 1000;
  let tick = null;
  let first = null;
  let inWorker = null; // the worker's own handler of messages
  const frame = { said, root, width: 400, hidden: false, deaf: false };
  const seen = {
    createObjectURL: ([text]) => text,
  };
  class Worker {
    constructor(program) {
      const heard = {};
      const self = {
        postMessage: (data) => this.onmessage({ data }),
        importScripts: (code) => {
          try {
            // What a browser does with a promise nobody catches.
            const unhandled = (reason) => heard.unhandledrejection({ reason, preventDefault: () => {} });
            new Function('loore', 'unhandled', code)(self.loore, unhandled); // eslint-disable-line no-new-func
          } catch (e) { this.onerror({ lineno: 1, preventDefault: () => {} }); }
        },
        addEventListener: (name, fn) => { heard[name] = fn; },
      };
      new Function('self', 'URL', program)(self, {}); // eslint-disable-line no-new-func
      inWorker = heard.message;
    }

    postMessage(data) { if (!frame.deaf) inWorker({ data }); }

    terminate() { inWorker = () => {}; }
  }
  const parent = {};
  const win = {
    parent,
    get innerWidth() { return frame.width; },
    addEventListener: (name, fn) => { first = fn; },
    removeEventListener: () => {},
  };
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => frame.hidden });
  new Function( // eslint-disable-line no-new-func
    'window', 'Worker', 'Blob', 'URL', 'ResizeObserver', 'CSSStyleSheet', 'performance', 'setInterval', 'setTimeout', PROGRAM,
  )(
    win, Worker, function Blob(parts) { return parts; }, seen, class { observe() {} },
    class { constructor() { this.cssRules = []; } replaceSync() {} }, { now: () => now }, (fn) => { tick = fn; }, (fn) => fn(),
  );
  const port = { postMessage: (d) => said.push(d) };
  first({ source: parent, ports: [port] });
  port.onmessage({ data: { t: 'start', js, css: '', theme: 'dark', vars: {}, now: Date.now() } });
  return Object.assign(frame, {
    pass: (ms) => { now += ms; },
    second: (times = 1) => { for (let i = 0; i < times; i += 1) { now += 1000; tick(); } },
    answer: (d) => port.onmessage({ data: { t: 'answer', ...d } }),
    person: (name, target) => hands[name]({ isTrusted: true, target }),
    asked: (name) => said.filter((d) => d.t === 'ask' && d.name === name),
    stopped: () => said.find((d) => d.t === 'stopped')?.kind,
  });
}
const settle = () => new Promise((yes) => { setTimeout(yes, 0); });

afterEach(() => { delete document.hidden; });

test('a page that draws nothing is stopped, but only while it is on the screen', () => {
  const frame = openFrame('1;');
  frame.width = 0; // the other page of the two is shown on a narrow screen
  frame.second(30);
  expect(frame.stopped()).toBeUndefined();
  frame.width = 400;
  frame.hidden = true;
  frame.second(30);
  expect(frame.stopped()).toBeUndefined();
  frame.hidden = false;
  frame.second(5);
  expect(frame.stopped()).toBe('empty');
});

test('a page that does not answer is stopped only while it is on the screen', () => {
  const frame = openFrame("loore.show('<p>Good evening</p>');");
  frame.second();
  expect(frame.said).toContainEqual({ t: 'seen' });
  frame.deaf = true;
  frame.width = 0;
  frame.second(30);
  expect(frame.stopped()).toBeUndefined();
  frame.width = 400;
  frame.second(6);
  expect(frame.stopped()).toBe('hang');
});

test('drawing ten times a second is not too much in a tab whose clock hardly runs', () => {
  const frame = openFrame("let n = 0; self.drawAgain = () => { n += 1; loore.show('<p>' + n + '</p>'); };");
  const draw = window.drawAgain;
  frame.hidden = true;
  for (let i = 0; i < 600; i += 1) { frame.pass(100); draw(); } // a minute without one tick
  expect(frame.stopped()).toBeUndefined();
  for (let i = 0; i < 300; i += 1) { frame.pass(1); draw(); } // three hundred in a third of a second are
  expect(frame.stopped()).toBe('busy');
  delete window.drawAgain;
});

test('what Loore could not do is no mistake of the page, whether the page waited for it or not', async () => {
  const frame = openFrame("loore.show('<p>Good evening</p>'); loore.recall().catch(unhandled); loore.entries().catch(unhandled);");
  frame.answer({ id: 1, ok: false, why: 'Loore could not do this just now.', told: true });
  frame.answer({ id: 2, ok: false, why: 'Loore could not read this just now.', told: true });
  await settle();
  expect(frame.said.filter((d) => ['slip', 'stopped'].includes(d.t))).toEqual([]);
});

test('what the page asked wrongly is its mistake', async () => {
  const frame = openFrame("loore.show('<p>Good evening</p>'); loore.recall().catch(unhandled);");
  frame.answer({ id: 1, ok: false, why: 'Loore does not know this.' });
  await settle();
  expect(frame.stopped()).toBe('error');
});

test('a slider says each value once', () => {
  const frame = openFrame(`loore.show('<input type="range" data-do="r"><input type="search" data-do="s"><input data-do="t">');
    ['r', 's', 't'].forEach((name) => loore.on(name, (e) => { loore.remember({ [name]: e.value }); }));`);
  const [range, search, plain] = frame.root.querySelectorAll('input');
  [[range, '51'], [search, 'weir'], [plain, 'a line']].forEach(([el, value]) => {
    el.value = value;
    frame.person('input', el);
    frame.person('change', el);
  });
  expect(frame.asked('remember').map((d) => d.args.value)).toEqual(['{"r":"51"}', '{"s":"weir"}', '{"t":"a line"}']);
});
