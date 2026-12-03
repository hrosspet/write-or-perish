// MarkdownBody pulls in react-markdown (ESM, untransformed by CRA jest).
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('../api', () => ({ post: jest.fn(), delete: jest.fn() }));
jest.mock('../contexts/UserContext', () => ({ useUser: jest.fn() }));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockToast }) }));

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import ExternalQuoteBubble from './ExternalQuoteBubble';
import { SAVE_LABEL, SAVED_LABEL } from './PickSaveBookmark';

const pick = (overrides) => ({
  id: 42,
  content: 'A picked tweet.',
  source: 'read_pick',
  author_handle: 'carol',
  url: 'https://x.com/carol/status/1',
  user_id: 7,
  read_at: null,
  recommendation_kind: 'read',
  saved: false,
  ...overrides,
});

const show = (quote, props = {}) => render(
  <MemoryRouter>
    <ExternalQuoteBubble nodeId={9} showRecommendationFeedback quote={quote} {...props} />
  </MemoryRouter>,
);

beforeEach(() => {
  api.post.mockReset();
  api.delete.mockReset();
  mockToast.mockReset();
  useUser.mockReturnValue({ user: { id: 7 } });
  window.open = jest.fn();
});

test('an unsaved pick shows an outline bookmark that saves it', async () => {
  api.post.mockResolvedValue({ data: { saved: true, id: 42, source: 'twitter_bookmark' } });
  show(pick());
  const button = screen.getByRole('button', { name: SAVE_LABEL });
  expect(button).toHaveAttribute('aria-pressed', 'false');
  expect(button.querySelector('svg')).toHaveAttribute('fill', 'none');
  fireEvent.click(button);
  expect(api.post).toHaveBeenCalledWith('/external/items/42/save');
  const saved = await screen.findByRole('button', { name: SAVED_LABEL });
  expect(saved).toHaveAttribute('aria-pressed', 'true');
  expect(saved.querySelector('svg')).toHaveAttribute('fill', 'currentColor');
  // The click did not open the reference page or the post.
  expect(window.open).not.toHaveBeenCalled();
});

test('the filled bookmark takes the pick back out of the references', async () => {
  api.delete.mockResolvedValue({ data: { saved: false, id: 42, source: 'news_pick' } });
  show(pick({ source: 'web_clip', recommendation_kind: 'news', saved: true }));
  fireEvent.click(screen.getByRole('button', { name: SAVED_LABEL }));
  expect(api.delete).toHaveBeenCalledWith('/external/items/42/save');
  expect(await screen.findByRole('button', { name: SAVE_LABEL })).toBeInTheDocument();
});

test('every kind of glean pick has it', () => {
  for (const kind of ['read', 'news', 'world_risk']) {
    const { unmount } = show(pick({ recommendation_kind: kind }));
    expect(screen.getByRole('button', { name: SAVE_LABEL })).toBeInTheDocument();
    unmount();
  }
});

test('only the owner sees it, and only on a pick', () => {
  useUser.mockReturnValue({ user: { id: 8 } });
  const { unmount } = show(pick());
  expect(screen.queryByRole('button', { name: SAVE_LABEL })).toBeNull();
  unmount();
  useUser.mockReturnValue({ user: { id: 7 } });
  show(pick({ recommendation_kind: undefined }));
  expect(screen.queryByRole('button', { name: SAVE_LABEL })).toBeNull();
});

test('a refused save says why and keeps the outline', async () => {
  api.post.mockRejectedValue({ response: { data: { error: 'It is in your references already.' } } });
  show(pick());
  fireEvent.click(screen.getByRole('button', { name: SAVE_LABEL }));
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith('It is in your references already.', 4000));
  expect(screen.getByRole('button', { name: SAVE_LABEL })).toBeInTheDocument();
});
