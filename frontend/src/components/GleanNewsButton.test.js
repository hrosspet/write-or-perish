jest.mock('../api', () => ({ post: jest.fn() }));
jest.mock('../contexts/UserContext', () => ({ useUser: jest.fn() }));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockAddToast }) }));

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useParams } from 'react-router-dom';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import GleanNewsButton, { GLEAN_NEWS_LABEL } from './GleanNewsButton';

function NodeStub() {
  const { id } = useParams();
  return <div>{`Node page ${id}`}</div>;
}

const renderButton = (props = {}) => render(
  <MemoryRouter initialEntries={['/']}>
    <Routes>
      <Route path="/" element={<GleanNewsButton nodeId={12} {...props} />} />
      <Route path="/node/:id" element={<NodeStub />} />
    </Routes>
  </MemoryRouter>,
);

beforeEach(() => {
  api.post.mockReset();
  mockAddToast.mockReset();
});

test('hidden unless the server says the user may glean news', () => {
  useUser.mockReturnValue({ user: { id: 1, is_admin: true, news_glean_available: false } });
  renderButton();
  expect(screen.queryByRole('button', { name: GLEAN_NEWS_LABEL })).toBeNull();
});

test('hidden without a user or the field', () => {
  useUser.mockReturnValue({ user: null });
  const { unmount } = renderButton();
  expect(screen.queryByRole('button', { name: GLEAN_NEWS_LABEL })).toBeNull();
  unmount();
  useUser.mockReturnValue({ user: { id: 1, is_admin: true } });
  renderButton();
  expect(screen.queryByRole('button', { name: GLEAN_NEWS_LABEL })).toBeNull();
});

test('shown when available; a press starts the news glean and opens the reply', async () => {
  useUser.mockReturnValue({ user: { id: 1, news_glean_available: true } });
  api.post.mockResolvedValue({ data: { prompt_node_id: 40, llm_node_id: 41 } });
  renderButton({ model: 'gpt-5.6-luna' });
  fireEvent.click(screen.getByRole('button', { name: GLEAN_NEWS_LABEL }));
  expect(api.post).toHaveBeenCalledWith('/read/news/from-node/12', { model: 'gpt-5.6-luna' });
  await waitFor(() => expect(screen.getByText('Node page 41')).toBeInTheDocument());
});

test('a refusal is said in a toast', async () => {
  useUser.mockReturnValue({ user: { id: 1, news_glean_available: true } });
  api.post.mockRejectedValue({ response: { status: 403, data: { error: 'Glean news is not available on your account.' } } });
  renderButton();
  fireEvent.click(screen.getByRole('button', { name: GLEAN_NEWS_LABEL }));
  await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith(
    'Glean news is not available on your account.', 6000));
  expect(screen.getByRole('button', { name: GLEAN_NEWS_LABEL })).not.toBeDisabled();
});
