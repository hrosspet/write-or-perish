// Loore Clipper — service worker.
//
// One key press: read the active tab (Readability + Turndown, or the
// tweet extractor on x.com), POST it to Loore as a saved reference with
// a scoped bearer token, and close the tab so the next one is in front.
//
// Permissions are deliberately narrow: `activeTab` is granted only at the
// moment the user presses the shortcut or clicks the action, so the
// extension can never read a page on its own. Its network requests go to
// the Loore address chosen in Options (loore.org by default), never with
// the browser's Loore sign-in (credentials: 'omit').
//
// Connect to Loore (connect.js): the token arrives without copying. The
// extension opens Loore's Connect page, passes it a challenge, takes the
// one-time code the page gives it after the person presses Connect, and
// trades the code and its own secret for the token.

importScripts('instances.js', 'connect.js', 'answers.js');

const DEFAULTS = { baseUrl: LooreInstances.PRODUCTION, token: '' };
const BADGE_MS = 1800;

const getSettings = () => chrome.storage.local.get(DEFAULTS);
const setLast = (last) => chrome.storage.local.set({ last });

async function badge(text, color) {
  await chrome.action.setBadgeBackgroundColor({ color });
  await chrome.action.setBadgeText({ text });
  setTimeout(() => chrome.action.setBadgeText({ text: '' }), BADGE_MS);
}

async function fail(message, extra = {}) {
  await setLast({ ok: false, message, at: Date.now(), ...extra });
  await badge('!', '#b3423f');
}

async function capture(tabId) {
  const results = await chrome.scripting.executeScript({
    target: { tabId },
    files: ['vendor/Readability.js', 'vendor/turndown.js', 'turndown-rules.js', 'capture.js'],
  });
  return results && results[0] ? results[0].result : null;
}

// Chrome may refuse to inject into a PDF tab at all (it has in some
// versions). The URL and the tab title are still ours under activeTab,
// and that is all the in-page capture saves for a PDF anyway.
const PDF_URL = /\.pdf(?:[?#]|$)/i;

function pdfLinkFromTab(tab) {
  let title = (tab.title || '').replace(/\.pdf$/i, '').trim();
  if (!title) {
    try {
      title = decodeURIComponent(new URL(tab.url).pathname.split('/').pop() || '')
        .replace(/\.pdf$/i, '').trim();
    } catch (e) { /* keep empty */ }
  }
  title = title || tab.url;
  return {
    url: tab.url, title, pdf: true, author: null, posted_at: null,
    content: `PDF: [${title}](${tab.url})`,
  };
}

async function clip(tab, closeAfter) {
  const { baseUrl, token } = await getSettings();
  if (!token) {
    await fail('Not connected to Loore yet. Press Connect to Loore in the extension’s popup or Options.');
    chrome.runtime.openOptionsPage();
    return;
  }
  // Nothing is read from the page, and nothing is sent, to an address
  // that is not one of Loore's.
  const instance = LooreInstances.find(baseUrl);
  if (!instance) {
    await fail('The Loore address in Options is not one this extension may use.');
    chrome.runtime.openOptionsPage();
    return;
  }
  if (instance.optional && !(await chrome.permissions.contains({
    origins: [LooreInstances.originPattern(instance)],
  }))) {
    await fail(`Chrome has not been allowed to reach ${instance.label}. Pick it again in Options.`);
    chrome.runtime.openOptionsPage();
    return;
  }
  let page;
  try {
    page = await capture(tab.id);
  } catch (e) {
    if (tab.url && PDF_URL.test(tab.url)) {
      page = pdfLinkFromTab(tab);
    } else {
      await fail(`Cannot read this page (${e.message}).`, { url: tab.url });
      return;
    }
  }
  if (page && page.pdf && tab.title && !PDF_URL.test(tab.title)) {
    // Chrome titles a PDF tab from the document's own Title metadata
    // when it has one; that beats a name derived from the file name.
    page.title = tab.title.trim();
  }
  if (!page || !page.content || !page.content.trim()) {
    await fail('Nothing readable on this page.', { url: tab.url });
    return;
  }
  let res;
  try {
    res = await fetch(`${instance.url}/api/external/clip`, {
      method: 'POST',
      redirect: 'error',
      credentials: 'omit',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify(page),
    });
  } catch (e) {
    await fail(`Loore unreachable at ${baseUrl} (${e.message}).`, { url: page.url });
    return;
  }
  if (res.status === 401) {
    await fail('Loore did not accept the token. Press Connect to Loore in Options to connect again.', { url: page.url });
    chrome.runtime.openOptionsPage();
    return;
  }
  if (!res.ok) {
    let body = null;
    try { body = await res.json(); } catch (e) { /* not JSON */ }
    // A refusal Loore names (External references off): its own sentence.
    const known = LooreAnswers.refusal(res.status, body);
    if (known) {
      await fail(known, { url: page.url, code: body.code });
      return;
    }
    const detail = (body && body.error) || '';
    await fail(`Loore answered ${res.status}${detail ? `: ${detail}` : ''}.`, { url: page.url });
    return;
  }
  const data = await res.json();
  await setLast({
    ok: true, at: Date.now(), url: page.url, title: page.title,
    created: data.created, updated: !!data.updated, source: data.source,
    truncated: !!data.truncated, chars: page.content.length, pdf: !!page.pdf,
  });
  await badge(data.created || data.updated ? '✓' : '=', '#5a8f5a');
  if (closeAfter) {
    try { await chrome.tabs.remove(tab.id); } catch (e) { /* already gone */ }
  }
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return tab;
}

chrome.commands.onCommand.addListener(async (command, tab) => {
  const target = tab || await activeTab();
  if (!target) return;
  await clip(target, command === 'clip-and-close');
});

// ── Connect to Loore ─────────────────────────────────────────────────────

const AGAIN = 'Press Connect to Loore in the extension again.';

// The Connect the person started, while it lasts: { verifier, challenge,
// baseUrl, startedAt }. In chrome.storage.session: memory only, and not
// readable by the script the extension runs in Loore's page.
async function getPending() {
  const { pending } = await chrome.storage.session.get('pending');
  if (!pending || Date.now() - pending.startedAt > LooreConnect.PENDING_MS) return null;
  return pending;
}

async function allowed(instance) {
  return !instance.optional || chrome.permissions.contains({
    origins: [LooreInstances.originPattern(instance)],
  });
}

// From the popup or Options: open the chosen Loore's Connect page.
async function startConnect(baseUrl) {
  const instance = LooreInstances.find(baseUrl);
  if (!instance) return { ok: false, message: 'That Loore address is not one this extension may use.' };
  if (!(await allowed(instance))) {
    return { ok: false, message: `Chrome has not been allowed to reach ${instance.label}. Pick it again in Options.` };
  }
  const verifier = LooreConnect.newVerifier();
  const challenge = await LooreConnect.challengeFor(verifier);
  await chrome.storage.session.set({
    pending: { verifier, challenge, baseUrl: instance.url, startedAt: Date.now() },
  });
  await chrome.tabs.create({ url: LooreConnect.connectUrl(instance) });
  return { ok: true };
}

// A Connect page of the Loore being connected finished loading (also
// after a sign-in in the same tab, or one opened from a sign-in email):
// pass it the challenge. Tabs of other sites have no `url` here (no host
// permission), and nothing runs while no Connect is waiting.
chrome.tabs.onUpdated.addListener(async (tabId, info, tab) => {
  if ((info.status !== 'complete' && !info.url) || !tab || tab.status !== 'complete') return;
  const pending = await getPending();
  if (!pending) return;
  const instance = LooreInstances.find(pending.baseUrl);
  if (!LooreConnect.isConnectPage(tab.url, instance)) return;
  try {
    await chrome.scripting.executeScript({
      target: { tabId }, func: LooreConnect.bridge, args: [pending.challenge],
    });
  } catch (e) {
    await fail(`Cannot reach the Loore page to connect (${e.message}).`);
  }
});

function senderOrigin(sender) {
  if (sender.origin) return sender.origin;
  try { return new URL(sender.url).origin; } catch (e) { return null; }
}

// The bridge passes the code the Connect page received: trade it, with
// the verifier, for the token. Only from the top frame of a page of the
// Loore being connected, for the challenge of the Connect in progress.
async function finishConnect(msg, sender) {
  const pending = await getPending();
  if (!pending) return { ok: false, message: `This connect request has expired. ${AGAIN}` };
  const instance = LooreInstances.find(pending.baseUrl);
  if (!instance || sender.id !== chrome.runtime.id || !sender.tab || sender.frameId !== 0
      || senderOrigin(sender) !== instance.url || msg.challenge !== pending.challenge
      || typeof msg.code !== 'string' || !LooreConnect.TOKEN43.test(msg.code)) {
    return { ok: false, message: `This page did not come from the extension’s connect request. ${AGAIN}` };
  }
  const { token: oldToken, baseUrl: oldBaseUrl } = await getSettings();
  // Connecting again: Loore revokes the token this extension held for
  // the same Loore, so the References page does not collect old ones.
  const replaces = oldToken && LooreInstances.find(oldBaseUrl) === instance ? oldToken : undefined;
  let res;
  try {
    res = await fetch(`${instance.url}/api/external/clipper/exchange`, {
      method: 'POST',
      redirect: 'error',
      credentials: 'omit',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: msg.code, verifier: pending.verifier, replaces }),
    });
  } catch (e) {
    return { ok: false, message: `Loore unreachable at ${instance.label} (${e.message}).` };
  }
  let data = {};
  try { data = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok || typeof data.token !== 'string') {
    return { ok: false, message: data.error || `Loore answered ${res.status}.` };
  }
  await chrome.storage.session.remove('pending');
  await chrome.storage.local.set({
    baseUrl: instance.url, token: data.token,
    account: { username: data.username, baseUrl: instance.url, at: Date.now() },
  });
  await setLast({ ok: true, connected: true, at: Date.now(), username: data.username, instance: instance.label });
  await badge('✓', '#5a8f5a');
  return { ok: true, username: data.username };
}

function fromExtensionPage(sender) {
  return sender.id === chrome.runtime.id && typeof sender.url === 'string'
    && sender.url.startsWith(chrome.runtime.getURL(''));
}

// The popup's and Options' buttons, and the bridge, route through here
// so the logic lives in one place.
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg) return false;
  const answer = (work) => {
    work.then(sendResponse, (e) => sendResponse({ ok: false, message: e.message }));
    return true; // async sendResponse
  };
  if (msg.type === 'clip') {
    activeTab()
      .then((tab) => (tab ? clip(tab, !!msg.close) : fail('No active tab.')))
      .then(() => sendResponse({ done: true }))
      .catch((e) => fail(e.message).then(() => sendResponse({ done: false })));
    return true;
  }
  if (msg.type === 'connect-start' && fromExtensionPage(sender)) {
    return answer(getSettings().then((s) => startConnect(msg.baseUrl || s.baseUrl)));
  }
  if (msg.type === 'connect-code') return answer(finishConnect(msg, sender));
  return false;
});
