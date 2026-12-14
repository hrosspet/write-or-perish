// Payments on (#438; Peter, 2026-11-12): an account that never had a
// subscription sees only the subscribe page: the levels (prices plus tax),
// the code field, signing out and deleting the account. Nothing else of the
// app is shown; accounts set by hand, active and lapsed ones are let in.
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
    interceptors: { response: { handlers: [] } },
  },
}));

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import SubscribePage from './SubscribePage';
import SubscriptionBanner from '../components/SubscriptionBanner';
import { notLetIn, subscriptionStatusLine } from '../utils/subscription';

const LEVELS = [
  { level: 'standard', amount_cents: 3000, currency: 'usd' },
  { level: 'supporter', amount_cents: 9900, currency: 'usd' },
];
const sub = (over = {}) => ({
  state: 'none', level: null, status: 'none', current_period_end: null,
  trial_end: null, cancel_at_period_end: false, trial_available: true,
  trial_days: 14, plan_set_by_hand: false, ai_replies: false, ...over,
});
const user = (over = {}) => ({
  username: 'ana', email: 'ana@example.com', approved: true, plan: 'free',
  payments_enabled: true, subscription: sub(), ...over,
});

test('who is not let in', () => {
  expect(notLetIn(user())).toBe(true);
  // Payments off: no payments_enabled, nobody is stopped.
  expect(notLetIn({ approved: true, plan: 'free' })).toBe(false);
  expect(notLetIn(user({ subscription: sub({ state: 'set_by_hand' }) }))).toBe(false);
  expect(notLetIn(user({ subscription: sub({ state: 'active' }) }))).toBe(false);
  expect(notLetIn(user({ subscription: sub({ state: 'lapsed' }) }))).toBe(false);
  // The waitlist comes first.
  expect(notLetIn(user({ approved: false }))).toBe(false);
});

test('the subscribe page: levels with tax, the code, sign out, deletion', async () => {
  mockUserCtx = { user: user(), setUser: jest.fn() };
  mockGet.mockResolvedValue({ data: { subscription: sub(), levels: LEVELS, contact_email: 'info@loore.org' } });
  render(<MemoryRouter><SubscribePage /></MemoryRouter>);
  expect(screen.getByText(/no active subscription yet/)).toBeInTheDocument();
  expect(await screen.findByText(/\$30 a month, plus tax where it applies/)).toBeInTheDocument();
  expect(screen.getByLabelText('Code')).toBeInTheDocument();
  expect(screen.getByText('Sign out').closest('a').getAttribute('href')).toMatch(/\/auth\/logout$/);
  expect(screen.getByText('Delete my account')).toBeInTheDocument();
});

test('an ended subscription that never paid shows the not-let-in wording', async () => {
  const ended = sub({ state: 'none', status: 'ended', level: 'standard', trial_available: false });
  mockUserCtx = { user: user({ subscription: ended }), setUser: jest.fn() };
  mockGet.mockResolvedValue({ data: { subscription: ended, levels: LEVELS } });
  render(<MemoryRouter><SubscribePage /></MemoryRouter>);
  expect(screen.getByText(/no active subscription yet/)).toBeInTheDocument();
  expect(await screen.findByText('The first payment is due at checkout.')).toBeInTheDocument();
  expect(screen.queryByText(/trial/)).toBeNull();
  expect(screen.queryByText(/has ended/)).toBeNull();
  expect(screen.queryByText(/writing, reading and export stay/)).toBeNull();
});

test('a first payment that failed says Loore stays closed', () => {
  const line = subscriptionStatusLine(sub({ state: 'none', status: 'past_due', level: 'standard' }));
  expect(line).toMatch(/first payment didn't go through, so Loore stays closed/);
  expect(subscriptionStatusLine(sub({ state: 'lapsed', status: 'past_due', level: 'standard' })))
    .toMatch(/AI replies, Voice mode and profile updates are paused/);
});

test('a failed payment is said on load, with the link to Settings', () => {
  mockUserCtx = {
    user: user({ subscription: sub({ state: 'lapsed', status: 'past_due', level: 'standard' }) }),
  };
  render(<MemoryRouter><SubscriptionBanner /></MemoryRouter>);
  expect(screen.getByText(/last payment didn't go through/)).toBeInTheDocument();
  expect(screen.getByText('Settings').closest('a')).toHaveAttribute('href', '/account#subscription');
});

test('no banner while payments are off', () => {
  mockUserCtx = { user: { plan: 'alpha' } };
  render(<MemoryRouter><SubscriptionBanner /></MemoryRouter>);
  expect(screen.queryByText('Settings')).toBeNull();
});

// Peter, 2026-11-13: "yes, Ben should be able to export". The page offers
// the download of the account's data beside signing out and deletion; the
// rest of the app stays closed.
describe('download your data', () => {
  const api = require('../api').default;
  let clicked;
  beforeEach(() => {
    clicked = [];
    api.head = jest.fn(() => Promise.resolve({}));
    api.defaults = { baseURL: '/api' };
    jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click() {
      clicked.push(this.getAttribute('href'));
    });
  });
  afterEach(() => {
    HTMLAnchorElement.prototype.click.mockRestore();
    delete api.head;
    delete api.defaults;
  });

  const renderPage = () => {
    mockUserCtx = { user: user(), setUser: jest.fn() };
    mockGet.mockResolvedValue({ data: { subscription: sub(), levels: LEVELS } });
    render(<MemoryRouter><SubscribePage /></MemoryRouter>);
  };

  test('the button downloads the export', async () => {
    const { fireEvent, waitFor } = require('@testing-library/react');
    renderPage();
    fireEvent.click(screen.getByText('Download your data'));
    await waitFor(() => expect(clicked).toEqual(['/api/export/threads']));
    expect(api.head).toHaveBeenCalledWith('/export/threads');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  test('a download that cannot start says so', async () => {
    const { fireEvent } = require('@testing-library/react');
    api.head = jest.fn(() => Promise.reject(new Error('offline')));
    renderPage();
    fireEvent.click(screen.getByText('Download your data'));
    expect(await screen.findByRole('alert')).toHaveTextContent("The export couldn't start");
    expect(clicked).toEqual([]);
  });
});

// #714: an invited person who signed in by email may have an account Loore
// prepared for their X account. The page says so before the trial can
// start, with Sign in with X (Connect X for this account).
describe('a prepared account for an email sign-in', () => {
  const renderAt = (u, path = '/') => {
    mockUserCtx = { user: u, setUser: jest.fn() };
    mockGet.mockResolvedValue({ data: { subscription: sub(), levels: LEVELS } });
    render(<MemoryRouter initialEntries={[path]}><SubscribePage /></MemoryRouter>);
  };

  test('email sign-in without X: the line and the button, above the levels', async () => {
    renderAt(user({ twitter_login: false, prepared_account_question: true }));
    const line = screen.getByText(
      'Did someone prepare a Loore account for you? Sign in with X to open it.');
    const button = screen.getByText('Sign in with X').closest('a');
    expect(button.getAttribute('href')).toMatch(/\/auth\/x\/connect$/);
    const levels = await screen.findByText(/\$30 a month/);
    // Before the trial: the line comes first on the page.
    expect(line.compareDocumentPosition(levels) & Node.DOCUMENT_POSITION_FOLLOWING)
      .toBeTruthy();
  });

  test('an account with X does not show it', () => {
    renderAt(user({ twitter_login: true, twitter_handle: 'ana', prepared_account_question: false }));
    expect(screen.queryByText(/Did someone prepare a Loore account/)).toBeNull();
  });

  // The Beta walk of 2026-12-12: an invited person whose free days ended
  // signs in by email and has no X, but the account is their own (their
  // letter's, with their writing): the server says the question does not
  // apply.
  test('an email account that already used Loore does not show it', () => {
    renderAt(user({
      twitter_login: false, prepared_account_question: false,
      free_period: { state: 'ended', days: 14, ends_at: '2026-12-10T21:34:00Z' },
    }));
    expect(screen.getByText('Your free days have ended')).toBeInTheDocument();
    expect(screen.queryByText(/Did someone prepare a Loore account/)).toBeNull();
  });

  test('Connect X coming back with no prepared account says so', () => {
    renderAt(user({ twitter_login: true }), '/account?x_login=linked#x');
    expect(screen.getByRole('status')).toHaveTextContent(
      'No other Loore account was prepared for that X account');
  });

  test('an unknown outcome shows nothing', () => {
    renderAt(user({ twitter_login: false }), '/account?x_login=bogus');
    expect(screen.queryByRole('status')).toBeNull();
  });
});
