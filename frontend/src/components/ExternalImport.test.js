// The cards of "Add from other sources" (on the Import page until
// 2026-12-10, Peter: the Import page takes the person's own writing only;
// a section of the References page until 2026-12-16, since then inside its
// Save a reference dialog). Each card says what it saves is a reference
// and points own writing to the Import page; the Chrome clipper keeps its
// gate (External references on); new references from a background fetch
// reach the list on the page. The cards' state is the page's
// (useReferenceSources), so the harness here holds it as the page does.
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), delete: jest.fn() },
}));
let mockUser = { id: 1 };
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));

import React from 'react';
import { render, screen, within, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import api from '../api';
import ExternalImport from './ExternalImport';
import useReferenceSources from '../hooks/useReferenceSources';

function Harness({ onItemsChanged, scrollTo }) {
  const sources = useReferenceSources({ onItemsChanged });
  return <ExternalImport sources={sources} scrollTo={scrollTo} />;
}

let total = 0;
beforeEach(() => {
  mockUser = { id: 1 };
  total = 0;
  api.get.mockReset();
  api.post.mockReset();
  api.get.mockImplementation((path) => {
    if (path === '/external/items') {
      return Promise.resolve({ data: { items: [], counts: { community_archive: total } } });
    }
    if (path === '/external/tokens') return Promise.resolve({ data: { tokens: [] } });
    return Promise.resolve({ data: { configured: true, connected: false } });
  });
  Element.prototype.scrollIntoView = jest.fn();
});

function renderSources(entry = '/references', props = {}) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Harness {...props} />
    </MemoryRouter>,
  );
}

const card = (title) => screen.getByRole('heading', { level: 3, name: title }).parentElement;

test('the Community Archive saves someone\'s tweets as references; own tweets go to Import', async () => {
  renderSources();
  const ca = card('Community Archive');
  expect(ca).toHaveTextContent(
    "Save someone's tweets from the open Community Archive, which holds the tweets of every account "
    + 'that donated its archive. They are saved as references. To bring in your own tweets as your '
    + 'writing, use the Import page.',
  );
  expect(within(ca).getByRole('link', { name: 'Import page' })).toHaveAttribute('href', '/import');
  expect(await screen.findByRole('button', { name: 'Connect X' })).toBeInTheDocument();
  // Nothing of the old Import page section: its title, counts, shortcut
  expect(screen.queryByText('Import References')).toBeNull();
  expect(screen.queryByText(/Cmd\+K/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'View references' })).toBeNull();
});

test('the X card says bookmarks are saved as references', async () => {
  renderSources();
  const x = await waitFor(() => card('X Bookmarks'));
  expect(x).toHaveAttribute('id', 'x-bookmarks');
  expect(await within(x).findByText(/save your X bookmarks here as\s+references/)).toBeInTheDocument();
});

// Since 2026-12-11 a PDF by someone else is saved from the page's plus,
// beside a link (SaveReferenceModal.test.js); the sources hold the
// connections only.
test('no PDF card among the sources', async () => {
  renderSources();
  await screen.findByRole('button', { name: 'Connect X' });
  expect(screen.queryByRole('heading', { name: 'A PDF by someone else' })).toBeNull();
  expect(screen.queryByLabelText('Choose a PDF')).toBeNull();
  expect(document.getElementById('pdf')).toBeNull();
});

test('the Chrome clipper shows only with External references on, as before', async () => {
  const { unmount } = renderSources();
  await screen.findByRole('button', { name: 'Connect X' });
  expect(screen.queryByRole('heading', { name: 'Chrome clipper' })).toBeNull();
  unmount();
  mockUser = { id: 1, external_content_enabled: true };
  renderSources();
  expect(card('Chrome clipper')).toHaveAttribute('id', 'clipper');
  expect(screen.getByRole('button', { name: 'Create token' })).toBeInTheDocument();
});

test('the clipper\'s install steps sit in a closed "For developers" disclosure', async () => {
  mockUser = { id: 1, external_content_enabled: true };
  renderSources();
  const clipper = card('Chrome clipper');
  const details = within(clipper).getByText('For developers').closest('details');
  expect(details).not.toHaveAttribute('open');
  // The developer steps are inside it; the rest of the card is outside.
  expect(within(details).getByText(/turn on Developer mode/)).toBeInTheDocument();
  expect(within(details).getByText('extension/')).toBeInTheDocument();
  expect(within(clipper).getByText(/Save any open tab into your references/).closest('details')).toBeNull();
  expect(within(details).getByText(/press Connect/)).toBeInTheDocument();
  expect(within(clipper).getByRole('button', { name: 'Create token' })).toBeInTheDocument();
  // Before the disclosure, outside it: no store install yet (the
  // first-visit stories, 2026-12-14).
  const store = within(clipper).getByText('The clipper is not in the Chrome Web Store yet.');
  expect(store.closest('details')).toBeNull();
  expect(store.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(clipper).queryByRole('link', { name: /Chrome Web Store/ })).toBeNull();
});

// The server's CLIPPER_WEB_STORE_URL (Peter, 2026-12-14), "" by default:
// set, the card links to the store instead of saying the clipper is not
// there, and the connect step follows the link; the developer steps stay
// in the closed disclosure.
describe('the clipper in the Chrome Web Store', () => {
  const STORE = 'https://chromewebstore.google.com/detail/example';

  test('an empty setting: the sentence, no link', () => {
    mockUser = { id: 1, external_content_enabled: true, clipper_web_store_url: '' };
    renderSources();
    const clipper = card('Chrome clipper');
    expect(within(clipper).getByText('The clipper is not in the Chrome Web Store yet.')).toBeInTheDocument();
    expect(within(clipper).queryByRole('link', { name: /Chrome Web Store/ })).toBeNull();
  });

  test('set: the link to it, then the connect step; the developer steps stay folded', () => {
    mockUser = { id: 1, external_content_enabled: true, clipper_web_store_url: STORE };
    renderSources();
    const clipper = card('Chrome clipper');
    expect(within(clipper).queryByText('The clipper is not in the Chrome Web Store yet.')).toBeNull();
    const link = within(clipper).getByRole('link', { name: 'Install the clipper from the Chrome Web Store' });
    expect(link).toHaveAttribute('href', STORE);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link.closest('details')).toBeNull();
    const connect = within(clipper).getByText(/press Connect/);
    expect(connect.closest('details')).toBeNull();
    expect(link.compareDocumentPosition(connect) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(clipper).getAllByText(/press Connect/)).toHaveLength(1);
    const details = within(clipper).getByText('For developers').closest('details');
    expect(details).not.toHaveAttribute('open');
    expect(within(details).getByText(/turn on Developer mode/)).toBeInTheDocument();
    expect(connect.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

// The page turns a link's anchor (#x-bookmarks, #clipper, X's
// ?x_connect=…) into the card the dialog shows (ReferencesPage.test.js).
test('the card a link named is scrolled to', async () => {
  renderSources('/references', { scrollTo: 'x-bookmarks' });
  await waitFor(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalled());
  expect(Element.prototype.scrollIntoView.mock.instances[0]).toHaveAttribute('id', 'x-bookmarks');
});

test('no card named, no scrolling', async () => {
  renderSources('/references#x-bookmarks');
  await screen.findByRole('button', { name: 'Connect X' });
  expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled();
});

// The polls of a fetch replace the X status every few seconds; the dialog
// must not jump back to the card each time (the person may have scrolled
// by then).
test.each(['x-bookmarks', 'clipper'])(
  'the %s card is scrolled to once, not on every poll of a fetch', async (scrollTo) => {
    jest.useFakeTimers();
    mockUser = { id: 1, external_content_enabled: true };
    api.post.mockResolvedValue({ data: { task_id: 't', status: 'pending' } });
    renderSources('/references', { scrollTo });
    await act(async () => { await Promise.resolve(); });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Connect X' })).toBeInTheDocument());
    const afterLoad = Element.prototype.scrollIntoView.mock.calls.length;
    expect(afterLoad).toBeGreaterThan(0);

    const statusReads = () => api.get.mock.calls
      .filter(([p]) => p === '/external/twitter/status').length;
    const before = statusReads();
    fireEvent.change(screen.getByPlaceholderText('@username'), { target: { value: '@someone' } });
    fireEvent.click(screen.getByRole('button', { name: 'Fetch tweets' }));
    for (let tick = 0; tick < 4; tick += 1) {
      total += 5;
      // eslint-disable-next-line no-await-in-loop
      await act(async () => { jest.advanceTimersByTime(5000); });
    }
    // The polls ran (each read the X status again) and did not scroll.
    expect(statusReads() - before).toBeGreaterThanOrEqual(3);
    expect(Element.prototype.scrollIntoView.mock.calls.length).toBe(afterLoad);
    jest.useRealTimers();
  },
);

test('tweets from a Community Archive fetch reach the list as they arrive', async () => {
  jest.useFakeTimers();
  const onItemsChanged = jest.fn();
  api.post.mockResolvedValue({ data: { task_id: 't', status: 'pending' } });
  renderSources('/references', { onItemsChanged });
  await act(async () => { await Promise.resolve(); });
  fireEvent.change(screen.getByPlaceholderText('@username'), { target: { value: '@someone' } });
  fireEvent.click(screen.getByRole('button', { name: 'Fetch tweets' }));
  // "below" left on 2026-12-16: the list is not under the cards any more.
  expect(await screen.findByText(
    'Fetching in the background. The tweets appear in your references as they arrive.')).toBeInTheDocument();
  expect(api.post).toHaveBeenCalledWith('/external/community-archive/fetch', { username: '@someone' });

  // No new tweets yet: nothing to show
  await act(async () => { jest.advanceTimersByTime(5000); });
  expect(onItemsChanged).not.toHaveBeenCalled();
  // Twelve tweets arrived
  total = 12;
  await act(async () => { jest.advanceTimersByTime(5000); });
  await waitFor(() => expect(onItemsChanged).toHaveBeenCalledTimes(1));
  jest.useRealTimers();
});

// ── The person's own handle (A.184; Peter, 2026-12-11: "we need to
// explain the choice") ─────────────────────────────────────────────────
// Typing the X handle Loore knows is the person's asks first: as
// references they are searched and quoted and stay out of the profile; as
// entries, on the Import page, they also shape the profile and intentions.

function Where() {
  const loc = useLocation();
  return <div data-testid="where">{`${loc.pathname}${loc.hash}`}</div>;
}

function renderWithImport() {
  return render(
    <MemoryRouter initialEntries={['/references']}>
      <Routes>
        <Route path="/references" element={<Harness />} />
        <Route path="/import" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  );
}

const typeAndFetch = (handle) => {
  fireEvent.change(screen.getByPlaceholderText('@username'), { target: { value: handle } });
  fireEvent.click(screen.getByRole('button', { name: 'Fetch tweets' }));
};

test('the own handle asks before saving, in plain words', async () => {
  mockUser = { id: 1, own_tweets_handle: 'Alice_X' };
  renderSources();
  typeAndFetch(' @alice_x ');
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByRole('heading', { name: 'These are your own tweets' })).toBeInTheDocument();
  expect(dialog).toHaveTextContent(
    'As references, Loore can search and quote them, and they stay out of your profile. '
    + 'As entries, on the Import page, they also shape your profile and intentions.');
  expect(within(dialog).getByRole('button', { name: /^Save as references/ }))
    .toHaveTextContent('Loore saves them on this page.');
  expect(within(dialog).getByRole('button', { name: /^Import as entries/ }))
    .toHaveTextContent('Opens the Import page, where you confirm the import.');
  expect(api.post).not.toHaveBeenCalled();
});

test('"Save as references" saves them as before', async () => {
  mockUser = { id: 1, own_tweets_handle: 'alice_x' };
  api.post.mockResolvedValue({ data: { task_id: 't', status: 'pending' } });
  renderSources();
  typeAndFetch('@alice_x');
  fireEvent.click(within(await screen.findByRole('dialog'))
    .getByRole('button', { name: /^Save as references/ }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(
    '/external/community-archive/fetch', { username: '@alice_x' }));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(await screen.findByText(/The tweets appear in your references as they arrive/)).toBeInTheDocument();
});

test('"Import as entries" opens the Import page\'s card and saves nothing', async () => {
  mockUser = { id: 1, own_tweets_handle: 'alice_x' };
  renderWithImport();
  typeAndFetch('alice_x');
  fireEvent.click(within(await screen.findByRole('dialog'))
    .getByRole('button', { name: /^Import as entries/ }));
  expect(await screen.findByTestId('where')).toHaveTextContent('/import#own-tweets');
  expect(api.post).not.toHaveBeenCalled();
});

test('Escape or Cancel saves nothing', async () => {
  mockUser = { id: 1, own_tweets_handle: 'alice_x' };
  renderSources();
  typeAndFetch('alice_x');
  await screen.findByRole('dialog');
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
  typeAndFetch('alice_x');
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
});

test('someone else\'s handle is saved at once; so is any handle without a known X account', async () => {
  mockUser = { id: 1, own_tweets_handle: 'alice_x' };
  api.post.mockResolvedValue({ data: { task_id: 't', status: 'pending' } });
  const { unmount } = renderSources();
  typeAndFetch('@alice_x2');
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole('dialog')).toBeNull();
  unmount();
  mockUser = { id: 1, own_tweets_handle: null };
  renderSources();
  typeAndFetch('@alice_x');
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2));
  expect(screen.queryByRole('dialog')).toBeNull();
});

// The question opens inside the Save a reference dialog (since 2026-12-16),
// whose own Escape listens on the window: the question's Escape closes the
// question alone.
test('Escape closes the question, not the dialog it opened in', async () => {
  mockUser = { id: 1, own_tweets_handle: 'alice_x' };
  const outer = jest.fn();
  window.addEventListener('keydown', outer);
  try {
    renderSources();
    typeAndFetch('alice_x');
    const dialog = await screen.findByRole('dialog');
    fireEvent.keyDown(within(dialog).getByRole('button', { name: 'Cancel' }), { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(outer).not.toHaveBeenCalled();
    expect(api.post).not.toHaveBeenCalled();
  } finally {
    window.removeEventListener('keydown', outer);
  }
});
