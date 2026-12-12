// The free days (first letters, #849) on the Account page's subscription
// section and on the subscribe page: while they run, their end and that
// nothing is charged unless the person chooses it (no card before or
// during them); once they ended, the first payment is at checkout, and
// nothing speaks of a trial the person never had.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: jest.fn(),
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
import { ENDED_LINE, ENDED_TITLE } from '../utils/freePeriod';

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
const userWith = (s, fp) => ({
  username: 'mara', plan: 'free', payments_enabled: true, subscription: s,
  free_period: fp,
});

const renderSection = (user) => {
  mockUserCtx = { user, setUser: jest.fn() };
  mockGet.mockResolvedValue({ data: { subscription: user.subscription, levels: LEVELS } });
  render(<MemoryRouter><SubscriptionSection user={user} setUser={jest.fn()} /></MemoryRouter>);
};

test('while the free days run: their end, and no card', async () => {
  renderSection(userWith(sub({ state: 'set_by_hand', plan_set_by_hand: true, ai_replies: true }), {
    state: 'running', days: 14, started_at: '2026-12-10T12:00:00Z',
    ends_at: '2026-12-24T12:00:00Z', ending_soon: false, price: null,
  }));
  expect(await screen.findByText(/Your free period runs until 24 December\./)).toBeInTheDocument();
  expect(screen.getByText(/Nothing is charged unless you choose it then\./)).toBeInTheDocument();
  expect(screen.queryByText(/There is nothing to pay/)).toBeNull();
  expect(screen.queryByText('Standard')).toBeNull();
});

// The notice of the last days links here ("Subscription"). Nothing can be
// chosen while the days run (Checkout refuses the account), so the section
// promises no offer before their end: it says the offer comes when they
// end, for an invited and an uninvited person alike.
test.each(['cohort', 'signup'])(
  'in the last free days (%s), the section says when the offer comes',
  async (source) => {
    renderSection(userWith(sub({ state: 'set_by_hand', plan_set_by_hand: true, ai_replies: true }), {
      state: 'running', days: 14, started_at: '2026-12-10T12:00:00Z',
      ends_at: '2026-12-24T12:00:00Z', ending_soon: true, price: null, source,
    }));
    expect(await screen.findByText(
      'Your free period runs until 24 December. When it ends, Loore offers '
      + 'a subscription. Nothing is charged unless you choose it then.'))
      .toBeInTheDocument();
    expect(screen.queryByText(/Before it ends/)).toBeNull();
    expect(screen.queryByText(/offers a subscription here/)).toBeNull();
    expect(screen.queryByRole('button', { name: /Standard/ })).toBeNull();
  });

test('once they ended: the first payment at checkout, never a trial', async () => {
  renderSection(userWith(sub(), {
    state: 'ended', days: 14, started_at: '2026-11-20T12:00:00Z',
    ends_at: '2026-12-04T12:00:00Z', ending_soon: false, price: null,
  }));
  expect(await screen.findByText('Standard')).toBeInTheDocument();
  expect(screen.getByText(
    'Your 14 free days ended on 4 December, so the first payment is due at checkout.'))
    .toBeInTheDocument();
  expect(screen.queryByText(/trial/i)).toBeNull();
});

test('the subscribe page after the free days: its own title and line', async () => {
  const user = userWith(sub(), {
    state: 'ended', days: 14, started_at: '2026-11-20T12:00:00Z',
    ends_at: '2026-12-04T12:00:00Z', ending_soon: false, price: null,
  });
  mockUserCtx = { user, setUser: jest.fn() };
  mockGet.mockResolvedValue({ data: { subscription: user.subscription, levels: LEVELS } });
  render(<MemoryRouter><SubscribePage /></MemoryRouter>);
  expect(await screen.findByText(ENDED_TITLE)).toBeInTheDocument();
  expect(screen.getByText(ENDED_LINE)).toBeInTheDocument();
  expect(screen.queryByText('Welcome to Loore')).toBeNull();
  expect(screen.queryByText(/no active subscription yet/)).toBeNull();
});
