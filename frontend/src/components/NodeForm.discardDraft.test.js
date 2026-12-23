// "Discard draft" (A.241): it stands on the draft status line, away from
// Send and Record, and asks first for a text of more than 200 characters.
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { id: 1, username: 'u' } }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn() }),
}));
jest.mock('./StreamingMicButton', () => ({ __esModule: true, default: () => <button type="button">Record</button> }));
const mockDelete = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: () => Promise.reject({ response: { status: 404 } }),
    post: () => Promise.resolve({ data: { id: 3, updated_at: '2026-12-23T10:00:00' } }),
    delete: (...a) => mockDelete(...a),
  },
}));

import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm, { ASK_BEFORE_DISCARD_CHARS } from './NodeForm';

beforeEach(() => {
  localStorage.clear();
  mockDelete.mockReset();
  mockDelete.mockResolvedValue({ data: {} });
});

const type = async (text) => {
  render(<MemoryRouter><NodeForm /></MemoryRouter>);
  await act(async () => {});
  const box = screen.getByRole('textbox');
  fireEvent.change(box, { target: { value: text } });
  return box;
};
const press = async (name) => {
  await act(async () => { fireEvent.click(screen.getByRole('button', { name })); });
};

test('the button is not in the row of Send and Record', async () => {
  await type('a few words');
  const row = screen.getByRole('button', { name: 'Send' }).parentElement;
  expect(row).toContainElement(screen.getByRole('button', { name: 'Record' }));
  expect(row).not.toContainElement(screen.getByRole('button', { name: 'Discard draft' }));
});

test('a short text goes at once', async () => {
  const box = await type('x'.repeat(ASK_BEFORE_DISCARD_CHARS));
  await press('Discard draft');
  expect(screen.queryByText('Discard this text?')).toBeNull();
  expect(box.value).toBe('');
  expect(mockDelete).toHaveBeenCalled();
});

test('a longer text is asked about; "Keep it" keeps it, "Discard" removes it', async () => {
  const long = 'x'.repeat(ASK_BEFORE_DISCARD_CHARS + 1);
  const box = await type(long);
  await press('Discard draft');
  expect(screen.getByText("It can't be brought back.")).toBeInTheDocument();
  await press('Keep it');
  expect(box.value).toBe(long);
  expect(mockDelete).not.toHaveBeenCalled();

  await press('Discard draft');
  await press('Discard');
  expect(box.value).toBe('');
  expect(mockDelete).toHaveBeenCalled();
});
