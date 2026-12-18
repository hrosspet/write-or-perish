// The import upload sends an in-memory copy of the picked file, never the
// original (a file from a cloud app on Android can fail when read again
// during upload). A file the browser cannot read is not uploaded.
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args) },
}));

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ImportData from './ImportData';
import { FILE_READ_MESSAGE } from '../utils/docxUpload';

const bytesOf = (f) =>
  new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res(new Uint8Array(r.result));
    r.onerror = () => rej(r.error);
    r.readAsArrayBuffer(f);
  });

beforeEach(() => mockPost.mockReset());

function pick(file) {
  render(<ImportData inline />);
  const input = screen.getByLabelText(/Import Markdown, Word \(\.docx\) or PDF/);
  fireEvent.change(input, { target: { files: [file] } });
}

test('a docx without media is uploaded as an in-memory copy, not the original', async () => {
  mockPost.mockReturnValue(new Promise(() => {}));
  const file = new File(['not really a zip'], 'Notes.docx', { type: 'application/vnd.x' });
  pick(file);
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
  const sent = mockPost.mock.calls[0][1].get('zip_file');
  expect(sent).not.toBe(file);
  expect(sent.name).toBe('Notes.docx');
  expect(sent.type).toBe('application/vnd.x');
  expect(await bytesOf(sent)).toEqual(await bytesOf(file));
});

test('a file that cannot be read shows the cloud-file message and makes no request', async () => {
  const file = new File(['x'], 'Paper.pdf', { type: 'application/pdf' });
  file.arrayBuffer = () => Promise.reject(new DOMException('gone', 'NotReadableError'));
  pick(file);
  await waitFor(() => expect(screen.getByText(FILE_READ_MESSAGE)).toBeTruthy());
  expect(mockPost).not.toHaveBeenCalled();
});

test('the picker offers one Markdown or text file too', () => {
  render(<ImportData inline />);
  const input = screen.getByLabelText(/Import Markdown, Word \(\.docx\) or PDF/);
  expect(input.getAttribute('accept').split(',')).toEqual(
    expect.arrayContaining(['.zip', '.md', '.txt', '.docx', '.pdf']));
});

test('one Markdown file goes up with its own time', async () => {
  mockPost.mockReturnValue(new Promise(() => {}));
  const md = new File(['# Walk notes'], 'walk-notes.md', {
    type: 'text/markdown', lastModified: 1765450800000,
  });
  pick(md);
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
  const form = mockPost.mock.calls[0][1];
  expect(form.get('zip_file').name).toBe('walk-notes.md');
  expect(form.get('last_modified')).toBe('1765450800000');
});

// The Beta walk of 2026-12-12: "Found 1 document(214 bytes)".
test('the confirm dialog says how many documents and bytes, with a space between', async () => {
  mockPost.mockResolvedValue({ data: {
    files: [{ name: 'walk-notes.md', filename_without_ext: 'walk-notes', content: 'x',
      size: 214, modified_at: '2026-12-11T10:00:00', token_count: 50 }],
    total_files: 1, total_tokens: 50, total_size: 214, errors: [],
  } });
  // A zip of notes: one document is imported without the dialog.
  pick(new File(['zip'], 'walk-notes.zip', { type: 'application/zip' }));
  const found = await screen.findByText(/^Found/, { selector: 'p' });
  expect(found.textContent.replace(/\s+/g, ' ').trim()).toBe('Found 1 document (214 bytes)');
});

test('a Word document goes up without a time of the browser', async () => {
  mockPost.mockReturnValue(new Promise(() => {}));
  pick(new File(['x'], 'Notes.docx', { type: 'application/vnd.x', lastModified: 5 }));
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
  expect(mockPost.mock.calls[0][1].get('last_modified')).toBeNull();
});
