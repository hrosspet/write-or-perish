// PDF import. Until 2026-12-10 the confirm step asked "Whose writing is
// this?"; now the Import page takes the person's own writing only (Peter,
// 2026-12-10), so a PDF goes in as theirs ("mine" is sent, as the server
// asks of every PDF), and the confirm step says so and names References
// for a PDF by someone else. An old .doc gets its message without being
// uploaded.
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args) },
}));

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ImportData from './ImportData';
import { OLD_DOC_MESSAGE } from '../utils/docxUpload';

const pdfEntry = {
  name: 'Paper.pdf',
  filename_without_ext: 'Paper',
  content: '## Introduction\n\nText.',
  size: 22,
  modified_at: '2021-03-04T05:06:07',
  token_count: 5,
  source_format: 'pdf',
  pages: 12,
  chapters: 3,
  reference: {
    title: 'A Study of Things', author: 'Jane Doe',
    date: '2020-01-02T03:04:05', truncated: false, char_cap: 100000,
  },
};

const analyzed = {
  files: [pdfEntry], total_files: 1, total_tokens: 5, total_size: 22, errors: [],
};

beforeEach(() => mockPost.mockReset());

async function uploadPdf() {
  mockPost.mockImplementation((url) => {
    if (url === '/import/analyze') return Promise.resolve({ data: analyzed });
    return Promise.resolve({ data: { created: 3, skipped: 0 } });
  });
  render(<ImportData inline />);
  const input = screen.getByLabelText(/Import Markdown, Word \(\.docx\) or PDF/);
  expect(input.getAttribute('accept')).toBe('.zip,.md,.txt,.docx,.doc,.pdf');
  const file = new File(['%PDF-1.4'], 'Paper.pdf', { type: 'application/pdf' });
  fireEvent.change(input, { target: { files: [file] } });
  await waitFor(() => expect(screen.getByText('Confirm Import', { selector: 'h3' })).toBeTruthy());
}

test('a PDF is imported as the person\'s own writing, without a question', async () => {
  await uploadPdf();
  expect(mockPost.mock.calls[0][0]).toBe('/import/analyze');
  expect(screen.queryByText('Whose writing is this?')).toBeNull();
  expect(screen.queryByRole('radio', { name: /Someone else's/ })).toBeNull();

  // Said where the person confirms, with the page for someone else's PDF
  const note = screen.getByTestId('pdf-own-writing');
  expect(note).toHaveTextContent(
    'Loore imports this PDF as your own writing. If someone else wrote it, save it on References instead.',
  );
  expect(screen.getByRole('link', { name: 'References' })).toHaveAttribute('href', '/references#pdf');
  // The entry options stay
  expect(screen.getByText('Import Type')).toBeTruthy();

  const confirm = screen.getByRole('button', { name: 'Confirm Import' });
  expect(confirm.disabled).toBe(false);
  fireEvent.click(confirm);
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(2));
  const [url, body] = mockPost.mock.calls[1];
  expect(url).toBe('/import/confirm');
  expect(body.whose_writing).toBe('mine');
  expect(body.files).toEqual([pdfEntry]);
  await waitFor(() => expect(screen.getByText('Import Finished')).toBeTruthy());
});

test('a Markdown or Word import sends no whose_writing and shows no PDF note', async () => {
  const md = { ...pdfEntry, name: 'n.md', source_format: undefined, pages: undefined };
  mockPost.mockImplementation((url) => (url === '/import/analyze'
    ? Promise.resolve({ data: { ...analyzed, files: [md] } })
    : Promise.resolve({ data: { created: 1, skipped: 0 } })));
  render(<ImportData inline />);
  fireEvent.change(screen.getByLabelText(/Import Markdown, Word \(\.docx\) or PDF/), {
    target: { files: [new File(['x'], 'notes.zip', { type: 'application/zip' })] },
  });
  await screen.findByRole('button', { name: 'Confirm Import' });
  expect(screen.queryByTestId('pdf-own-writing')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Confirm Import' }));
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(2));
  expect(mockPost.mock.calls[1][1]).not.toHaveProperty('whose_writing');
});

test('an old .doc gets its message without an upload', async () => {
  render(<ImportData inline />);
  const input = screen.getByLabelText(/Import Markdown, Word \(\.docx\) or PDF/);
  const file = new File(['\xd0\xcf'], 'Old Report.doc');
  fireEvent.change(input, { target: { files: [file] } });
  await waitFor(() => expect(screen.getByText(OLD_DOC_MESSAGE)).toBeTruthy());
  expect(mockPost).not.toHaveBeenCalled();
});
