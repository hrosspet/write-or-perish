// The line that names other entries about the same, where the confirmation of
// a deletion stands (A.243): when it comes, what it says, when it goes.
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), delete: jest.fn(), put: jest.fn() },
}));
jest.mock('./Bubble', () => ({
  __esModule: true,
  default: ({ node, actions }) => (
    <div>{actions.map((a) => (
      <button key={a.label} type="button" onClick={a.action}>{`${a.label} ${node.id}`}</button>
    ))}</div>
  ),
  splitPreview: () => ({ title: '' }),
}));

import React from 'react';
import { render, screen, fireEvent, act, waitFor } from '@testing-library/react';
import { Link, MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import api from '../api';
import Log from './Log';
import { ToastProvider } from '../contexts/ToastContext';
import { sameMatterLine } from '../utils/sameMatter';

const Listed = () => <pre>{JSON.stringify(useLocation().state)}</pre>;

async function deleteThread(answer, found) {
  api.get.mockImplementation((url) => (url.startsWith('/log')
    ? Promise.resolve({ data: { nodes: [{ id: 3 }, { id: 4 }], has_more: false } }) : found()));
  api.delete.mockResolvedValue({ data: answer });
  render(
    <MemoryRouter initialEntries={['/log']}>
      <ToastProvider>
        <Link to="/other">another page</Link>
        <Routes>
          <Route path="/log" element={<Log />} />
          <Route path="/other" element={<p>other</p>} />
          <Route path="/about-the-same" element={<Listed />} />
        </Routes>
      </ToastProvider>
    </MemoryRouter>,
  );
  fireEvent.click(await screen.findByText('Delete thread 3'));
  await act(async () => { fireEvent.click(screen.getByText('Delete thread')); });
}

const FOUND = { ids: [9, 7, 8], replies: 0, more: false };
const line = () => screen.queryByRole('status');

beforeEach(() => { jest.clearAllMocks(); });

test('it takes the place of the note, stays, and leads to the list', async () => {
  jest.useFakeTimers();
  try {
    await deleteThread({ ask_same_matter: true }, () => Promise.resolve({ data: FOUND }));
    expect(api.get).toHaveBeenLastCalledWith('/same-matter/3');
    expect(line()).toHaveTextContent(
      'Thread deleted. 3 other entries seem to be about the same. Look at them');
    expect(screen.getAllByText(/Thread deleted\./)).toHaveLength(1);
    act(() => { jest.advanceTimersByTime(600000); });
    expect(line()).toBeInTheDocument();
  } finally { jest.useRealTimers(); }
  fireEvent.click(screen.getByText('Look at them'));
  expect(screen.getByText('{"takenBack":3,"ids":[9,7,8]}')).toBeInTheDocument();
  await waitFor(() => expect(line()).not.toBeInTheDocument());
});

test('it goes with the next page, and with Close', async () => {
  await deleteThread({ ask_same_matter: true }, () => Promise.resolve({ data: FOUND }));
  fireEvent.click(screen.getByText('another page'));
  await waitFor(() => expect(line()).not.toBeInTheDocument());
});

test('the next deletion takes the line of the one before away', async () => {
  await deleteThread({ ask_same_matter: true }, () => Promise.resolve({ data: FOUND }));
  expect(line()).toBeInTheDocument();
  api.get.mockResolvedValue({ data: { ids: [], replies: 0, more: false } });
  fireEvent.click(screen.getByText('Delete thread 4'));
  await act(async () => { fireEvent.click(screen.getByText('Delete thread')); });
  expect(line()).not.toBeInTheDocument();
  expect(screen.getByText('Thread deleted.')).toBeInTheDocument();
});

test('Close', async () => {
  await deleteThread({ ask_same_matter: true }, () => Promise.resolve({ data: FOUND }));
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(line()).not.toBeInTheDocument();
});

test('nothing found and a request that fails say nothing', async () => {
  await deleteThread({ ask_same_matter: true },
    () => Promise.resolve({ data: { ids: [], replies: 0, more: false } }));
  expect(line()).not.toBeInTheDocument();
  expect(screen.getByText('Thread deleted.')).toBeInTheDocument();
});

test('a request that fails says nothing', async () => {
  await deleteThread({ ask_same_matter: true }, () => Promise.reject(new Error('down')));
  expect(line()).not.toBeInTheDocument();
  expect(screen.getByText('Thread deleted.')).toBeInTheDocument();
});

test('without the word of the server nothing is asked', async () => {
  await deleteThread({}, () => Promise.reject(new Error('not asked')));
  expect(api.get.mock.calls.every(([url]) => url.startsWith('/log'))).toBe(true);
});

test.each([
  [1, 0, false, '1 other entry seems to be about the same.'],
  [2, 2, false, "2 of Loore's replies seem to be about the same."],
  [1, 1, false, "1 of Loore's replies seems to be about the same."],
  [3, 1, false, "2 other entries and 1 of Loore's replies seem to be about the same."],
  [20, 3, true, 'More than 20 others seem to be about the same.'],
])('%i found, %i of them replies', (count, replies, more, words) => {
  expect(sameMatterLine({ ids: Array(count).fill(1), replies, more })).toBe(words);
});
