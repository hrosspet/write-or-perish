// PDF import. Everything imported on the Import page is the person's own
// writing (Peter, 2026-12-10), so a PDF goes in as theirs ("mine" is sent,
// as the server asks of every PDF). A PDF is always one file, so its dialog
// is the short one: the number of tokens, privacy and AI usage (Peter,
// 2026-12-15). The Import page's intro, and on the Welcome page the line
// under the picker, say that someone else's writing goes on References.
// An old .doc gets its message without being uploaded.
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

test('a PDF is imported as the person\'s own writing from the short dialog', async () => {
  mockPost.mockImplementation((url) => {
    if (url === '/import/analyze') return Promise.resolve({ data: analyzed });
    return Promise.resolve({ data: { created: 1, skipped: 0, entry_id: 41 } });
  });
  render(<ImportData inline />);
  const input = screen.getByLabelText(/Import Markdown, Word \(\.docx\) or PDF/);
  expect(input.getAttribute('accept')).toBe('.zip,.md,.txt,.docx,.doc,.pdf');
  const file = new File(['%PDF-1.4'], 'Paper.pdf', { type: 'application/pdf' });
  fireEvent.change(input, { target: { files: [file] } });

  await screen.findByText('Confirm Import', { selector: 'h3' });
  expect(screen.queryByText('Whose writing is this?')).toBeNull();
  expect(screen.queryByText('Import Type')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Confirm Import' }));
  await waitFor(() => expect(screen.getByText('Import Finished')).toBeTruthy());
  expect(mockPost.mock.calls.map(([url]) => url)).toEqual(['/import/analyze', '/import/confirm']);
  const body = mockPost.mock.calls[1][1];
  expect(body.whose_writing).toBe('mine');
  expect(body.files).toEqual([pdfEntry]);
  expect(screen.getByRole('link', { name: 'Open the entry' })).toHaveAttribute('href', '/node/41');
});

test('an old .doc gets its message without an upload', async () => {
  render(<ImportData inline />);
  const input = screen.getByLabelText(/Import Markdown, Word \(\.docx\) or PDF/);
  const file = new File(['\xd0\xcf'], 'Old Report.doc');
  fireEvent.change(input, { target: { files: [file] } });
  await waitFor(() => expect(screen.getByText(OLD_DOC_MESSAGE)).toBeTruthy());
  expect(mockPost).not.toHaveBeenCalled();
});
