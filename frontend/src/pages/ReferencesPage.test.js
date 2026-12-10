// The References page: its header names the Log beside it (RecordsHeader),
// also while the cards load. Under it, what a reference is, with a link to
// the Import page for the person's own writing (Peter, 2026-12-10), then
// the "Paste a link" field (SaveLinkField), then "Add from other sources"
// (ExternalImport, on the Import page until 2026-12-10): open when there
// are no references yet or a link asks for one of its cards, closed
// otherwise.
jest.mock('../api', () => ({
  get: jest.fn(), post: jest.fn(), delete: jest.fn(), put: jest.fn(),
}));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockToast }) }));
let mockUser = { id: 1, approved: true };
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
// The card itself is tested elsewhere; here it only has to appear, with
// its id and the title it shows.
jest.mock('../components/Bubble', () => ({
  __esModule: true,
  default: ({ node }) => (
    <div data-testid="card"><span>{node.id}</span> <span>{node.thread_name}</span></div>
  ),
}));
jest.mock('../components/ReferenceFooter', () => () => null);
jest.mock('../components/DeleteConfirmDialog', () => () => null);
// The sources are tested in ExternalImport.test.js; here they only have to
// appear, and say when new references arrived.
jest.mock('../components/ExternalImport', () => ({
  __esModule: true,
  default: ({ onItemsChanged }) => (
    <div data-testid="sources">
      <button type="button" onClick={onItemsChanged}>new references</button>
    </div>
  ),
}));

import React from 'react';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import api from '../api';
import ReferencesPage from './ReferencesPage';

let platformSpy;
beforeEach(() => {
  mockUser = { id: 1, approved: true };
  api.get.mockReset();
  api.post.mockReset();
  mockToast.mockReset();
  platformSpy = jest.spyOn(window.navigator, 'platform', 'get').mockReturnValue('MacIntel');
});
afterEach(() => platformSpy.mockRestore());

const INTRO = 'A reference is something written by someone else that you save here, such as a web page, '
  + 'a tweet or a PDF. You can read and search it next to your own writing (⌘K), and it stays out '
  + 'of your profile. For your own writing, use the Import page.';

function listOf(items) {
  api.get.mockImplementation((path) => (path === '/external/items'
    ? Promise.resolve({ data: { items, has_more: false } })
    : Promise.resolve({ data: { connected: false } })));
}

function renderPage(entry = '/references') {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <ReferencesPage onSearchClick={jest.fn()} />
    </MemoryRouter>,
  );
}

const toggle = () => screen.getByRole('button', { name: 'Add from other sources' });
const page7 = { id: 7, source: 'web_clip', content: 'A page', url: 'https://example.com/a' };

describe('the header, what references are, and the sources', () => {
  test('the header shows while the references load', () => {
    api.get.mockReturnValue(new Promise(() => {}));
    renderPage();
    expect(screen.getByText('Loading references...')).toBeInTheDocument();
    const nav = within(screen.getByRole('navigation', { name: 'Your records' }));
    expect(nav.getByRole('heading', { level: 2, name: 'References' })).toHaveAttribute('aria-current', 'page');
    expect(nav.getByRole('link', { name: 'Log' })).toHaveAttribute('href', '/log');
  });

  test('a failed load keeps the header and says so', async () => {
    api.get.mockRejectedValue(new Error('down'));
    jest.spyOn(console, 'error').mockImplementation(() => {});
    renderPage();
    expect(await screen.findByText('Error loading references.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Log' })).toBeInTheDocument();
    console.error.mockRestore();
  });

  test('with references: what a reference is, the cards, the sources closed', async () => {
    listOf([page7]);
    renderPage();
    expect(await screen.findByTestId('card')).toHaveTextContent('7');
    const intro = screen.getByTestId('references-intro');
    expect(intro).toHaveTextContent(INTRO);
    expect(within(intro).getByRole('link', { name: 'Import page' })).toHaveAttribute('href', '/import');
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('sources')).toBeNull();
    fireEvent.click(toggle());
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('sources')).toBeInTheDocument();
    fireEvent.click(toggle());
    expect(screen.queryByTestId('sources')).toBeNull();
  });

  test('empty: what a reference is, and the sources open', async () => {
    listOf([]);
    renderPage();
    expect(await screen.findByTestId('sources')).toBeInTheDocument();
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('references-intro')).toHaveTextContent(INTRO);
    expect(screen.queryByTestId('card')).toBeNull();
  });

  test('the shortcut is the viewer\'s own: Ctrl+K off Apple systems', async () => {
    platformSpy.mockReturnValue('Win32');
    listOf([page7]);
    renderPage();
    expect(await screen.findByTestId('references-intro'))
      .toHaveTextContent('next to your own writing (Ctrl+K), and it stays out');
  });

  test('on a touch device without a keyboard the search icon is named', async () => {
    const before = window.matchMedia;
    window.matchMedia = jest.fn().mockReturnValue({ matches: true });
    listOf([page7]);
    renderPage();
    expect(await screen.findByTestId('references-intro'))
      .toHaveTextContent('next to your own writing (the search icon above), and it stays out');
    window.matchMedia = before;
  });

  test.each([
    '/references#x-bookmarks',
    '/references#sources',
    '/references#clipper',
    '/references#pdf',
    '/references?x_connect=ok',
  ])('%s opens the sources, also with references', async (entry) => {
    listOf([page7]);
    renderPage(entry);
    await screen.findByTestId('card');
    expect(screen.getByTestId('sources')).toBeInTheDocument();
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
  });

  test('new references from a source come in above the list', async () => {
    listOf([page7]);
    renderPage('/references#sources');
    await screen.findByTestId('card');
    listOf([{ id: 8, source: 'community_archive', content: 'A tweet' }, page7]);
    fireEvent.click(screen.getByRole('button', { name: 'new references' }));
    await waitFor(() => expect(screen.getAllByTestId('card')).toHaveLength(2));
    expect(screen.getAllByTestId('card')[0]).toHaveTextContent('8');
    // Refreshed without the loading state: the sources stayed open
    expect(screen.getByTestId('sources')).toBeInTheDocument();
  });

  // A fetch can add hundreds of references: the list starts again at the
  // newest page, with "Load more" for the rest, newest saved first.
  describe('many new references at once', () => {
    let saved;  // the account's references, newest saved first
    const ref = (id) => ({ id, source: 'community_archive', content: `Tweet ${id}` });
    const range = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => from + i);
    const shownIds = () => screen.getAllByTestId('card')
      .map((c) => Number(c.querySelector('span').textContent));

    function serve() {
      api.get.mockImplementation((path, { params } = {}) => {
        if (path !== '/external/items') return Promise.resolve({ data: { connected: false } });
        const start = (params.page - 1) * params.per_page;
        return Promise.resolve({ data: {
          items: saved.slice(start, start + params.per_page),
          has_more: start + params.per_page < saved.length,
        } });
      });
    }
    const loadMore = () => fireEvent.click(screen.getByText('Load more...'));
    const newRefs = () => fireEvent.click(screen.getByRole('button', { name: 'new references' }));

    test('a short list, then 50 new: the newest 20, and Load more brings the rest', async () => {
      saved = range(1, 10).reverse().map(ref);           // 10 … 1
      serve();
      renderPage('/references#sources');
      await waitFor(() => expect(shownIds()).toHaveLength(10));
      expect(screen.queryByText('Load more...')).toBeNull();

      saved = [...range(11, 60).reverse().map(ref), ...saved];   // 60 … 1
      newRefs();
      await waitFor(() => expect(shownIds()).toEqual(range(41, 60).reverse()));
      loadMore();
      await waitFor(() => expect(shownIds()).toHaveLength(40));
      loadMore();
      await waitFor(() => expect(shownIds()).toHaveLength(60));
      expect(shownIds()).toEqual(range(1, 60).reverse());
      expect(screen.queryByText('Load more...')).toBeNull();
    });

    test('a long list, then 50 new: Load more keeps newest-saved-first order', async () => {
      saved = range(1, 45).reverse().map(ref);           // 45 … 1
      serve();
      renderPage('/references#sources');
      await waitFor(() => expect(shownIds()).toEqual(range(26, 45).reverse()));

      saved = [...range(46, 95).reverse().map(ref), ...saved];   // 95 … 1
      newRefs();
      await waitFor(() => expect(shownIds()).toEqual(range(76, 95).reverse()));
      loadMore();
      await waitFor(() => expect(shownIds()).toEqual(range(56, 95).reverse()));
      loadMore();
      await waitFor(() => expect(shownIds()).toHaveLength(60));
      expect(shownIds()).toEqual(range(36, 95).reverse());
    });
  });
});

describe('Save a link on the page', () => {
  const LINK = 'https://example.com/essay';
  const old = { id: 3, title: 'An older page', preview: 'Old', source: 'web_clip' };
  const fresh = { id: 9, title: 'The new essay', preview: 'New', source: 'web_clip' };

  let seenLocation = null;
  function Where() {
    seenLocation = useLocation();
    return null;
  }

  function show(entry = '/references', items = [old]) {
    listOf(items);
    return render(
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/references" element={<><ReferencesPage /><Where /></>} />
          <Route path="/references/:id" element={<div>Reference page</div>} />
        </Routes>
      </MemoryRouter>,
    );
  }

  const field = () => screen.getByRole('textbox', { name: 'Paste a link' });

  beforeEach(() => {
    seenLocation = null;
    Element.prototype.scrollIntoView = jest.fn();
  });

  test('the field sits under what references are, the sources under it', async () => {
    show('/references', []);
    const input = await screen.findByRole('textbox', { name: 'Paste a link' });
    const nav = screen.getByRole('navigation', { name: 'Your records' });
    const intro = screen.getByTestId('references-intro');
    // The header, what references are, the field, then the sources.
    expect(nav.compareDocumentPosition(intro) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(intro.compareDocumentPosition(input) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(input.compareDocumentPosition(toggle()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test('a saved link appears at the top of the list', async () => {
    api.post.mockResolvedValue({ data: { created: true, id: 9, text_missing: false, item: fresh } });
    show();
    await screen.findByText('An older page');
    fireEvent.change(field(), { target: { value: LINK } });
    fireEvent.submit(screen.getByTestId('save-link'));
    await waitFor(() => expect(screen.getAllByTestId('card')[0]).toHaveTextContent('The new essay'));
    expect(screen.getAllByTestId('card')).toHaveLength(2);
  });

  test('a first save on an empty page keeps the sources open', async () => {
    api.post.mockResolvedValue({ data: { created: true, id: 9, text_missing: false, item: fresh } });
    show('/references', []);
    await screen.findByTestId('sources');
    fireEvent.change(field(), { target: { value: LINK } });
    fireEvent.submit(screen.getByTestId('save-link'));
    await waitFor(() => expect(screen.getAllByTestId('card')).toHaveLength(1));
    expect(screen.getByTestId('sources')).toBeInTheDocument();
  });

  test('a link already in the list scrolls to its card', async () => {
    api.post.mockResolvedValue({ data: { created: false, id: 3, item: old } });
    show();
    await screen.findByText('An older page');
    fireEvent.change(field(), { target: { value: LINK } });
    fireEvent.submit(screen.getByTestId('save-link'));
    await waitFor(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalled());
    expect(screen.getAllByTestId('card')).toHaveLength(1);
  });

  test('a link saved long ago opens its reference', async () => {
    api.post.mockResolvedValue({ data: { created: false, id: 77, item: { ...old, id: 77 } } });
    show();
    await screen.findByText('An older page');
    fireEvent.change(field(), { target: { value: LINK } });
    fireEvent.submit(screen.getByTestId('save-link'));
    expect(await screen.findByText('Reference page')).toBeInTheDocument();
  });

  test('a link shared into the page fills the field and saves nothing by itself', async () => {
    show(`/references?save=${encodeURIComponent(LINK)}&text=ignored`);
    await screen.findByText('An older page');
    expect(field()).toHaveValue(LINK);
    expect(api.post).not.toHaveBeenCalled();
    // The shared link leaves the address.
    await waitFor(() => expect(seenLocation.search).toBe(''));
    expect(field()).toHaveValue(LINK);
  });
});
