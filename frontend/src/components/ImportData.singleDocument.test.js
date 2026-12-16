// One document that is not an archive (Markdown, text, Word, PDF) gets a
// short Confirm Import dialog: the number of tokens, privacy and AI usage
// (Peter, 2026-12-15: "yes, number of tokens, privacy and AI usage"). It is
// one entry, so there is no Import Type or Date Ordering. The AI usage
// starts at the account's setting and the value shown is sent, also on a
// re-import of a document already in Loore. A zip keeps the full dialog.
// The deleted-content question still comes up, and the result opens the
// new entry.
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

const PRIVATE_NOTE = 'Imported entries are private. You can share or publish the ones you choose afterwards.';

const entry = (name, extra = {}) => ({
  name, filename_without_ext: name.replace(/\.[^.]+$/, ''), content: 'Text.', size: 5,
  modified_at: '2021-03-04T05:06:07', token_count: 1, ...extra,
});
const analyzed = (files) => ({
  files, total_files: files.length, total_tokens: 1234 * files.length,
  total_size: 5 * files.length, errors: [],
});
const finished = { message: 'Import successful', created: 1, skipped: 0, restored: 0, updated: 0 };

const docsInput = () => screen.getByLabelText(/Import Markdown, Word \(\.docx\) or PDF/);
const pick = (name) => fireEvent.change(docsInput(), {
  target: { files: [new File(['x'], name)] },
});
const confirmCalls = () => mockPost.mock.calls.filter(([url]) => url === '/import/confirm');
const aiSelect = () => screen.getByDisplayValue(/· (No AI access|AI can use)/);

function renderImport(props = { inline: true }) {
  render(<MemoryRouter><ImportData {...props} /></MemoryRouter>);
}

beforeEach(() => mockPost.mockReset());

test.each([
  ['walk-notes.md', {}],
  ['own-notes.txt', {}],
  ['Diary.docx', { source_format: 'docx' }],
  ['Essay.pdf', { source_format: 'pdf', pages: 6, chapters: 2 }],
])('%s: the short dialog shows tokens, privacy and AI usage only', async (name, extra) => {
  mockPost.mockImplementation((url) => (url === '/import/analyze'
    ? Promise.resolve({ data: analyzed([entry(name, extra)]) })
    : Promise.resolve({ data: { ...finished, entry_id: 7 } })));
  renderImport();
  pick(name);

  await screen.findByText('Confirm Import', { selector: 'h3' });
  expect(confirmCalls()).toHaveLength(0);
  const tokens = screen.getByText(/^Estimated tokens:/, { selector: 'p' });
  expect(tokens.textContent.replace(/\s+/g, ' ').trim()).toBe('Estimated tokens: 1,234');
  expect(screen.getByText(PRIVATE_NOTE)).toBeTruthy();
  expect(aiSelect().value).toBe('none');
  // Gone for one document: the archive's lines and choices.
  expect(screen.queryByText(/^Found/, { selector: 'p' })).toBeNull();
  expect(screen.queryByText('Import Type')).toBeNull();
  expect(screen.queryByText('Date Ordering')).toBeNull();
  expect(screen.queryByText(/as your own writing/)).toBeNull();
  expect(screen.queryByText(/6 pages/)).toBeNull();

  fireEvent.change(aiSelect(), { target: { value: 'chat' } });
  fireEvent.click(screen.getByRole('button', { name: 'Confirm Import' }));
  expect(await screen.findByText('Import Finished')).toBeTruthy();
  expect(confirmCalls()[0][1]).toEqual({
    files: [entry(name, extra)], ai_usage: 'chat', privacy_level: 'private',
    ...(extra.source_format === 'pdf' ? { whose_writing: 'mine' } : {}),
  });
  expect(screen.getByRole('link', { name: 'Open the entry' })).toHaveAttribute('href', '/node/7');
  expect(screen.getByRole('button', { name: 'OK' })).toBeTruthy();
});

test('Cancel imports nothing', async () => {
  mockPost.mockResolvedValue({ data: analyzed([entry('a.md')]) });
  renderImport();
  pick('a.md');
  await screen.findByText('Confirm Import', { selector: 'h3' });
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.queryByText('Confirm Import', { selector: 'h3' })).toBeNull());
  expect(confirmCalls()).toHaveLength(0);
});

test('a re-import of a document already in Loore sends the AI usage picked, not the account\'s', async () => {
  mockPost.mockImplementation((url) => (url === '/import/analyze'
    ? Promise.resolve({ data: analyzed([entry('Diary.docx', { source_format: 'docx' })]) })
    : Promise.resolve({ data: { ...finished, created: 0, updated: 1, entry_id: 3 } })));
  renderImport();
  pick('Diary.docx');
  await screen.findByText('Confirm Import', { selector: 'h3' });
  expect(aiSelect().value).toBe('none'); // the account's setting
  fireEvent.change(aiSelect(), { target: { value: 'train' } });
  fireEvent.click(screen.getByRole('button', { name: 'Confirm Import' }));
  expect(await screen.findByText('Import Finished')).toBeTruthy();
  expect(confirmCalls()[0][1].ai_usage).toBe('train');
  expect(screen.getByText(/their AI-usage\s+setting now matches this import/)).toBeTruthy();
});

test('a zip keeps the full dialog, and its result has no entry link', async () => {
  const files = [entry('a.md'), entry('b.md'), entry('c.docx', { source_format: 'docx' })];
  mockPost.mockImplementation((url) => (url === '/import/analyze'
    ? Promise.resolve({ data: analyzed(files) })
    : Promise.resolve({ data: { ...finished, created: 3, entry_id: null } })));
  renderImport();
  pick('notes.zip');
  await screen.findByText('Confirm Import', { selector: 'h3' });
  expect(screen.getByText(/^Found/, { selector: 'p' })).toBeTruthy();
  expect(screen.getByText('Import Type')).toBeTruthy();
  expect(screen.getByText('Date Ordering')).toBeTruthy();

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
  await screen.findByText('Confirm Import', { selector: 'h3' });
  fireEvent.click(screen.getByRole('button', { name: 'Confirm Import' }));
  expect(await screen.findByText('Previously Deleted Content')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Restore deleted content' }));
  expect(await screen.findByText('Import Finished')).toBeTruthy();
  expect(confirmCalls()[1][1]).toEqual({
    files: [entry('a.md')], ai_usage: 'none', privacy_level: 'private', on_deleted: 'restore',
  });
  expect(screen.getByRole('link', { name: 'Open the entry' })).toHaveAttribute('href', '/node/9');
});

test('a failed single-file import says why inside its dialog', async () => {
  mockPost.mockImplementation((url) => (url === '/import/analyze'
    ? Promise.resolve({ data: analyzed([entry('a.md')]) })
    : Promise.reject({ response: { status: 409, data: {
      error: 'Another import is running.', code: 'import_running' } } })));
  renderImport();
  pick('a.md');
  await screen.findByText('Confirm Import', { selector: 'h3' });
  fireEvent.click(screen.getByRole('button', { name: 'Confirm Import' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Another import is running.');
});

test('a refused file stops before any dialog', async () => {
  mockPost.mockRejectedValue({ response: { status: 400, data: {
    error: 'This PDF looks scanned: it has no text Loore can read.' } } });
  renderImport();
  pick('Scan.pdf');
  expect(await screen.findByText('This PDF looks scanned: it has no text Loore can read.')).toBeTruthy();
  expect(screen.queryByText('Confirm Import', { selector: 'h3' })).toBeNull();
  expect(confirmCalls()).toHaveLength(0);
});

test('the Welcome picker says whose writing a document is; the Import page has its intro', async () => {
  renderImport({});
  fireEvent.click(screen.getByRole('button', { name: 'Import Data' }));
  const line = await screen.findByTestId('documents-own-writing');
  expect(line).toHaveTextContent(
    'Loore imports documents as your own writing. If someone else wrote it, save it on References instead.',
  );
  // At the PDF part of Save a reference (inside "Add from other sources"
  // since 2026-12-16).
  expect(screen.getByRole('link', { name: 'References' })).toHaveAttribute('href', '/references#pdf');
});

test('the inline importer (the Import page, under its intro) has no second line', () => {
  renderImport();
  expect(screen.queryByTestId('documents-own-writing')).toBeNull();
});
