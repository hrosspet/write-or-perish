// /pricing: the public prices (Peter, 2026-12-11: "only the public pricing
// page is needed and the link on the dialog"). The amounts are the
// server's (GET /api/pricing), never the page's; a failed load is one plain
// sentence; with payments off (the route's 404) the page goes where an
// unknown address goes.
let mockUser = null;
let mockUserLoading = false;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, loading: mockUserLoading }),
}));
let mockAnswer = null;
const mockGets = [];
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (path) => {
      mockGets.push(path);
      return mockAnswer ? mockAnswer() : new Promise(() => {});
    },
  },
}));

import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import PricingPage from './PricingPage';
import { LOAD_FAILED } from '../utils/pricing';

const ANSWER = {
  currency: 'usd',
  levels: [{ level: 'standard', amount_cents: 3000 },
    { level: 'supporter', amount_cents: 9900 }],
  free_days: 14,
  contact_email: 'info@loore.org',
  letters: true,
  uninvited_without_card: false,
};
const ok = (data) => () => Promise.resolve({ data });
const failed = (status) => () => Promise.reject(
  status ? { response: { status, data: {} } } : new Error('Network Error'));

const page = () => render(
  <MemoryRouter initialEntries={['/pricing']}>
    <Routes>
      <Route path="/pricing" element={<PricingPage />} />
      <Route path="/" element={<div>root-page</div>} />
    </Routes>
  </MemoryRouter>,
);

const usd = (n) => new Intl.NumberFormat(undefined, {
  style: 'currency', currency: 'USD', minimumFractionDigits: 0,
}).format(n);

beforeEach(() => {
  mockUser = null;
  mockUserLoading = false;
  mockAnswer = null;
  mockGets.length = 0;
});

test('signed out: the levels, their amounts from the server, the free days', async () => {
  mockAnswer = ok(ANSWER);
  const { container } = page();
  expect(await screen.findByRole('heading', { level: 1, name: 'Pricing' })).toBeInTheDocument();
  expect(mockGets).toEqual(['/pricing']);
  expect(document.title).toBe('Pricing — Loore');
  const standard = screen.getByRole('region', { name: 'Standard' });
  expect(standard).toHaveTextContent(`${usd(30)} a month, plus tax where it applies.`);
  expect(standard).toHaveTextContent(
    'Loore with AI replies, Voice mode and your profile kept up to date.');
  const supporter = screen.getByRole('region', { name: 'Supporter' });
  expect(supporter).toHaveTextContent(`${usd(99)} a month, plus tax where it applies.`);
  expect(supporter).toHaveTextContent(
    "The same Loore. What you pay above Standard keeps a lower price open for people who can't afford it.");
  expect(container).toHaveTextContent(
    'Need a lower price? Write to info@loore.org for a code. No proof needed.');
  expect(screen.getByRole('link', { name: 'info@loore.org' }))
    .toHaveAttribute('href', 'mailto:info@loore.org');
  const free = screen.getByRole('region', { name: 'Free days' });
  expect(free).toHaveTextContent('The first 14 days are free, once per account; with a card, also once per card.');
  expect(free).toHaveTextContent(
    'If you were invited with a letter, your free days need no card and start when you choose. '
    + 'Before they end, Loore tells you; when they end, it offers a subscription. Nothing is charged unless you choose it then.');
  expect(free).toHaveTextContent(
    'Without a letter, the free days start with a subscription: your card is charged when they end, unless you cancel before.');
  const paying = screen.getByRole('region', { name: 'Paying and cancelling' });
  expect(paying).toHaveTextContent('A subscription is paid monthly and renews until you cancel it.');
  expect(paying).toHaveTextContent(
    'A cancelled subscription runs to the end of the period you paid for.');
  // Under the levels, the monthly limit, without an amount (the
  // first-visit stories, 2026-12-14).
  const limit = screen.getByTestId('pricing-monthly-limit');
  expect(limit).toHaveTextContent(
    'Each level has a monthly limit on AI use, set well above everyday use. If you reach it, '
    + 'new AI requests pause until the limit resets, and Loore tells you the date.');
  expect(limit.textContent).not.toMatch(/\d|\$/);
  expect(supporter.compareDocumentPosition(limit) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(limit.compareDocumentPosition(free) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // The lower price is asked for, never named; no badge, no "popular".
  expect(container).not.toHaveTextContent('Reduced');
  expect(container).not.toHaveTextContent('$12');
  expect(container).not.toHaveTextContent(/popular/i);
  expect(screen.getByRole('link', { name: 'Loore' })).toHaveAttribute('href', '/landing');
});

test('other settings on the server, other amounts on the page', async () => {
  mockAnswer = ok({
    ...ANSWER, currency: 'eur', free_days: 10, contact_email: 'prices@example.org',
    levels: [{ level: 'standard', amount_cents: 2550 }, { level: 'supporter', amount_cents: 8000 }],
  });
  const { container } = page();
  const eur = (n, digits) => new Intl.NumberFormat(undefined, {
    style: 'currency', currency: 'EUR', minimumFractionDigits: digits,
  }).format(n);
  expect(await screen.findByRole('region', { name: 'Standard' }))
    .toHaveTextContent(`${eur(25.5, 2)} a month`);
  expect(screen.getByRole('region', { name: 'Supporter' }))
    .toHaveTextContent(`${eur(80, 0)} a month`);
  expect(container).not.toHaveTextContent(usd(30));
  expect(container).toHaveTextContent('The first 10 days are free, once per account; with a card, also once per card.');
  expect(container).toHaveTextContent('Write to prices@example.org for a code.');
});

test('a failed load says so in one sentence, with no prices', async () => {
  for (const answer of [failed(500), failed(null), ok({ levels: [] })]) {
    mockAnswer = answer;
    const { container, unmount } = page();
    expect(await screen.findByRole('alert')).toHaveTextContent(LOAD_FAILED);
    expect(screen.getByRole('heading', { level: 1, name: 'Pricing' })).toBeInTheDocument();
    expect(container).not.toHaveTextContent('Standard');
    expect(container).not.toHaveTextContent('$');
    unmount();
  }
});

test('payments off (the route is not there): the page goes where an unknown address goes', async () => {
  mockAnswer = failed(404);
  page();
  expect(await screen.findByText('root-page')).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Pricing' })).toBeNull();
});

test('nothing shows before the answer', () => {
  page();
  expect(screen.queryByRole('heading', { name: 'Pricing' })).toBeNull();
  expect(screen.queryByText(/a month/)).toBeNull();
});

test('a person whose free days are their own sees their days, with no card', async () => {
  mockUser = {
    id: 5, username: 'mara',
    free_period: { state: 'not_started', days: 21, paths: {} },
  };
  mockAnswer = ok(ANSWER);
  page();
  const free = await screen.findByRole('region', { name: 'Free days' });
  expect(free).toHaveTextContent(
    'Your 21 free days need no card. Before they end, Loore tells you; when they end, it offers a subscription. '
    + 'Nothing is charged unless you choose it then.');
  expect(free).not.toHaveTextContent('Without a letter');
  expect(free).not.toHaveTextContent('14');
  expect(screen.getByRole('link', { name: 'Loore' })).toHaveAttribute('href', '/');
});

test('signed in without free days of their own: the general words', async () => {
  mockUser = { id: 6, username: 'ana', free_period: { state: 'ended', days: 14 } };
  mockAnswer = ok(ANSWER);
  page();
  const free = await screen.findByRole('region', { name: 'Free days' });
  expect(free).toHaveTextContent('The first 14 days are free, once per account; with a card, also once per card.');
});

test('while the user is still loading, nothing shows', async () => {
  mockUserLoading = true;
  mockAnswer = ok(ANSWER);
  page();
  await act(async () => {});
  expect(mockGets).toEqual(['/pricing']);
  expect(screen.queryByRole('heading', { name: 'Pricing' })).toBeNull();
});

test('letters off on this server: no sentence about letters, only the card trial', async () => {
  mockAnswer = ok({ ...ANSWER, letters: false });
  page();
  const free = await screen.findByRole('region', { name: 'Free days' });
  expect(free).toHaveTextContent('The first 14 days are free, once per account; with a card, also once per card.');
  expect(free).toHaveTextContent(
    'They start with a subscription: your card is charged when they end, unless you cancel before.');
  expect(free).not.toHaveTextContent(/letter/i);
  expect(free).not.toHaveTextContent('no card');
});

test('new accounts without a letter need no card either (the uninvited sign-up\'s switch)', async () => {
  mockAnswer = ok({ ...ANSWER, uninvited_without_card: true });
  page();
  const free = await screen.findByRole('region', { name: 'Free days' });
  expect(free).toHaveTextContent(
    "A new account's free days need no card and start when you choose. "
    + 'Before they end, Loore tells you; when they end, it offers a subscription. Nothing is charged unless you choose it then.');
  expect(free).not.toHaveTextContent(/letter/i);
  expect(free).not.toHaveTextContent('your card is charged');
});
