// Loore Clipper — Connect to Loore with one press (A.175).
//
// 1. The extension makes a random secret (the verifier) and keeps it in
//    chrome.storage.session (memory only). Its S256 hash is the challenge.
// 2. It opens <Loore>/clipper/connect in a tab and, with the host
//    permission it already has for that Loore address, runs `bridge` in
//    that page: the bridge puts the challenge on the page and waits.
// 3. The signed-in person presses Connect. The page asks Loore for a
//    one-time code bound to the challenge and posts it to its own window;
//    the bridge passes it to the service worker.
// 4. The service worker sends the code and the verifier to Loore
//    (/api/external/clipper/exchange) and stores the token it gets back.
//
// The token is in no page and no address. A web page cannot run the
// bridge or read the page, and the code is useless without the verifier.
//
// Loaded by the service worker (importScripts); also required by
// extension/test/connect.test.js.
var LooreConnect = (function () {
  var PATH = '/clipper/connect';
  // How long a started Connect waits for the person (sign-in included:
  // an email link can take a few minutes). Heuristic, named in the PR.
  var PENDING_MS = 15 * 60 * 1000;
  // 32 random bytes in base64url without padding: verifier, challenge
  // and the code Loore makes.
  var TOKEN43 = /^[A-Za-z0-9_-]{43}$/;

  function base64url(bytes) {
    var s = '';
    for (var i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
    return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  function newVerifier() {
    var bytes = new Uint8Array(32);
    crypto.getRandomValues(bytes);
    return base64url(bytes);
  }

  // RFC 7636 S256: base64url(sha256(verifier)).
  async function challengeFor(verifier) {
    var digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
    return base64url(new Uint8Array(digest));
  }

  // Whether `url` is the Connect page of `instance` (an entry of
  // LooreInstances.LIST): the same origin exactly, the same path.
  function isConnectPage(url, instance) {
    if (!instance || typeof url !== 'string') return false;
    var u;
    try { u = new URL(url); } catch (e) { return false; }
    return u.origin === instance.url && u.pathname.replace(/\/+$/, '') === PATH;
  }

  function connectUrl(instance) {
    return instance.url + PATH;
  }

  // Runs in the Connect page, in the extension's isolated world
  // (chrome.scripting.executeScript with `func`), so it must not use
  // anything from this file. It puts the challenge on the page, takes a
  // code the page posts to its own window for that challenge, hands it to
  // the service worker and posts the outcome back to the page. Running it
  // again (the page reloaded or the service worker restarted) only
  // updates the challenge.
  function bridge(challenge) {
    var root = document.documentElement;
    root.setAttribute('data-loore-clipper-challenge', challenge);
    var state = window.__looreClipperBridge;
    if (state) { state.challenge = challenge; return 'updated'; }
    state = window.__looreClipperBridge = { challenge: challenge, busy: false };
    window.addEventListener('message', function (event) {
      if (event.source !== window || event.origin !== location.origin) return;
      var d = event.data;
      if (!d || d.type !== 'loore-clipper-code' || d.challenge !== state.challenge
          || typeof d.code !== 'string' || state.busy) return;
      state.busy = true;
      chrome.runtime.sendMessage({ type: 'connect-code', code: d.code, challenge: d.challenge }, function (answer) {
        var failed = chrome.runtime.lastError;
        state.busy = false;
        window.postMessage({
          type: 'loore-clipper-result',
          challenge: d.challenge,
          ok: !!(answer && answer.ok),
          username: (answer && answer.username) || null,
          message: (answer && answer.message) || (failed ? 'The extension did not answer.' : ''),
        }, location.origin);
      });
    });
    return 'installed';
  }

  return {
    PATH: PATH, PENDING_MS: PENDING_MS, TOKEN43: TOKEN43,
    base64url: base64url, newVerifier: newVerifier, challengeFor: challengeFor,
    isConnectPage: isConnectPage, connectUrl: connectUrl, bridge: bridge,
  };
})();
if (typeof module !== 'undefined') module.exports = LooreConnect;
