// The list's cards are checked elsewhere; here only what they show.
jest.mock('../components/Bubble', () => ({ node }) => <div data-testid="card">{node.thread_name}</div>);
jest.mock('../components/ReferenceFooter', () => () => null);
jest.mock('../components/DeleteConfirmDialog', () => () => null);
jest.mock('../api', () => ({ get: jest.fn(), post: jest.fn(), delete: jest.fn() }));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockToast }) }));

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import api from '../api';
import ReferencesPage from './ReferencesPage';

const LINK = 'https://example.com/essay';
const old = { id: 3, title: 'An older page', preview: 'Old', source: 'web_clip' };
const fresh = { id: 9, title: 'The new essay', preview: 'New', source: 'web_clip' };

let seenLocation = null;
function Where() {
  seenLocation = useLocation();
  return null;
}

function show(entry = '/references', items = [old]) {
  api.get.mockImplementation((path) => {
    if (path === '/external/items') {
      return Promise.resolve({ data: { items, has_more: false } });
    }
    return Promise.resolve({ data: { connected: false } });
  });
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/references" element={<><ReferencesPage /><Where /></>} />
        <Route path="/references/:id" element={<div>Reference page</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

const field = () => screen.getByRole('textbox', { name: 'Paste a link' });

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
  mockToast.mockReset();
  seenLocation = null;
  Element.prototype.scrollIntoView = jest.fn();
});

test('the field sits at the top, also with no references yet', async () => {
  show('/references', []);
  expect(await screen.findByRole('textbox', { name: 'Paste a link' })).toBeInTheDocument();
  expect(screen.getByText(/will appear here/)).toBeInTheDocument();
});

test('a saved link appears at the top of the list', async () => {
  api.post.mockResolvedValue({ data: { created: true, id: 9, text_missing: false, item: fresh } });
  show();
  await screen.findByText('An older page');
  fireEvent.change(field(), { target: { value: LINK } });
  fireEvent.submit(screen.getByTestId('save-link'));
  await waitFor(() => expect(screen.getAllByTestId('card')[0]).toHaveTextContent('The new essay'));
  expect(screen.getAllByTestId('card')).toHaveLength(2);
});

test('a link already in the list scrolls to its card', async () => {
  api.post.mockResolvedValue({ data: { created: false, id: 3, item: old } });
  show();
  await screen.findByText('An older page');
  fireEvent.change(field(), { target: { value: LINK } });
  fireEvent.submit(screen.getByTestId('save-link'));
  await waitFor(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalled());
  expect(screen.getAllByTestId('card')).toHaveLength(1);
});

test('a link saved long ago opens its reference', async () => {
  api.post.mockResolvedValue({ data: { created: false, id: 77, item: { ...old, id: 77 } } });
  show();
  await screen.findByText('An older page');
  fireEvent.change(field(), { target: { value: LINK } });
  fireEvent.submit(screen.getByTestId('save-link'));
  expect(await screen.findByText('Reference page')).toBeInTheDocument();
});

test('a link shared into the page fills the field and saves nothing by itself', async () => {
  show(`/references?save=${encodeURIComponent(LINK)}&text=ignored`);
  await screen.findByText('An older page');
  expect(field()).toHaveValue(LINK);
  expect(api.post).not.toHaveBeenCalled();
  // The shared link leaves the address.
  await waitFor(() => expect(seenLocation.search).toBe(''));
  expect(field()).toHaveValue(LINK);
});
