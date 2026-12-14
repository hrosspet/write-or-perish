// The Beta before the payment provider is live (Peter, 2026-12-14: "The
// free period dialog and the 14 day counter must work for Beta
// independent of Stripe"). The server sends `payments_enabled` (the
// Beta's rules apply) with `payments_open: false` (no payment can be
// taken): nothing on the web offers a way to pay, the subscription
// section says "Subscriptions are not open yet.", and the notice under
// the bar says that Loore stays open, in the last three days and after
// the end (`kept_open`).
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockGet = jest.fn();
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: (...args) => mockPost(...args),
    put: jest.fn(),
    delete: jest.fn(),
  },
}));
jest.mock('./PrefillConsentCard', () => () => null);
jest.mock('./DeleteAccountDialog', () => () => null);

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import SubscriptionSection from './SubscriptionSection';
import SubscribePage from '../pages/SubscribePage';
import FreePeriodNotice, { noticeText } from './FreePeriodNotice';
import {
  KEPT_OPEN_TEXT, endingNotOpenText,
} from '../utils/freePeriod';
import { SUBSCRIPTIONS_NOT_OPEN_TEXT, paymentsOpen } from '../utils/subscription';
import { payingText, readPricing, STRIPE_PAGE_TEXT } from '../utils/pricing';

const NOT_OPEN = 'Subscriptions are not open yet.';
const ENDING = 'Your free days end on December 24. Subscriptions are not open '
  + 'yet, so Loore stays open for you after that until they are.';
const ENDED = 'Your free days have ended. Subscriptions are not open yet, so '
  + 'Loore stays open for you until they are. We will tell you before '
  + 'anything changes.';

const LEVELS = [
  { level: 'standard', amount_cents: 3000, currency: 'usd' },
  { level: 'supporter', amount_cents: 9900, currency: 'usd' },
];
const sub = (over = {}) => ({
  state: 'none', level: null, status: 'none', current_period_end: null,
  trial_end: null, cancel_at_period_end: false, trial_available: false,
  trial_days: 14, plan_set_by_hand: false, ai_replies: false,
  has_customer: false, alpha_tester: false, trial_card_refused: false, ...over,
});
const byHand = () => sub({ state: 'set_by_hand', plan_set_by_hand: true, ai_replies: true });
const running = (over = {}) => ({
  state: 'running', days: 14, started_at: '2026-12-10T12:00:00Z',
  ends_at: '2026-12-24T12:00:00Z', ending_soon: false, kept_open: false,
  price: null, source: 'cohort', ...over,
});
const ended = (over = {}) => running({ state: 'ended', kept_open: true, ...over });
const userWith = (s, fp, open = false) => ({
  username: 'mara', plan: 'free', payments_enabled: true, payments_open: open,
  subscription: s, free_period: fp, email: 'mara@example.com',
});

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockGet.mockResolvedValue({ data: { subscription: sub(), levels: LEVELS } });
  try { window.localStorage.clear(); } catch (e) { /* private mode */ }
});

const renderSection = (user) => {
  mockUserCtx = { user, setUser: jest.fn() };
  render(<MemoryRouter><SubscriptionSection user={user} setUser={jest.fn()} /></MemoryRouter>);
};

const noWayToPay = () => {
  expect(screen.queryByText('Standard')).toBeNull();
  expect(screen.queryByText('Supporter')).toBeNull();
  expect(screen.queryByRole('button', { name: /Use code/ })).toBeNull();
  expect(screen.queryByRole('button', { name: /Manage or cancel/ })).toBeNull();
  expect(screen.queryByText(/first payment is due at checkout/)).toBeNull();
  expect(screen.queryByText(/Need a lower price/)).toBeNull();
  expect(mockGet).not.toHaveBeenCalled();
  expect(mockPost).not.toHaveBeenCalled();
};

test('the sentences are the ones given', () => {
  expect(SUBSCRIPTIONS_NOT_OPEN_TEXT).toBe(NOT_OPEN);
  expect(KEPT_OPEN_TEXT).toBe(ENDED);
  expect(endingNotOpenText(running())).toBe(ENDING);
});

test('payments_open false closes the way to pay; a missing key is open', () => {
  expect(paymentsOpen(userWith(sub(), null, false))).toBe(false);
  expect(paymentsOpen(userWith(sub(), null, true))).toBe(true);
  expect(paymentsOpen({ payments_enabled: true })).toBe(true);
  expect(paymentsOpen({})).toBe(false);
});

test('while the days run: their end, then that subscriptions are not open', () => {
  renderSection(userWith(byHand(), running()));
  expect(screen.getByText('Your free period runs until December 24.')).toBeInTheDocument();
  expect(screen.getByText(NOT_OPEN)).toBeInTheDocument();
  expect(screen.queryByText(/When it ends, Loore offers a subscription/)).toBeNull();
  noWayToPay();
});

test('after the end, kept open: the one sentence', () => {
  renderSection(userWith(byHand(), ended()));
  expect(screen.getByText(NOT_OPEN)).toBeInTheDocument();
  expect(screen.queryByText(/There is nothing to pay/)).toBeNull();
  expect(screen.queryByText(/free days ended on/)).toBeNull();
  noWayToPay();
});

test('an account not let in sees no levels and no checkout on the subscribe page', () => {
  const user = userWith(sub(), null);
  mockUserCtx = { user, setUser: jest.fn() };
  render(<MemoryRouter><SubscribePage /></MemoryRouter>);
  expect(screen.getByText(NOT_OPEN)).toBeInTheDocument();
  noWayToPay();
});

test('a plan set by hand: nothing to pay, as before', () => {
  renderSection({ ...userWith(byHand(), null), plan: 'alpha' });
  expect(screen.getByText(/There is nothing to pay/)).toBeInTheDocument();
  noWayToPay();
});

test('the day payments go on: the levels and checkout as before', async () => {
  renderSection(userWith(sub(), null, true));
  expect(await screen.findByText('Standard')).toBeInTheDocument();
  expect(mockGet).toHaveBeenCalledWith('/billing');
  expect(screen.getByText(/first payment is due at checkout/)).toBeInTheDocument();
});

// ── The notice under the bar ─────────────────────────────────────────

test('the notice\'s line in each state', () => {
  expect(noticeText(running({ ending_soon: true }), false)).toBe(ENDING);
  expect(noticeText(ended(), false)).toBe(ENDED);
  expect(noticeText(running({ ending_soon: false }), false)).toBeNull();
  // Payments on: the ordinary line, and nothing after the end (the
  // subscribe page says it then).
  expect(noticeText(running({ ending_soon: true }), true))
    .toBe('Your free period ends on December 24.');
  expect(noticeText(ended({ kept_open: false }), true)).toBeNull();
});

const renderNotice = (user, path = '/log') => {
  mockUserCtx = { user, setUser: jest.fn() };
  render(<MemoryRouter initialEntries={[path]}><FreePeriodNotice /></MemoryRouter>);
};

test('the last three days without payments: the line, and no link to pay', () => {
  renderNotice(userWith(byHand(), running({ ending_soon: true })));
  expect(screen.getByRole('status')).toHaveTextContent(ENDING);
  expect(screen.queryByRole('link', { name: 'Subscription' })).toBeNull();
});

test('after the end without payments: the line that Loore stays open', () => {
  renderNotice(userWith(byHand(), ended()));
  expect(screen.getByRole('status')).toHaveTextContent(ENDED);
  expect(screen.queryByRole('link', { name: 'Subscription' })).toBeNull();
});

test('with payments on the last days keep their link', () => {
  renderNotice(userWith(byHand(), running({ ending_soon: true }), true));
  expect(screen.getByRole('status')).toHaveTextContent('Your free period ends on December 24.');
  expect(screen.getByRole('link', { name: 'Subscription' })).toBeInTheDocument();
});

test('dismissing the last days\' line does not hide the one after the end', () => {
  window.localStorage.setItem('loore:free-period-notice-dismissed', '2026-12-24T12:00:00Z');
  renderNotice(userWith(byHand(), ended()));
  expect(screen.getByRole('status')).toHaveTextContent(ENDED);
});

// ── The public pricing page ──────────────────────────────────────────

test('the pricing page names no place to pay before payments open', () => {
  const answer = {
    currency: 'usd', levels: LEVELS, free_days: 14,
    contact_email: 'info@loore.org', letters: true, open_sign_up: false,
  };
  const closed = readPricing({ ...answer, payments_open: false });
  expect(payingText(closed)).toBe('A subscription is paid monthly and renews '
    + 'until you cancel it. Subscriptions are not open yet.');
  expect(payingText(closed)).not.toContain('Stripe');
  const open = readPricing({ ...answer, payments_open: true });
  expect(payingText(open)).toContain(STRIPE_PAGE_TEXT);
  // An older server's answer without the key: as before.
  expect(payingText(readPricing(answer))).toContain(STRIPE_PAGE_TEXT);
});
