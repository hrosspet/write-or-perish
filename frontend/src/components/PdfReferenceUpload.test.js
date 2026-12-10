// A PDF someone else wrote, saved as a reference from the References page
// (until 2026-12-10 the Import page's "Someone else's" answer): the same
// two requests, /import/analyze then /import/confirm with whose_writing
// "someone_else", with a step between them that shows what was read.
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args) },
}));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockToast }) }));

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import PdfReferenceUpload, {
  NOT_A_PDF_MESSAGE, TRUNCATED_SAVED_MESSAGE,
} from './PdfReferenceUpload';

const pdfEntry = {
  name: 'Paper.pdf',
  filename_without_ext: 'Paper',
  content: '## Introduction\n\nText.',
  source_format: 'pdf',
  pages: 12,
  chapters: 3,
  reference: {
    title: 'A Study of Things', author: 'Jane Doe',
    date: '2020-01-02T03:04:05', truncated: false, char_cap: 100000,
  },
};

beforeEach(() => {
  mockPost.mockReset();
  mockToast.mockReset();
});

function answer(entry, confirmData) {
  mockPost.mockImplementation((url) => (url === '/import/analyze'
    ? Promise.resolve({ data: { files: [entry], total_files: 1, errors: [] } })
    : Promise.resolve({ data: confirmData })));
}

function pick(name = 'Paper.pdf') {
  fireEvent.change(screen.getByLabelText('Choose a PDF'), {
    target: { files: [new File(['%PDF-1.4'], name, { type: 'application/pdf' })] },
  });
}

test('the PDF is read, shown, and saved as someone else\'s writing', async () => {
  answer(pdfEntry, { saved_as: 'reference', reference_id: 9, created: 1, truncated: false });
  const onSaved = jest.fn();
  render(<PdfReferenceUpload onSaved={onSaved} />);
  pick();
  const shown = await screen.findByTestId('pdf-reference-confirm');
  expect(mockPost.mock.calls[0][0]).toBe('/import/analyze');
  expect(mockPost.mock.calls[0][1].get('zip_file').name).toBe('Paper.pdf');
  expect(shown).toHaveTextContent('“A Study of Things” by Jane Doe, 12 pages, 3 chapters from its bookmarks.');

  fireEvent.click(screen.getByRole('button', { name: 'Save as a reference' }));
  await waitFor(() => expect(onSaved).toHaveBeenCalledWith(9));
  const [url, body] = mockPost.mock.calls[1];
  expect(url).toBe('/import/confirm');
  expect(body).toEqual({
    files: [pdfEntry],
    import_type: 'separate_nodes',
    date_ordering: 'modified',
    privacy_level: 'private',
    whose_writing: 'someone_else',
  });
  expect(mockToast).toHaveBeenCalledWith('Saved', 3000);
  // Back to the button for the next PDF
  expect(screen.getByLabelText('Choose a PDF')).toBeInTheDocument();
});

test('a PDF longer than a reference holds says so before and after the save', async () => {
  const long = { ...pdfEntry, reference: { ...pdfEntry.reference, truncated: true } };
  answer(long, { saved_as: 'reference', reference_id: 9, created: 1, truncated: true });
  render(<PdfReferenceUpload />);
  pick();
  expect(await screen.findByTestId('pdf-reference-confirm'))
    .toHaveTextContent('only the first 100,000 characters are saved.');
  fireEvent.click(screen.getByRole('button', { name: 'Save as a reference' }));
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(TRUNCATED_SAVED_MESSAGE, 6000));
});

test('a PDF saved before is shown, not saved again', async () => {
  answer(pdfEntry, { saved_as: 'reference', reference_id: 4, created: 0, skipped: 1 });
  const onAlreadySaved = jest.fn();
  render(<PdfReferenceUpload onAlreadySaved={onAlreadySaved} />);
  pick();
  fireEvent.click(await screen.findByRole('button', { name: 'Save as a reference' }));
  await waitFor(() => expect(onAlreadySaved).toHaveBeenCalledWith(4));
  expect(mockToast).toHaveBeenCalledWith('Already in your references', 3000);
});

test('Cancel saves nothing', async () => {
  answer(pdfEntry, {});
  render(<PdfReferenceUpload />);
  pick();
  fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
  expect(screen.getByLabelText('Choose a PDF')).toBeInTheDocument();
  expect(mockPost).toHaveBeenCalledTimes(1);
});

test('a file that is not a PDF is refused without an upload', () => {
  render(<PdfReferenceUpload />);
  pick('notes.docx');
  expect(screen.getByRole('alert')).toHaveTextContent(NOT_A_PDF_MESSAGE);
  expect(mockPost).not.toHaveBeenCalled();
});

test('the server\'s refusal is shown', async () => {
  mockPost.mockImplementation((url) => (url === '/import/analyze'
    ? Promise.resolve({ data: { files: [pdfEntry] } })
    : Promise.reject({ response: { status: 400, data: { error: 'This PDF has no text to save.' } } })));
  render(<PdfReferenceUpload />);
  pick();
  fireEvent.click(await screen.findByRole('button', { name: 'Save as a reference' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('This PDF has no text to save.');
});
