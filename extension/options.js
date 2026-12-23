const DEFAULTS = { baseUrl: LooreInstances.PRODUCTION, token: '', account: null };
const $ = (id) => document.getElementById(id);

function show(text, cls) {
  const el = $('status');
  el.textContent = text;
  el.className = cls || '';
}

// The token card is on the References page, in the plus's Save a
// reference dialog under "Add from other sources" (the Import page until
// 2026-12-10, the page itself until 2026-12-16); #clipper opens the
// dialog there, at the card.
function syncReferencesLink() {
  $('referencesLink').href = `${$('baseUrl').value}/references#clipper`;
}

// The line at the top: whom the stored token connects to.
function showConnection(s) {
  const el = $('connection');
  const instance = LooreInstances.find(s.baseUrl);
  const where = instance ? instance.label : s.baseUrl;
  if (s.token && s.account && s.account.baseUrl === s.baseUrl && s.account.username) {
    el.textContent = `Connected to ${where} as ${s.account.username}.`;
    el.className = 'ok';
  } else if (s.token) {
    el.textContent = `A token is saved for ${where}.`;
    el.className = '';
  } else {
    el.textContent = 'Not connected to Loore yet.';
    el.className = '';
  }
  $('connect').textContent = s.token ? 'Connect again' : 'Connect to Loore';
}

async function load() {
  const s = await chrome.storage.local.get(DEFAULTS);
  $('baseUrl').value = s.baseUrl;
  $('token').value = s.token;
  syncReferencesLink();
  showConnection(s);
}

// loore.org is covered by the install. staging and localhost are optional
// host permissions: Chrome asks the user here, from the click, once.
// Returns false (and says why) when the user declines.
async function allowInstance(baseUrl) {
  const instance = LooreInstances.find(baseUrl);
  if (!instance) { show('That Loore address is not supported.', 'err'); return false; }
  if (!instance.optional) return true;
  const granted = await chrome.permissions.request({ origins: [LooreInstances.originPattern(instance)] });
  if (!granted) show(`Chrome was not allowed to reach ${instance.label}, so it cannot be used.`, 'err');
  return granted;
}

// Connect to Loore: the service worker opens the chosen Loore's Connect
// page in a tab; the token arrives when the person presses Connect there.
async function connect() {
  const baseUrl = $('baseUrl').value;
  if (!(await allowInstance(baseUrl))) return;
  $('connect').disabled = true;
  chrome.runtime.sendMessage({ type: 'connect-start', baseUrl }, (answer) => {
    $('connect').disabled = false;
    if (answer && answer.ok) {
      show('Loore is open in a new tab: press Connect there.', 'ok');
    } else {
      show((answer && answer.message) || 'Could not start connecting.', 'err');
    }
  });
}

async function save() {
  const baseUrl = $('baseUrl').value;
  const token = $('token').value.trim();
  if (!(await allowInstance(baseUrl))) return false;
  // A pasted token: whose it is shows after Test connection.
  await chrome.storage.local.set({ baseUrl, token, account: null });
  show('Saved.', 'ok');
  return true;
}

async function test() {
  if (!(await save())) return;
  const { baseUrl, token } = await chrome.storage.local.get(DEFAULTS);
  if (!token) { show('Paste a token first.', 'err'); return; }
  const instance = LooreInstances.find(baseUrl);
  show('Checking…');
  try {
    const res = await fetch(`${instance.url}/api/external/clip/status`, {
      redirect: 'error',
      credentials: 'omit',
      headers: { Authorization: `Bearer ${token}` },
    });
    if (res.status === 401) { show('Token rejected. Press Connect to Loore, or create a new token on the References page.', 'err'); return; }
    if (!res.ok) {
      let body = null;
      try { body = await res.json(); } catch (e) { /* not JSON */ }
      show(LooreAnswers.refusal(res.status, body) || `Loore answered ${res.status}.`, 'err');
      return;
    }
    const d = await res.json();
    const clips = (d.counts && d.counts.web_clip) || 0;
    await chrome.storage.local.set({ account: { username: d.username, baseUrl: instance.url, at: Date.now() } });
    show(`Connected as ${d.username} · ${clips} clipped page${clips === 1 ? '' : 's'} so far.`, 'ok');
  } catch (e) {
    show(`Cannot reach ${instance.label} (${e.message}).`, 'err');
  }
}

$('connect').addEventListener('click', connect);
$('save').addEventListener('click', save);
$('test').addEventListener('click', test);
$('baseUrl').addEventListener('change', syncReferencesLink);
// A Connect finished in the Loore tab: show it here at once.
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'local' && (changes.token || changes.account || changes.baseUrl)) load();
});
load();
