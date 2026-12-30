// What the Voice page shows while Loore's words play: the line, and the page's
// pulse and bars wherever the line can't be true.
let mockWave;
jest.mock('./CallLine', () => ({ wave, state }) => {
  mockWave = wave;
  return <i data-testid="line">{state}</i>;
});
jest.mock('../components/EcgAnimation', () => ({ active }) => (
  <i data-testid="pulse">{active ? 'beats' : 'still'}</i>));
const mockLook = jest.fn();
jest.mock('./playedWave', () => ({
  ...jest.requireActual('./playedWave'), lookAt: (url) => mockLook(url),
}));

import React from 'react';
import { act, render, screen } from '@testing-library/react';
import ClosingSound, { RESTS_MS } from './ClosingSound';

let player;
let rerender;
let isClosing;
const page = () => {
  const audio = { ...player.said, whatPlays: () => ({ ...player.plays }) };
  return <ClosingSound audio={audio} isClosing={isClosing}><b>as today</b></ClosingSound>;
};
const flush = () => act(async () => { for (let i = 0; i < 10; i += 1) await Promise.resolve(); }); // eslint-disable-line no-await-in-loop
const pass = async (ms) => { act(() => { jest.advanceTimersByTime(ms); }); await flush(); };
const is = async (said = {}, plays = {}) => {
  Object.assign(player.said, said);
  Object.assign(player.plays, plays);
  if (rerender) rerender(page());
  else ({ rerender } = render(page()));
  await flush();
};
const plays = (plan = {}) => is({ isPlaying: true }, { isSounding: true, ...plan });
const shown = () => (screen.queryByTestId('line') ? 'line' : null)
  || (screen.queryByTestId('pulse') ? 'pulse' : null) || (screen.queryByText('as today') && 'today');

beforeEach(() => {
  jest.useFakeTimers('modern');
  rerender = null;
  isClosing = true;
  mockLook.mockReset();
  mockLook.mockResolvedValue({ high: Float32Array.of(0.5), low: Float32Array.of(-0.5) });
  player = {
    said: {
      isPlaying: false, waitingForChunks: false, cumulativeTime: 0, totalDuration: 8,
    },
    plays: {
      urls: ['/a'], url: '/a', time: 0, rate: 1, isSounding: false, hasEnded: false, isLoaded: true,
    },
  };
});
afterEach(() => jest.useRealTimers());

test('before the first sound the page is as today; then the line, in Loore\'s colour', async () => {
  await is();
  expect(shown()).toBe('today');
  await plays();
  expect(shown()).toBe('line');
  expect(screen.getByTestId('line')).toHaveTextContent('speaking');
  expect(mockWave.at(mockWave.look()).who).toBe('loore');
});

test('any other reply keeps its pulse and bars, and its file is not looked at', async () => {
  isClosing = false;
  await plays();
  await pass(2000);
  expect(shown()).toBe('today');
  expect(mockLook).not.toHaveBeenCalled();
});

test('paused it stays; after the last word it comes to rest, then the page is as today', async () => {
  await plays();
  await is({ isPlaying: false, cumulativeTime: 3 }, { isSounding: false });
  await pass(60000);
  expect(shown()).toBe('line');
  await plays();
  await is({ isPlaying: false, cumulativeTime: 8 }, { isSounding: false, hasEnded: true });
  await pass(RESTS_MS - 100);
  expect(shown()).toBe('line');
  await pass(200);
  expect(shown()).toBe('today');
  // Once more from the beginning.
  await is({ cumulativeTime: 0 }, { hasEnded: false });
  await plays();
  expect(shown()).toBe('line');
});

test('between two pieces it waits; each piece is looked at when it is there', async () => {
  await plays();
  await is({ isPlaying: false, waitingForChunks: true, cumulativeTime: 8 },
    { isSounding: false, hasEnded: true });
  await pass(9000);
  expect(shown()).toBe('line');
  await is({ waitingForChunks: false }, { urls: ['/a', '/b'], hasEnded: false });
  await pass(100);
  await plays({ url: '/b' });
  expect(shown()).toBe('line');
  expect(mockLook.mock.calls).toEqual([['/a'], ['/b']]);
});

test('the sound comes first: no second look while the player still loads', async () => {
  await is({}, { isLoaded: false });
  await plays();
  await pass(400);
  expect(mockLook).not.toHaveBeenCalled();
  expect(shown()).toBe('pulse');
  expect(screen.getByTestId('pulse')).toHaveTextContent('still');
  await is({}, { isLoaded: true });
  await pass(100);
  expect(shown()).toBe('line');
});

test('the points come late: pulse and bars until then', async () => {
  let known;
  mockLook.mockReturnValue(new Promise((resolve) => { known = resolve; }));
  await plays();
  await pass(600);
  expect(shown()).toBe('pulse');
  await pass(200);
  expect(shown()).toBe('today');
  known({ high: Float32Array.of(0.5), low: Float32Array.of(-0.5) });
  await flush();
  expect(shown()).toBe('line');
});

test('a file that can not be looked at: that piece as today, the next with its line', async () => {
  mockLook.mockRejectedValueOnce(new Error('unreadable'));
  await is({}, { urls: ['/a', '/b'] });
  await pass(100);
  await plays();
  expect(shown()).toBe('today');
  await plays({ url: '/b' });
  expect(shown()).toBe('line');
  await plays({ url: '/a' });
  expect(shown()).toBe('today');
});

test('a player that doesn\'t say what plays: as today', async () => {
  render(<ClosingSound audio={{ isPlaying: true }} isClosing><b>as today</b></ClosingSound>);
  await flush();
  expect(shown()).toBe('today');
});
