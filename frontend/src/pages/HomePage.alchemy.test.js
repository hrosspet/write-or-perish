// The Alchemy card (A.230): only for those let in, below the other cards.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({ useUser: () => mockUserCtx }));
const mockNavigate = jest.fn();
jest.mock('react-router-dom', () => ({
  ...jest.requireActual('react-router-dom'),
  useNavigate: () => mockNavigate,
}));

import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import HomePage from './HomePage';

const renderHome = (user) => {
  mockUserCtx = { user: { username: 'ana', has_own_entries: true, ...user } };
  return render(<MemoryRouter><HomePage /></MemoryRouter>);
};

beforeAll(() => {
  window.IntersectionObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
beforeEach(() => { mockNavigate.mockReset(); });

test.each([
  ['without Glean', {}],
  ['with Glean', { glean_enabled: true }],
  ['with Glean and Share', { glean_enabled: true, share_v1_enabled: true }],
])('%s: one card at the end, which opens the page', (_, user) => {
  renderHome({ alchemy_available: true, ...user });
  const titles = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent);
  expect(titles.filter((t) => t === 'Alchemy')).toHaveLength(1);
  expect(titles[titles.length - 1]).toBe('Alchemy');
  expect(screen.getByText('Walk through a book, one passage at a time.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Alchemy' }));
  expect(mockNavigate).toHaveBeenCalledTimes(1);
  expect(mockNavigate).toHaveBeenCalledWith('/alchemy');
});

test.each([[{}], [{ glean_enabled: true }]])('not let in: no card (%j)', (user) => {
  renderHome(user);
  expect(screen.queryByText('Alchemy')).toBeNull();
});
