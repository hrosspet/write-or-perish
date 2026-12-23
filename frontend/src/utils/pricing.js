// The public pricing page (/pricing, pages/PricingPage; Peter, 2026-12-11:
// "only the public pricing page is needed and the link on the dialog").
// The numbers come from the server's settings through GET /api/pricing
// (backend/routes/pricing.py), the same answer for everyone: { currency,
// levels: [{level, amount_cents}], free_days, contact_email, letters,
// open_sign_up, payments_open }; letters and open_sign_up say how people
// get their free days on this server, so the page says only what is true
// here; payments_open, whether a payment can be taken now (false before
// the payment provider is live: the page then says that subscriptions are
// not open yet instead of where to pay). The route answers 404 while the
// Beta's rules are off, and the page then goes where an unknown address
// goes. Neither phone app has this page or a link to it.
import api from '../api';
import { freePeriodOf } from './freePeriod';
import { LEVEL_NOTES, SUBSCRIPTIONS_NOT_OPEN_TEXT, formatPrice } from './subscription';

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
    // The reduced level's monthly amount (a code opens it); null from an
    // older server, and the card then shows no amount.
    reducedAmountCents: Number(data.reduced_amount_cents) > 0
      ? Number(data.reduced_amount_cents) : null,
    freeDays: Number(data.free_days) > 0 ? Number(data.free_days) : 0,
    contact: typeof data.contact_email === 'string' && data.contact_email
      ? data.contact_email : null,
    // Letters (COHORT_V1): the free period, with no card, for an invited
    // person and, once let in, for a person without a letter.
    letters: data.letters === true,
    // A person without a letter is let in at sign-up (the server's
    // UNINVITED_FREE_PERIOD); false: they join the waiting list first.
    openSignUp: data.open_sign_up === true,
    // A payment can be taken now; an answer without the key (an older
    // server) counts as open.
    paymentsOpen: data.payments_open !== false,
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

// A level's card (Peter, 2026-12-18: the levels side by side, "that's how
// it's usually done"): the amount, then this; the tax note under it.
export const PRICE_PER_MONTH = ' / month';
export const TAX_NOTE = 'plus tax where it applies';

// Under the levels (the first-visit stories, 2026-12-14; public wording,
// live only on Peter's word): that a limit exists, without amounts. Only
// new AI requests pause at the limit, not Loore (Peter, 2026-12-14). When
// the limit resets differs (the calendar month, or a subscriber's paid
// period), so the sentence names no moment; the limit's own message names
// the date (utils/spendCap, the server's spend_cap_message).
export const MONTHLY_LIMIT_TEXT = 'Each level has a monthly limit on AI use, '
  + 'set well above everyday use. If you reach it, new AI requests pause '
  + 'until the limit resets, and Loore tells you the date.';

// What every level includes (Peter, 2026-12-16, the exact items): since
// 2026-12-18 Standard's checklist on its card, on this page only. No
// amounts; the phone apps and the subscribe page do not have it.
export const EVERY_LEVEL_ITEMS = [
  'Voice mode and Text mode: speak or write, and Loore replies',
  'A profile of you, your intentions and your to-dos, kept up to date from what you say, for you to read and correct',
  "Glean: from the day's tweets, news and world risks, the few items you actually care about",
  'Your past brought in: notes, tweets, earlier AI conversations, PDFs',
  // Peter, 2026-12-18: say why saving helps. As built, a saved reference
  // reaches Loore's replies while External references is on: the model
  // searches the saved references and reads one's text (read_full).
  "References: save a page, post or PDF by someone else, and Loore's replies can draw on it",
  'iPhone and Android apps, in testing now',
  'Your writing is yours: export or delete it at any time',
];

// LEVELS_INCLUDE_TEXT (utils/subscription, the subscribe page's sentence)
// as one checklist item: the first of Standard's.
export const MODELS_ITEM = 'Replies from the strongest models of Anthropic '
  + 'or OpenAI, whichever you choose, with no daily or weekly limit on messages';

export const STANDARD_ITEMS = [MODELS_ITEM, ...EVERY_LEVEL_ITEMS];

// The line under a level's name on its card: LEVEL_NOTES (what Settings
// says), except Supporter's, whose card says only its first sentence; what
// Supporter adds is its own checklist.
const CARD_LINES = {
  supporter: 'The same Loore, with the same limits.',
};

// The Reduced card, the first of the cards and a paler one (Peter,
// 2026-12-21: "I'd like to add Reduced as the first of all of them, but it
// should be more pale than the other cards"). It has the other cards'
// structure: its amount comes from the server's `reduced_amount_cents`
// (Peter, 2026-12-21, reversing 2026-11-12); there is no checkout button,
// the price is opened by a code. "write to us" is a link to the server's
// contact address. One sentence per item.
export const REDUCED_NAME = 'Reduced';
export const REDUCED_LINE = 'The same Loore as Standard, with the same limits.';
export const REDUCED_LINK = 'write to us';
export const REDUCED_ITEMS = [
  'Loore exists to help people find and realise their own potential, and that should not depend on what you can afford',
  { before: 'If the Standard price is too much for you, ', link: REDUCED_LINK,
    after: ' for a code', mail: true },
  'No proof needed',
];

// Amounts on this page without "US" before the dollar sign (Peter,
// 2026-12-21: "drop the US in all cards' prices"); other pages keep
// formatPrice's output.
export function formatCardPrice(cents, currency = 'usd') {
  const amount = (cents || 0) / 100;
  try {
    return new Intl.NumberFormat(undefined, {
      style: 'currency',
      currency: currency.toUpperCase(),
      currencyDisplay: 'narrowSymbol',
      minimumFractionDigits: amount % 1 ? 2 : 0,
    }).format(amount);
  } catch (e) {
    return formatPrice(cents, currency);
  }
}

// Under the cards, small (Peter, 2026-12-21). Its second sentence is a
// promise to subscribers.
export const PRICES_MAY_CHANGE_TEXT = 'Prices may change. If you subscribe, '
  + 'the price you pay changes only after we have told you by email.';

export const EVERYTHING_IN_STANDARD_AND = 'Everything in Standard, and:';
export const EVERYTHING_IN_STANDARD = 'Everything in Standard';

// Step 04 of the vision page, "Find your people." (Peter, 2026-12-18);
// the id is VisionPage's FIND_YOUR_PEOPLE_ID.
export const VISION_PATH = '/vision#find-your-people';

// What Supporter adds (Peter, 2026-12-18, the exact items). An item is
// plain text; { before, link, after } with `link` a link to VISION_PATH;
// or { text, note }: words that open a card with `note` in it, as the
// notes on the invitation letter do (components/cohort/LinkPreviews).
export const SUPPORTER_ITEMS = [
  { before: "You make Loore's ", link: 'larger vision', after: ' more likely' },
  "You support the reduced subscriptions of people who can't afford the Standard price",
];

export function itemText(item) {
  if (typeof item === 'string') return item;
  if (item.text !== undefined) return item.text;
  return `${item.before}${item.link}${item.after}`;
}

// A level's card, apart from its name and amount: { line, lead, items }.
// Standard lists what every level includes, after `first` when there is
// one (freeDaysItem); Supporter, "Everything in Standard, and:" with its
// own items; any other level (none is served today) its LEVEL_NOTES line
// and "Everything in Standard", no items.
export function levelCard(level, first = null) {
  const line = CARD_LINES[level] || LEVEL_NOTES[level] || null;
  if (level === 'standard') {
    return { line, lead: null, items: first ? [first, ...STANDARD_ITEMS] : STANDARD_ITEMS };
  }
  if (level === 'supporter') {
    return { line, lead: EVERYTHING_IN_STANDARD_AND, items: SUPPORTER_ITEMS };
  }
  return { line, lead: EVERYTHING_IN_STANDARD, items: [] };
}

export const PAYING_HEADING = 'Paying and cancelling';

export function ownFreeDaysText(days) {
  return `Your ${days} free days need no card.`;
}

// One free run per account. No card trial any more (Peter, 2026-12-14:
// "we decided against card before the free period"), so nothing is said
// of cards here.
export function freeDaysText(days) {
  return `The first ${days} days are free, once per account.`;
}

// With letters on this server. A public page names no letter (Peter,
// 2026-12-14: "we don't mention the letter anywhere publicly on Loore…
// Say instead Without invitation"): it says invitation.
export const LETTER_FREE_DAYS_TEXT = 'With an invitation, your free days '
  + 'need no card and start when you choose.';

// The free period's promise, as the dialog and the Account page put it.
export const BEFORE_THEY_END_TEXT = 'Before they end, Loore tells you; when '
  + 'they end, it offers a subscription. Nothing is charged unless you choose it then.';

// Without an invitation (Peter's words, 2026-12-14): let in at sign-up
// while the server's UNINVITED_FREE_PERIOD is on, the waiting list first
// while it is off; the same free days, with no card, either way.
export const NO_LETTER_OPEN_TEXT = 'Without an invitation, the same free '
  + 'days start when you sign up, with no card required.';
export const NO_LETTER_WAITING_TEXT = 'Without an invitation, you can join '
  + 'the waiting list. When you are let in, you get the same free days, '
  + 'with no card required.';

// The free days' sentences for someone without free days of their own,
// from what this server gives: [[sentence, ...], ...], one list a
// paragraph. Free days exist only with letters (the server sends
// free_days 0 otherwise, and the page then has no Free days section).
export function freeDaysParagraphs(pricing) {
  const out = [[freeDaysText(pricing.freeDays)]];
  if (pricing.letters) {
    out.push([LETTER_FREE_DAYS_TEXT, BEFORE_THEY_END_TEXT]);
    out.push([pricing.openSignUp ? NO_LETTER_OPEN_TEXT : NO_LETTER_WAITING_TEXT]);
  }
  return out;
}

// A sentence as a checklist item: without its full stop, as the others.
function asItem(sentence) {
  return sentence.replace(/\.$/, '');
}

// The free days as Standard's first item (Peter, 2026-12-18), with the
// rest of what the page said of them in its note: { text, note }, note
// null when there is nothing more to say; null without free days. A
// person with free days of their own: their days, and that Loore tells
// them before the days end. Anyone else: this server's free days, and
// how they are had here (freeDaysParagraphs), the paragraphs apart by an
// empty line (the card keeps line breaks).
export function freeDaysItem(pricing, ownDays) {
  if (ownDays) return { text: asItem(ownFreeDaysText(ownDays)), note: BEFORE_THEY_END_TEXT };
  if (!pricing || !pricing.freeDays) return null;
  const [first, ...rest] = freeDaysParagraphs(pricing);
  const note = rest.map((sentences) => sentences.join(' ')).join('\n\n');
  return { text: asItem(first.join(' ')), note: note || null };
}

export const PAYING_TEXT = 'A subscription is paid monthly and renews '
  + 'until you cancel it.';

export const STRIPE_PAGE_TEXT = "Your Account page opens Stripe's page, "
  + 'where you can switch between Standard and Supporter, change your card, '
  + 'see invoices or cancel.';

// The paying paragraph: where to pay, or, before the payment provider is
// live, that subscriptions are not open yet (no way to pay is named).
export function payingText(pricing) {
  const after = pricing && pricing.paymentsOpen === false
    ? SUBSCRIPTIONS_NOT_OPEN_TEXT : STRIPE_PAGE_TEXT;
  return `${PAYING_TEXT} ${after}`;
}

export const LOAD_FAILED = "Couldn't load the prices. Please try again later.";
