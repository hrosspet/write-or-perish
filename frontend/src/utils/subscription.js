// Payments (#438), on the web. Everything here is inert unless the server
// has the Beta's rules on (payments on, or the Beta before the payment
// provider is live): the user object then carries `payments_enabled` (the
// name kept for the phone apps: it says the rules apply), `payments_open`
// (a payment can be taken now) and `subscription`, and an account without
// AI replies gets a 402
// `subscription_required` (or, where its writing was saved, a 2xx with
// `subscription_required: true`) instead of a reply.
//
// Like utils/spendCap.js, a session flag lets Voice refuse a recording
// before it starts, and an event ('loore:subscription-required') raises
// SubscriptionBanner, whose link goes to Settings. The iPhone app shows
// the same server message without the link.

import { formatLongDate } from './date';

const EVENT = 'loore:subscription-required';

let _paymentsEnabled = false;
let _required = false;
let _message = null;
// The waiting list's sentence, from the user object (null for everybody
// else): what a refused press says before any answer of the server's has
// said it.
let _waitingMessage = null;

if (typeof window !== 'undefined') {
  window.addEventListener(EVENT, (e) => {
    _required = true;
    if (e && e.detail && e.detail.message) _message = e.detail.message;
  });
}

export const DEFAULT_SUBSCRIPTION_MESSAGE =
  "Loore doesn't reply on an account without a subscription. " +
  'Your writing is saved.';

// Called with the user object on every load (UserContext).
// The server's state replaces what the session learned (a subscription
// that just started clears the flag).
export function rememberSubscription(user) {
  _paymentsEnabled = !!(user && user.payments_enabled);
  const sub = user && user.subscription;
  // A person whose free period has not started (first letters, #849) has
  // the replies of their first reflection; the server keeps them there.
  _required = !!(_paymentsEnabled && sub && sub.ai_replies === false
    && !freePeriodNotStarted(user));
  // An account on the waiting list reads the same sentence at a refused
  // press (Voice's Record, Glean) as on the Account page. Whoever leaves
  // the list doesn't keep it.
  const waiting = (onWaitingList(user) && sub.waiting_list_message) || null;
  if (_waitingMessage && _message === _waitingMessage) _message = null;
  _waitingMessage = waiting;
}

// Payments on and the account was never let in (no subscription yet, or
// its first payment failed): the app shows only the subscribe page. Not a
// person whose free period has not started (#849): their letter and first
// reflection are open, and the dialog starts the rest (App).
export function notLetIn(user) {
  return !!(user && user.approved && user.payments_enabled
    && user.subscription && user.subscription.state === 'none'
    && !freePeriodNotStarted(user));
}

function freePeriodNotStarted(user) {
  return !!(user && user.free_period && user.free_period.state === 'not_started');
}

export function paymentsEnabled() {
  return _paymentsEnabled;
}

// A payment can be taken now (the server's `payments_open`; Peter,
// 2026-12-14: "The free period dialog and the 14 day counter must work for
// Beta independent of Stripe"). False before the payment provider is
// live: the Beta's rules apply, and nothing offers a way to pay (no
// levels, no checkout, no Stripe page). A server that does not send the
// key counts as open, as before it existed.
export function paymentsOpen(user) {
  return !!(user && user.payments_enabled && user.payments_open !== false);
}

// Where a way to pay would be, before the payment provider is live: the
// Account page's subscription section and the public pricing page.
export const SUBSCRIPTIONS_NOT_OPEN_TEXT = 'Subscriptions are not open yet.';

// An alpha account on the Beta's waiting list (A.225; the server's
// utils/alpha_waiting_list): `subscription.waiting_list`, with the text to
// show in `subscription.waiting_list_message`. It comes in by an
// invitation, so nothing offers it a level or a checkout.
export function onWaitingList(user) {
  return !!(user && user.payments_enabled && user.subscription
    && user.subscription.waiting_list);
}

export function isSubscriptionRequired() {
  return _required;
}

export function subscriptionMessage() {
  return _message || _waitingMessage || DEFAULT_SUBSCRIPTION_MESSAGE;
}

// Raise the banner (and set the flag): a refused press, a 402, or a 2xx
// that saved the writing and skipped the reply.
export function notifySubscriptionRequired(message) {
  _required = true;
  if (message) _message = message;
  try {
    window.dispatchEvent(new CustomEvent(EVENT, {
      detail: { message: subscriptionMessage() },
    }));
  } catch (e) {
    // Ignore — CustomEvent unavailable.
  }
}

// For an answer that saved the writing: raise the banner when it says the
// reply was skipped for the subscription.
export function noteSkippedReply(data) {
  if (data && data.subscription_required) {
    notifySubscriptionRequired(data.subscription_message);
  }
}

export function isSubscriptionRequiredError(err) {
  const res = err && err.response;
  return !!res && res.status === 402
    && !!res.data && res.data.error === 'subscription_required';
}

export const SUBSCRIPTION_REQUIRED_EVENT = EVENT;

// Tests only.
export function resetSubscriptionForTests() {
  _paymentsEnabled = false;
  _required = false;
  _message = null;
  _waitingMessage = null;
}

// ── Display ──────────────────────────────────────────────────────────

export const LEVEL_NAMES = {
  standard: 'Standard',
  supporter: 'Supporter',
  discounted: 'Reduced',
};

// What each level is, under its name: Settings' levels. The public
// pricing page's cards say the same, except Supporter's, which says the
// first sentence and lists the rest (utils/pricing, levelCard).
export const LEVEL_NOTES = {
  standard: "Loore with AI replies, Voice mode and your profile kept up to date.",
  supporter: "The same Loore, with the same limits. You support Loore's larger vision and pay for the reduced subscriptions of people who can't afford the Standard price.",
  // Offered without a code only to alpha testers (#438).
  discounted: "The same Loore, at the price for alpha testers.",
};

// True of every level (Peter, 2026-12-16, the exact words): under the
// levels on the subscribe page, web only; the public pricing page has it
// as the first item of Standard's checklist (utils/pricing, MODELS_ITEM).
// No amounts; the phone apps name no price and have no such page.
export const LEVELS_INCLUDE_TEXT = 'Replies come from the strongest models '
  + 'of Anthropic or OpenAI, whichever you choose, with no daily or weekly '
  + 'limit on messages.';

// "Need a lower price? Write to <address> for a code. No proof needed."
// (Settings and the pricing page; the address is SUBSCRIPTION_CONTACT_EMAIL.)
export const LOWER_PRICE_BEFORE = 'Need a lower price? Write to ';
export const LOWER_PRICE_AFTER = ' for a code. No proof needed.';

// What a change of level and a cancellation do (Settings and the pricing
// page).
export const LEVEL_CHANGES_TEXT = 'Moving up is charged for the rest of the '
  + 'month at once; moving down takes effect when the month you paid for '
  + 'ends. A cancelled subscription runs to the end of the period you paid '
  + 'for.';

export function formatPrice(cents, currency = 'usd') {
  const amount = (cents || 0) / 100;
  try {
    return new Intl.NumberFormat(undefined, {
      style: 'currency',
      currency: currency.toUpperCase(),
      minimumFractionDigits: amount % 1 ? 2 : 0,
    }).format(amount);
  } catch (e) {
    return `${amount} ${currency.toUpperCase()}`;
  }
}

// "December 14, 2026": the server's day (UTC), month first in English,
// never in the browser's own form.
export function formatDay(iso) {
  return formatLongDate(iso, { timeZone: 'UTC' }) || null;
}

// One line on the state: what the account has and the next date.
export function subscriptionStatusLine(sub) {
  if (!sub) return null;
  const level = LEVEL_NAMES[sub.level] || null;
  const end = formatDay(sub.current_period_end);
  const trialEnd = formatDay(sub.trial_end);
  switch (sub.status) {
    case 'trialing':
      // An alpha tester who subscribed during the free month: the trial is
      // the rest of that month.
      if (sub.alpha_tester) {
        if (sub.cancel_at_period_end) {
          return `${level}, cancelled. Your free month runs until ${trialEnd || end}; you won't be charged.`;
        }
        return `${level}. Your free month runs until ${trialEnd || end}; the first payment is on that day.`;
      }
      if (sub.cancel_at_period_end) {
        return `${level} trial, cancelled. It ends on ${trialEnd || end}; you won't be charged.`;
      }
      return `${level} trial until ${trialEnd || end}. The first payment is on that day.`;
    case 'active':
      if (sub.cancel_at_period_end) {
        return `${level}, cancelled. It ends on ${end}.`;
      }
      return `${level}. Next payment on ${end}.`;
    case 'past_due':
      if (sub.state === 'none') {
        // The first payment failed: the account was never let in.
        return `${level}. The first payment didn't go through, so Loore stays closed until it does. Update your card to continue.`;
      }
      return `${level}. The last payment didn't go through, so AI replies, Voice mode and profile updates are paused until it does. Update your card to continue.`;
    case 'ended':
      // Ended before a first payment: the subscribe page says the account
      // has no active subscription; nothing about writing that stays.
      if (sub.state === 'none') return null;
      return 'Your subscription has ended. Your writing, reading and export stay; AI replies, Voice mode and profile updates are paused.';
    default:
      return null;
  }
}

// ── The alpha free month (#438) ──────────────────────────────────────
// Alpha testers have a free month from the Beta release date, the same
// dates for everyone (`sub.free_month_start`, `sub.free_month_until`), then
// the discounted price without a code. Before it (`free_month_upcoming`)
// nothing changes for them; `free_month_active` while it runs.

// Days before the end of the free month when the web says it ends soon.
export const FREE_MONTH_NOTICE_DAYS = 7;

// The month ended before the payment provider is live
// (`free_month_kept_open`, A.225): the account stays open until
// subscriptions open, as an invited person's free days do.
export const FREE_MONTH_KEPT_OPEN_TEXT = 'Your free month as an alpha tester '
  + 'has ended. Subscriptions are not open yet, so Loore stays open for you '
  + 'until they are.';

// The free month's line in Settings, for a tester without a live
// subscription. `price` is the discounted level's, formatted.
export function freeMonthLine(sub, price) {
  if (!sub || !sub.alpha_tester) return null;
  if (sub.free_month_kept_open) return FREE_MONTH_KEPT_OPEN_TEXT;
  const until = formatDay(sub.free_month_until);
  if (sub.free_month_upcoming) {
    const after = price ? ` After it, Loore is ${price} a month for you, plus tax where it applies.` : '';
    return `Your free month as an alpha tester runs from ${formatDay(sub.free_month_start)} to ${until}. Until it starts, nothing changes.${after}`;
  }
  if (sub.free_month_active) {
    const after = price ? ` After it, Loore is ${price} a month for you, plus tax where it applies.` : '';
    return `Your free month as an alpha tester runs until ${until}.${after}`;
  }
  return 'Your free month has ended. Your writing, reading and export stay; AI replies, Voice mode and profile updates are paused.';
}

// Whether the web should say that the free month ends soon: a tester
// without a live subscription in the month's last FREE_MONTH_NOTICE_DAYS.
export function freeMonthEndsSoon(sub, now = Date.now()) {
  if (!sub || !sub.alpha_tester || !sub.free_month_active) return false;
  if (sub.free_month_kept_open) return false;
  if (['trialing', 'active', 'past_due'].includes(sub.status)) return false;
  const end = sub.free_month_until ? new Date(sub.free_month_until).getTime() : NaN;
  if (Number.isNaN(end)) return false;
  return end - now <= FREE_MONTH_NOTICE_DAYS * 86400000;
}
