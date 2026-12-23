// "Delete thread" on the Log's cards (A.243): what the dialog and the note say,
// for a thread and for a reply pinned in somebody else's thread.
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), delete: jest.fn() },
}));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockToast }) }));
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
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../api';
import Log from './Log';

const card = (id, extra) => ({
  id, thread_root_id: id, can_rename: true, privacy_level: 'private', ...extra });

async function deleteCard(label, button) {
  api.get.mockResolvedValue({ data: { has_more: false, nodes: [
    card(1), card(2), card(3, { privacy_level: 'public', thread_root_id: 2 }),
    card(4, { privacy_level: 'public', can_rename: false }),
  ] } });
  api.delete.mockResolvedValue({ data: {} });
  render(<MemoryRouter><Log /></MemoryRouter>);
  fireEvent.click(await screen.findByText(label));
  const words = screen.getByRole('heading', { name: /Delete/ }).parentElement.textContent;
  await act(async () => { fireEvent.click(screen.getByText(button)); });
  return words;
}

const OTHERS = 'What other people wrote stays';

test('a private thread', async () => {
  const words = await deleteCard('Delete thread 1', 'Delete thread');
  expect(words).toContain('Delete the whole thread?');
  expect(words).not.toContain(OTHERS);
  expect(mockToast).toHaveBeenLastCalledWith('Thread deleted.', 3000);
});

test('a private thread with a public reply that is pinned here', async () => {
  expect(await deleteCard('Delete thread 2', 'Delete thread')).toContain(OTHERS);
});

test("a reply pinned in somebody else's thread is no thread", async () => {
  const words = await deleteCard('Delete reply 4', 'Delete');
  expect(words).toContain('Delete this reply?');
  expect(words).toContain(OTHERS);
  expect(words).not.toContain('thread');
  expect(mockToast).toHaveBeenLastCalledWith('Deleted.', 3000);
  expect(screen.queryByText('Rename thread 4')).not.toBeInTheDocument();
});
