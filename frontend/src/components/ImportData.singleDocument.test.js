// One document that is not an archive (Markdown, text, Word, PDF) is
// imported as soon as it is picked, with no "Confirm Import" dialog
// (Peter, 2026-12-15: "this dialog imo shouldn't be there for single
// files, only for archives / folders of multiple files"). The entry is
// private and takes the account's AI usage: the confirm sends no Import
// Type, Date Ordering or AI usage, and the server applies the account's
// setting. A zip keeps the dialog. The deleted-content question still
// comes up, and the result opens the new entry.
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args), get: jest.fn() },
}));
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { id: 1, username: 'u', default_ai_usage: 'none' } }),
}));

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ImportData from './ImportData';

const entry = (name, extra = {}) => ({
  name, filename_without_ext: name.replace(/\.[^.]+$/, ''), content: 'Text.', size: 5,
  modified_at: '2021-03-04T05:06:07', token_count: 1, ...extra,
});
const analyzed = (files) => ({
  files, total_files: files.length, total_tokens: files.length,
  total_size: 5 * files.length, errors: [],
});
const finished = { message: 'Import successful', created: 1, skipped: 0, restored: 0, updated: 0 };

const docsInput = () => screen.getByLabelText(/Import Markdown, Word \(\.docx\) or PDF/);
const pick = (name) => fireEvent.change(docsInput(), {
  target: { files: [new File(['x'], name)] },
});
const confirmCalls = () => mockPost.mock.calls.filter(([url]) => url === '/import/confirm');

function renderImport(props = { inline: true }) {
  render(<MemoryRouter><ImportData {...props} /></MemoryRouter>);
}

beforeEach(() => mockPost.mockReset());

test.each([
  ['walk-notes.md', {}],
  ['own-notes.txt', {}],
  ['Diary.docx', { source_format: 'docx' }],
])('%s is imported at once, with no dialog and no choices sent', async (name, extra) => {
  let finish;
  mockPost.mockImplementation((url) => (url === '/import/analyze'
    ? Promise.resolve({ data: analyzed([entry(name, extra)]) })
    : new Promise((resolve) => { finish = resolve; })));
  renderImport();
  pick(name);

  // The confirm starts without a dialog; the page shows its progress.
  await waitFor(() => expect(confirmCalls()).toHaveLength(1));
  expect(screen.getByText('Importing…')).toBeTruthy();
  expect(screen.queryByText('Confirm Import', { selector: 'h3' })).toBeNull();
  expect(screen.queryByText('Import Type')).toBeNull();
  const body = confirmCalls()[0][1];
  expect(body).toEqual({ files: [entry(name, extra)], privacy_level: 'private' });

  finish({ data: { ...finished, entry_id: 7 } });
  expect(await screen.findByText('Import Finished')).toBeTruthy();
  expect(screen.getByRole('link', { name: 'Open the entry' })).toHaveAttribute('href', '/node/7');
  expect(screen.getByRole('button', { name: 'OK' })).toBeTruthy();
});

test('a zip keeps the dialog with its choices, and its result has no entry link', async () => {
  const files = [entry('a.md'), entry('b.md'), entry('c.docx', { source_format: 'docx' })];
  mockPost.mockImplementation((url) => (url === '/import/analyze'
    ? Promise.resolve({ data: analyzed(files) })
    : Promise.resolve({ data: { ...finished, created: 3, entry_id: null } })));
  renderImport();
  pick('notes.zip');
  await screen.findByText('Confirm Import', { selector: 'h3' });
  expect(screen.getByText('Import Type')).toBeTruthy();
  expect(screen.getByText('Date Ordering')).toBeTruthy();
  expect(confirmCalls()).toHaveLength(0);

  fireEvent.click(screen.getByRole('button', { name: 'Confirm Import' }));
  expect(await screen.findByText('Import Finished')).toBeTruthy();
  expect(confirmCalls()[0][1]).toEqual({
    files, import_type: 'separate_nodes', date_ordering: 'modified',
    ai_usage: 'none', privacy_level: 'private',
  });
  expect(screen.queryByRole('link', { name: 'Open the entry' })).toBeNull();
});

test('a single file matching a deleted entry still asks, and the answer imports it', async () => {
  let confirms = 0;
  mockPost.mockImplementation((url) => {
    if (url === '/import/analyze') return Promise.resolve({ data: analyzed([entry('a.md')]) });
    confirms += 1;
    if (confirms === 1) {
      return Promise.reject({ response: { status: 409, data: {
        error: 'deleted_content_matches', deleted_matches: 1 } } });
    }
    return Promise.resolve({ data: { ...finished, created: 0, restored: 1, entry_id: 9 } });
  });
  renderImport();
  pick('a.md');
  expect(await screen.findByText('Previously Deleted Content')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Restore deleted content' }));
  expect(await screen.findByText('Import Finished')).toBeTruthy();
  expect(confirmCalls()[1][1]).toEqual({
    files: [entry('a.md')], privacy_level: 'private', on_deleted: 'restore',
  });
  expect(screen.getByRole('link', { name: 'Open the entry' })).toHaveAttribute('href', '/node/9');
});

test('a failed single-file import says why on the page', async () => {
  mockPost.mockImplementation((url) => (url === '/import/analyze'
    ? Promise.resolve({ data: analyzed([entry('a.md')]) })
    : Promise.reject({ response: { status: 409, data: {
      error: 'Another import is running.', code: 'import_running' } } })));
  renderImport();
  pick('a.md');
  expect(await screen.findByText('Another import is running.')).toBeTruthy();
  expect(screen.queryByText('Confirm Import', { selector: 'h3' })).toBeNull();
  // The importers are back for another try.
  expect(docsInput()).toBeTruthy();
});

test('a refused file stops before any import', async () => {
  mockPost.mockRejectedValue({ response: { status: 400, data: {
    error: 'This PDF looks scanned: it has no text Loore can read.' } } });
  renderImport();
  pick('Scan.pdf');
  expect(await screen.findByText('This PDF looks scanned: it has no text Loore can read.')).toBeTruthy();
  expect(confirmCalls()).toHaveLength(0);
});

test('the Welcome picker says whose writing a document is; the Import page has its intro', async () => {
  renderImport({});
  fireEvent.click(screen.getByRole('button', { name: 'Import Data' }));
  const line = await screen.findByTestId('documents-own-writing');
  expect(line).toHaveTextContent(
    'Loore imports documents as your own writing. If someone else wrote it, save it on References instead.',
  );
  expect(screen.getByRole('link', { name: 'References' })).toHaveAttribute('href', '/references');
});

test('the inline importer (the Import page, under its intro) has no second line', () => {
  renderImport();
  expect(screen.queryByTestId('documents-own-writing')).toBeNull();
});
