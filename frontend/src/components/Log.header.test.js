// The Log's header names References beside it (RecordsHeader), also
// while the entries load and after a failed load.
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), delete: jest.fn(), put: jest.fn() },
}));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));
jest.mock('./Bubble', () => ({
  __esModule: true,
  default: ({ node }) => <div data-testid="card">{node.id}</div>,
  splitPreview: () => ({ title: '' }),
}));

import React from 'react';
import { render, screen, within, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../api';
import Log from './Log';

function renderLog(onSearchClick = jest.fn()) {
  render(<MemoryRouter initialEntries={['/log']}><Log onSearchClick={onSearchClick} /></MemoryRouter>);
}

beforeEach(() => api.get.mockReset());

test('the header shows while the entries load', () => {
  api.get.mockReturnValue(new Promise(() => {}));
  renderLog();
  expect(screen.getByText('Loading log...')).toBeInTheDocument();
  const nav = within(screen.getByRole('navigation', { name: 'Your records' }));
  expect(nav.getByRole('heading', { level: 2, name: 'Log' })).toHaveAttribute('aria-current', 'page');
  expect(nav.getByRole('link', { name: 'References' })).toHaveAttribute('href', '/references');
});

test('a failed load keeps the header and says so', async () => {
  api.get.mockRejectedValue(new Error('down'));
  jest.spyOn(console, 'error').mockImplementation(() => {});
  renderLog();
  expect(await screen.findByText('Error loading log.')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'References' })).toBeInTheDocument();
  console.error.mockRestore();
});

test('the entries under the header, and the search button searches entries', async () => {
  api.get.mockResolvedValue({ data: { nodes: [{ id: 3, preview: 'x' }], has_more: false } });
  const onSearch = jest.fn();
  renderLog(onSearch);
  expect(await screen.findByTestId('card')).toHaveTextContent('3');
  fireEvent.click(screen.getByRole('button', { name: 'Search your entries' }));
  expect(onSearch).toHaveBeenCalledTimes(1);
});

// The plus (Peter, 2026-12-11): at the right end of the header row, after
// the search button, for everyone; it opens Write new entry (App's modal).
test('the plus writes a new entry, in every state of the page', async () => {
  api.get.mockReturnValue(new Promise(() => {}));
  const onNewEntry = jest.fn();
  render(
    <MemoryRouter initialEntries={['/log']}>
      <Log onSearchClick={jest.fn()} onNewEntryClick={onNewEntry} />
    </MemoryRouter>,
  );
  const plus = screen.getByRole('button', { name: 'Write new entry' });
  const search = screen.getByRole('button', { name: 'Search your entries' });
  expect(search.compareDocumentPosition(plus) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  fireEvent.click(plus);
  expect(onNewEntry).toHaveBeenCalledTimes(1);
});

test('the plus is there with entries and without', async () => {
  api.get.mockResolvedValue({ data: { nodes: [], has_more: false } });
  render(
    <MemoryRouter initialEntries={['/log']}>
      <Log onSearchClick={jest.fn()} onNewEntryClick={jest.fn()} />
    </MemoryRouter>,
  );
  await screen.findByText(/Your private entries will appear here/);
  expect(screen.getByRole('button', { name: 'Write new entry' })).toBeInTheDocument();
});

test('empty: the Log keeps its own line', async () => {
  api.get.mockResolvedValue({ data: { nodes: [], has_more: false } });
  renderLog();
  expect(await screen.findByText(/Your private entries will appear here/)).toBeInTheDocument();
});

// The "?" with what a reference is shows only on References (Peter,
// 2026-12-16: "When Log is open, References should behave as it behaves
// now, without the question mark info").
test('the Log has no help button, and "References" stays a plain link', async () => {
  api.get.mockResolvedValue({ data: { nodes: [{ id: 3, preview: 'x' }], has_more: false } });
  renderLog();
  await screen.findByTestId('card');
  expect(screen.queryByRole('button', { name: 'What is a reference?' })).toBeNull();
  expect(screen.queryByTestId('help-popover-button')).toBeNull();
  const nav = within(screen.getByRole('navigation', { name: 'Your records' }));
  expect(nav.getByRole('link', { name: 'References' })).toHaveAttribute('href', '/references');
  expect(nav.queryAllByRole('button')).toHaveLength(0);
});
