// Payments on (the first-visit stories, 2026-12-14): the monthly limit's
// banner names the day new AI requests are paused until for this account,
// month first, as the server's own sentence does: the first of next month
// for an account on the calendar month, a later first after a carry, the
// day the next paid period starts for a subscriber. The free alpha's words and the free period's
// sentence are unchanged.
import {
  markSpendBlocked, resetSpendCapForTests, spendCapBannerMessage,
  SPEND_CAP_DEFAULT_MESSAGE,
} from './spendCap';
import { rememberSubscription } from './subscription';

const NOV_20 = new Date(Date.UTC(2026, 10, 20));

afterEach(() => {
  resetSpendCapForTests();
  rememberSubscription(null);
});

const paymentsOn = () => rememberSubscription({
  payments_enabled: true, subscription: { ai_replies: true },
});

test('a subscriber: the day the next paid period starts', () => {
  paymentsOn();
  markSpendBlocked('2026-11-27');
  expect(spendCapBannerMessage(NOV_20)).toBe(
    "You've reached your monthly limit on AI use. New AI requests are paused until November 27, 2026.");
});

test('the calendar month: the first of next month, named', () => {
  paymentsOn();
  markSpendBlocked('2026-12-01');
  expect(spendCapBannerMessage(NOV_20)).toBe(
    "You've reached your monthly limit on AI use. New AI requests are paused until December 1, 2026.");
});

test('a carry: the later first, named', () => {
  paymentsOn();
  markSpendBlocked('2027-01-01');
  expect(spendCapBannerMessage(NOV_20)).toBe(
    "You've reached your monthly limit on AI use. New AI requests are paused until January 1, 2027.");
});

test('no date from the server, or one already past: the month, as before', () => {
  paymentsOn();
  markSpendBlocked();
  expect(spendCapBannerMessage(NOV_20)).toBe(
    "You've reached your monthly usage limit. It resets at the start of next month.");
  resetSpendCapForTests();
  markSpendBlocked('2026-11-01');
  expect(spendCapBannerMessage(NOV_20)).toBe(
    "You've reached your monthly usage limit. It resets at the start of next month.");
});

test('the free period\'s sentence stays the server\'s', () => {
  paymentsOn();
  markSpendBlocked(null, false, 'You have reached the usage limit of your free period. Write to Peter.');
  expect(spendCapBannerMessage(NOV_20)).toBe(
    'You have reached the usage limit of your free period. Write to Peter.');
});

test('payments off: the free alpha\'s words are unchanged', () => {
  markSpendBlocked('2026-12-01');
  expect(spendCapBannerMessage(NOV_20)).toBe(SPEND_CAP_DEFAULT_MESSAGE);
});
