// The entries named after one was taken back (A.243): what the page shows, and
// what "Delete" and "Keep from Loore" do with them.
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), delete: jest.fn(), put: jest.fn() },
}));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockToast }) }));

import React from 'react';
import { render, screen, fireEvent, act, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../api';
import SameMatterPage from './SameMatterPage';

const item = (id, extra) => ({
  id, by_loore: false, created_at: '2026-11-30T05:29:00Z', privacy_level: 'private',
  ai_usage: 'chat', passage: `words ${id}`, cut_before: false, cut_after: false,
  has_replies: false, others_reply: false, ...extra,
});

async function open(items, { pages = [], state } = {}) {
  jest.clearAllMocks();
  api.post.mockReset().mockResolvedValue({ data: { items, pages } });
  const at = { pathname: '/about-the-same',
    state: state === undefined ? { takenBack: 3, ids: items.map((i) => i.id) } : state };
  await act(async () => {
    render(<MemoryRouter initialEntries={[at]}><SameMatterPage /></MemoryRouter>);
  });
}
const row = (id) => within(screen.getAllByRole('listitem')[id]);
const press = async (button) => { await act(async () => { fireEvent.click(button); }); };

test('each entry with when, the fitting words and what can be done', async () => {
  await open([
    item(7, { cut_before: true, cut_after: true, privacy_level: 'public' }),
    item(8, { by_loore: true }),
  ], { pages: ['memory', 'intentions', 'todo'] });
  expect(api.post).toHaveBeenCalledWith('/same-matter/3/look', { ids: [7, 8] });
  expect(screen.getByRole('heading')).toHaveTextContent('These seem to be about the same');
  expect(screen.getByText(/It can be wrong, and it can miss some\./)).toBeInTheDocument();
  expect(row(0).getByText('… words 7 …')).toBeInTheDocument();
  expect(row(0).getByText('Public')).toBeInTheDocument();
  expect(row(1).getByText("Loore's reply")).toBeInTheDocument();
  expect(row(1).queryByText('Public')).not.toBeInTheDocument();
  expect(row(0).getByText('Open')).toHaveAttribute('href', '/node/7');
  expect(screen.getByText(/does not compare its own pages/)).toHaveTextContent(
    'Loore does not compare its own pages. Your Memory, Intentions and Todo can hold it too.');
});

test('Delete asks as everywhere, and the words leave the page', async () => {
  await open([item(7), item(8)]);
  api.delete.mockResolvedValue({ data: {} });
  await press(row(0).getByText('Delete'));
  expect(screen.getByText('Delete this entry?')).toBeInTheDocument();
  expect(api.delete).not.toHaveBeenCalled();
  await press(screen.getAllByText('Delete').pop());
  expect(api.delete).toHaveBeenCalledWith('/nodes/7', {
    params: { delete_descendants: false, delete_orphaned_prompt: 'unchanged' } });
  expect(row(0).getByRole('status')).toHaveTextContent('Deleted.');
  expect(screen.queryByText('words 7')).not.toBeInTheDocument();
  expect(row(1).getByText('Delete')).toBeInTheDocument();
});

test('what goes along with a deletion shows as deleted too', async () => {
  await open([item(7, { has_replies: true }), item(8), item(9)]);
  api.delete.mockResolvedValue({ data: {} });
  api.post.mockResolvedValue({ data: { items: [item(9)], pages: [] } });
  await press(row(0).getByText('Delete'));
  await press(screen.getByText('Delete it and the replies below it'));
  expect(api.post).toHaveBeenLastCalledWith('/same-matter/3/look', { ids: [8, 9] });
  expect(row(1).getByRole('status')).toHaveTextContent('Deleted.');
  expect(row(2).getByText('words 9')).toBeInTheDocument();
});

test('instructions changed for the session are asked about', async () => {
  await open([item(7)]);
  jest.spyOn(console, 'error').mockImplementation(() => {});
  api.delete.mockRejectedValueOnce(
    { response: { status: 409, data: { code: 'instructions_changed' } } });
  await press(screen.getByText('Delete'));
  await press(screen.getAllByText('Delete').pop());
  expect(screen.getByText('Delete your instructions too?')).toBeInTheDocument();
  api.delete.mockResolvedValue({ data: {} });
  await press(screen.getByText('Keep your instructions'));
  expect(api.delete).toHaveBeenLastCalledWith('/nodes/7', {
    params: { delete_descendants: false, delete_orphaned_prompt: false } });
  expect(screen.getByRole('status')).toHaveTextContent('Deleted.');
  console.error.mockRestore();
});

test('Keep from Loore saves the setting alone; the words stay', async () => {
  await open([item(7), item(8, { has_replies: true, others_reply: true })]);
  api.get.mockResolvedValue({ data: { content: 'the whole text' } });
  api.put.mockResolvedValue({ data: {} });
  await press(row(0).getByText('Keep from Loore'));
  expect(api.put).toHaveBeenCalledWith('/nodes/7', {
    content: 'the whole text', base_content: 'the whole text', ai_usage: 'none' });
  expect(row(0).getByRole('status')).toHaveTextContent('Loore no longer reads it.');
  expect(row(0).getByText('words 7')).toBeInTheDocument();
  // With replies the same question as in Edit.
  await press(row(1).getByText('Keep from Loore'));
  expect(screen.getByText('Apply to replies too?')).toBeInTheDocument();
  expect(screen.getByText(/Other people's replies don't change/)).toBeInTheDocument();
  await press(screen.getByText('This entry and the replies below it'));
  expect(api.put).toHaveBeenLastCalledWith('/nodes/8', expect.objectContaining({
    ai_usage: 'none', apply_to_descendants: true }));
});

test('what fails is said, and nothing shows as done', async () => {
  await open([item(7)]);
  jest.spyOn(console, 'error').mockImplementation(() => {});
  api.get.mockRejectedValue(new Error('down'));
  await press(screen.getByText('Keep from Loore'));
  expect(mockToast).toHaveBeenCalledWith('This could not be saved. Please try again.', 8000);
  api.delete.mockRejectedValue(new Error('down'));
  await press(screen.getByText('Delete'));
  await press(screen.getAllByText('Delete').pop());
  expect(mockToast).toHaveBeenLastCalledWith(
    'This could not be deleted. Please try again.', 8000);
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  console.error.mockRestore();
});

test('a list that cannot be loaded can be asked for again', async () => {
  jest.clearAllMocks();
  api.post.mockReset().mockRejectedValueOnce(new Error('down'))
    .mockResolvedValue({ data: { items: [item(7)], pages: [] } });
  await act(async () => {
    render(
      <MemoryRouter initialEntries={[{ pathname: '/', state: { takenBack: 3, ids: [7] } }]}>
        <SameMatterPage />
      </MemoryRouter>);
  });
  expect(screen.getByRole('alert')).toHaveTextContent('They could not be loaded.');
  await press(screen.getByText('Try again'));
  expect(screen.getByRole('heading')).toHaveTextContent('This seems to be about the same');
  expect(screen.getByText('words 7')).toBeInTheDocument();
});

test('opened by its address, or after everything is done, it has nothing', async () => {
  await open([], { state: null });
  expect(api.post).not.toHaveBeenCalled();
  expect(screen.getByRole('heading')).toHaveTextContent('Nothing to look at');
});

test('all taken back already', async () => {
  await open([], { state: { takenBack: 3, ids: [7] }, pages: ['profile'] });
  expect(screen.getByText(/deleted, or Loore no longer reads them/)).toBeInTheDocument();
  expect(screen.getByText('Profile')).toHaveAttribute('href', '/profile');
});
