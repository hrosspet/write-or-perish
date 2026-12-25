// A thread Loore opened for two stands under the other person's name.
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true, default: { get: (...a) => mockGet(...a) },
}));
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { id: 2, username: 'ben', circles_enabled: true } }),
}));

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import SharedWithYouPage from './SharedWithYouPage';

const entry = (over) => ({
  id: 5, title: '@anna and @ben', preview: '', created_at: '2025-10-28T09:00:00',
  last_reply_by: null, by_loore: true, ...over,
});
const show = async (people) => {
  mockGet.mockResolvedValue({
    data: { people, hidden: [], hidden_leavable: [], next_before: null },
  });
  render(<MemoryRouter><SharedWithYouPage /></MemoryRouter>);
  await screen.findByText('@anna and @ben');
};

test('it says that Loore opened it; there is nothing of hers to hide', async () => {
  await show([{ username: 'anna', entries: [entry()] }]);
  expect(screen.getByRole('heading', { name: '@anna' })).toBeInTheDocument();
  expect(screen.getByText('Opened by Loore, 28 October 2025')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Stop showing/ })).toBeNull();
});

test('beside an entry of hers the way to hide her is there', async () => {
  await show([{ username: 'anna', entries: [
    entry(), entry({ id: 6, title: 'Her own', by_loore: undefined }),
  ] }]);
  expect(screen.getByRole('button', { name: "Stop showing @anna's entries" }))
    .toBeInTheDocument();
});

test('once her account is gone it stands under Loore', async () => {
  await show([{ username: null, entries: [entry()] }]);
  expect(screen.getByRole('heading', { name: 'Loore' })).toBeInTheDocument();
});
