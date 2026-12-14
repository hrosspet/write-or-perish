// Payments on (#697): a new account comes from the terms straight to the
// subscribe page, not to the waitlist, so "Start from your tweets?" asks
// here (X sign-in, not answered yet), when Loore knows it has the tweets
// (A.202).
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
    interceptors: { response: { handlers: [] } },
  },
}));

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import SubscribePage from './SubscribePage';

const user = (over = {}) => ({
  username: 'bird', email: null, approved: true, plan: 'free',
  payments_enabled: true, twitter_login: true, prefill_consent: null,
  prefill_offer: { state: 'ask', kind: 'tweets', profile: false, intentions: false },
  subscription: { state: 'none', status: 'none', trial_available: true,
                  trial_days: 14, ai_replies: false },
  ...over,
});

beforeEach(() => {
  mockGet.mockResolvedValue({ data: { subscription: user().subscription,
                                      levels: [], contact_email: 'info@loore.org' } });
});

test('an X sign-in that has not answered is asked here', () => {
  mockUserCtx = { user: user(), setUser: jest.fn() };
  render(<MemoryRouter><SubscribePage /></MemoryRouter>);
  expect(screen.getByText('Your public tweets are in the Community Archive')).toBeInTheDocument();
  expect(screen.getByText('Already on X?')).toBeInTheDocument();
});

test('not asked once answered, or when Loore found nothing', () => {
  mockUserCtx = { user: user({ prefill_consent: 'no', prefill_offer: null }), setUser: jest.fn() };
  const { unmount } = render(<MemoryRouter><SubscribePage /></MemoryRouter>);
  expect(screen.queryByText('Your public tweets are in the Community Archive')).not.toBeInTheDocument();
  unmount();
  mockUserCtx = { user: user({ prefill_offer: null }), setUser: jest.fn() };
  render(<MemoryRouter><SubscribePage /></MemoryRouter>);
  expect(screen.queryByText('Your public tweets are in the Community Archive')).not.toBeInTheDocument();
});
