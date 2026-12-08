// The References page: its header names the Log beside it (RecordsHeader),
// also while the cards load, and its empty state says what references
// are and where they come from, with a link to the Import page.
jest.mock('../api', () => ({
  get: jest.fn(), post: jest.fn(), delete: jest.fn(), put: jest.fn(),
}));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));
let mockUser = { id: 1, approved: true };
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
// The card itself is tested elsewhere; here it only has to appear.
jest.mock('../components/Bubble', () => ({
  __esModule: true,
  default: ({ node }) => <div data-testid="card">{node.id}</div>,
}));

import React from 'react';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../api';
import ReferencesPage from './ReferencesPage';

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/references']}>
      <ReferencesPage onSearchClick={jest.fn()} />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockUser = { id: 1, approved: true };
  api.get.mockReset();
});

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
