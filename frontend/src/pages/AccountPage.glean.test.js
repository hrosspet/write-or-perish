// The Glean switch in Account settings (#435, Peter 2026-10-09): shown
// inside the rollout gate (glean_available), set to the user's effective
// value (on by default with Community Archive or X data, which the server
// works out), and saving it stores the user's explicit choice.
let mockUserCtx;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => mockUserCtx,
}));
const mockPut = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: jest.fn(),
    delete: jest.fn(),
    put: (...args) => mockPut(...args),
    get: jest.fn(() => new Promise(() => {})),
  },
}));
jest.mock('../components/ModelSelector', () => () => null);

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AccountPage from './AccountPage';

const baseUser = {
  username: 'ana', email: 'ana@example.com', twitter_login: false,
  pending_email: null, pending_email_expired: false, plan: 'alpha',
};

const renderPage = (user) => {
  mockUserCtx = { user: { ...baseUser, ...user }, setUser: jest.fn() };
  return render(<MemoryRouter><AccountPage /></MemoryRouter>);
};

const gleanSwitch = () => screen.queryByRole('switch', { name: 'Glean' });

beforeEach(() => {
  mockPut.mockReset();
});

test('outside the rollout gate there is no Glean switch', () => {
  renderPage({ glean_available: false, glean_enabled: false });
  expect(gleanSwitch()).toBeNull();
});

test('inside the gate the switch shows the effective value', () => {
  renderPage({ glean_available: true, glean_enabled: true });
  expect(gleanSwitch()).toBeChecked();
});

test('turning it off saves the explicit choice', async () => {
  const updated = { ...baseUser, glean_available: true, glean_enabled: false };
  mockPut.mockResolvedValue({ data: { user: updated } });
  renderPage({ glean_available: true, glean_enabled: true });
  fireEvent.click(gleanSwitch());
  expect(mockPut).toHaveBeenCalledWith('/dashboard/user', { glean_enabled: false });
  await waitFor(() => expect(mockUserCtx.setUser).toHaveBeenCalledWith(updated));
});

// What Glean reads (NEWS_GLEAN_V1, experimental): switches under the
// switch, only when the server sends the choices (inside the experiment).
const CHOICES = [
  { key: 'people', name: 'People', available: true, ticked: true, note: null },
  { key: 'news', name: 'News', available: true, ticked: false, note: null },
  { key: 'world_risks', name: 'World risks', available: false, ticked: true,
    note: 'Needs a Sentinel sign-in (flask news-sentinel-login).' },
];

test('without the choices there are no switches', () => {
  renderPage({ glean_available: true, glean_enabled: true });
  expect(screen.queryByText('What Glean reads')).toBeNull();
  expect(screen.queryByRole('switch', { name: 'News' })).toBeNull();
});

test('with Glean off the switches are not shown', () => {
  renderPage({ glean_available: true, glean_enabled: false, glean_source_choices: CHOICES });
  expect(screen.queryByText('What Glean reads')).toBeNull();
});

test('the three switches show what is ticked and what is not offered', () => {
  renderPage({ glean_available: true, glean_enabled: true, glean_source_choices: CHOICES });
  expect(screen.getByText('What Glean reads')).toBeInTheDocument();
  expect(screen.getByRole('switch', { name: 'People' })).toBeChecked();
  expect(screen.getByRole('switch', { name: 'News' })).not.toBeChecked();
  const world = screen.getByRole('switch', { name: 'World risks' });
  expect(world).toBeDisabled();
  expect(screen.getByText('Needs a Sentinel sign-in (flask news-sentinel-login).')).toBeInTheDocument();
});

test('turning one on saves the whole ticked list', async () => {
  const updated = { ...baseUser, glean_available: true, glean_enabled: true,
    glean_source_choices: CHOICES.map((c) => (c.key === 'news' ? { ...c, ticked: true } : c)) };
  mockPut.mockResolvedValue({ data: { user: updated } });
  renderPage({ glean_available: true, glean_enabled: true, glean_source_choices: CHOICES });
  fireEvent.click(screen.getByRole('switch', { name: 'News' }));
  expect(mockPut).toHaveBeenCalledWith('/dashboard/user',
    { glean_sources: ['people', 'news', 'world_risks'] });
  await waitFor(() => expect(mockUserCtx.setUser).toHaveBeenCalledWith(updated));
});

test('turning one off leaves it out of the list', () => {
  mockPut.mockResolvedValue({ data: {} });
  const bothTicked = CHOICES.map((c) => (c.key === 'news' ? { ...c, ticked: true } : c));
  renderPage({ glean_available: true, glean_enabled: true, glean_source_choices: bothTicked });
  fireEvent.click(screen.getByRole('switch', { name: 'People' }));
  expect(mockPut).toHaveBeenCalledWith('/dashboard/user', { glean_sources: ['news', 'world_risks'] });
});

test('the last ticked source Loore can offer cannot be turned off', () => {
  // World risks is ticked but not offered: People is the last one.
  renderPage({ glean_available: true, glean_enabled: true, glean_source_choices: CHOICES });
  const people = screen.getByRole('switch', { name: 'People' });
  expect(people).toBeChecked();
  expect(people).toBeDisabled();
  expect(screen.getByRole('switch', { name: 'News' })).not.toBeDisabled();
});

test('each source switch exposes its state and shows why the last one is locked', () => {
  renderPage({ glean_available: true, glean_enabled: true, glean_source_choices: CHOICES });
  const people = screen.getByRole('switch', { name: 'People' });
  expect(people).toHaveAttribute('aria-checked', 'true');
  expect(people).toHaveAttribute('title', expect.stringContaining('At least one source stays on'));
  const news = screen.getByRole('switch', { name: 'News' });
  expect(news).toHaveAttribute('aria-checked', 'false');
  expect(news).not.toHaveAttribute('title');
});

test('a switch can be focused and is a native button, so Space and Enter toggle it', () => {
  renderPage({ glean_available: true, glean_enabled: true, glean_source_choices: CHOICES });
  const news = screen.getByRole('switch', { name: 'News' });
  news.focus();
  expect(news).toHaveFocus();
  expect(news.tagName).toBe('BUTTON');
});

// News for everyone (NEWS_GLEAN_FOR_ALL, Peter 2026-12-16): an account
// without X data gleans News only, so with the sources shown the helper
// names them, not the tweets.
const NEWS_ONLY = [
  { key: 'people', name: 'People', available: true, ticked: false, note: null },
  { key: 'news', name: 'News', available: true, ticked: true, note: null },
];

test('with the sources shown the helper names them, not the tweets', () => {
  renderPage({ glean_available: true, glean_enabled: true, glean_source_choices: NEWS_ONLY });
  expect(screen.getByText(/Loore reads the sources below against what you said/)).toBeInTheDocument();
  expect(screen.queryByText(/day's tweets in the Community Archive/)).toBeNull();
  // News alone is the last source on: locked while Glean is on.
  expect(screen.getByRole('switch', { name: 'News' })).toBeDisabled();
  expect(screen.getByRole('switch', { name: 'People' })).not.toBeChecked();
  expect(screen.queryByRole('switch', { name: 'World risks' })).toBeNull();
});

test('without the sources the helper is about the tweets, as before', () => {
  renderPage({ glean_available: true, glean_enabled: true });
  expect(screen.getByText(/day's tweets in the Community Archive/)).toBeInTheDocument();
});
