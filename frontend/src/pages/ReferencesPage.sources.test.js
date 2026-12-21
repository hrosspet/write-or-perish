// "Add from other sources" inside Save a reference (Peter, 2026-12-16:
// "Pls move this menu into the dialog that opens after clicking the plus
// icon"). The cards' state belongs to the page (useReferenceSources), so
// closing the dialog stops no fetch or sync: new references still reach
// the list, a result that lands while the cards are not shown is a toast,
// and the card shows it when the dialog is opened again. A clipper token
// just created is shown above the dialog, which Escape does not close
// under it.
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), delete: jest.fn(), put: jest.fn() },
}));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockToast }) }));
let mockUser = { id: 1, approved: true };
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
jest.mock('../components/Bubble', () => ({
  __esModule: true,
  default: ({ node }) => <div data-testid="card">{node.thread_name}</div>,
}));
jest.mock('../components/ReferenceFooter', () => () => null);
jest.mock('../components/DeleteConfirmDialog', () => () => null);

import React from 'react';
import { render, screen, within, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../api';
import ReferencesPage from './ReferencesPage';
import { X_REVOKED_TOAST } from '../hooks/useReferenceSources';

const old = { id: 3, title: 'An older page', preview: 'Old', source: 'web_clip' };
const bookmark = { id: 8, title: 'A bookmarked tweet', preview: 'New', source: 'twitter_bookmark' };

let x;          // the X status the server answers
let saved;      // the account's references, newest saved first
beforeEach(() => {
  mockUser = { id: 1, approved: true, external_content_enabled: true };
  mockToast.mockReset();
  api.get.mockReset();
  api.post.mockReset();
  Element.prototype.scrollIntoView = jest.fn();
  x = { configured: true, connected: true, handle: 'someone', last_synced_at: '2026-12-15T10:00:00Z' };
  saved = [old];
  api.get.mockImplementation((path, { params } = {}) => {
    if (path === '/external/twitter/status') return Promise.resolve({ data: x });
    if (path === '/external/tokens') return Promise.resolve({ data: { tokens: [] } });
    if (path === '/external/items' && params && params.per_page === 1) {
      return Promise.resolve({ data: { items: [], counts: { twitter_bookmark: saved.length } } });
    }
    return Promise.resolve({ data: { items: saved, has_more: false } });
  });
});
afterEach(() => jest.useRealTimers());

function renderPage(entry = '/references') {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <ReferencesPage onSearchClick={jest.fn()} />
    </MemoryRouter>,
  );
}

const plus = () => screen.getByRole('button', { name: 'Save a reference' });
const dialog = () => screen.queryByRole('dialog', { name: 'Save a reference' });
const toggle = () => screen.getByRole('button', { name: 'Add from other sources' });
const xCard = () => screen.getByRole('heading', { level: 3, name: 'X Bookmarks' }).parentElement;
const flush = () => act(async () => { await Promise.resolve(); });

test('an X sync goes on after the dialog closes: the list gets the bookmarks, the result is a toast and stays in the card', async () => {
  jest.useFakeTimers();
  renderPage('/references#x-bookmarks');
  await flush();
  const sync = await within(dialog()).findByRole('button', { name: 'Sync bookmarks' });
  api.post.mockResolvedValue({ data: { status: 'queued' } });
  fireEvent.click(sync);
  expect(await screen.findByRole('button', { name: 'Syncing…' })).toBeDisabled();
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(dialog()).toBeNull();

  // The sync lands while the dialog is closed.
  x = { ...x, last_synced_at: '2026-12-16T10:00:00Z', last_sync_created: 1 };
  saved = [bookmark, old];
  await act(async () => { jest.advanceTimersByTime(3000); });
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith('Synced — 1 new bookmark.', 6000));
  await waitFor(() => expect(screen.getAllByTestId('card')).toHaveLength(2));
  expect(screen.getAllByTestId('card')[0]).toHaveTextContent('A bookmarked tweet');

  // Opened again (folded, from the plus) and unfolded: the card says it too.
  fireEvent.click(plus());
  expect(toggle()).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(toggle());
  expect(within(xCard()).getByText('Synced — 1 new bookmark.')).toBeInTheDocument();
  expect(within(xCard()).getByRole('button', { name: 'Sync bookmarks' })).not.toBeDisabled();
});

test('a sync still running shows "Syncing…" when the dialog is opened again; no toast while the card is shown', async () => {
  jest.useFakeTimers();
  renderPage('/references#x-bookmarks');
  await flush();
  api.post.mockResolvedValue({ data: { status: 'queued' } });
  fireEvent.click(await within(dialog()).findByRole('button', { name: 'Sync bookmarks' }));
  await screen.findByRole('button', { name: 'Syncing…' });
  fireEvent.keyDown(window, { key: 'Escape' });
  await act(async () => { jest.advanceTimersByTime(3000); });

  fireEvent.click(plus());
  fireEvent.click(toggle());
  expect(within(xCard()).getByRole('button', { name: 'Syncing…' })).toBeDisabled();

  x = { ...x, last_synced_at: '2026-12-16T10:00:00Z', last_sync_created: 0 };
  await act(async () => { jest.advanceTimersByTime(3000); });
  expect(await within(xCard()).findByText('Synced — no new bookmarks.')).toBeInTheDocument();
  expect(mockToast).not.toHaveBeenCalled();
});

test('X access revoked during a sync, with the dialog closed: the toast says where to reconnect', async () => {
  jest.useFakeTimers();
  renderPage('/references#x-bookmarks');
  await flush();
  api.post.mockResolvedValue({ data: { status: 'queued' } });
  fireEvent.click(await within(dialog()).findByRole('button', { name: 'Sync bookmarks' }));
  await screen.findByRole('button', { name: 'Syncing…' });
  fireEvent.keyDown(window, { key: 'Escape' });
  x = { ...x, revoked: true };
  await act(async () => { jest.advanceTimersByTime(3000); });
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(X_REVOKED_TOAST, 6000));
  expect(X_REVOKED_TOAST).toBe(
    'X access was revoked. To reconnect, press the plus and open Add from other sources.');
  // In the card, the revoked status itself, with Reconnect X.
  fireEvent.click(plus());
  fireEvent.click(toggle());
  expect(within(xCard()).getByText(/access was revoked or expired/)).toBeInTheDocument();
  expect(within(xCard()).getByRole('button', { name: 'Reconnect X' })).toBeInTheDocument();
});

test('a Community Archive fetch goes on after the dialog closes: its tweets reach the list', async () => {
  jest.useFakeTimers();
  renderPage('/references#sources');
  await flush();
  api.post.mockResolvedValue({ data: { task_id: 't', status: 'pending' } });
  fireEvent.change(await screen.findByPlaceholderText('@username'), { target: { value: '@someone' } });
  fireEvent.click(screen.getByRole('button', { name: 'Fetch tweets' }));
  expect(await screen.findByText(
    'Fetching in the background. The tweets appear in your references as they arrive.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(dialog()).toBeNull();

  saved = [{ ...bookmark, source: 'community_archive', title: 'An archived tweet' }, old];
  await act(async () => { jest.advanceTimersByTime(5000); });
  await waitFor(() => expect(screen.getAllByTestId('card')).toHaveLength(2));
  expect(screen.getAllByTestId('card')[0]).toHaveTextContent('An archived tweet');
  // Opened again: what was typed and the line are still there.
  fireEvent.click(plus());
  fireEvent.click(toggle());
  expect(screen.getByPlaceholderText('@username')).toHaveValue('@someone');
  expect(screen.getByText(/The tweets appear in your references as they arrive/)).toBeInTheDocument();
});

test('a fetch refused after the dialog closed is a toast', async () => {
  renderPage('/references#sources');
  let answer;
  api.post.mockImplementation(() => new Promise((resolve, reject) => { answer = reject; }));
  fireEvent.change(await screen.findByPlaceholderText('@username'), { target: { value: '@nobody' } });
  fireEvent.click(screen.getByRole('button', { name: 'Fetch tweets' }));
  fireEvent.keyDown(window, { key: 'Escape' });
  await act(async () => { answer({ response: { data: { error: 'No such account in the archive' } } }); });
  expect(mockToast).toHaveBeenCalledWith('No such account in the archive', 6000);
});

test('a new clipper token shows above the dialog, takes the focus, and Escape does not close the dialog under it', async () => {
  renderPage('/references#clipper');
  api.post.mockResolvedValue({ data: { id: 5, token: 'loore_secret' } });
  const create = await within(dialog()).findByRole('button', { name: 'Create token' });
  create.focus();
  fireEvent.click(create);
  const tokenDialog = await screen.findByRole('dialog', { name: 'Your clipper token' });
  expect(within(tokenDialog).getByRole('button', { name: 'Copy token to clipboard' })).toHaveFocus();
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(dialog()).toBeInTheDocument();
  expect(screen.getByRole('dialog', { name: 'Your clipper token' })).toBeInTheDocument();
  // Tab stays in it.
  const done = within(tokenDialog).getByRole('button', { name: /Done, I've saved it/ });
  done.focus();
  fireEvent.keyDown(done, { key: 'Tab' });
  expect(within(tokenDialog).getByRole('button', { name: 'Copy token to clipboard' })).toHaveFocus();

  fireEvent.click(done);
  expect(screen.queryByRole('dialog', { name: 'Your clipper token' })).toBeNull();
  // The focus is back on Create token, and Escape closes the dialog again.
  expect(within(dialog()).getByRole('button', { name: 'Create token' })).toHaveFocus();
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(dialog()).toBeNull();
});
