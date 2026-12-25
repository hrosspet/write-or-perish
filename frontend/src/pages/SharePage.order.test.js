// The Share page lists drafts above what is published, the newest first
// (A.241): a draft just saved from a session must not stand at the bottom.
jest.mock('../components/MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { username: 'mara', share_v1_enabled: true } }),
}));
jest.mock('../api', () => ({ get: jest.fn() }));

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../api';
import SharePage from './SharePage';

const share = (id, status, content) => ({
  id, status, content, share_type: 'other',
  created_at: '2026-12-20T10:00:00Z', published_at: '2026-12-21T10:00:00Z',
  revoked_at: '2026-12-22T10:00:00Z',
});

test('drafts stand first, in the order the server sends them (newest first)', async () => {
  api.get.mockResolvedValue({ data: { shares: [
    share(4, 'draft', 'newer draft'),
    share(3, 'published', 'published piece'),
    share(2, 'draft', 'older draft'),
    share(1, 'revoked', 'taken back'),
  ] } });
  render(<MemoryRouter><SharePage /></MemoryRouter>);
  await screen.findByText('newer draft');
  const text = document.body.textContent;
  const at = (s) => text.indexOf(s);
  expect(at('Drafts')).toBeLessThan(at('newer draft'));
  expect(at('newer draft')).toBeLessThan(at('older draft'));
  expect(at('older draft')).toBeLessThan(at('published piece'));
  expect(at('published piece')).toBeLessThan(at('taken back'));
});
