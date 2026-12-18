// The References page: its header names the Log beside it (RecordsHeader),
// also while the cards load, with the plus that opens Save a reference
// (Peter, 2026-12-11: a link or a PDF someone else wrote, in a dialog;
// until then the link field stood on the page and the PDF was a card
// among the sources). Since 2026-12-16 (Peter) the dialog also holds "Add
// from other sources" (the PDF part and ExternalImport), folded when the
// plus opens it, unfolded when a link asks for one of its cards; the page
// no longer has the section. What a reference is, with a link to the
// Import page for the person's own writing (Peter, 2026-12-10), is behind
// the "?" beside the title.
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
// The cards are tested in ExternalImport.test.js and their state in
// ReferencesPage.sources.test.js; here they only have to appear, and say
// when new references arrived (the page's onItemsChanged), and the card a
// link named.
let mockSourcesArgs = null;
const mockSources = { newToken: null, closeToken: () => {} };
jest.mock('../hooks/useReferenceSources', () => ({
  __esModule: true,
  default: (args) => { mockSourcesArgs = args; return mockSources; },
}));
jest.mock('../components/ExternalImport', () => ({
  __esModule: true,
  default: ({ scrollTo }) => (
    <div data-testid="sources" data-scroll-to={scrollTo || ''}>
      <button type="button" onClick={() => mockSourcesArgs.onItemsChanged()}>new references</button>
    </div>
  ),
}));

import React from 'react';
import { render, screen, within, fireEvent, waitFor, act } from '@testing-library/react';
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
const helpButton = () => screen.getByRole('button', { name: 'What is a reference?' });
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

  test('with references: the cards; the page has no sources section and no intro', async () => {
    listOf([page7]);
    renderPage();
    expect(await screen.findByTestId('card')).toHaveTextContent('7');
    expect(screen.queryByRole('button', { name: 'Add from other sources' })).toBeNull();
    expect(screen.queryByTestId('sources')).toBeNull();
    expect(screen.queryByText(/Add from other sources/)).toBeNull();
    expect(screen.queryByTestId('references-intro')).toBeNull();
  });

  // Peter, 2026-12-16: the intro "into a popup … Do it as it's done
  // usually": a "?" beside the title, opened by a click.
  test('what a reference is: behind the "?" beside the title, word for word, with its link', async () => {
    listOf([page7]);
    renderPage();
    await screen.findByTestId('card');
    expect(screen.queryByTestId('references-intro')).toBeNull();
    expect(helpButton()).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(helpButton());
    expect(helpButton()).toHaveAttribute('aria-expanded', 'true');
    const intro = screen.getByTestId('references-intro');
    expect(intro).toHaveTextContent(INTRO);
    expect(within(intro).getByRole('link', { name: 'Import page' })).toHaveAttribute('href', '/import');
    fireEvent.keyDown(document.activeElement, { key: 'Escape' });
    expect(screen.queryByTestId('references-intro')).toBeNull();
    expect(helpButton()).toHaveFocus();
  });

  test('the "?" is there while the references load', () => {
    api.get.mockReturnValue(new Promise(() => {}));
    renderPage();
    fireEvent.click(helpButton());
    expect(screen.getByTestId('references-intro')).toHaveTextContent(INTRO);
  });

  test('empty: no sources on the page either', async () => {
    listOf([]);
    renderPage();
    await screen.findByTestId('references-empty');
    expect(screen.queryByTestId('sources')).toBeNull();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByTestId('card')).toBeNull();
  });

  // A person with no references sees how to save one. "the sources
  // below" until 2026-12-16; both buttons open the plus's dialog with
  // "Add from other sources" unfolded, as the empty page showed them open.
  test('empty: a line says how to save one, and its buttons open Save a reference unfolded', async () => {
    listOf([]);
    renderPage();
    const empty = await screen.findByTestId('references-empty');
    expect(empty).toHaveTextContent(
      'Nothing saved yet. Save a link or a PDF, or add references from other sources.');
    fireEvent.click(within(empty).getByRole('button', { name: 'Save a link or a PDF' }));
    const dialog = screen.getByRole('dialog', { name: 'Save a reference' });
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    expect(within(dialog).getByTestId('save-reference-pdf')).toBeInTheDocument();
    expect(within(dialog).getByTestId('sources')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Paste a link' })).toHaveFocus();
    fireEvent.keyDown(window, { key: 'Escape' });

    fireEvent.click(within(screen.getByTestId('references-empty'))
      .getByRole('button', { name: 'add references from other sources' }));
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    expect(toggle()).toHaveFocus();
    expect(screen.getByTestId('sources')).toBeInTheDocument();
  });

  test('empty: the clipper is named, linked to its store page, only when the store URL is set', async () => {
    const STORE = 'https://chromewebstore.google.com/detail/loore-clipper/abc';
    mockUser = { id: 1, approved: true, clipper_web_store_url: STORE };
    listOf([]);
    renderPage();
    const empty = await screen.findByTestId('references-empty');
    expect(empty).toHaveTextContent(
      'Nothing saved yet. Save a link or a PDF, or add references from other sources. '
      + 'In Chrome, the Loore Clipper saves the page you are reading with one key press.');
    const link = within(empty).getByRole('link', { name: 'Loore Clipper' });
    expect(link).toHaveAttribute('href', STORE);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  test('empty: with no store URL the line is as before', async () => {
    mockUser = { id: 1, approved: true, clipper_web_store_url: '' };
    listOf([]);
    renderPage();
    const empty = await screen.findByTestId('references-empty');
    expect(empty).toHaveTextContent(/^Nothing saved yet\. Save a link or a PDF, or add references from other sources\.$/);
    expect(within(empty).queryByRole('link')).toBeNull();
  });

  test('with references there is no such line', async () => {
    listOf([page7]);
    renderPage();
    await screen.findByTestId('card');
    expect(screen.queryByTestId('references-empty')).toBeNull();
  });

  test('the shortcut is the viewer\'s own: Ctrl+K off Apple systems', async () => {
    platformSpy.mockReturnValue('Win32');
    listOf([page7]);
    renderPage();
    await screen.findByTestId('card');
    fireEvent.click(helpButton());
    expect(screen.getByTestId('references-intro'))
      .toHaveTextContent('next to your own writing (Ctrl+K), and it stays out');
  });

  test('on a touch device without a keyboard the search icon is named', async () => {
    const before = window.matchMedia;
    window.matchMedia = jest.fn().mockReturnValue({ matches: true });
    listOf([page7]);
    renderPage();
    await screen.findByTestId('card');
    fireEvent.click(helpButton());
    expect(screen.getByTestId('references-intro'))
      .toHaveTextContent('next to your own writing (the search icon above), and it stays out');
    window.matchMedia = before;
  });

  // A link to a card (the X notice, the Account page, the clipper's
  // pages, X's connect coming back) opens the dialog with the cards, at
  // the card it names.
  test.each([
    ['/references#x-bookmarks', 'x-bookmarks'],
    ['/references#sources', ''],
    ['/references#clipper', 'clipper'],
    ['/references?x_connect=ok', 'x-bookmarks'],
    ['/references?x_connect=failed', 'x-bookmarks'],
  ])('%s opens Save a reference with the sources unfolded, also with references', async (entry, card) => {
    let seen = null;
    function Where() { seen = useLocation(); return null; }
    listOf([page7]);
    render(
      <MemoryRouter initialEntries={[entry]}>
        <ReferencesPage onSearchClick={jest.fn()} />
        <Where />
      </MemoryRouter>,
    );
    await screen.findByTestId('card');
    const dialog = screen.getByRole('dialog', { name: 'Save a reference' });
    expect(within(dialog).getByTestId('sources')).toHaveAttribute('data-scroll-to', card);
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    expect(toggle()).toHaveFocus();
    // The anchor and X's answer leave the address: a reload does not open it again.
    await waitFor(() => expect(seen.hash).toBe(''));
    expect(seen.search).toBe('');
  });

  test('new references from a source come in above the list', async () => {
    listOf([page7]);
    renderPage('/references#sources');
    await screen.findByTestId('card');
    listOf([{ id: 8, source: 'community_archive', content: 'A tweet' }, page7]);
    fireEvent.click(screen.getByRole('button', { name: 'new references' }));
    await waitFor(() => expect(screen.getAllByTestId('card')).toHaveLength(2));
    expect(screen.getAllByTestId('card')[0]).toHaveTextContent('8');
    // Refreshed without the loading state: the dialog and its sources stayed
    expect(screen.getByTestId('sources')).toBeInTheDocument();
  });

  test('also with the dialog closed (the page holds the sources\' state)', async () => {
    listOf([page7]);
    renderPage();
    await screen.findByTestId('card');
    expect(screen.queryByRole('dialog')).toBeNull();
    listOf([{ id: 8, source: 'community_archive', content: 'A tweet' }, page7]);
    act(() => mockSourcesArgs.onItemsChanged());
    await waitFor(() => expect(screen.getAllByTestId('card')).toHaveLength(2));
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


// The plus (Peter, 2026-12-11: "There should be a plus instead, which
// would pop up a modal with the input field and save button that is now
// at the top of the page"): the header's plus opens Save a reference, the
// link field first and a PDF someone else wrote under it. A save that
// answers closes the dialog; a refusal stays in it.
describe('Save a reference from the plus', () => {
  const LINK = 'https://example.com/essay';
  const old = { id: 3, title: 'An older page', preview: 'Old', source: 'web_clip' };
  const fresh = { id: 9, title: 'The new essay', preview: 'New', source: 'web_clip' };
  const paper = { id: 12, title: 'A Study of Things', preview: 'Paper', source: 'pdf' };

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

  const plus = () => screen.getByRole('button', { name: 'Save a reference' });
  const dialog = () => screen.queryByRole('dialog', { name: 'Save a reference' });
  const field = () => screen.getByRole('textbox', { name: 'Paste a link' });
  const saveLink = (url = LINK) => {
    fireEvent.change(field(), { target: { value: url } });
    fireEvent.submit(screen.getByTestId('save-link'));
  };

  beforeEach(() => {
    seenLocation = null;
    Element.prototype.scrollIntoView = jest.fn();
  });

  test('the page has the plus and no link field until it is pressed', async () => {
    show();
    await screen.findByText('An older page');
    expect(screen.queryByRole('textbox', { name: 'Paste a link' })).toBeNull();
    expect(dialog()).toBeNull();
    // The plus sits in the header row, after the search button.
    const header = screen.getByRole('navigation', { name: 'Your records' }).parentElement;
    expect(within(header).getByRole('button', { name: 'Save a reference' })).toBe(plus());
  });

  test('the plus is there while the references load', () => {
    api.get.mockReturnValue(new Promise(() => {}));
    render(<MemoryRouter initialEntries={['/references']}><ReferencesPage /></MemoryRouter>);
    expect(screen.getByText('Loading references...')).toBeInTheDocument();
    fireEvent.click(plus());
    expect(dialog()).toBeInTheDocument();
  });

  test('a dialog opened while the list loads keeps what was typed when the list arrives', async () => {
    let arrive;
    api.get.mockImplementation((path) => (path === '/external/items'
      ? new Promise((resolve) => { arrive = () => resolve({ data: { items: [old], has_more: false } }); })
      : Promise.resolve({ data: { connected: false } })));
    render(<MemoryRouter initialEntries={['/references']}><ReferencesPage /></MemoryRouter>);
    fireEvent.click(plus());
    fireEvent.change(field(), { target: { value: LINK } });
    const before = field();
    await act(async () => { arrive(); });
    expect(await screen.findByText('An older page')).toBeInTheDocument();
    expect(field()).toBe(before);
    expect(field()).toHaveValue(LINK);
    expect(field()).toHaveFocus();
  });

  test('the plus opens the dialog with the cursor in the link field; Escape closes it', async () => {
    show();
    await screen.findByText('An older page');
    plus().focus();
    fireEvent.click(plus());
    const d = dialog();
    expect(d).toHaveAttribute('aria-modal', 'true');
    expect(within(d).getByRole('heading', { name: 'Save a reference' })).toBeInTheDocument();
    expect(field()).toHaveFocus();
    expect(field()).toHaveValue('');
    expect(within(d).getByRole('button', { name: 'Save' })).toBeInTheDocument();
    // Under it, "Add from other sources", folded (Peter, 2026-12-16): the
    // PDF part and the cards are inside it.
    expect(within(d).getByRole('button', { name: 'Add from other sources' })).toBe(toggle());
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('save-reference-pdf')).toBeNull();
    expect(screen.queryByTestId('sources')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Choose a PDF' })).toBeNull();
    fireEvent.click(toggle());
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    const part = document.getElementById(toggle().getAttribute('aria-controls'));
    expect(part).toBeVisible();
    // The quieter second way: a PDF someone else wrote, own PDFs to Import;
    // then the cards.
    const pdf = screen.getByTestId('save-reference-pdf');
    expect(part).toContainElement(pdf);
    expect(pdf.compareDocumentPosition(within(part).getByTestId('sources'))
      & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(pdf).toHaveTextContent(
      'Or save a PDF someone else wrote, such as a paper or a book. A PDF you wrote belongs on the Import page.');
    expect(within(pdf).getByRole('link', { name: 'Import page' })).toHaveAttribute('href', '/import');
    expect(within(pdf).getByRole('button', { name: 'Choose a PDF' })).toBeInTheDocument();
    expect(within(pdf).getByLabelText('Choose a PDF')).toHaveAttribute('accept', '.pdf,application/pdf');

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(dialog()).toBeNull();
    // The focus goes back to the plus.
    expect(plus()).toHaveFocus();
  });

  test('the plus opens it folded every time, also after it was unfolded', async () => {
    show();
    await screen.findByText('An older page');
    fireEvent.click(plus());
    fireEvent.click(toggle());
    expect(screen.getByTestId('sources')).toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'Escape' });
    fireEvent.click(plus());
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('sources')).toBeNull();
    expect(field()).toHaveFocus();
  });

  test('folded and unfolded again, the cards come back; the PDF part keeps what it holds', async () => {
    show();
    await screen.findByText('An older page');
    fireEvent.click(plus());
    fireEvent.click(toggle());
    fireEvent.click(toggle());
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('sources')).toBeNull();
    expect(screen.getByTestId('save-reference-pdf')).not.toBeVisible();
    fireEvent.click(toggle());
    expect(screen.getByTestId('sources')).toBeInTheDocument();
    expect(screen.getByTestId('save-reference-pdf')).toBeVisible();
  });

  test('the backdrop and the close button close it too', async () => {
    show();
    await screen.findByText('An older page');
    fireEvent.click(plus());
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(dialog()).toBeNull();
    fireEvent.click(plus());
    fireEvent.click(dialog().parentElement);
    expect(dialog()).toBeNull();
  });

  test('a saved link closes the dialog and its card is on top of the list', async () => {
    api.post.mockResolvedValue({ data: { created: true, id: 9, text_missing: false, item: fresh } });
    show();
    await screen.findByText('An older page');
    fireEvent.click(plus());
    saveLink();
    await waitFor(() => expect(dialog()).toBeNull());
    expect(api.post).toHaveBeenCalledWith('/external/save-link', { url: LINK });
    expect(mockToast).toHaveBeenCalledWith('Saved', 3000);
    expect(screen.getAllByTestId('card')).toHaveLength(2);
    expect(screen.getAllByTestId('card')[0]).toHaveTextContent('The new essay');
  });

  test('a first save on an empty page: the empty line goes, the card shows', async () => {
    api.post.mockResolvedValue({ data: { created: true, id: 9, text_missing: false, item: fresh } });
    show('/references', []);
    await screen.findByTestId('references-empty');
    fireEvent.click(plus());
    saveLink();
    await waitFor(() => expect(screen.getAllByTestId('card')).toHaveLength(1));
    expect(dialog()).toBeNull();
    expect(screen.queryByTestId('references-empty')).toBeNull();
  });

  test('a link already in the list: the dialog closes, the message shows, the card is scrolled to', async () => {
    api.post.mockResolvedValue({ data: { created: false, id: 3, item: old } });
    show();
    await screen.findByText('An older page');
    fireEvent.click(plus());
    saveLink();
    await waitFor(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalled());
    expect(dialog()).toBeNull();
    expect(mockToast).toHaveBeenCalledWith('Already in your references', 3000);
    expect(screen.getAllByTestId('card')).toHaveLength(1);
  });

  test('a link saved long ago opens its reference, with the message', async () => {
    api.post.mockResolvedValue({ data: { created: false, id: 77, item: { ...old, id: 77 } } });
    show();
    await screen.findByText('An older page');
    fireEvent.click(plus());
    saveLink();
    expect(await screen.findByText('Reference page')).toBeInTheDocument();
    expect(mockToast).toHaveBeenCalledWith('Already in your references', 3000);
  });

  test('a refusal stays in the dialog, under the field', async () => {
    api.post.mockRejectedValue({ response: { status: 400, data: { error: 'That is not a link' } } });
    show();
    await screen.findByText('An older page');
    fireEvent.click(plus());
    saveLink('nonsense');
    expect(await within(dialog()).findByRole('alert')).toHaveTextContent('That is not a link.');
    expect(field()).toHaveValue('nonsense');
    expect(screen.getAllByTestId('card')).toHaveLength(1);
  });

  test('a link shared into the page opens the dialog with it filled in, and saves nothing by itself', async () => {
    show(`/references?save=${encodeURIComponent(LINK)}&text=ignored`);
    expect(dialog()).toBeInTheDocument();
    await screen.findByText('An older page');
    expect(field()).toHaveValue(LINK);
    expect(field()).toHaveFocus();
    expect(api.post).not.toHaveBeenCalled();
    // The shared link leaves the address.
    await waitFor(() => expect(seenLocation.search).toBe(''));
    expect(field()).toHaveValue(LINK);
    // Saved with Save, as any link.
    api.post.mockResolvedValue({ data: { created: true, id: 9, text_missing: false, item: fresh } });
    fireEvent.submit(screen.getByTestId('save-link'));
    await waitFor(() => expect(dialog()).toBeNull());
    expect(api.post).toHaveBeenCalledWith('/external/save-link', { url: LINK });
    expect(screen.getAllByTestId('card')[0]).toHaveTextContent('The new essay');
  });

  test('closed without saving, the shared link is gone: the plus opens an empty field', async () => {
    show(`/references?save=${encodeURIComponent(LINK)}`);
    await screen.findByText('An older page');
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(dialog()).toBeNull();
    fireEvent.click(plus());
    expect(field()).toHaveValue('');
  });

  test('shared text without a link does not open the dialog', async () => {
    show('/references?text=just%20words');
    await screen.findByText('An older page');
    expect(dialog()).toBeNull();
    await waitFor(() => expect(seenLocation.search).toBe(''));
  });

  // The review of PR 885: the dialog can be closed while a save runs.
  describe('an answer that arrives after the dialog was closed', () => {
    let answer;
    const hold = () => {
      api.post.mockImplementation(() => new Promise((resolve, reject) => {
        answer = { resolve, reject };
      }));
    };

    test('a refusal is a toast', async () => {
      show();
      await screen.findByText('An older page');
      hold();
      fireEvent.click(plus());
      saveLink();
      fireEvent.keyDown(window, { key: 'Escape' });
      expect(dialog()).toBeNull();
      await act(async () => {
        answer.reject({ response: { status: 429, data: { error: 'You saved 60 links this hour' } } });
      });
      expect(mockToast).toHaveBeenCalledWith(
        'Could not save the link. You saved 60 links this hour.', 6000);
    });

    test('a saved link puts its card on top and leaves a dialog opened since as it is', async () => {
      show();
      await screen.findByText('An older page');
      hold();
      fireEvent.click(plus());
      saveLink();
      fireEvent.keyDown(window, { key: 'Escape' });
      fireEvent.click(plus());
      fireEvent.change(field(), { target: { value: 'https://example.com/second' } });
      await act(async () => {
        answer.resolve({ data: { created: true, id: 9, text_missing: false, item: fresh } });
      });
      expect(dialog()).toBeInTheDocument();
      expect(field()).toHaveValue('https://example.com/second');
      expect(screen.getAllByTestId('card')[0]).toHaveTextContent('The new essay');
      expect(mockToast).toHaveBeenCalledWith('Saved', 3000);
    });

    test('"already saved" for a link not in the list shows its toast and opens no page', async () => {
      show();
      await screen.findByText('An older page');
      hold();
      fireEvent.click(plus());
      saveLink();
      fireEvent.keyDown(window, { key: 'Escape' });
      await act(async () => {
        answer.resolve({ data: { created: false, id: 77, item: { ...old, id: 77 } } });
      });
      expect(mockToast).toHaveBeenCalledWith('Already in your references', 3000);
      expect(screen.queryByText('Reference page')).toBeNull();
      expect(screen.getByText('An older page')).toBeInTheDocument();
    });
  });

  describe('a PDF someone else wrote, in the same dialog', () => {
    const pdfEntry = {
      name: 'Paper.pdf', filename_without_ext: 'Paper', content: 'Text.',
      source_format: 'pdf', pages: 12, chapters: 0,
      reference: { title: 'A Study of Things', author: 'Jane Doe', truncated: false, char_cap: 100000 },
    };
    // The PDF part is inside "Add from other sources" (Peter, 2026-12-16).
    const choose = (name = 'Paper.pdf') => {
      if (toggle().getAttribute('aria-expanded') === 'false') fireEvent.click(toggle());
      fireEvent.change(screen.getByLabelText('Choose a PDF'), {
        target: { files: [new File(['%PDF-1.4'], name, { type: 'application/pdf' })] },
      });
    };
    function answer(confirmData) {
      api.post.mockImplementation((url) => (url === '/import/analyze'
        ? Promise.resolve({ data: { files: [pdfEntry], total_files: 1, errors: [] } })
        : Promise.resolve({ data: confirmData })));
    }

    test('a new PDF: read, shown, saved; the dialog closes and its card is on top', async () => {
      answer({ saved_as: 'reference', reference_id: 12, created: 1, truncated: false });
      show();
      await screen.findByText('An older page');
      fireEvent.click(plus());
      // The list after the save: the newest page, with the PDF first
      listOf([paper, old]);
      choose();
      const shown = await screen.findByTestId('pdf-reference-confirm');
      expect(shown).toHaveTextContent('“A Study of Things” by Jane Doe, 12 pages.');
      // The focus moves to the save button once the PDF is read.
      expect(screen.getByRole('button', { name: 'Save as a reference' })).toHaveFocus();
      fireEvent.click(screen.getByRole('button', { name: 'Save as a reference' }));
      await waitFor(() => expect(dialog()).toBeNull());
      expect(api.post).toHaveBeenLastCalledWith('/import/confirm',
        expect.objectContaining({ whose_writing: 'someone_else' }));
      expect(mockToast).toHaveBeenCalledWith('Saved', 3000);
      await waitFor(() => expect(screen.getAllByTestId('card')).toHaveLength(2));
      expect(screen.getAllByTestId('card')[0]).toHaveTextContent('A Study of Things');
    });

    test('a PDF saved before: the dialog closes, the message shows, its page opens', async () => {
      answer({ saved_as: 'reference', reference_id: 55, created: 0 });
      show();
      await screen.findByText('An older page');
      fireEvent.click(plus());
      choose();
      fireEvent.click(await screen.findByRole('button', { name: 'Save as a reference' }));
      expect(await screen.findByText('Reference page')).toBeInTheDocument();
      expect(mockToast).toHaveBeenCalledWith('Already in your references', 3000);
    });

    test('not a PDF: the message stays in the dialog', async () => {
      show();
      await screen.findByText('An older page');
      fireEvent.click(plus());
      choose('notes.txt');
      expect(within(dialog()).getByRole('alert')).toHaveTextContent('Choose a PDF file.');
      expect(api.post).not.toHaveBeenCalled();
    });

    test('Cancel after reading keeps the dialog open, back at Choose a PDF', async () => {
      answer({ created: 1, reference_id: 12 });
      show();
      await screen.findByText('An older page');
      fireEvent.click(plus());
      choose();
      fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
      expect(dialog()).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Choose a PDF' })).toBeInTheDocument();
      expect(api.post).toHaveBeenCalledTimes(1);
    });

    // Closed while "Save as a reference" runs (the review of PR 885).
    function holdConfirm() {
      let confirm;
      api.post.mockImplementation((url) => (url === '/import/analyze'
        ? Promise.resolve({ data: { files: [pdfEntry], total_files: 1, errors: [] } })
        : new Promise((resolve, reject) => { confirm = { resolve, reject }; })));
      return () => confirm;
    }

    test('closed while saving: a refusal is a toast', async () => {
      const confirm = holdConfirm();
      show();
      await screen.findByText('An older page');
      fireEvent.click(plus());
      choose();
      fireEvent.click(await screen.findByRole('button', { name: 'Save as a reference' }));
      fireEvent.keyDown(window, { key: 'Escape' });
      expect(dialog()).toBeNull();
      await act(async () => {
        confirm().reject({ response: { status: 400, data: { error: 'This PDF is too large' } } });
      });
      expect(mockToast).toHaveBeenCalledWith('Could not save the PDF. This PDF is too large.', 6000);
    });

    test('closed while saving, then opened again: the saved PDF comes into the list, the new dialog stays', async () => {
      const confirm = holdConfirm();
      show();
      await screen.findByText('An older page');
      fireEvent.click(plus());
      choose();
      fireEvent.click(await screen.findByRole('button', { name: 'Save as a reference' }));
      fireEvent.keyDown(window, { key: 'Escape' });
      fireEvent.click(plus());
      fireEvent.change(field(), { target: { value: 'https://example.com/second' } });
      listOf([paper, old]);
      await act(async () => {
        confirm().resolve({ data: { saved_as: 'reference', reference_id: 12, created: 1, truncated: false } });
      });
      await waitFor(() => expect(screen.getAllByTestId('card')).toHaveLength(2));
      expect(screen.getAllByTestId('card')[0]).toHaveTextContent('A Study of Things');
      expect(dialog()).toBeInTheDocument();
      expect(field()).toHaveValue('https://example.com/second');
    });

    // The anchor of the PDF card until 2026-12-11; the Import page links
    // it for a PDF someone else wrote. The PDF part is inside "Add from
    // other sources" since 2026-12-16, so it opens unfolded.
    test('/references#pdf opens the dialog unfolded, on the PDF part', async () => {
      show('/references#pdf');
      expect(dialog()).toBeInTheDocument();
      await screen.findByText('An older page');
      expect(screen.getByRole('button', { name: 'Choose a PDF' })).toHaveFocus();
      expect(toggle()).toHaveAttribute('aria-expanded', 'true');
      // The anchor leaves the address, so closing does not leave it to a reload.
      await waitFor(() => expect(seenLocation.hash).toBe(''));
      fireEvent.keyDown(window, { key: 'Escape' });
      expect(dialog()).toBeNull();
    });
  });
});

// External references switched off (the first-visit stories, 2026-12-14):
// the dialog says that a saved link or PDF is kept, and when Loore
// searches it; saving works as before.
describe('Save a reference with External references off', () => {
  const OFF_LINE = 'External references are off. What you save here is kept, and Loore '
    + 'searches and quotes it only after you turn them on in Account.';
  const open = async () => {
    listOf([]);
    renderPage();
    await screen.findByTestId('references-empty');
    fireEvent.click(screen.getAllByRole('button', { name: 'Save a reference' })[0]);
    return screen.getByRole('dialog', { name: 'Save a reference' });
  };

  test('off: the line under the link field, Account linking to its switch', async () => {
    mockUser = { id: 1, approved: true, external_content_available: true, external_content_enabled: false };
    const dialog = await open();
    const line = within(dialog).getByTestId('references-off-line');
    expect(line).toHaveTextContent(OFF_LINE);
    expect(within(line).getByRole('link', { name: 'Account' })).toHaveAttribute('href', '/account#references');
    // Under the link field, above "Add from other sources" and its PDF part, once.
    expect(screen.getByTestId('save-link').compareDocumentPosition(line)
      & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(line.compareDocumentPosition(toggle())
      & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(toggle());
    expect(line.compareDocumentPosition(screen.getByTestId('save-reference-pdf'))
      & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(dialog).getAllByText(/External references are off/)).toHaveLength(1);
    // Saving stays as it is.
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Choose a PDF' })).toBeInTheDocument();
  });

  test('on: no line', async () => {
    mockUser = { id: 1, approved: true, external_content_available: true, external_content_enabled: true };
    const dialog = await open();
    expect(within(dialog).queryByTestId('references-off-line')).toBeNull();
  });

  test('where the switch does not exist: no line', async () => {
    mockUser = { id: 1, approved: true, external_content_available: false, external_content_enabled: false };
    const dialog = await open();
    expect(within(dialog).queryByTestId('references-off-line')).toBeNull();
  });
});
