// The public pricing page (/pricing, pages/PricingPage; Peter, 2026-12-11:
// "only the public pricing page is needed and the link on the dialog").
// The numbers come from the server's settings through GET /api/pricing
// (backend/routes/pricing.py), the same answer for everyone: { currency,
// levels: [{level, amount_cents}], free_days, contact_email, letters,
// uninvited_without_card }; the last two say which kinds of free days this
// server gives, so the page says only what is true here. The route
// answers 404 while payments are off, and the page then goes where an
// unknown address goes. Neither phone app has this page or a link to it.
import api from '../api';
import { freePeriodOf } from './freePeriod';

export const PRICING_PATH = '/pricing';

export function fetchPricing() {
  return api.get('/pricing');
}

// The answer, checked: null when it is not one the page can show.
export function readPricing(data) {
  if (!data || !Array.isArray(data.levels)) return null;
  const levels = data.levels.filter((l) => l && typeof l.level === 'string'
    && Number(l.amount_cents) > 0);
  if (!levels.length) return null;
  return {
    currency: typeof data.currency === 'string' && data.currency ? data.currency : 'usd',
    levels,
    freeDays: Number(data.free_days) > 0 ? Number(data.free_days) : 0,
    contact: typeof data.contact_email === 'string' && data.contact_email
      ? data.contact_email : null,
    // Letters (COHORT_V1): an invited person's free days need no card.
    letters: data.letters === true,
    // A new account without a letter needs no card either (the uninvited
    // sign-up's free period; false until it is built and switched on).
    uninvitedWithoutCard: data.uninvited_without_card === true,
  };
}

// Signed in with free days of one's own (first letters, #849), not yet
// started or running: their length, as the dialog that starts them says.
// 0 otherwise.
export function ownFreeDays(user) {
  const fp = freePeriodOf(user);
  if (!fp || !(fp.state === 'not_started' || fp.state === 'running')) return 0;
  return Number(fp.days) > 0 ? Number(fp.days) : 0;
}

// ── The page's words ────────────────────────────────────────────────────
export const PAGE_TITLE = 'Pricing';

// After a level's amount, as Settings says it.
export const PRICE_AFTER = ' a month, plus tax where it applies.';

// Under the levels (the first-visit stories, 2026-12-14; public wording,
// live only on Peter's word): that a limit exists, without amounts. Only
// new AI requests pause at the limit, not Loore (Peter, 2026-12-14). When
// the limit resets differs (the calendar month, or a subscriber's paid
// period), so the sentence names no moment; the limit's own message names
// the date (utils/spendCap, the server's spend_cap_message).
export const MONTHLY_LIMIT_TEXT = 'Each level has a monthly limit on AI use, '
  + 'set well above everyday use. If you reach it, new AI requests pause '
  + 'until the limit resets, and Loore tells you the date.';

export const FREE_DAYS_HEADING = 'Free days';
export const PAYING_HEADING = 'Paying and cancelling';

export function ownFreeDaysText(days) {
  return `Your ${days} free days need no card.`;
}

// True for every kind of free days: one free run per account, and a card
// that started a trial on another account starts none here
// (stripe_billing.settle_subscription).
export function freeDaysText(days) {
  return `The first ${days} days are free, once per account; with a card, `
    + 'also once per card.';
}

// With letters on this server.
export const LETTER_FREE_DAYS_TEXT = 'If you were invited with a letter, '
  + 'your free days need no card and start when you choose.';

// With the uninvited sign-up's free period on: a new account, invited or
// not. Older accounts keep the card trial, so it says "a new account".
export const NEW_ACCOUNT_FREE_DAYS_TEXT = "A new account's free days need "
  + 'no card and start when you choose.';

// The free period's promise, as the dialog and the Account page put it.
export const BEFORE_THEY_END_TEXT = 'Before they end, Loore tells you; when '
  + 'they end, it offers a subscription. Nothing is charged unless you choose it then.';

// The card trial: after the letters' sentence, or alone without letters.
export const CARD_FREE_DAYS_TEXT = 'Without a letter, the free days start '
  + 'with a subscription: your card is charged when they end, unless you '
  + 'cancel before.';
export const CARD_ONLY_FREE_DAYS_TEXT = 'They start with a subscription: '
  + 'your card is charged when they end, unless you cancel before.';

// The free days' sentences for someone without free days of their own,
// from what this server gives: [[sentence, ...], ...], one list a
// paragraph.
export function freeDaysParagraphs(pricing) {
  const out = [[freeDaysText(pricing.freeDays)]];
  if (pricing.uninvitedWithoutCard) {
    out.push([NEW_ACCOUNT_FREE_DAYS_TEXT, BEFORE_THEY_END_TEXT]);
  } else if (pricing.letters) {
    out.push([LETTER_FREE_DAYS_TEXT, BEFORE_THEY_END_TEXT]);
    out.push([CARD_FREE_DAYS_TEXT]);
  } else {
    out.push([CARD_ONLY_FREE_DAYS_TEXT]);
  }
  return out;
}

export const PAYING_TEXT = 'A subscription is paid monthly and renews '
  + 'until you cancel it.';

export const STRIPE_PAGE_TEXT = "Your Account page opens Stripe's page, "
  + 'where you can switch between Standard and Supporter, change your card, '
  + 'see invoices or cancel.';

export const LOAD_FAILED = "Couldn't load the prices. Please try again later.";
