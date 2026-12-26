// Home shows one line at a time: a message from a person first, and then
// Loore's own line only at the next visit (utils/homeLine).
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: (...a) => mockGet(...a), post: jest.fn(), put: jest.fn(), delete: jest.fn() },
}));
let mockUser;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, setUser: () => {} }),
}));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: () => {} }) }));
jest.mock('../contexts/AudioContext', () => ({ useAudio: () => ({}) }));
jest.mock('./StreamingMicButton', () => () => null);
jest.mock('../ownHome/OwnHomeFrame', () => () => <div data-testid="frame" />);

import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import HomePage from '../pages/HomePage';
import { AppDialogProvider } from '../contexts/AppDialogContext';
import { noteUpdates, holdOwnLine } from '../utils/homeLine';

const FROM_BEN = { entry_id: 5, node_id: 9, username: 'ben' };
let line;
let ownHome;
const home = (dialogOpen = false) => (
  <MemoryRouter><AppDialogProvider value={dialogOpen}><HomePage /></AppDialogProvider></MemoryRouter>
);
const open = async () => {
  let shown;
  await act(async () => { shown = render(home()); });
  return shown;
};
const thread = () => screen.queryByTestId('home-thread-line');
const year = () => screen.queryByTestId('year-line');

beforeAll(() => {
  window.IntersectionObserver = class { observe() {} unobserve() {} disconnect() {} };
});
beforeEach(() => {
  holdOwnLine(null);
  localStorage.clear();
  mockUser = {
    username: 'anna', has_own_entries: true, circles_enabled: true,
    year_v1_enabled: true, year_line: { year: 2026, made: false },
  };
  line = null;
  mockGet.mockReset();
  mockGet.mockImplementation(async (url) => (
    url === '/own-home/' ? { data: ownHome } : { data: { line } }));
});

test("Loore's own line waits until it is known that nobody wrote", async () => {
  let answer;
  mockGet.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
  await open();
  expect(year()).toBeNull();
  await act(async () => { answer({ data: { line: null } }); });
  expect(year()).toBeInTheDocument();
  expect(thread()).toBeNull();
});

test('without an answer, and without Circles, the own line comes', async () => {
  mockGet.mockRejectedValue(new Error('offline'));
  const shown = await open();
  expect(year()).toBeInTheDocument();
  shown.unmount();
  mockUser = { ...mockUser, circles_enabled: undefined };
  await open();
  expect(year()).toBeInTheDocument();
});

test('a person comes first, and the own line only at the next visit', async () => {
  line = FROM_BEN;
  const first = await open();
  expect(thread()).toBeInTheDocument();
  expect(year()).toBeNull();
  first.unmount();
  // Back on Home after the thread was read, in the same visit.
  line = null;
  const second = await open();
  expect(thread()).toBeNull();
  expect(year()).toBeNull();
  second.unmount();
  holdOwnLine(null); // the app is loaded again
  await open();
  expect(year()).toBeInTheDocument();
});

test('somebody writes while Home is open: their line takes the place', async () => {
  await open();
  expect(year()).toBeInTheDocument();
  line = FROM_BEN;
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  expect(thread()).toBeInTheDocument();
  expect(year()).toBeNull();
});

test.each([
  ['introduction_request', false], ['fix_ready_to_try', false], ['circle_share', false], ['errand', false],
  ['fix_live', true],
])('the updates with %s: the own line stands on Home: %s', async (type, stands) => {
  const { rerender } = await open();
  noteUpdates({ notifications: [{ type }] }, 'anna');
  await act(async () => { rerender(home(true)); });
  await act(async () => { rerender(home(false)); });
  expect(!!year()).toBe(stands);
});

test("on the person's own page the line stands above it, outside of the frame", async () => {
  ownHome = {
    active: true, agreed_reads: [], memory: null, proposal: null, writer: { model: 'Opus 5.5' },
    page: { id: 3, code: 'c', css: '', js: '', reads: [], created_at: '2027-01-02T20:00:00Z', wish: 'w' },
  };
  mockUser.own_home = { active: true };
  line = FROM_BEN;
  const shown = await open();
  const frame = screen.getByTestId('frame');
  expect(thread().compareDocumentPosition(frame)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(year()).toBeNull();
  shown.unmount();
  holdOwnLine(null);
  line = null;
  await open();
  expect(year().compareDocumentPosition(screen.getByTestId('frame'))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
});

describe('somebody waits for an answer to an introduction', () => {
  const WAITS = { people: 1, id: 7, name: 'Selvaraj', until: '2027-01-19T12:00:00Z' };
  const request = () => screen.queryByTestId('home-request-line');
  let waits;
  beforeEach(() => {
    mockUser.introductions_available = true;
    waits = null;
    mockGet.mockImplementation(async (url) => {
      if (url === '/own-home/') return { data: ownHome };
      return { data: { line: url === '/introductions/line-on-home' ? waits : line } };
    });
  });

  test('a thread of two comes before them, and is the only line', async () => {
    line = FROM_BEN;
    waits = WAITS;
    await open();
    expect(thread()).toBeInTheDocument();
    expect(request()).toBeNull();
    expect(year()).toBeNull();
  });

  test('their line stands alone, and the year at a later visit', async () => {
    waits = WAITS;
    const first = await open();
    expect(request()).toHaveTextContent('Selvaraj waits for your answer');
    expect(year()).toBeNull();
    first.unmount();
    waits = null; // answered, in the same visit
    const second = await open();
    expect(request()).toBeNull();
    expect(year()).toBeNull();
    second.unmount();
    holdOwnLine(null);
    await open();
    expect(year()).toBeInTheDocument();
  });

  test('an error while a thread line stands brings no second line', async () => {
    line = FROM_BEN;
    waits = WAITS;
    await open();
    mockGet.mockRejectedValue(new Error('offline'));
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(thread()).toBeInTheDocument();
    expect(request()).toBeNull();
    expect(year()).toBeNull();
  });
});
