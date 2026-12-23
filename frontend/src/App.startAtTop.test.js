// A page opened by a link or from the menu begins at its top (#978): the
// window keeps its place when the app changes the address, so the Log opened
// from the end of a long thread began scrolled down.
let mockUser = null;
jest.mock('./contexts/UserContext', () => ({
  useUser: () => ({
    user: mockUser, loading: false, setUser: () => {},
    markHasOwnEntries: () => {}, reloadUser: () => {},
  }),
}));
jest.mock('./contexts/AudioContext', () => ({
  AudioProvider: ({ children }) => children,
  useAudio: () => ({}),
}));
jest.mock('./hooks/useSessionUpdates', () => ({
  ...jest.requireActual('./hooks/useSessionUpdates'),
  useSessionUpdates: () => [null, () => {}],
}));
jest.mock('./api', () => ({
  __esModule: true,
  default: { get: () => new Promise(() => {}), post: () => new Promise(() => {}) },
}));
jest.mock('./components/NavBar', () => () => null);
jest.mock('./components/SpendCapBanner', () => () => null);
jest.mock('./components/DataDeletionBanner', () => () => null);
jest.mock('./components/ProfileGenerationWatcher', () => () => null);
jest.mock('./components/MarkdownBody', () => () => null);
jest.mock('./components/SearchModal', () => () => null);
jest.mock('./components/NodeFormModal', () => () => null);
jest.mock('./components/Log', () => () => <div>log-page</div>);
jest.mock('./components/NodeDetailWrapper', () => () => <div>thread-page</div>);
jest.mock('./pages/PublicThreadPage', () => () => <div>public-thread-page</div>);
jest.mock('./pages/HomePage', () => () => <div>home-page</div>);
// The account page goes to its anchor in an effect of its own, as the real one.
jest.mock('./pages/AccountPage', () => {
  const { useEffect } = jest.requireActual('react');
  const { useLocation } = jest.requireActual('react-router-dom');
  return function Account() {
    const { hash } = useLocation();
    useEffect(() => { if (hash) mockPlaces.push(hash); }, [hash]);
    return <div>account-page</div>;
  };
});
const mockPlaces = [];

import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { MemoryRouter, useNavigate } from 'react-router-dom';
import App from './App';

const ana = { id: 1, username: 'ana', approved: true, terms_up_to_date: true };
let go;
const Hand = () => { go = useNavigate(); return null; };
const start = (path) => render(
  <MemoryRouter initialEntries={[path]}><Hand /><App /></MemoryRouter>);
const move = (...to) => act(async () => { go(...to); });
const TOP = 'top';

beforeEach(() => {
  mockUser = ana;
  mockPlaces.length = 0;
  window.scrollTo = (x, y) => { mockPlaces.push(x === 0 && y === 0 ? TOP : [x, y]); };
});

test('from a thread to the Log: the Log begins at its top, once', async () => {
  start('/node/5');
  expect(mockPlaces).toEqual([]);
  await move('/log');
  expect(screen.getByText('log-page')).toBeInTheDocument();
  expect(mockPlaces).toEqual([TOP]);
});

test('from the Log to a thread too; the thread then goes to its entry itself', async () => {
  start('/log');
  await move('/node/5');
  expect(screen.getByText('thread-page')).toBeInTheDocument();
  expect(mockPlaces).toEqual([TOP]);
});

test('an address that replaces another path is a new page as well', async () => {
  start('/log');
  await move('/account', { replace: true });
  expect(mockPlaces).toEqual([TOP]);
});

test('Back and Forward are left to the browser', async () => {
  start('/log');
  await move('/account');
  mockPlaces.length = 0;
  await move(-1);
  expect(screen.getByText('log-page')).toBeInTheDocument();
  await move(1);
  expect(screen.getByText('account-page')).toBeInTheDocument();
  expect(mockPlaces).toEqual([]);
});

test.each([
  ['the Log', '/log', '/log?view=all'],
  ['Home', '/', '/?changelog=1'],
  ['the account page', '/account?checkout=done', '/account'],
])('another query is the same page: %s', async (_name, from, to) => {
  start(from);
  await move(to);
  await move(from, { replace: true });
  expect(mockPlaces).toEqual([]);
});

test('a page with an anchor goes to it after the top; an anchor within the page is left alone', async () => {
  start('/log');
  await move('/account#model');
  expect(mockPlaces).toEqual([TOP, '#model']);
  await move('/account#ai-usage');
  expect(mockPlaces).toEqual([TOP, '#model', '#ai-usage']);
});

test.each([['/node/5', '/node/6'], ['/node/5', '/@ben/a-walk']])(
  'from thread to thread (%s to %s) no jump to the top: the page moves to the next entry', async (from, to) => {
    start(from);
    await move(to);
    expect(mockPlaces).toEqual([]);
  });

test('a visitor going from one public thread to another begins at the top', async () => {
  mockUser = null;
  start('/node/5');
  await move('/node/6');
  expect(screen.getByText('public-thread-page')).toBeInTheDocument();
  expect(mockPlaces).toEqual([TOP]);
});
