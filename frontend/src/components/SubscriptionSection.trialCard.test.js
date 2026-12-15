// No card trial (Peter, 2026-12-14: "we decided against card before the
// free period"). An account in state "none" that sees the levels (a
// trial's card refused before, its own trial used, a letter declined) is
// told that the first payment is due at checkout, and nothing about a
// trial: the server never offers one (trial_available is always false).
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

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import SubscriptionSection, { FIRST_PAYMENT_AT_CHECKOUT_TEXT } from './SubscriptionSection';

const LEVELS = [
  { level: 'standard', amount_cents: 3000, currency: 'usd' },
  { level: 'supporter', amount_cents: 9900, currency: 'usd' },
];
const sub = (over = {}) => ({
  state: 'none', level: 'standard', status: 'ended', current_period_end: null,
  trial_end: null, cancel_at_period_end: false, trial_available: false,
  trial_days: 14, plan_set_by_hand: false, ai_replies: false,
  has_customer: true, alpha_tester: false, trial_card_refused: true, ...over,
});

const renderWith = async (s) => {
  const user = { username: 'ben', plan: 'free', payments_enabled: true, subscription: s };
  mockUserCtx = { user, setUser: jest.fn() };
  mockGet.mockResolvedValue({ data: { subscription: s, levels: LEVELS, contact_email: 'info@loore.org' } });
  render(<MemoryRouter><SubscriptionSection user={user} setUser={jest.fn()} /></MemoryRouter>);
  await screen.findByText('Standard');
};

test('the card had a trial elsewhere before: the first payment at checkout, no trial named', async () => {
  await renderWith(sub());
  expect(screen.getByText(FIRST_PAYMENT_AT_CHECKOUT_TEXT)).toBeInTheDocument();
  expect(FIRST_PAYMENT_AT_CHECKOUT_TEXT).toBe('The first payment is due at checkout.');
  expect(screen.getByText('Supporter')).toBeInTheDocument();
  expect(screen.queryByText(/trial/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/card is charged/)).not.toBeInTheDocument();
});

test("the account's own trial used: the same sentence", async () => {
  await renderWith(sub({ trial_card_refused: false }));
  expect(screen.getByText(FIRST_PAYMENT_AT_CHECKOUT_TEXT)).toBeInTheDocument();
  expect(screen.queryByText(/free trial was used/)).not.toBeInTheDocument();
});

test('trial_available from an older server is not read: no free days are promised', async () => {
  await renderWith(sub({ trial_card_refused: false, trial_available: true }));
  expect(screen.getByText(FIRST_PAYMENT_AT_CHECKOUT_TEXT)).toBeInTheDocument();
  expect(screen.queryByText(/days are free/)).not.toBeInTheDocument();
});
