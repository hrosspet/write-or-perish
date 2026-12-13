// Referrals (#439): the admin's Subscriptions tab lists who invited whom
// and the free week each side got, and says what each side gets now: one
// fixed credit, a quarter of Standard's price (Peter, 2026-11-13).
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: jest.fn(),
    patch: jest.fn(),
  },
}));

import React from 'react';
import { render, screen } from '@testing-library/react';
import AdminSubscriptions from './AdminSubscriptions';

test('who invited whom, and the free weeks', async () => {
  mockGet.mockImplementation((url) => {
    if (url === '/admin/referrals') {
      return Promise.resolve({ data: { referrals: [
        { id: 'i3', inviter: 'ana', invite_state: 'open', invite_kind: 'x', friend: null,
          friend_approved: null, created_at: '2026-11-13T10:00:00Z', rewarded_at: null,
          inviter_reward: null, friend_reward: null },
        { id: 'i2', inviter: 'ines', invite_state: 'used', invite_kind: 'email',
          friend: 'fred', friend_approved: true,
          created_at: '2026-11-01T10:00:00Z', rewarded_at: '2026-11-15T10:00:00Z',
          inviter_reward: 'granted', inviter_credit_cents: 500, inviter_credit_currency: 'usd',
          friend_reward: 'granted', friend_credit_cents: 750, friend_credit_currency: 'usd' },
        { id: 'r1', inviter: null, invite_state: null, friend: 'gus', friend_approved: false,
          created_at: '2026-11-02T10:00:00Z', rewarded_at: null,
          inviter_reward: null, friend_reward: null },
      ], credit: { cents: 750, currency: 'usd' } } });
    }
    if (url === '/admin/subscriptions') return Promise.resolve({ data: { subscriptions: [] } });
    return Promise.resolve({ data: { codes: [] } });
  });
  render(<AdminSubscriptions />);
  expect(await screen.findByText('Invitations')).toBeInTheDocument();
  expect(await screen.findByText('ines')).toBeInTheDocument();
  expect(screen.getByText('fred')).toBeInTheDocument();
  // The inviter's credit capped at what the friend paid; the friend's the
  // fixed one.
  expect(screen.getByText('$5')).toBeInTheDocument();
  expect(screen.getByText('$7.50')).toBeInTheDocument();
  expect(screen.getByText(/Each side's free week is \$7\.50 of credit, whatever their level or tax/)).toBeInTheDocument();
  expect(screen.getByText('(deleted)')).toBeInTheDocument();
  // Each invite's state (#439), never whom it was for; "link": made
  // through the reusable link that invites replaced.
  expect(screen.getByText('open (X)')).toBeInTheDocument();
  expect(screen.getByText('used (email)')).toBeInTheDocument();
  expect(screen.getByText('link')).toBeInTheDocument();
  expect(screen.getByText('waiting')).toBeInTheDocument();
});

test('under REFERRAL_REWARD "week": the day the next payment moved to, no amount', async () => {
  mockGet.mockImplementation((url) => {
    if (url === '/admin/referrals') {
      return Promise.resolve({ data: { reward: 'week', credit: null, referrals: [
        { id: 'i5', inviter: 'ines', invite_state: 'used', invite_kind: 'x',
          friend: 'fred', friend_approved: true,
          created_at: '2026-12-01T10:00:00Z', rewarded_at: '2026-12-10T10:00:00Z',
          inviter_reward: 'skipped_not_paying', inviter_credit_cents: null,
          inviter_week_until: null,
          friend_reward: 'granted', friend_credit_cents: null,
          friend_week_until: '2027-01-16T10:00:00Z' },
      ] } });
    }
    if (url === '/admin/subscriptions') return Promise.resolve({ data: { subscriptions: [] } });
    return Promise.resolve({ data: { codes: [] } });
  });
  render(<AdminSubscriptions />);
  expect(await screen.findByText('fred')).toBeInTheDocument();
  expect(screen.getByText(/^next payment /)).toBeInTheDocument();
  expect(screen.getByText('skipped not paying')).toBeInTheDocument();
  expect(screen.getByText(/moves its next payment one week later/)).toBeInTheDocument();
  expect(screen.queryByText(/of credit/)).toBeNull();
});
