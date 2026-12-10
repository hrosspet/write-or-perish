const $ = (id) => document.getElementById(id);

function ago(ts) {
  const s = Math.round((Date.now() - ts) / 1000);
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  return new Date(ts).toLocaleString();
}

async function renderLast() {
  const { last, baseUrl, token } = await chrome.storage.local.get({
    last: null, baseUrl: 'https://loore.org', token: '',
  });
  $('import').href = `${baseUrl}/references`;
  // No token yet: offer Connect instead of letting a press fail.
  $('setup').hidden = !!token;
  $('close').disabled = !token;
  $('keep').disabled = !token;
  const el = $('last');
  if (!last) { el.textContent = token ? 'Nothing clipped yet.' : ''; el.className = ''; return; }
  if (last.ok && last.connected) {
    el.textContent = `Connected to ${last.instance || 'Loore'} as ${last.username} ${ago(last.at)}.`;
    el.className = 'ok';
  } else if (last.ok) {
    const what = last.source === 'twitter_bookmark' ? 'tweet' : (last.pdf ? 'PDF link' : 'page');
    const verb = last.created ? 'Saved' : (last.updated ? 'Updated' : 'Already saved');
    el.textContent = `${verb} ${what} “${last.title || last.url}” ${ago(last.at)}`
      + (last.truncated ? ' (truncated to 100k characters)' : '') + '.';
    el.className = 'ok';
  } else {
    el.textContent = `${last.message} (${ago(last.at)})`;
    el.className = 'err';
  }
}

function send(close) {
  $('last').textContent = 'Clipping…';
  $('last').className = '';
  chrome.runtime.sendMessage({ type: 'clip', close }, () => {
    if (close) { window.close(); return; }
    renderLast();
  });
}

$('close').addEventListener('click', () => send(true));
$('keep').addEventListener('click', () => send(false));
const openOptions = (e) => { e.preventDefault(); chrome.runtime.openOptionsPage(); };
$('options').addEventListener('click', openOptions);
// Connect to Loore: the service worker opens Loore's Connect page.
$('connect').addEventListener('click', () => {
  $('connect').disabled = true;
  chrome.runtime.sendMessage({ type: 'connect-start' }, (answer) => {
    if (answer && answer.ok) { window.close(); return; }
    $('connect').disabled = false;
    $('last').textContent = (answer && answer.message) || 'Could not start connecting.';
    $('last').className = 'err';
  });
});
chrome.storage.onChanged.addListener(renderLast);
renderLast();
