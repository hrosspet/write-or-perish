// Client-side knowledge of the per-user monthly spend cap (issue #85), so
// cost actions can be blocked BEFORE they start — most importantly, before a
// voice recording begins, since a long recording stopped only at the end
// would be lost work.
//
// The flag is set from two sources: the user object on load (UserContext calls
// markSpendBlocked when user.spend_blocked is true) and any 402 surfaced this
// session (the api.js interceptor dispatches 'loore:spend-capped'). It only
// ever flips true within a session; a new month clears it on the next load
// (user.spend_blocked comes back false).
//
// Both sources also carry the date the cap lifts (user.spend_cap_lifts_on,
// the 402's lifts_on; "YYYY-MM-DD", UTC). It is the first of next month,
// unless last month's overflow is larger than a whole month's limit and
// holds the cap for longer (#594). For a subscribed account the limit is
// counted per paid period, and the date is the day the next period
// starts, which can be before the first of next month.
//
// Payments on (#438): the trial's ceiling and an alpha tester's free
// month's lift with the first payment, not on a date and not with the
// month. The server says so (user.spend_cap_lifts_with_payment, the 402's
// lifts_with_payment, a 2xx's spend_cap_lifts_with_payment), and the texts
// here then say that instead of a reset.

import { paymentsEnabled } from './subscription';
import { formatLongDate, formatMonthDay } from './date';

let _capped = false;
let _liftsOn = null;
let _liftsWithPayment = false;
// First letters (COHORT_V1): a free period's ceiling, which no payment
// lifts. The server's own sentence (it names the founder to write to), or
// null for every other cap.
let _freePeriodMessage = null;

function rememberFreePeriod(message) {
  _freePeriodMessage = typeof message === 'string' && message ? message : null;
}

function rememberLiftDate(liftsOn) {
  if (typeof liftsOn === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(liftsOn)) {
    _liftsOn = liftsOn;
  }
}

if (typeof window !== 'undefined') {
  window.addEventListener('loore:spend-capped', (e) => {
    _capped = true;
    rememberLiftDate(e && e.detail && e.detail.liftsOn);
    // A 402 (api.js) says which cap it is; the banner raised here without
    // a detail keeps what is known.
    if (e && e.detail) {
      _liftsWithPayment = !!e.detail.liftsWithPayment;
      rememberFreePeriod(e.detail.freePeriodMessage);
    }
  });
}

export function markSpendBlocked(liftsOn, liftsWithPayment, freePeriodMessage) {
  _capped = true;
  rememberLiftDate(liftsOn);
  _liftsWithPayment = !!liftsWithPayment;
  rememberFreePeriod(freePeriodMessage);
}

// The free period's sentence from a payload's fields (the current user's,
// or a 2xx's spend_capped fields), or null.
export function freePeriodMessageOf(data) {
  return data && data.spend_cap_lifts_with_founder ? data.spend_cap_message || null : null;
}

export function isSpendBlocked() {
  return _capped;
}

// Re-surface the banner (and mark blocked) — call this when a capped user
// attempts a cost action that we're refusing client-side.
// A response that saved the writing but skipped the reply for the cap
// (`spend_capped`) passes its `spend_cap_lifts_on` and
// `spend_cap_lifts_with_payment`; a press refused here passes nothing and
// keeps what is known.
export function notifySpendBlocked(liftsOn, liftsWithPayment, freePeriodMessage) {
  _capped = true;
  rememberLiftDate(liftsOn);
  if (liftsOn !== undefined || liftsWithPayment !== undefined) {
    _liftsWithPayment = !!liftsWithPayment;
    rememberFreePeriod(freePeriodMessage);
  }
  try {
    window.dispatchEvent(new CustomEvent('loore:spend-capped', {}));
  } catch (e) {
    // Ignore — CustomEvent unavailable.
  }
}

// Tells the capped user why the press they just made did nothing (#341).
// The banner (notifySpendBlocked / the api.js 402 interceptor) states the
// cap in general; this toast answers the record or upload press itself.
// The cap resets at the start of the server's month, which is UTC, or on
// the later date the server sent (a carry over a whole month's limit).
function nextMonthStart(now) {
  return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 1));
}

function spendCapLiftDate(now) {
  const next = nextMonthStart(now);
  if (!_liftsOn) return next;
  const [y, m, d] = _liftsOn.split('-').map(Number);
  const lifts = new Date(Date.UTC(y, m - 1, d));
  // A date from an earlier month of a long session is already past.
  return lifts > now ? lifts : next;
}

// The server's day (UTC), month first in English, never in the browser's
// own form: "March 1" in the free alpha's sentence, as the server's says
// it; "February 20, 2027" where new AI requests are paused until it.
function formatLiftDate(date) {
  return formatMonthDay(date, { timeZone: 'UTC' });
}

export function spendCapResetDate(now = new Date()) {
  return formatLongDate(spendCapLiftDate(now), { timeZone: 'UTC' });
}

// The banner's text when the 402 sent none (or the banner was raised here):
// the server's wording, which names the date only when the cap lifts later
// than the start of next month. While payments are on (#438) the limit is
// not the free alpha's, and the wording says so.
export const SPEND_CAP_DEFAULT_MESSAGE =
  "You've reached your monthly usage limit for the free alpha. " +
  "It resets at the start of next month.";

function capSentence() {
  return paymentsEnabled()
    ? "You've reached your monthly usage limit."
    : "You've reached your monthly usage limit for the free alpha.";
}

// A cap only the first payment lifts (the trial's, the free month's): the
// server's 402 names which; raised here, the words fit both. They name the
// state, never where or how to pay.
export const SPEND_CAP_UNTIL_PAYMENT_MESSAGE =
  "You've reached your usage limit. It lifts with your first payment.";

// "January 14, 2027" (UTC, the server's day), as the server's own
// sentence says it.
function monthDayYear(date) {
  return formatLongDate(date, { timeZone: 'UTC' });
}

// The day the cap resets as the server sent it, or null: none sent, or
// one already past in a long session.
function knownLiftDate(now) {
  if (!_liftsOn) return null;
  const [y, m, d] = _liftsOn.split('-').map(Number);
  const lifts = new Date(Date.UTC(y, m - 1, d));
  return lifts > now ? lifts : null;
}

export function spendCapBannerMessage(now = new Date()) {
  if (_freePeriodMessage) return _freePeriodMessage;
  if (_liftsWithPayment) return SPEND_CAP_UNTIL_PAYMENT_MESSAGE;
  // Payments on: the day new AI requests are paused until for this
  // account (only they pause, not Loore; Peter, 2026-12-14), as the
  // server's sentence names it (the first of next month, a later first after a
  // carry, or the day the next paid period starts; the first-visit
  // stories, 2026-12-14). Without a date from the server, the month.
  if (paymentsEnabled()) {
    const known = knownLiftDate(now);
    return known
      ? `You've reached your monthly limit on AI use. New AI requests are paused until ${monthDayYear(known)}.`
      : `${capSentence()} It resets at the start of next month.`;
  }
  const lifts = spendCapLiftDate(now);
  if (lifts.getTime() === nextMonthStart(now).getTime()) {
    return paymentsEnabled()
      ? `${capSentence()} It resets at the start of next month.`
      : SPEND_CAP_DEFAULT_MESSAGE;
  }
  return `${capSentence()} It resets on ${formatLiftDate(lifts)}.`;
}

// Tests only: forget what this session learned.
export function resetSpendCapForTests() {
  _capped = false;
  _liftsOn = null;
  _liftsWithPayment = false;
  _freePeriodMessage = null;
}

export function spendCapToastMessage(action, now = new Date()) {
  const what = action === 'upload' ? 'upload audio'
    : action === 'glean' ? 'glean' : 'start a new recording';
  if (_freePeriodMessage) {
    return `You've reached the usage limit of your free period, so you can't ${what}.`;
  }
  if (_liftsWithPayment) {
    return `You've reached your usage limit, so you can't ${what} `
      + 'until your first payment.';
  }
  // The banner's words and date (Peter, 2026-12-14: only new AI requests
  // pause at the limit).
  return `You've reached your monthly limit on AI use, so you can't ${what}. `
    + `New AI requests are paused until ${spendCapResetDate(now)}.`;
}

// True for the 402 every capped endpoint returns (see api.js).
export function isSpendCapError(err) {
  const res = err && err.response;
  return !!res && res.status === 402
    && !!res.data && res.data.error === 'monthly_spend_limit_reached';
}
