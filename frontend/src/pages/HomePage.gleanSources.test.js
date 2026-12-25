// The Glean card's sources (NEWS_GLEAN_V1, experimental): under Voice /
// Text, a second row with the enabled sources in the same segmented
// style, only with two or more of them. Choosing one saves it for the
// user (PUT glean_source) and never starts the card; the card starts the
// same flow as before.
const mockPut = jest.fn();
jest.mock('../contexts/AudioContext', () => ({ useAudio: () => ({}) }));
jest.mock('../api', () => ({
  __esModule: true,
  default: { put: (...args) => mockPut(...args) },
}));
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockNavigate = jest.fn();
jest.mock('react-router-dom', () => ({
  ...jest.requireActual('react-router-dom'),
  useNavigate: () => mockNavigate,
}));

import React from 'react';
import { render, screen, fireEvent, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import HomePage from './HomePage';

const PEOPLE = { key: 'people', name: 'People' };
const NEWS = { key: 'news', name: 'News' };
const WORLD = { key: 'world_risks', name: 'World risks' };
const setUser = jest.fn();

const renderHome = (user) => {
  mockUserCtx = { user: { username: 'ana', has_own_entries: true, glean_enabled: true, ...user }, setUser };
  return render(<MemoryRouter><HomePage /></MemoryRouter>);
};

const sourceRow = () => screen.queryByRole('radiogroup', { name: 'Glean: what it reads' });

beforeAll(() => {
  window.IntersectionObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

beforeEach(() => {
  mockNavigate.mockReset();
  mockPut.mockReset();
  mockPut.mockResolvedValue({ data: {} });
  setUser.mockReset();
  localStorage.clear();
});

test('without the source fields the Glean card is as before', () => {
  renderHome({});
  expect(screen.getByRole('group', { name: 'Glean' })).toBeInTheDocument();
  expect(sourceRow()).toBeNull();
});

test('one enabled source: no row', () => {
  renderHome({ glean_sources: [NEWS], glean_source: 'news' });
  expect(sourceRow()).toBeNull();
});

test('no enabled source: no Glean card', () => {
  renderHome({ glean_sources: [], glean_source: null });
  expect(screen.queryByRole('group', { name: 'Glean' })).toBeNull();
});

test('three sources: one segment each, the chosen one checked; choosing saves it', () => {
  renderHome({ glean_sources: [PEOPLE, NEWS, WORLD], glean_source: 'news' });
  const glean = screen.getByRole('group', { name: 'Glean' });
  const row = within(glean).getByRole('radiogroup', { name: 'Glean: what it reads' });
  const radios = within(row).getAllByRole('radio');
  expect(radios.map((r) => r.textContent)).toEqual(['People', 'News', 'World risks']);
  expect(within(row).getByRole('radio', { name: 'News' })).toHaveAttribute('aria-checked', 'true');
  fireEvent.click(within(row).getByRole('radio', { name: 'World risks' }));
  expect(mockPut).toHaveBeenCalledWith('/dashboard/user', { glean_source: 'world_risks' });
  expect(within(row).getByRole('radio', { name: 'World risks' })).toHaveAttribute('aria-checked', 'true');
  // Choosing never starts the card.
  expect(mockNavigate).not.toHaveBeenCalled();
  // The card starts the same flow as before.
  fireEvent.click(screen.getByRole('button', { name: 'Glean by voice' }));
  expect(mockNavigate).toHaveBeenCalledWith('/voice?glean=1');
});

test('arrow keys move between the sources', () => {
  renderHome({ glean_sources: [PEOPLE, NEWS], glean_source: 'people' });
  const row = sourceRow();
  fireEvent.keyDown(row, { key: 'ArrowRight' });
  expect(mockPut).toHaveBeenCalledWith('/dashboard/user', { glean_source: 'news' });
  expect(within(row).getByRole('radio', { name: 'News' })).toHaveAttribute('aria-checked', 'true');
});
