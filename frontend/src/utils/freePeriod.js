// The free period that starts per person, in a dialog (first letters,
// #849; the server's backend/utils/free_period.py). The current user's
// `free_period`: null, or { state: 'not_started' | 'running' | 'ended',
// days, started_at, ends_at, ending_soon, kept_open, price: {cents,
// currency} | null, paths?: {letter, reflection} } (paths only before the
// start). The key is there only while COHORT_V1 is on, and the value only
// while the Beta's rules apply (payments on, or before the payment
// provider is live), for an account without access of its own.
// `kept_open`: the period ended while no payment can be taken, so the
// account stays open until subscriptions open.
import api from '../api';
import { formatPrice } from './subscription';
import { formatMonthDay } from './date';
import { prefillAsks, prefillChecking, waitsForStartingPoint } from './tweetSeed';

// The window event api.js raises on a 402 `free_period_not_started`: the
// backstop that opens the dialog wherever a call outside the letter and
// the first reflection was refused. `detail.reason` is
// 'first_reflection_limit' for a write after the reflection's limit.
export const FREE_PERIOD_EVENT = 'loore:free-period-not-started';
export const FREE_PERIOD_CODE = 'free_period_not_started';
export const LIMIT_REASON = 'first_reflection_limit';

export function freePeriodOf(user) {
  return (user && user.free_period) || null;
}

export function freePeriodNotStarted(user) {
  const fp = freePeriodOf(user);
  return !!(fp && fp.state === 'not_started');
}

export function freePeriodRunning(user) {
  const fp = freePeriodOf(user);
  return !!(fp && fp.state === 'running');
}

export function freePeriodEnded(user) {
  const fp = freePeriodOf(user);
  return !!(fp && fp.state === 'ended');
}

// Before the payment provider is live (the server's FREE_PERIODS_ENABLED
// with payments off): a period that ended keeps the account open until
// subscriptions open, and the person is told so.
export function freePeriodKeptOpen(user) {
  const fp = freePeriodOf(user);
  return !!(fp && fp.state === 'ended' && fp.kept_open);
}

// A person who signed up uninvited (Peter, 2026-12-11; the server's
// backend/utils/signup_reflection.py): no letter and no first reflection
// before the start ("the decision to start free period right after they
// sign up"); once the period runs, the question Loore prepares for
// everyone, which the server sends (`question: {text, audio, pending}`).
export function isUninvited(fp) {
  return !!(fp && fp.source === 'signup');
}

// The step between the start and Home: whether to fill the account from the
// person's tweets, and the wait after a Yes (FirstReflectionPage).
export const QUESTION_PATH = '/first-reflection';

// The router's state of the Home an uninvited person lands on after the
// start: no notice opens over it (EmptyAccountNotice).
export const AFTER_START = { afterStart: true };

// The uninvited person's question is still to be asked: their period
// runs, no thread was made for it, and the account allows AI (the server's
// `question.pending`).
export function questionPending(fp) {
  return !!(isUninvited(fp) && fp.state === 'running'
    && fp.question && fp.question.pending);
}

// Something comes before Home (A.202): Loore is looking for the person's
// tweets, asks about them, or brings them in. Not once they have written
// something: a later Yes on the Account page holds nobody up.
export function stepBeforeHome(user) {
  return questionPending(freePeriodOf(user)) && user.has_own_entries !== true
    && (waitsForStartingPoint(user.starting_point) || prefillAsks(user)
      || prefillChecking(user));
}

// While that step waits, every page but its own and the account's and about
// pages (OPEN_PAGES) shows it first.
export function stepFirst(user, pathname) {
  if (!pathname || pathname === QUESTION_PATH || !stepBeforeHome(user)) return false;
  return !OPEN_PAGES.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

// Pages a person before the start opens without the dialog: the account's
// own (Account: the free period's line, the data download, deleting it;
// the deletion and restore steps), the public about pages, and the
// sign-in steps. A thread (/node/<id>) and Voice on a thread are the
// server's to decide: the first reflection opens, anything else answers
// `free_period_not_started`, which opens the dialog (the backstop).
const OPEN_PAGES = [
  '/account', '/confirm-account-deletion', '/account-deleted',
  '/account-restore', '/prepared-account', '/switch-account',
  '/beta-thank-you', '/alpha-thank-you', '/confirm-email',
  '/vision', '/why-loore', '/how-to', '/landing', '/login',
];

export function opensBeforeStart(pathname, search = '') {
  if (!pathname) return true;
  if (pathname.startsWith('/invitation/')) return true;
  // Somebody wrote to them: a public page (docs/INTRODUCTIONS.md).
  if (pathname.startsWith('/introduction/')) return true;
  if (/^\/node\/\d+\/?$/.test(pathname)) return true;
  if (pathname === '/voice' || pathname === '/voice/') {
    // Voice on a thread (the first reflection's, the server decides); a
    // fresh Voice session would start a new thread, which is outside.
    const params = new URLSearchParams(search || '');
    return !!(params.get('parent') || params.get('resume'));
  }
  return OPEN_PAGES.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

// The period's last day as the dialog shows it ("December 24", month
// first as every date in words on the web): today, in the person's own
// time, plus the days. With *iso*, that moment's day.
export function endDayText(days, now = new Date()) {
  const end = new Date(now.getTime());
  end.setDate(end.getDate() + (Number(days) || 0));
  return dayMonth(end);
}

export function dayMonth(date) {
  return formatMonthDay(date) || date.toDateString();
}

// The end of a period that runs or ran, in the person's own time.
export function endsOnText(fp) {
  if (!fp || !fp.ends_at) return null;
  const at = new Date(fp.ends_at);
  if (Number.isNaN(at.getTime())) return null;
  return dayMonth(at);
}

// Where "Not now" leads: the place in the first reflection the person last
// was (the caller's), else the first reflection's thread, else the letter.
export function notNowPath(fp, lastOpen, cohort) {
  if (lastOpen) return lastOpen;
  const paths = (fp && fp.paths) || {};
  if (paths.reflection) return paths.reflection;
  if (paths.letter) return paths.letter;
  if (cohort && cohort.code) return `/invitation/${cohort.code}`;
  return '/account';
}

// ── The dialog's words (Peter's design, 2026-12-10) ─────────────────────
export function dialogTitle(days) {
  return `Start your ${days} free days`;
}

// "You can read" (the first-visit stories, 2026-12-14): after the free
// days end, the first reflection is open for reading, not for writing.
export const DIALOG_INTRO = 'You can read your letter and your first '
  + 'reflection either way. The rest of Loore opens when you start your '
  + 'free period: ';
// An uninvited person has no letter and no first reflection before the
// start.
export const DIALOG_INTRO_UNINVITED = 'Your account is ready. Loore opens '
  + 'when you start your free period: ';

export function dialogIntro(fp) {
  return isUninvited(fp) ? DIALOG_INTRO_UNINVITED : DIALOG_INTRO;
}

export function dialogIntroStrong(days) {
  return `${days} days of everything, with no card.`;
}

// O1 (open): with the price (Standard's, from the server's config) or
// without it.
export function priceWords(price) {
  if (!price || !price.cents) return null;
  return formatPrice(price.cents, price.currency || 'usd');
}

export const PRICE_BEFORE = 'Before the days end, Loore tells you. When '
  + 'they end, it offers a subscription, ';
export const PRICE_AFTER = ' plus tax where it applies. Nothing is charged '
  + 'unless you choose it then.';
export const NO_PRICE_TEXT = 'Loore is a paid product. Before the days end, '
  + 'it tells you; when they end, it offers a subscription. Nothing is '
  + 'charged unless you choose it then.';
// After either sentence, the web dialog's link to the public prices
// (/pricing, in a new tab).
export const PRICING_LINK_LABEL = 'See pricing';
export const PRICING_LINK_NEW_TAB = 'See pricing (opens in a new tab)';

export function startLabel(days) {
  return `Start the ${days} days`;
}

export const NOT_NOW_LABEL = 'Not now';
export const NOT_NOW_NOTE = '"Not now" takes you back to your first '
  + 'reflection. Loore asks again the next time you open another part.';
// Before the reflection was opened from the letter, "Not now" leads to the
// letter (#849, the brief), so the note says so.
export const NOT_NOW_NOTE_LETTER = '"Not now" takes you back to your letter. '
  + 'Loore asks again the next time you open another part.';
// Opened by the first reflection's own page (its limit, the Beta walk of
// 2026-12-12): "Not now" leaves the person where they are.
export const NOT_NOW_NOTE_HERE = '"Not now" keeps you here. Loore asks '
  + 'again the next time you open another part.';
// With no letter to go back to (an account with no letter's link, and an
// uninvited person, who has no letter and no first reflection before the
// start): "Not now" leads to Account.
export const NOT_NOW_NOTE_ACCOUNT = '"Not now" takes you to your Account '
  + 'page. Loore asks again the next time you open another part.';

// The dialog's note for where "Not now" leads from where it was opened
// (useFreePeriodGate): null, the person stays; the letter; a page of the
// first reflection (its thread, Voice on it); else Account.
export function notNowNote(target) {
  if (!target) return NOT_NOW_NOTE_HERE;
  if (target.startsWith('/invitation/')) return NOT_NOW_NOTE_LETTER;
  if (/^\/(node\/\d+|voice)/.test(target)) return NOT_NOW_NOTE;
  return NOT_NOW_NOTE_ACCOUNT;
}
export const START_FAILED = "Couldn't start your free period. Please try again.";

// The Account page's subscription section and the subscribe page, for the
// free days (#849; no card before or during them, D5). While they run the
// section offers nothing to choose (the account counts as a plan set by
// hand, and Checkout refuses it): the subscription is offered when they
// end (D5: "when it ends the person is told and offered the
// subscription"), so the sentence says when, also under the notice's
// "Subscription" link in their last days.
export function freePeriodRunningText(fp) {
  const day = endsOnText(fp);
  return `Your free period runs until ${day || 'its last day'}. When it `
    + 'ends, Loore offers a subscription. Nothing is charged unless you '
    + 'choose it then.';
}

// Before the payment provider is live: the first sentence of the running
// text, then SUBSCRIPTIONS_NOT_OPEN_TEXT (utils/subscription) instead of
// the offer at the end.
export function freePeriodRunsUntilText(fp) {
  const day = endsOnText(fp);
  return `Your free period runs until ${day || 'its last day'}.`;
}

// The notice under the bar while no payment can be taken (Peter's
// wording, 2026-12-14): in the last three days, and after the end.
export function endingNotOpenText(fp) {
  const day = endsOnText(fp);
  return `Your free days end ${day ? `on ${day}` : 'soon'}. Subscriptions `
    + 'are not open yet, so Loore stays open for you after that until they '
    + 'are.';
}

export const KEPT_OPEN_TEXT = 'Your free days have ended. Subscriptions are '
  + 'not open yet, so Loore stays open for you until they are. We will tell '
  + 'you before anything changes.';

export function freePeriodEndedText(fp) {
  const day = endsOnText(fp);
  const days = (fp && fp.days) || 14;
  return `Your ${days} free days ended${day ? ` on ${day}` : ''}, so the `
    + 'first payment is due at checkout.';
}

export const ENDED_TITLE = 'Your free days have ended';
const ENDED_OPENS = 'Loore opens again as soon as a subscription starts.';
export const ENDED_LINE = `${ENDED_OPENS} What you wrote is kept, and you `
  + 'can download it below.';
// After the end, the first reflection stays readable (the dialog: "You can
// read your letter and your first reflection either way"); where the reply
// form was, the subscribe page's own words and the way to it.
export const ENDED_REFLECTION_LINE = `${ENDED_TITLE}. ${ENDED_OPENS}`;
export const ENDED_REFLECTION_BUTTON = 'Subscribe';

// The Account page before the start (#849): a line with a button that
// starts the free days.
export function notStartedAccountText(fp) {
  const days = (fp && fp.days) || 14;
  if (isUninvited(fp)) {
    return `Your ${days} free days have not started. Loore opens when you `
      + 'start them.';
  }
  return `Your ${days} free days have not started. Your letter and your `
    + 'first reflection are open; the rest of Loore opens when you start '
    + 'them.';
}

// Under that button: what the dialog says about the end and the money.
export function accountStartNote(fp) {
  return `Started today, they end on ${endDayText((fp && fp.days) || 14)}. `
    + 'Nothing is charged unless you choose it then.';
}

// The thread that asks an uninvited person their first question, made or
// opened again (hooks/useFirstQuestion).
export const OPEN_FAILED = "Couldn't open your first reflection. Please try again.";

export function openFirstReflection(mode) {
  return api.post('/free-period/reflection', { mode });
}

// After the first reflection's limit (D4): where the reply or the record
// button was.
export const LIMIT_LINE = 'Your first reflection is complete for now. The '
  + 'rest of it, and of Loore, opens when you start your free period.';
export const LIMIT_BUTTON = 'Start your free period';

export function startFreePeriod() {
  return api.post('/free-period/start', {});
}

export function fetchFreePeriod() {
  return api.get('/free-period');
}

// Open the dialog from anywhere (a page's own button).
export function askToStart(reason = null) {
  try {
    window.dispatchEvent(new CustomEvent(FREE_PERIOD_EVENT, {
      detail: { reason, message: null },
    }));
  } catch (e) {
    // CustomEvent unavailable: nothing opens.
  }
}
