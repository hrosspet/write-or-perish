// The public pricing page (/pricing, pages/PricingPage; Peter, 2026-12-11:
// "only the public pricing page is needed and the link on the dialog").
// The numbers come from the server's settings through GET /api/pricing
// (backend/routes/pricing.py), the same answer for everyone: { currency,
// levels: [{level, amount_cents}], free_days, contact_email }. The route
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

export const FREE_DAYS_HEADING = 'Free days';
export const PAYING_HEADING = 'Paying and cancelling';

export function ownFreeDaysText(days) {
  return `Your ${days} free days need no card.`;
}

export function freeDaysText(days) {
  return `The first ${days} days are free, once per account.`;
}

export const LETTER_FREE_DAYS_TEXT = 'If you were invited with a letter, '
  + 'your free days need no card and start when you choose.';

// The free period's promise, as the dialog and the Account page put it.
export const BEFORE_THEY_END_TEXT = 'Before they end, Loore tells you and '
  + 'offers a subscription. Nothing is charged unless you choose it then.';

export const CARD_FREE_DAYS_TEXT = 'Without a letter, the free days start '
  + 'with a subscription: your card is charged when they end, unless you '
  + 'cancel before.';

export const PAYING_TEXT = 'A subscription is paid monthly and renews '
  + 'until you cancel it.';

export const STRIPE_PAGE_TEXT = "Your Account page opens Stripe's page, "
  + 'where you can switch between Standard and Supporter, change your card, '
  + 'see invoices or cancel.';

export const LOAD_FAILED = "Couldn't load the prices. Please try again later.";
