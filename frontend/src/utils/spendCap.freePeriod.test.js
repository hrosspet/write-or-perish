// First letters (Peter, 2026-11-30): an invited person's free period has the
// trial's model-cost ceiling, which no payment lifts. The server says so
// (`lifts_with_founder` and its own sentence on a 402,
// `spend_cap_lifts_with_founder` with `spend_cap_message` on the user and
// on a saved entry's answer); the banner and the toasts then never speak
// of a payment or a reset.
import {
  freePeriodMessageOf, markSpendBlocked, notifySpendBlocked,
  resetSpendCapForTests, spendCapBannerMessage, spendCapToastMessage,
} from './spendCap';
import api from '../api';

afterEach(() => resetSpendCapForTests());

const SENTENCE = "You've reached the usage limit of your free period. Write to Peter about it.";

const rejected = () => api.interceptors.response.handlers
  .filter(Boolean).map((h) => h.rejected).filter(Boolean)[0];

test('an invited person loaded under the free period\'s ceiling reads the server\'s sentence', () => {
  const user = { spend_blocked: true, spend_cap_lifts_on: null,
    spend_cap_lifts_with_founder: true, spend_cap_message: SENTENCE };
  markSpendBlocked(user.spend_cap_lifts_on, user.spend_cap_lifts_with_payment,
    freePeriodMessageOf(user));
  expect(spendCapBannerMessage()).toBe(SENTENCE);
  expect(spendCapToastMessage('record')).toBe(
    "You've reached the usage limit of your free period, so you can't start a new recording.");
  expect(spendCapToastMessage('upload')).not.toMatch(/payment|resets/);
});

test('a saved entry\'s answer and a 402 carry it the same way', async () => {
  notifySpendBlocked(null, false, freePeriodMessageOf({
    spend_capped: true, spend_cap_lifts_with_founder: true, spend_cap_message: SENTENCE }));
  expect(spendCapBannerMessage()).toBe(SENTENCE);
  resetSpendCapForTests();
  const seen = [];
  const listen = (e) => seen.push(e.detail);
  window.addEventListener('loore:spend-capped', listen);
  await expect(rejected()({ response: { status: 402, data: {
    error: 'monthly_spend_limit_reached', message: SENTENCE, lifts_on: null,
    lifts_with_founder: true } } })).rejects.toBeTruthy();
  window.removeEventListener('loore:spend-capped', listen);
  expect(seen[0].freePeriodMessage).toBe(SENTENCE);
  expect(spendCapBannerMessage()).toBe(SENTENCE);
  // Any other cap keeps its own text.
  expect(freePeriodMessageOf({ spend_cap_lifts_with_payment: true })).toBeNull();
});
