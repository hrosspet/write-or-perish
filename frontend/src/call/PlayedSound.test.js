// What the Voice page shows while a reply plays: the line, and the page's pulse
// and bars wherever the line can't be true.
let mockWave;
jest.mock('./CallLine', () => ({ wave, state }) => {
  mockWave = wave;
  return <i data-testid="line">{state}</i>;
});
const mockLook = jest.fn();
jest.mock('./playedWave', () => ({
  ...jest.requireActual('./playedWave'), lookAt: (url) => mockLook(url),
}));

import React from 'react';
import { act, render, screen } from '@testing-library/react';
import PlayedSound, { RESTS_MS } from './PlayedSound';

// Ten loud seconds.
const POINTS = { high: new Float32Array(500).fill(0.5), low: new Float32Array(500).fill(-0.5) };
let player;
let rerender;
let isLive;
const page = () => {
  const audio = { ...player.said, whatPlays: () => ({ ...player.plays }) };
  return <PlayedSound audio={audio} isLive={isLive}><b>as today</b></PlayedSound>;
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
  || (screen.queryByText('as today') && 'today');

beforeEach(() => {
  jest.useFakeTimers('modern');
  rerender = null;
  isLive = true;
  mockLook.mockReset();
  mockLook.mockResolvedValue(POINTS);
  player = {
    said: {
      isPlaying: false, waitingForChunks: false, cumulativeTime: 0, totalDuration: 8,
    },
    plays: {
      urls: ['/a'], url: '/a', index: 0, time: 0, rate: 1,
      isSounding: false, hasEnded: false, ahead: 8, isLoaded: true,
    },
  };
});
afterEach(() => jest.useRealTimers());

test('it rests until somebody presses Play, and then shows the sound, in Loore\'s colour', async () => {
  await is();
  await pass(60000);
  expect(shown()).toBe('line');
  expect(mockWave.at(mockWave.look()).who).toBe(null);
  await plays({ time: 0.01 });
  act(() => { jest.advanceTimersByTime(40); });
  expect(shown()).toBe('line');
  expect(screen.getByTestId('line')).toHaveTextContent('speaking');
  expect(mockWave.at(mockWave.look()).who).toBe('loore');
});

test('without live conversations on the account: as today, and no file is looked at', async () => {
  isLive = false;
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
  await plays({ url: '/b', index: 1 });
  expect(shown()).toBe('line');
  expect(mockLook.mock.calls).toEqual([['/a'], ['/b']]);
});

test('the sound comes first: no second look while the player needs the connection', async () => {
  await is({}, { isLoaded: false, ahead: 2 });
  await plays();
  await pass(600);
  expect(mockLook).not.toHaveBeenCalled();
  expect(shown()).toBe('line');
  // Loore speaks, and the line stands still: not for long.
  await pass(200);
  expect(shown()).toBe('today');
  await is({}, { ahead: 12 });
  await pass(100);
  expect(shown()).toBe('line');
});

test('a browser that doesn\'t say what it has loaded', async () => {
  await is({}, { isLoaded: false, ahead: null });
  await plays({ time: 0.5 });
  await pass(100);
  expect(mockLook).not.toHaveBeenCalled();
  await plays({ time: 1.1 });
  await pass(100);
  expect(shown()).toBe('line');
});

test('a long reply: the piece that plays and the one after it, one at a time', async () => {
  const waiting = [];
  mockLook.mockImplementation(() => new Promise((resolve) => { waiting.push(resolve); }));
  await is({}, { urls: ['/a', '/b', '/c', '/d', '/e'] });
  await pass(500);
  expect(mockLook.mock.calls).toEqual([['/a']]);
  waiting[0](POINTS);
  await flush();
  await pass(500);
  expect(mockLook.mock.calls).toEqual([['/a'], ['/b']]);
  waiting[1](POINTS);
  await flush();
  await pass(5000);
  expect(mockLook).toHaveBeenCalledTimes(2);
  // Moved to another piece: that one next. Until its points are there it rests.
  await plays({ url: '/d', index: 3 });
  await pass(5000);
  expect(mockLook.mock.calls[2]).toEqual(['/d']);
  expect(shown()).toBe('line');
  expect(mockWave.at(mockWave.look()).who).toBe(null);
  waiting[2](POINTS);
  await flush();
  await is({}, { time: 0.01 });
  act(() => { jest.advanceTimersByTime(40); });
  expect(mockWave.at(mockWave.look()).who).toBe('loore');
});

test('a file longer than a phone can hold at once is not looked at', async () => {
  await is({ chunkDurations: [3600] });
  await plays();
  await pass(100);
  expect(mockLook).not.toHaveBeenCalled();
  expect(shown()).toBe('today');
});

test('a file that can not be looked at: that piece as today, the next with its line', async () => {
  mockLook.mockRejectedValueOnce(new Error('unreadable'));
  await is({}, { urls: ['/a', '/b'] });
  await pass(100);
  await plays();
  expect(shown()).toBe('today');
  await plays({ url: '/b', index: 1 });
  expect(shown()).toBe('line');
  await plays({ url: '/a', index: 0 });
  expect(shown()).toBe('today');
});

test('a player that doesn\'t say what plays: as today', async () => {
  render(<PlayedSound audio={{ isPlaying: true }} isLive><b>as today</b></PlayedSound>);
  await flush();
  expect(shown()).toBe('today');
});
