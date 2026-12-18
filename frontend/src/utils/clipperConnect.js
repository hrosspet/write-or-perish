// Connect the Chrome clipper with one press (A.175). The steps and why
// nobody else gets a token this way: backend/utils/clipper_connect.py and
// extension/connect.js.
//
// The extension's script in this page sets CHALLENGE_ATTRIBUTE on <html>
// and listens for the code; this page never reads a challenge from its
// address, so a link sent to someone offers nothing to press.

export const CONNECT_PATH = '/clipper/connect';
// The clipper's privacy page (pages/ClipperPrivacyPage): public, linked
// from the Chrome Web Store listing and the extension's Options page.
export const CLIPPER_PRIVACY_PATH = '/clipper-privacy';
export const CHALLENGE_ATTRIBUTE = 'data-loore-clipper-challenge';
export const CODE_MESSAGE = 'loore-clipper-code';
export const RESULT_MESSAGE = 'loore-clipper-result';

// How long the page waits for the extension's script before it says to
// start from the extension, and for the extension's answer after the
// press (heuristics, named in the PR). The script runs as soon as the
// page has loaded, well within the first; the answer is one request.
export const WAIT_FOR_EXTENSION_MS = 3000;
export const WAIT_FOR_ANSWER_MS = 20000;

const TOKEN43 = /^[A-Za-z0-9_-]{43}$/;

export function isChallenge(value) {
  return typeof value === 'string' && TOKEN43.test(value);
}

export function readChallenge(doc = document) {
  const value = doc.documentElement.getAttribute(CHALLENGE_ATTRIBUTE);
  return isChallenge(value) ? value : null;
}

// Shown inside a frame (another site's page), the button could be pressed
// without the person seeing this page (as on /switch-account).
export function framed() {
  try {
    return window.top !== window.self;
  } catch (e) {
    return true;
  }
}

const READS = 'your AI provider reads the start of each saved page every '
  + 'night to keep a topic digest, and reads in full the pages it finds and '
  + 'quotes in a conversation';

// What happens to saved pages, by the account's settings: who reads them.
// The same facts as extension/store/listing.md's privacy answers.
export function savedPagesText(user) {
  const intro = 'Saved pages become references in your account: kept apart '
    + 'from what you write, and never part of your profile.';
  if (!user || user.default_ai_usage === 'none') {
    return `${intro} Your Default AI usage is None, so no AI reads them `
      + 'while it stays None. If you change that setting, your AI provider '
      + 'will read the start of each saved page every night to keep a topic '
      + 'digest and read in full the pages it finds and quotes in a '
      + "conversation, and OpenAI's embedding model will index their text "
      + 'so they can be searched.';
  }
  const index = user.search_kept_to_provider
    ? 'Search by meaning is off for this account, so OpenAI does not index '
      + 'them.'
    : "OpenAI's embedding model indexes their text so they can be searched.";
  return `${intro} Loore's AI reads them: ${READS}. ${index}`;
}

// "Chrome clipper, connected Dec 10, 2026": the name the server gives the
// token (utils/clipper_connect.token_name), for the sentence that says
// where to find it. The server's date is UTC; near midnight the list may
// show the next or the previous day.
// Python's %b, not the browser's locale (which writes "Sept").
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep',
  'Oct', 'Nov', 'Dec'];

export function tokenNameFor(date = new Date()) {
  // Month first, as every date in words on the web (Peter, 2026-12-14).
  return `Chrome clipper, connected ${MONTHS[date.getUTCMonth()]} `
    + `${date.getUTCDate()}, ${date.getUTCFullYear()}`;
}
