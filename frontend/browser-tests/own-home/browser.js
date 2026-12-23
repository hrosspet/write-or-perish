// Headless Chrome through its debugging port, without dependencies (Node 22). CHROME: another path to the browser.
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const CHROME = process.env.CHROME || (process.platform === 'darwin'
  ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' : 'google-chrome');
const pause = (ms) => new Promise((yes) => setTimeout(yes, ms));

async function connect(address) {
  const socket = new WebSocket(address);
  await new Promise((yes) => { socket.onopen = yes; });
  const waiting = new Map();
  let last = 0;
  socket.onmessage = (e) => {
    const d = JSON.parse(e.data);
    if (d.id) { waiting.get(d.id)(d); waiting.delete(d.id); }
    if (d.method === 'Page.javascriptDialogOpening') send('Page.handleJavaScriptDialog', { accept: true });
  };
  function send(method, params = {}) {
    return new Promise((yes) => { last += 1; waiting.set(last, yes); socket.send(JSON.stringify({ id: last, method, params })); });
  }
  const js = async (expression) => {
    const { result } = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (!result || result.exceptionDetails) throw new Error(result?.exceptionDetails?.exception?.description || 'no answer');
    return result.result.value;
  };
  return { send, js, close: () => socket.close() };
}

exports.pause = pause;
exports.open = async (extra = []) => {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'own-home-'));
  const chrome = spawn(CHROME, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`, '--no-first-run',
    '--mute-audio', '--disable-background-networking', '--disable-component-update', '--disable-sync', '--disable-default-apps',
    ...extra, 'about:blank'], { stdio: 'ignore' });
  process.on('exit', () => chrome.kill());
  const portFile = path.join(profile, 'DevToolsActivePort');
  while (!fs.existsSync(portFile) || !fs.readFileSync(portFile, 'utf8').includes('\n')) await pause(100);
  const base = `http://127.0.0.1:${fs.readFileSync(portFile, 'utf8').split('\n')[0]}/json/list`;
  const targets = async () => (await fetch(base)).json();
  let first;
  while (!(first = (await targets()).find((t) => t.type === 'page'))) await pause(100);
  const page = await connect(first.webSocketDebuggerUrl);
  await page.send('Page.enable');
  await page.send('Emulation.setDeviceMetricsOverride', { width: 1100, height: 900, deviceScaleFactor: 1, mobile: false });
  return {
    ...page,
    // The document in the sandboxed frame is a target of its own.
    async frame() {
      const t = (await targets()).find((x) => x.type === 'iframe' && x.url.startsWith('about:srcdoc'));
      return t ? connect(t.webSocketDebuggerUrl) : null;
    },
    async press(x, y) {
      for (const type of ['mousePressed', 'mouseReleased']) await page.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 });
    },
    async close() {
      const over = new Promise((yes) => { chrome.on('exit', yes); });
      page.send('Browser.close');
      await over;
      fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
    },
  };
};
