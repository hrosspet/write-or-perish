// The first cohort (docs/experiments/FIRST-COHORT*.md), on the web: the
// invitation code kept through the X sign-in, which step /cohort shows,
// the once-per-session send to /cohort, and how the call's time reads.
// Everything the server says is read from GET /api/cohort/me and the
// `cohort` field of the current user (both only while COHORT_V1 is on).

import { codeStore } from './invite';
import { parseTimestamp } from './date';

// ── The invitation code, kept through the sign-in ───────────────────────

// "Start the interview" on /invitation/<code> keeps the code here, the way
// a referral invite code is kept (utils/invite.js), and /cohort claims it
// once the person is signed in. Unlike the referral code, a sign-in does
// not drop it. The claim drops it, and so do every refusal of the claim,
// "Not for me", and signing out: a code never follows another account
// that signs in on the same browser.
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
// reason: the code is dropped. For the wrong X account the page says to
// sign out and open the link again, which keeps the code anew. A server
// or network error keeps it, to be tried again.
export function claimRefusalIsFinal(status) {
  return typeof status === 'number' && status >= 400 && status < 500;
}

// ── On the way to the interview ─────────────────────────────────────────

// Set when /cohort opens the interview in the Text or Voice page, with the
// cohort's name: those pages then show a link back to /cohort. Dropped when
// the person is back on /cohort, or goes to any page other than a thread
// or Voice (utils: interviewBackLinkName).
const INTERVIEW_KEY = 'loore:cohortInterview';

export function markInterviewOpen(cohortName) {
  try {
    window.sessionStorage.setItem(INTERVIEW_KEY, cohortName || '');
  } catch (e) {
    // Ignore — storage unavailable: no link back.
  }
}

export function forgetInterviewOpen() {
  try {
    window.sessionStorage.removeItem(INTERVIEW_KEY);
  } catch (e) {
    // Ignore — storage unavailable.
  }
}

function interviewOpenName() {
  try {
    return window.sessionStorage.getItem(INTERVIEW_KEY);
  } catch (e) {
    return null;
  }
}

// /cohort opened the interview in this tab (Text or Voice).
export function interviewOpenFromCohort() {
  return interviewOpenName() !== null;
}

// The pages the interview runs on: the thread page and Voice.
export function isInterviewPage(pathname) {
  return pathname === '/voice' || /^\/node\/\d+$/.test(pathname);
}

/**
 * The cohort name for the "Back to …" link on the interview's page, or
 * null: only on a thread or Voice page, after /cohort opened the
 * interview, for an account with a cohort.
 */
export function interviewBackLinkName(pathname, user) {
  const name = interviewOpenName();
  if (name === null || !isInterviewPage(pathname)) return null;
  if (!user || !user.cohort) return null;
  return name || user.cohort.name || null;
}

// Signing out: nothing of this account's invitation stays in the browser.
export function forgetCohortOnSignOut() {
  forgetCohortCode();
  forgetInterviewOpen();
}

// ── Which step /cohort shows ────────────────────────────────────────────

export const STEP = {
  LOADING: 'loading',
  CLAIM: 'claim',
  NONE: 'none',
  // A cohort that offers no group (round 3): the letter and the private
  // reflection only.
  REFLECT: 'reflect',
  START: 'start',
  INTERVIEW: 'interview',
  REPORT: 'report',
  CALL: 'call',
  GROUP: 'group',
  DECLINED: 'declined',
  CLOSED: 'closed',
};

export const DRAFTING = new Set(['pending', 'processing']);

export function isLiveInvitation(inv) {
  return !!inv && inv.state !== 'declined' && inv.state !== 'closed';
}

/**
 * The one step /cohort shows for `me` (the answer of GET /api/cohort/me,
 * or null while it loads) and a code kept from the invitation page.
 *
 * - a kept code and no live invitation: claim it;
 * - no invitation: the group page for a founder, else "none";
 * - declined / closed: one sentence (a founder still gets the group);
 * - admitted: the group page;
 * - a cohort that offers no group: the reflection;
 * - the founder can read the report (or, an earlier round's, "Send
 *   nothing" was pressed), or the call is done: the call with the founder;
 * - a report (a draft being written, failed, with nothing to draft, or
 *   taken back after it was sent): the report;
 * - an interview started: continue it, or "I'm done";
 * - else: the two ways on from the letter.
 */
export function cohortStep(me, pendingCode = null) {
  if (!me) return STEP.LOADING;
  const inv = me.invitation;
  const founder = Array.isArray(me.owner_of) && me.owner_of.length > 0;
  if (pendingCode && !isLiveInvitation(inv)) return STEP.CLAIM;
  if (!inv) return founder ? STEP.GROUP : STEP.NONE;
  if (!isLiveInvitation(inv)) {
    if (founder) return STEP.GROUP;
    return inv.state === 'declined' ? STEP.DECLINED : STEP.CLOSED;
  }
  if (inv.admitted_at) return STEP.GROUP;
  if (inv.cohort && inv.cohort.offers_group === false) return STEP.REFLECT;
  const report = inv.report || {};
  if (report.shared_with_founder || report.skipped_at || inv.call_done_at) return STEP.CALL;
  if (report.node_id || report.task_status || report.sent_at) return STEP.REPORT;
  if (inv.interview && inv.interview.node_id) return STEP.INTERVIEW;
  return STEP.START;
}

// The letter page of an invitation (the person's own, for its code).
export function letterPath(code) {
  return `/invitation/${encodeURIComponent(code)}`;
}

// The steps in the order the person goes through them, for the short
// list at the top of /cohort (claiming and the end states are not shown).
export const STEP_ORDER = [
  { step: STEP.START, label: 'The interview' },
  { step: STEP.REPORT, label: 'The report' },
  { step: STEP.CALL, label: 'A call' },
  { step: STEP.GROUP, label: 'The group' },
];

export function stepIndex(step) {
  if (step === STEP.INTERVIEW) return 0;
  return STEP_ORDER.findIndex((s) => s.step === step);
}

// ── Sent to /cohort once per session ────────────────────────────────────

const SENT_KEY = 'loore:cohortShown';

// Where a sign-in lands when it names no page: Home, and /dashboard (the
// server's default after a sign-in, which goes on to /profile).
export const SIGN_IN_LANDINGS = new Set(['/', '/dashboard']);

// An invited person or a member whose report step is not finished.
export function reportStepOpen(user) {
  const c = user && user.cohort;
  return !!c && (c.role === 'invited' || c.role === 'member') && !c.report_step_done;
}

export function cohortShownThisSession() {
  try {
    return window.sessionStorage.getItem(SENT_KEY) === '1';
  } catch (e) {
    return true; // no storage: never send anyone anywhere
  }
}

export function markCohortShown() {
  try {
    window.sessionStorage.setItem(SENT_KEY, '1');
  } catch (e) {
    // Ignore — storage unavailable.
  }
}

/**
 * Whether the page this load arrived on (`firstPath`) should give way to
 * /cohort: a landing of a sign-in, a person with an unfinished report step
 * (or a kept invitation code), and not done yet in this session.
 */
export function shouldShowCohort(user, firstPath, { shown, pendingCode } = {}) {
  if (!user || !user.approved || shown) return false;
  if (!SIGN_IN_LANDINGS.has(firstPath)) return false;
  return reportStepOpen(user) || (!!pendingCode && 'cohort' in user);
}

// ── Times ───────────────────────────────────────────────────────────────

function viewerTimeZone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || null;
  } catch (e) {
    return null;
  }
}

/**
 * The call's time in the viewer's own time zone:
 * "Thursday 3 December at 19:00 (your time, Europe/Prague)". The year is
 * added when it is not this year's.
 */
export function callTimeText(iso, { now = new Date(), timeZone } = {}) {
  if (!iso) return '';
  const d = parseTimestamp(iso);
  if (isNaN(d.getTime())) return '';
  const zone = timeZone || viewerTimeZone() || undefined;
  const opts = zone ? { timeZone: zone } : {};
  // Each part on its own: browsers join them differently once a year is in.
  const part = (date, o) => date.toLocaleDateString('en-GB', { ...opts, ...o });
  const year = part(d, { year: 'numeric' });
  const date = [
    part(d, { weekday: 'long' }), part(d, { day: 'numeric' }), part(d, { month: 'long' }),
    ...(year !== part(now, { year: 'numeric' }) ? [year] : []),
  ].join(' ');
  const time = d.toLocaleTimeString('en-GB', {
    ...opts, hour: '2-digit', minute: '2-digit', hour12: false,
  });
  const where = zone ? `your time, ${zone.replace(/_/g, ' ')}` : 'your time';
  return `${date} at ${time} (${where})`;
}

// "today", "yesterday" or "on 28 November" (with the year when it is not
// this year's), for "You started the interview …" and "Set … on …".
export function onDayText(iso, now = new Date()) {
  if (!iso) return '';
  const d = parseTimestamp(iso);
  if (isNaN(d.getTime())) return '';
  if (d.toDateString() === now.toDateString()) return 'today';
  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  if (d.toDateString() === yesterday.toDateString()) return 'yesterday';
  return `on ${d.toLocaleDateString('en-GB', {
    day: 'numeric', month: 'long',
    ...(d.getFullYear() !== now.getFullYear() ? { year: 'numeric' } : {}),
  })}`;
}

// "28 November 2026" for a day ("YYYY-MM-DD"), read as that calendar day.
export function dayText(day) {
  if (!day || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return '';
  const [y, m, d] = day.split('-').map(Number);
  const date = new Date(Date.UTC(y, m - 1, d));
  return date.toLocaleDateString('en-GB', {
    day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC',
  });
}

// A <input type="datetime-local"> value ("2026-12-03T19:00") for an ISO
// time, in the viewer's time zone; and back to ISO (UTC, with a Z).
export function toLocalInput(iso) {
  if (!iso) return '';
  const d = parseTimestamp(iso);
  if (isNaN(d.getTime())) return '';
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
    + `T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function fromLocalInput(value) {
  if (!value) return null;
  const d = new Date(value);
  return isNaN(d.getTime()) ? null : d.toISOString();
}

// The error sentence of a refused request, as the server wrote it.
export function errorSentence(err, fallback = 'That did not work. Try again.') {
  const data = err && err.response && err.response.data;
  if (data && typeof data.error === 'string' && data.error
      && !['no_subscription', 'subscription_required',
        'monthly_spend_limit_reached'].includes(data.error)) {
    return data.error;
  }
  if (data && typeof data.message === 'string' && data.message) return data.message;
  return fallback;
}

// ── The letter, written out the first time (round 3) ────────────────────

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

export function prefersReducedMotion() {
  try {
    return !!(window.matchMedia
      && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  } catch (e) {
    return false;
  }
}

// ── Redaction offsets ───────────────────────────────────────────────────

/**
 * The server counts the draft's characters as code points; the browser's
 * selections count UTF-16 units. `toCp[i]` is the code point offset of
 * UTF-16 offset `i` (inside a surrogate pair: the character's end), and
 * `toU16[k]` the UTF-16 offset of code point `k`.
 */
export function offsetMaps(text) {
  const toCp = new Array(text.length + 1);
  const toU16 = [];
  let cp = 0;
  let i = 0;
  while (i < text.length) {
    const code = text.charCodeAt(i);
    const pair = code >= 0xd800 && code <= 0xdbff && i + 1 < text.length
      && text.charCodeAt(i + 1) >= 0xdc00 && text.charCodeAt(i + 1) <= 0xdfff;
    toU16.push(i);
    toCp[i] = cp;
    if (pair) toCp[i + 1] = cp + 1;
    i += pair ? 2 : 1;
    cp += 1;
  }
  toCp[text.length] = cp;
  toU16.push(text.length);
  return { toCp, toU16 };
}
