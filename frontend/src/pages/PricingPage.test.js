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
import { EVERY_LEVEL_ITEMS, LOAD_FAILED } from '../utils/pricing';
import { LEVELS_INCLUDE_TEXT } from '../utils/subscription';

const ANSWER = {
  currency: 'usd',
  levels: [{ level: 'standard', amount_cents: 3000 },
    { level: 'supporter', amount_cents: 9900 }],
  free_days: 14,
  contact_email: 'info@loore.org',
  letters: true,
  // The server's UNINVITED_FREE_PERIOD off (its default): a person without
  // a letter joins the waiting list first.
  open_sign_up: false,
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
    "The same Loore, with the same limits. You support Loore's larger vision and pay for the reduced subscriptions of people who can't afford the Standard price.");
  expect(container).toHaveTextContent(
    'Need a lower price? Write to info@loore.org for a code. No proof needed.');
  expect(screen.getByRole('link', { name: 'info@loore.org' }))
    .toHaveAttribute('href', 'mailto:info@loore.org');
  const free = screen.getByRole('region', { name: 'Free days' });
  expect(free).toHaveTextContent('The first 14 days are free, once per account.');
  expect(free).toHaveTextContent(
    'With an invitation, your free days need no card and start when you choose. '
    + 'Before they end, Loore tells you; when they end, it offers a subscription. Nothing is charged unless you choose it then.');
  // Peter's words (2026-12-14), the switch off.
  expect(free).toHaveTextContent(
    'Without an invitation, you can join the waiting list. When you are let in, you get the same free days, with no card.');
  expect(free).not.toHaveTextContent(/card is charged|once per card|trial/);
  // No letter is named on a public page (Peter, 2026-12-14).
  expect(container).not.toHaveTextContent(/letter/i);
  const paying = screen.getByRole('region', { name: 'Paying and cancelling' });
  expect(paying).toHaveTextContent('A subscription is paid monthly and renews until you cancel it.');
  expect(paying).toHaveTextContent(
    'A cancelled subscription runs to the end of the period you paid for.');
  // Under the levels, the monthly limit, without an amount (the
  // first-visit stories, 2026-12-14).
  const include = screen.getByTestId('pricing-levels-include');
  expect(include.textContent).toBe(
    'Replies come from the strongest models of Anthropic or OpenAI, whichever you choose, '
    + 'with no daily or weekly limit on messages.');
  expect(include.textContent).toBe(LEVELS_INCLUDE_TEXT);
  expect(include.textContent).not.toMatch(/\d|\$/);
  const limit = screen.getByTestId('pricing-monthly-limit');
  // Its own paragraph, directly before the monthly-limit sentence.
  expect(include).not.toBe(limit);
  expect(include.nextElementSibling).toBe(limit);
  expect(supporter.compareDocumentPosition(include) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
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
  expect(container).toHaveTextContent('The first 10 days are free, once per account.');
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
  expect(free).not.toHaveTextContent('Without an invitation');
  expect(free).not.toHaveTextContent('14');
  expect(screen.getByRole('link', { name: 'Loore' })).toHaveAttribute('href', '/');
});

test('signed in without free days of their own: the general words', async () => {
  mockUser = { id: 6, username: 'ana', free_period: { state: 'ended', days: 14 } };
  mockAnswer = ok(ANSWER);
  page();
  const free = await screen.findByRole('region', { name: 'Free days' });
  expect(free).toHaveTextContent('The first 14 days are free, once per account.');
});

test('while the user is still loading, nothing shows', async () => {
  mockUserLoading = true;
  mockAnswer = ok(ANSWER);
  page();
  await act(async () => {});
  expect(mockGets).toEqual(['/pricing']);
  expect(screen.queryByRole('heading', { name: 'Pricing' })).toBeNull();
});

test('letters off on this server: no free days to name (the server sends 0)', async () => {
  // No card trial (Peter, 2026-12-14): without letters there are no free
  // days, and the page has no Free days section.
  mockAnswer = ok({ ...ANSWER, letters: false, free_days: 0 });
  const { container } = page();
  expect(await screen.findByRole('region', { name: 'Paying and cancelling' })).toBeInTheDocument();
  expect(screen.queryByRole('region', { name: 'Free days' })).toBeNull();
  expect(container).not.toHaveTextContent(/letter|card is charged|trial/i);
});

test('letters off with days sent anyway: the days, nothing about letters or cards', async () => {
  mockAnswer = ok({ ...ANSWER, letters: false });
  page();
  const free = await screen.findByRole('region', { name: 'Free days' });
  expect(free).toHaveTextContent('The first 14 days are free, once per account.');
  expect(free).not.toHaveTextContent(/letter/i);
  expect(free).not.toHaveTextContent(/card/);
});

test('the switch on: without an invitation, the same free days start at sign-up, with no card', async () => {
  // Peter's words (2026-12-14), the switch on.
  mockAnswer = ok({ ...ANSWER, open_sign_up: true });
  page();
  const free = await screen.findByRole('region', { name: 'Free days' });
  expect(free).toHaveTextContent(
    'With an invitation, your free days need no card and start when you choose. '
    + 'Before they end, Loore tells you; when they end, it offers a subscription. Nothing is charged unless you choose it then.');
  expect(free).toHaveTextContent(
    'Without an invitation, the same free days start when you sign up, with no card.');
  expect(free).not.toHaveTextContent(/letter/i);
  expect(free).not.toHaveTextContent('waiting list');
  expect(free).not.toHaveTextContent(/card is charged|trial/);
});

test('an older server\'s uninvited_without_card is not read', async () => {
  mockAnswer = ok({ ...ANSWER, uninvited_without_card: true });
  page();
  const free = await screen.findByRole('region', { name: 'Free days' });
  expect(free).toHaveTextContent('Without an invitation, you can join the waiting list.');
});

test('the list of what every level includes: its heading, then the seven items in order, before the levels', async () => {
  mockAnswer = ok(ANSWER);
  await act(async () => { page(); });
  const region = screen.getByRole('region', { name: 'Every level includes' });
  const items = Array.from(region.querySelectorAll('li')).map((li) => li.textContent);
  expect(items).toEqual([
    'Voice mode and Text mode: speak or write, and Loore replies',
    'A profile of you, your intentions and your to-dos, kept up to date from what you say, for you to read and correct',
    'Glean: a few posts worth your attention from the Community Archive',
    'Your past brought in: notes, tweets, earlier AI conversations, PDFs',
    'References: pages, posts and PDFs by others that you save',
    'iPhone and Android apps, in testing now',
    'Your writing is yours: export or delete it at any time',
  ]);
  expect(items).toEqual(EVERY_LEVEL_ITEMS);
  expect(region.textContent).not.toMatch(/\$/);
  const title = screen.getByRole('heading', { level: 1 });
  const standard = screen.getByRole('region', { name: 'Standard' });
  expect(title.compareDocumentPosition(region) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(region.compareDocumentPosition(standard) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
