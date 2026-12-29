// First letters (docs/experiments/FIRST-LETTERS.md), on the web: the
// invitation code kept through the X sign-in, the letter written out the
// first time, and the reading place kept through the sign-in. Everything
// the server says is read from GET /api/invitation/<code>, GET
// /api/cohort/me and the `cohort` field of the current user (all only
// while COHORT_V1 is on).

import { codeStore } from './invite';

// ── The invitation code, kept through the sign-in ───────────────────────

// "Sign in with X" on /invitation/<code> keeps the code here, the way a
// referral invite code is kept (utils/invite.js), and the letter page
// claims it once the person is back and signed in. Unlike the referral
// code, a sign-in does not drop it. The claim drops it, and so do every
// refusal of the claim, "Not for me", and signing out: a code never
// follows another account that signs in on the same browser.
export const COHORT_CODE_MAX_AGE_DAYS = 30;
const cohortCodes = codeStore('loore:cohortInvitation', COHORT_CODE_MAX_AGE_DAYS);

export function rememberCohortCode(code, now = Date.now()) {
  return cohortCodes.remember(code, now);
}

export function pendingCohortCode(now = Date.now()) {
  return cohortCodes.pending(now);
}

export function forgetCohortCode() {
  cohortCodes.forget();
}

// A refused claim (4xx) can't succeed for this account, whatever the
// reason: the code is dropped. A server or network error keeps it, to be
// tried again.
export function claimRefusalIsFinal(status) {
  return typeof status === 'number' && status >= 400 && status < 500;
}

// Signing out: nothing of this account's invitation stays in the browser.
export function forgetCohortOnSignOut() {
  forgetCohortCode();
}

// The pages a conversation runs on: the thread page, Voice and a live call
// (the profile banner stays off them).
export function isConversationPage(pathname) {
  return pathname === '/voice' || pathname === '/call' || /^\/node\/\d+$/.test(pathname);
}

// The letter page of an invitation (the person's own, for its code).
export function letterPath(code) {
  return `/invitation/${encodeURIComponent(code)}`;
}

// The invitation's code when *destination* (a sign-in's return address)
// is a letter's page, else null. The code's alphabet is the one the
// server's letter route and the web server's location take.
export function letterCodeOf(destination) {
  const m = /^\/invitation\/([A-Za-z0-9_-]+)\/?(?:[?#]|$)/.exec(destination || '');
  return m ? m[1] : null;
}

// Sign in with X for a letter: the code rides along, so that an account
// that is not the invited one waits for the founder from its first step,
// and the sign-in comes back to the letter. The letter's own button and
// the sign-in card, when it was opened on the way back to a letter, both
// go here (after rememberCohortCode, so the letter claims it on return).
export function xSignInUrl(next, code) {
  const backendUrl = process.env.REACT_APP_BACKEND_URL || '';
  return `${backendUrl}/auth/login?next=${encodeURIComponent(next)}&cohort=${encodeURIComponent(code)}`;
}

// The error sentence of a refused request, as the server wrote it.
export function errorSentence(err, fallback = 'That did not work. Try again.') {
  const data = err && err.response && err.response.data;
  if (data && typeof data.error === 'string' && data.error
      && !['no_subscription', 'subscription_required',
        'monthly_spend_limit_reached', 'free_period_not_started'].includes(data.error)) {
    return data.error;
  }
  if (data && typeof data.message === 'string' && data.message) return data.message;
  return fallback;
}

// ── The letter, written out the first time ──────────────────────────────

// Peter, 2026-12-01: the first time the letter is opened on a device, its
// text appears as a model's reply does, word by word; opened again on the
// same device, it is there in full. Nothing skips it (Peter's correction):
// it runs to its end, and only then is it marked as shown. Heuristics:
// about a fast model's pace, the whole public letter in 10 to 20 seconds
// whatever its length; the private part at the same pace, at least 3 s.
export const LETTER_MS_PER_WORD = 60;
export const LETTER_MIN_MS = 10000;
export const LETTER_MAX_MS = 20000;
export const PRIVATE_MIN_MS = 3000;

export function revealDuration(words, part = 'public') {
  const min = part === 'private' ? PRIVATE_MIN_MS : LETTER_MIN_MS;
  return Math.min(LETTER_MAX_MS, Math.max(min, words * LETTER_MS_PER_WORD));
}

export function wordCount(text) {
  return (text || '').split(/\s+/).filter(Boolean).length;
}

const SHOWN_KEY = 'loore:letterShown';

/**
 * The letter's part ("public" or "private") was written out in full on
 * this device for this invitation code. Without storage: true (shown in
 * full at once).
 */
export function letterShown(code, part) {
  try {
    return window.localStorage.getItem(`${SHOWN_KEY}:${code}:${part}`) === '1';
  } catch (e) {
    return true;
  }
}

export function markLetterShown(code, part) {
  try {
    window.localStorage.setItem(`${SHOWN_KEY}:${code}:${part}`, '1');
  } catch (e) {
    // Ignore — storage unavailable: the letter shows in full anyway.
  }
}

// ── The reading place, kept through Sign in with X ──────────────────────

// Peter, 2026-12-04: "It should stay exactly where the user scrolled to
// before clicking the sign in". Sign in with X leaves for X and comes back
// in a new page load, at the top. Before it leaves, the page keeps where
// the reader was, in this browser (localStorage, not this tab's storage:
// on a phone X's app may send the browser back in a new tab, as with the
// kept invitation code above): the end of the part they could read
// (`boundary`) and the top of the panel they pressed (`panel`), each in px
// from the top of the window. Not a scroll offset: once the rest of the
// letter takes the cover's place, the page below that end is another
// height. Used once, then forgotten; ignored on another invitation's page.
const READING_PLACE_KEY = 'loore:letterReadingPlace';
// A sign-in with X that takes longer (a password reset, two factors) comes
// back to the top of the page.
export const READING_PLACE_MAX_AGE_MS = 30 * 60 * 1000;

export function rememberReadingPlace(code, { boundary, panel }, now = Date.now()) {
  try {
    window.localStorage.setItem(READING_PLACE_KEY, JSON.stringify({
      code, boundary: Math.round(boundary), panel: Math.round(panel), at: now,
    }));
  } catch (e) {
    // Not kept: the page comes back at its top.
  }
}

/** The place kept for this invitation's page, or null. */
export function readingPlace(code, now = Date.now()) {
  try {
    const kept = JSON.parse(window.localStorage.getItem(READING_PLACE_KEY) || 'null');
    if (!kept || kept.code !== code || typeof kept.boundary !== 'number') return null;
    if (!(now >= kept.at && now - kept.at < READING_PLACE_MAX_AGE_MS)) {
      forgetReadingPlace();
      return null;
    }
    return { boundary: kept.boundary, panel: typeof kept.panel === 'number' ? kept.panel : kept.boundary };
  } catch (e) {
    return null;
  }
}

export function forgetReadingPlace() {
  try {
    window.localStorage.removeItem(READING_PLACE_KEY);
  } catch (e) {
    // Nothing kept.
  }
}

/**
 * Where, in px from the top of the window, the end of the readable part
 * goes on return: where it was, when it was on screen, so the last
 * paragraph read stays put and the rest goes on below it, where the cover
 * was. Scrolled past it (only the panel on screen), the first new line
 * takes the panel's place instead, so that nothing new starts above the
 * window.
 */
export function readingPlaceTop(place) {
  if (place.boundary >= 0) return place.boundary;
  return Math.max(0, place.panel);
}

export function prefersReducedMotion() {
  try {
    return !!(window.matchMedia
      && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  } catch (e) {
    return false;
  }
}
