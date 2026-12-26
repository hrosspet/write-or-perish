// Alpha accounts into the Beta (A.225). An alpha tester's free month
// given before the payment provider is live: while it runs and after it
// (kept open) nothing offers a way to pay. An alpha account on the Beta's
// waiting list: the server's sentence, and no level or checkout, payments
// open or not.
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

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import SubscriptionSection from './SubscriptionSection';
import SubscriptionBanner from './SubscriptionBanner';
import {
  FREE_MONTH_KEPT_OPEN_TEXT, freeMonthEndsSoon, freeMonthLine, onWaitingList,
  resetSubscriptionForTests,
} from '../utils/subscription';

const NOT_OPEN = 'Subscriptions are not open yet.';
const WAITING = 'Loore is now in its Beta, and your account is on the waiting '
  + 'list. Your writing is saved: you can read it, export it or delete it. AI '
  + 'replies are paused until you are invited.';
const KEPT_OPEN = 'Your free month as an alpha tester has ended. Subscriptions '
  + 'are not open yet, so Loore stays open for you until they are.';

const sub = (over = {}) => ({
  state: 'active', level: null, status: 'none', current_period_end: null,
  trial_end: null, cancel_at_period_end: false, trial_available: false,
  trial_days: 14, plan_set_by_hand: false, ai_replies: true,
  has_customer: false, alpha_tester: true, free_month_active: true,
  free_month_upcoming: false, free_month_kept_open: false,
  free_month_start: '2026-12-22T00:00:00Z',
  free_month_until: '2027-01-21T00:00:00Z',
  waiting_list: false, waiting_list_message: null, ...over,
});
const waiting = () => sub({
  state: 'lapsed', ai_replies: false, alpha_tester: false,
  free_month_active: false, free_month_start: null, free_month_until: null,
  waiting_list: true, waiting_list_message: WAITING,
});
const userWith = (s, open = false) => ({
  username: 'tess', plan: 'free', payments_enabled: true, payments_open: open,
  subscription: s, free_period: null, email: 'tess@example.com',
});

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockGet.mockResolvedValue({ data: { subscription: sub(), levels: [] } });
  resetSubscriptionForTests();
  try { window.localStorage.clear(); } catch (e) { /* private mode */ }
});

const renderSection = (user) => {
  mockUserCtx = { user, setUser: jest.fn() };
  render(<MemoryRouter><SubscriptionSection user={user} setUser={jest.fn()} /></MemoryRouter>);
};

const noWayToPay = () => {
  expect(screen.queryByText('Standard')).toBeNull();
  expect(screen.queryByText('Reduced')).toBeNull();
  expect(screen.queryByRole('button', { name: /Use code/ })).toBeNull();
  expect(screen.queryByRole('button', { name: /Manage or cancel/ })).toBeNull();
  expect(screen.queryByText(/first payment/)).toBeNull();
  expect(screen.queryByText(/a month for you/)).toBeNull();
  expect(mockGet).not.toHaveBeenCalled();
  expect(mockPost).not.toHaveBeenCalled();
};

test('the sentences are the ones given', () => {
  expect(FREE_MONTH_KEPT_OPEN_TEXT).toBe(KEPT_OPEN);
});

test('the month before payments: its end, and no way to pay', () => {
  renderSection(userWith(sub()));
  expect(screen.getByText('Your free month as an alpha tester runs until January 21, 2027.'))
    .toBeInTheDocument();
  expect(screen.getByText(NOT_OPEN)).toBeInTheDocument();
  noWayToPay();
});

test('the month ended before payments: kept open, in one sentence', () => {
  const s = sub({ free_month_kept_open: true, free_month_until: '2026-12-01T00:00:00Z' });
  expect(freeMonthLine(s, '$12')).toBe(KEPT_OPEN);
  expect(freeMonthEndsSoon(s, Date.parse('2026-11-30T00:00:00Z'))).toBe(false);
  renderSection(userWith(s));
  expect(screen.getByText(KEPT_OPEN)).toBeInTheDocument();
  expect(screen.queryByText(NOT_OPEN)).toBeNull();
  expect(screen.queryByText(/AI replies, Voice mode and profile updates are paused/)).toBeNull();
  noWayToPay();
});

test('no banner about the month\'s end while payments are off', () => {
  const s = sub({ free_month_until: new Date(Date.now() + 2 * 86400000).toISOString() });
  mockUserCtx = { user: userWith(s), setUser: jest.fn() };
  render(<MemoryRouter><SubscriptionBanner /></MemoryRouter>);
  expect(screen.queryByText(/Your free month ends on/)).toBeNull();
});

test('on the waiting list: the sentence, nothing to buy, payments off', () => {
  const user = userWith(waiting());
  expect(onWaitingList(user)).toBe(true);
  renderSection(user);
  expect(screen.getByText(WAITING)).toBeInTheDocument();
  expect(screen.queryByText(NOT_OPEN)).toBeNull();
  noWayToPay();
});

test('on the waiting list: nothing to buy with payments open either', () => {
  renderSection(userWith(waiting(), true));
  expect(screen.getByText(WAITING)).toBeInTheDocument();
  noWayToPay();
});

test('not on the waiting list: as before', () => {
  expect(onWaitingList(userWith(sub()))).toBe(false);
  expect(onWaitingList({ payments_enabled: true })).toBe(false);
  expect(onWaitingList(null)).toBe(false);
});
