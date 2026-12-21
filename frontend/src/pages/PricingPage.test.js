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
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import PricingPage from './PricingPage';
import { FIND_YOUR_PEOPLE_ID } from './VisionPage';
import { EVERY_LEVEL_ITEMS, LOAD_FAILED, MODELS_ITEM } from '../utils/pricing';
import { LEVELS_INCLUDE_TEXT, LEVEL_NOTES } from '../utils/subscription';

const ANSWER = {
  currency: 'usd',
  levels: [{ level: 'standard', amount_cents: 3000 },
    { level: 'supporter', amount_cents: 9900 }],
  reduced_amount_cents: 1500,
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
      <Route path="/vision" element={<div>vision-page</div>} />
    </Routes>
  </MemoryRouter>,
);

// The free days' item, and its note's card opened as a tap or a click
// opens it (LinkPreviews, the invitation letter's notes).
const freeItem = () => screen.getByTestId('pricing-free-days');
const openNote = () => {
  const words = within(freeItem()).getByRole('button');
  act(() => { fireEvent.click(words); });
  return screen.getByRole('tooltip');
};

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
  expect(standard).toHaveTextContent(`${usd(30)} / month`);
  expect(standard).toHaveTextContent('plus tax where it applies');
  expect(standard).toHaveTextContent(
    'Loore with AI replies, Voice mode and your profile kept up to date.');
  const supporter = screen.getByRole('region', { name: 'Supporter' });
  expect(supporter).toHaveTextContent(`${usd(99)} / month`);
  expect(supporter).toHaveTextContent('plus tax where it applies');
  // Supporter's card says the first sentence of Settings' note; the rest
  // is its own checklist.
  expect(supporter).toHaveTextContent('The same Loore, with the same limits.');
  expect(supporter).not.toHaveTextContent('pay for the reduced subscriptions');
  expect(supporter).toHaveTextContent('Everything in Standard, and:');
  // The old line is gone from the page; the Reduced card replaces it.
  expect(container).not.toHaveTextContent('Need a lower price?');
  expect(screen.getByRole('link', { name: 'write to us' }))
    .toHaveAttribute('href', 'mailto:info@loore.org');
  // The free days: Standard's first item; the rest in its note, closed
  // until opened (Peter, 2026-12-18), and no Free days section.
  expect(freeItem().textContent).toBe('The first 14 days are free, once per account1');
  expect(standard).toContainElement(freeItem());
  expect(screen.queryByRole('region', { name: 'Free days' })).toBeNull();
  expect(screen.queryByRole('tooltip')).toBeNull();
  expect(container).not.toHaveTextContent('With an invitation');
  const note = openNote();
  expect(note).toHaveTextContent(
    'With an invitation, your free days need no card and start when you choose. '
    + 'Before they end, Loore tells you; when they end, it offers a subscription. Nothing is charged unless you choose it then.');
  // Peter's words (2026-12-14), the switch off.
  expect(note).toHaveTextContent(
    'Without an invitation, you can join the waiting list. When you are let in, you get the same free days, with no card required.');
  expect(note).not.toHaveTextContent(/card is charged|once per card|trial/);
  // No letter is named on a public page (Peter, 2026-12-14).
  expect(container).not.toHaveTextContent(/letter/i);
  const paying = screen.getByRole('region', { name: 'Paying and cancelling' });
  expect(paying).toHaveTextContent('A subscription is paid monthly and renews until you cancel it.');
  expect(paying).toHaveTextContent(
    'A cancelled subscription runs to the end of the period you paid for.');
  // The subscribe page's sentence on the models is Standard's first item,
  // shortened, and no longer a paragraph under the levels.
  const include = screen.getByTestId('pricing-levels-include');
  expect(include.textContent).toBe(
    'Replies from the strongest models of Anthropic or OpenAI, whichever you choose, '
    + 'with no daily or weekly limit on messages');
  expect(include.textContent).not.toMatch(/\d|\$/);
  expect(standard).toContainElement(include);
  expect(container).not.toHaveTextContent(LEVELS_INCLUDE_TEXT);
  // Under the levels, the monthly limit, without an amount (the
  // first-visit stories, 2026-12-14).
  const limit = screen.getByTestId('pricing-monthly-limit');
  expect(limit).toHaveTextContent(
    'Each level has a monthly limit on AI use, set well above everyday use. If you reach it, '
    + 'new AI requests pause until the limit resets, and Loore tells you the date.');
  expect(limit.textContent).not.toMatch(/\d|\$/);
  expect(supporter.compareDocumentPosition(limit) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(limit.compareDocumentPosition(paying) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // The reduced price is asked for, never named; no badge, no "popular".
  expect(screen.getByRole('region', { name: 'Reduced' })).toBeInTheDocument();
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
    .toHaveTextContent(`${eur(25.5, 2)} / month`);
  expect(screen.getByRole('region', { name: 'Supporter' }))
    .toHaveTextContent(`${eur(80, 0)} / month`);
  expect(container).not.toHaveTextContent(usd(30));
  expect(freeItem().textContent).toBe('The first 10 days are free, once per account1');
  expect(screen.getByRole('link', { name: 'write to us' }))
    .toHaveAttribute('href', 'mailto:prices@example.org');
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
  expect(screen.queryByText(/\/ month/)).toBeNull();
});

test('a person whose free days are their own sees their days, with no card', async () => {
  mockUser = {
    id: 5, username: 'mara',
    free_period: { state: 'not_started', days: 21, paths: {} },
  };
  mockAnswer = ok(ANSWER);
  await act(async () => { page(); });
  expect(freeItem().textContent).toBe('Your 21 free days need no card1');
  const note = openNote();
  expect(note.textContent).toBe(
    'Before they end, Loore tells you; when they end, it offers a subscription. '
    + 'Nothing is charged unless you choose it then.');
  expect(note).not.toHaveTextContent('Without an invitation');
  expect(screen.getByTestId('pricing-card-standard')).not.toHaveTextContent('14 days');
  expect(screen.getByRole('link', { name: 'Loore' })).toHaveAttribute('href', '/');
});

test('signed in without free days of their own: the general words', async () => {
  mockUser = { id: 6, username: 'ana', free_period: { state: 'ended', days: 14 } };
  mockAnswer = ok(ANSWER);
  await act(async () => { page(); });
  expect(freeItem().textContent).toBe('The first 14 days are free, once per account1');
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
  // days, and Standard's list has no item for them.
  mockAnswer = ok({ ...ANSWER, letters: false, free_days: 0 });
  const { container } = page();
  expect(await screen.findByRole('region', { name: 'Paying and cancelling' })).toBeInTheDocument();
  expect(screen.queryByTestId('pricing-free-days')).toBeNull();
  expect(screen.getByTestId('pricing-includes').querySelectorAll('li')).toHaveLength(8);
  expect(container).not.toHaveTextContent(/free/i);
  expect(container).not.toHaveTextContent(/letter|card is charged|trial/i);
});

test('letters off with days sent anyway: the days, nothing about letters or cards', async () => {
  mockAnswer = ok({ ...ANSWER, letters: false });
  await act(async () => { page(); });
  expect(freeItem().textContent).toBe('The first 14 days are free, once per account');
  // Nothing more to say: plain words, no note to open.
  expect(within(freeItem()).queryByRole('button')).toBeNull();
  expect(screen.getByTestId('pricing-card-standard')).not.toHaveTextContent(/letter|card/i);
});

test('the switch on: without an invitation, the same free days start at sign-up, with no card', async () => {
  // Peter's words (2026-12-14), the switch on.
  mockAnswer = ok({ ...ANSWER, open_sign_up: true });
  await act(async () => { page(); });
  const free = openNote();
  expect(free).toHaveTextContent(
    'With an invitation, your free days need no card and start when you choose. '
    + 'Before they end, Loore tells you; when they end, it offers a subscription. Nothing is charged unless you choose it then.');
  expect(free).toHaveTextContent(
    'Without an invitation, the same free days start when you sign up, with no card required.');
  expect(free).not.toHaveTextContent(/letter/i);
  expect(free).not.toHaveTextContent('waiting list');
  expect(free).not.toHaveTextContent(/card is charged|trial/);
});

test('an older server\'s uninvited_without_card is not read', async () => {
  mockAnswer = ok({ ...ANSWER, uninvited_without_card: true });
  await act(async () => { page(); });
  const free = openNote();
  expect(free).toHaveTextContent('Without an invitation, you can join the waiting list.');
});

test('the levels are cards, one per level the server sends, in its order', async () => {
  mockAnswer = ok(ANSWER);
  await act(async () => { page(); });
  const cards = screen.getAllByTestId(/^pricing-card-/);
  expect(cards.map((c) => c.getAttribute('data-testid')))
    .toEqual(['pricing-card-standard', 'pricing-card-supporter']);
  expect(cards[0].parentElement).toBe(cards[1].parentElement);
  // The layout (index.css) reads the count: side by side on a wide screen.
  expect(cards[0].parentElement).toHaveClass('loore-pricing-levels');
  expect(cards[0].parentElement).toHaveAttribute('data-count', '3');
  // Each card: its name as a heading, the line, the price, the tax note.
  cards.forEach((card) => {
    expect(within(card).getByRole('heading', { level: 2 })).toBeInTheDocument();
    expect(card).toHaveTextContent('plus tax where it applies');
  });
  // No section of its own for what every level includes, no badge.
  expect(screen.queryByRole('region', { name: 'Every level includes' })).toBeNull();
  expect(screen.queryByText('Every level includes')).toBeNull();
  const title = screen.getByRole('heading', { level: 1 });
  expect(title.compareDocumentPosition(cards[0]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test('the price: the amount, then " / month", the tax note under it', async () => {
  mockAnswer = ok(ANSWER);
  await act(async () => { page(); });
  const price = screen.getByTestId('pricing-price-standard');
  expect(price.textContent).toBe(`${usd(30)} / month`);
  expect(price.firstChild.textContent).toBe(usd(30));
  expect(price.nextElementSibling.textContent).toBe('plus tax where it applies');
  expect(screen.getByTestId('pricing-price-supporter').textContent).toBe(`${usd(99)} / month`);
  // No other way of saying it on the page ("a monthly limit" is not one).
  expect(screen.queryByText(/a month\b/)).toBeNull();
});

test("Standard's checklist: the models, then what every level includes, each with a check mark", async () => {
  mockAnswer = ok(ANSWER);
  await act(async () => { page(); });
  const standard = screen.getByRole('region', { name: 'Standard' });
  const list = within(standard).getByRole('list');
  expect(list).toBe(screen.getByTestId('pricing-includes'));
  const items = within(list).getAllByRole('listitem');
  expect(items.map((li) => li.textContent)).toEqual([
    'The first 14 days are free, once per account1',
    'Replies from the strongest models of Anthropic or OpenAI, whichever you choose, with no daily or weekly limit on messages',
    'Voice mode and Text mode: speak or write, and Loore replies',
    'A profile of you, your intentions and your to-dos, kept up to date from what you say, for you to read and correct',
    "Glean: from the day's tweets, news and world risks, the few items you actually care about",
    'Your past brought in: notes, tweets, earlier AI conversations, PDFs',
    "References: save a page, post or PDF by someone else, and Loore's replies can draw on it",
    'iPhone and Android apps, in testing now',
    'Your writing is yours: export or delete it at any time',
  ]);
  expect(items.slice(1).map((li) => li.textContent)).toEqual([MODELS_ITEM, ...EVERY_LEVEL_ITEMS]);
  items.forEach((li) => {
    const svg = li.querySelector('svg');
    expect(svg).not.toBeNull();
    expect(svg).toHaveAttribute('aria-hidden', 'true');
  });
  // Standard has no "Everything in" line.
  expect(standard).not.toHaveTextContent('Everything in');
  expect(list.textContent).not.toMatch(/\$/);
});

test("Supporter: \"Everything in Standard, and:\", then its two items, the first linking to the vision", async () => {
  mockAnswer = ok(ANSWER);
  await act(async () => { page(); });
  const supporter = screen.getByRole('region', { name: 'Supporter' });
  const lead = within(supporter).getByText('Everything in Standard, and:');
  const list = within(supporter).getByRole('list');
  expect(lead.nextElementSibling).toBe(list);
  const items = within(list).getAllByRole('listitem');
  expect(items.map((li) => li.textContent)).toEqual([
    "You make Loore's larger vision more likely",
    "You support the reduced subscriptions of people who can't afford the Standard price",
  ]);
  const link = within(items[0]).getByRole('link', { name: 'larger vision' });
  // Step 04 of the vision page, "Find your people." (Peter, 2026-12-18).
  expect(link).toHaveAttribute('href', `/vision#${FIND_YOUR_PEOPLE_ID}`);
  expect(link).toHaveAttribute('href', '/vision#find-your-people');
  items.forEach((li) => {
    expect(li.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
  });
  // The link opens the public vision page.
  await act(async () => { link.click(); });
  expect(screen.getByText('vision-page')).toBeInTheDocument();
});

test('one level only: one card, the column as wide as the text', async () => {
  mockAnswer = ok({ ...ANSWER, levels: [{ level: 'standard', amount_cents: 3000 }] });
  await act(async () => { page(); });
  const cards = screen.getAllByTestId(/^pricing-card-/);
  expect(cards).toHaveLength(1);
  expect(cards[0].parentElement).toHaveAttribute('data-count', '2');
  expect(screen.queryByRole('region', { name: 'Supporter' })).toBeNull();
  expect(screen.queryByText(/Everything in/)).toBeNull();
  expect(screen.getByTestId('pricing-includes').querySelectorAll('li')).toHaveLength(9);
  expect(screen.getByTestId('pricing-monthly-limit')).toBeInTheDocument();
});

test('another level, were one served: its note and "Everything in Standard", no items', async () => {
  mockAnswer = ok({ ...ANSWER, levels: [...ANSWER.levels, { level: 'discounted', amount_cents: 1500 }] });
  await act(async () => { page(); });
  const card = screen.getByTestId('pricing-card-discounted');
  expect(card).toHaveTextContent(LEVEL_NOTES.discounted);
  expect(within(card).getByText('Everything in Standard')).toBeInTheDocument();
  expect(within(card).queryByRole('list')).toBeNull();
  expect(card.parentElement).toHaveAttribute('data-count', '4');
});

test('payments not open yet: the cards, and "Subscriptions are not open yet." where it was', async () => {
  mockAnswer = ok({ ...ANSWER, payments_open: false });
  const { container } = page();
  const paying = await screen.findByRole('region', { name: 'Paying and cancelling' });
  expect(paying).toHaveTextContent(
    'A subscription is paid monthly and renews until you cancel it. Subscriptions are not open yet.');
  expect(paying).not.toHaveTextContent('Stripe');
  expect(screen.getAllByTestId(/^pricing-card-/)).toHaveLength(2);
  // No way to pay: the only button is the free days' note.
  const buttons = Array.from(container.querySelectorAll('button'));
  expect(buttons).toHaveLength(1);
  expect(buttons[0]).toHaveClass('loore-note');
});

test("the free days' note: closed by default, opened by the keyboard's focus, a click or a tap, closed by Escape", async () => {
  mockAnswer = ok(ANSWER);
  await act(async () => { page(); });
  const words = within(freeItem()).getByRole('button', { name: 'Note: The first 14 days are free, once per account' });
  // A small "1" as an upper index after the words (Peter, 2026-12-18).
  expect(words).toHaveClass('loore-pricing-note');
  expect(words.textContent).toBe('1');
  expect(words.parentElement.tagName).toBe('SUP');
  expect(screen.queryByRole('tooltip')).toBeNull();
  // The keyboard: a key, then the focus on the words.
  act(() => { fireEvent.keyDown(window, { key: 'Tab' }); });
  act(() => { words.focus(); });
  const note = screen.getByRole('tooltip');
  expect(note).toHaveTextContent('Without an invitation, you can join the waiting list.');
  expect(words.getAttribute('aria-describedby')).toBe(note.id);
  act(() => { fireEvent.keyDown(window, { key: 'Escape' }); });
  expect(screen.queryByRole('tooltip')).toBeNull();
  expect(words).not.toHaveAttribute('aria-describedby');
  // A click (or a tap) opens it too.
  act(() => { fireEvent.click(words); });
  expect(screen.getByRole('tooltip')).toBeInTheDocument();
});

const cardOrder = (container) => Array.from(container.querySelectorAll('.loore-pricing-card'))
  .map((c) => within(c).getByRole('heading', { level: 2 }).textContent);

test('three cards: Reduced first, then Standard, then Supporter', async () => {
  mockAnswer = ok(ANSWER);
  const { container } = page();
  await screen.findByRole('heading', { level: 1, name: 'Pricing' });
  expect(cardOrder(container)).toEqual(['Reduced', 'Standard', 'Supporter']);
});

test('the Reduced card: built as the others, with its amount, a checklist and a mail link, no button', async () => {
  mockAnswer = ok(ANSWER);
  await act(async () => { page(); });
  const card = screen.getByRole('region', { name: 'Reduced' });
  expect(card).toHaveTextContent('The same Loore as Standard, with the same limits.');
  expect(screen.getByTestId('pricing-price-reduced').textContent).toBe(`${usd(15)} / month`);
  expect(card).toHaveTextContent('plus tax where it applies');
  const items = within(screen.getByTestId('pricing-list-reduced')).getAllByRole('listitem');
  expect(items.map((li) => li.textContent)).toEqual([
    'Loore exists to help people find and realise their own potential',
    'That should not depend on what you can afford',
    'If the Standard price is too much for you, write to us for a code',
    'No proof needed',
  ]);
  expect(within(card).getByRole('link', { name: 'write to us' }))
    .toHaveAttribute('href', 'mailto:info@loore.org');
  expect(within(card).queryByRole('button')).toBeNull();
});

test('no "US" before the dollar sign on any card', async () => {
  mockAnswer = ok(ANSWER);
  const { container } = page();
  await screen.findByRole('heading', { level: 1, name: 'Pricing' });
  ['reduced', 'standard', 'supporter'].forEach((level) => {
    expect(screen.getByTestId(`pricing-price-${level}`).textContent).not.toMatch(/US/);
  });
  expect(container).toHaveTextContent(`${usd(15)} / month`);
});

test('the Reduced card from a server without its amount: no amount row', async () => {
  const { reduced_amount_cents: omitted, ...older } = ANSWER;
  mockAnswer = ok(older);
  await act(async () => { page(); });
  const card = screen.getByRole('region', { name: 'Reduced' });
  expect(screen.queryByTestId('pricing-price-reduced')).toBeNull();
  expect(card).not.toHaveTextContent('plus tax');
  expect(within(card).getAllByRole('listitem')).toHaveLength(4);
});

test('the Reduced card without a contact address: plain words, no link', async () => {
  mockAnswer = ok({ ...ANSWER, contact_email: null });
  await act(async () => { page(); });
  const card = screen.getByRole('region', { name: 'Reduced' });
  expect(card).toHaveTextContent('If the Standard price is too much for you, write to us for a code');
  expect(within(card).queryByRole('link')).toBeNull();
});

test('a footnote says that prices may change', async () => {
  mockAnswer = ok(ANSWER);
  await act(async () => { page(); });
  const note = screen.getByTestId('pricing-footnote');
  expect(note.textContent).toBe('Prices may change. If you subscribe, the price you pay '
    + 'changes only after we have told you by email.');
  const supporter = screen.getByRole('region', { name: 'Supporter' });
  expect(supporter.compareDocumentPosition(note) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
