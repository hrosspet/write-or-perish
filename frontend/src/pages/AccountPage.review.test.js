// A review account (the level "test", backend/utils/review_account.py):
// the Account page disables or hides what the server refuses it: its
// username and email, Connect X, inviting, a public default, public
// sharing, Default AI usage, and the deletions. An ordinary account keeps
// every control.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: jest.fn(),
    delete: jest.fn(),
    put: jest.fn(() => new Promise(() => {})),
    get: jest.fn(() => new Promise(() => {})),
  },
}));
jest.mock('../components/ModelSelector', () => () => null);
jest.mock('../components/InviteSection', () => () => <div>invite section</div>);

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AccountPage from './AccountPage';
import { REVIEW_ACCOUNT_TEXT } from '../utils/reviewAccount';

const baseUser = {
  username: 'reviewer', email: 'review@example.com', twitter_login: false,
  pending_email: null, pending_email_expired: false,
  share_v1_available: true, referrals_enabled: true,
  default_privacy_level: 'private', default_ai_usage: 'none',
  account_deletion: { grace_days: 30 },
  data_deletion: null,
};

const renderPage = (user) => {
  mockUserCtx = { user: { ...baseUser, ...user }, setUser: jest.fn() };
  return render(<MemoryRouter><AccountPage /></MemoryRouter>);
};

test('a review account sees its controls disabled or hidden', () => {
  renderPage({ plan: 'test' });
  expect(screen.getByRole('note')).toHaveTextContent(REVIEW_ACCOUNT_TEXT.notice);
  expect(screen.getByLabelText('Username')).toBeDisabled();
  expect(screen.getByLabelText(/^New email address/)).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Send confirmation link' })).toBeDisabled();
  expect(screen.queryByText('Connect X')).toBeNull();
  expect(screen.getByText(REVIEW_ACCOUNT_TEXT.x)).toBeInTheDocument();
  expect(screen.queryByText('invite section')).toBeNull();
  expect(screen.getByLabelText('Default privacy')).toBeDisabled();
  expect(screen.getByRole('switch', { name: 'Public sharing' })).toBeDisabled();
  expect(screen.getByLabelText('Default AI usage')).toBeDisabled();
  expect(screen.getByText(REVIEW_ACCOUNT_TEXT.aiUsage)).toBeInTheDocument();
  expect(screen.queryByText(/Delete all my content/)).toBeNull();
  expect(screen.getByText(REVIEW_ACCOUNT_TEXT.deletion)).toBeInTheDocument();
});

test('an ordinary account keeps every control', () => {
  renderPage({ plan: 'alpha', default_ai_usage: 'chat' });
  expect(screen.queryByRole('note')).toBeNull();
  expect(screen.getByLabelText('Username')).not.toBeDisabled();
  expect(screen.getByLabelText(/^New email address/)).not.toBeDisabled();
  expect(screen.getByText('Connect X')).toBeInTheDocument();
  expect(screen.getByText('invite section')).toBeInTheDocument();
  expect(screen.getByLabelText('Default privacy')).not.toBeDisabled();
  expect(screen.getByRole('switch', { name: 'Public sharing' })).not.toBeDisabled();
  expect(screen.getByLabelText('Default AI usage')).not.toBeDisabled();
  expect(screen.getAllByText(/Delete all my content/).length).toBeGreaterThan(0);
});
