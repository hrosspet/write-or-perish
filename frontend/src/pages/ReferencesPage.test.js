// The References page: its header names the Log beside it (RecordsHeader),
// also while the cards load, and its empty state says what references
// are and where they come from, with a link to the Import page. Under
// the header, the "Paste a link" field (SaveLinkField), also when empty.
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

import React from 'react';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import api from '../api';
import ReferencesPage from './ReferencesPage';

beforeEach(() => {
  mockUser = { id: 1, approved: true };
  api.get.mockReset();
  api.post.mockReset();
  mockToast.mockReset();
});

describe('the header and the empty page', () => {
  function renderPage() {
    return render(
      <MemoryRouter initialEntries={['/references']}>
        <ReferencesPage onSearchClick={jest.fn()} />
      </MemoryRouter>,
    );
  }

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

  test('with references: the cards under the header', async () => {
    api.get.mockResolvedValue({ data: {
      items: [{ id: 7, source: 'web_clip', content: 'A page', url: 'https://example.com/a' }],
      has_more: false,
    } });
    renderPage();
    expect(await screen.findByTestId('card')).toHaveTextContent('7');
    expect(screen.getByRole('heading', { level: 2, name: 'References' })).toBeInTheDocument();
    expect(screen.queryByText(/References are what you save/)).toBeNull();
  });

  test('empty: what references are and how to add them, with a link to Import', async () => {
    api.get.mockResolvedValue({ data: { items: [], has_more: false } });
    renderPage();
    const text = await screen.findByText(/References are what you save from elsewhere/);
    expect(text).toHaveTextContent(
      'References are what you save from elsewhere: you can read and search them next to your own writing, '
      + 'and they stay out of your profile. On the Import page you can add tweets from the Community Archive, '
      + 'your X bookmarks and PDFs written by someone else.',
    );
    expect(within(text).getByRole('link', { name: 'Import page' })).toHaveAttribute('href', '/import');
  });

  test('empty, with external references on: the Chrome clipper is named too', async () => {
    mockUser = { id: 1, approved: true, external_content_enabled: true };
    api.get.mockResolvedValue({ data: { items: [], has_more: false } });
    renderPage();
    const text = await screen.findByText(/References are what you save from elsewhere/);
    expect(text).toHaveTextContent(
      'your X bookmarks and PDFs written by someone else, and set up the Chrome clipper for web pages.',
    );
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
    api.get.mockImplementation((path) => {
      if (path === '/external/items') {
        return Promise.resolve({ data: { items, has_more: false } });
      }
      return Promise.resolve({ data: { connected: false } });
    });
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

  test('the field sits under the header, also with no references yet', async () => {
    show('/references', []);
    const input = await screen.findByRole('textbox', { name: 'Paste a link' });
    const nav = screen.getByRole('navigation', { name: 'Your records' });
    // The header first, then the field, then what references are.
    expect(nav.compareDocumentPosition(input) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const text = screen.getByText(/References are what you save from elsewhere/);
    expect(input.compareDocumentPosition(text) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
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
