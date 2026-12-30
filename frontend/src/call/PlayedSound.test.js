// What the Voice page shows while a reply plays: the line, and the page's pulse
// and bars wherever the line can't be true.
let mockWave;
jest.mock('./CallLine', () => ({ wave, state }) => {
  mockWave = wave;
  return <i data-testid="line">{state}</i>;
});
const mockLook = jest.fn();
jest.mock('./playedWave', () => ({
  ...jest.requireActual('./playedWave'), lookAt: (...args) => mockLook(...args),
}));

import React from 'react';
import { act, render, screen } from '@testing-library/react';
import PlayedSound, { RESTS_FIRST_MS, RESTS_LATER_MS, RESTS_MS } from './PlayedSound';

// Ten loud seconds.
const POINTS = { high: new Float32Array(500).fill(0.5), low: new Float32Array(500).fill(-0.5) };
let player;
let rerender;
let isLive;
// The sound goes on by itself while it sounds; not while it *waits* for its file.
const whatPlays = () => {
  const { waits, ...now } = player.plays;
  const passed = now.isSounding && !waits ? (Date.now() - player.since) / 1000 : 0;
  return { ...now, time: now.time + passed };
};
const lookedAt = () => mockLook.mock.calls.map(([url]) => url);
const page = () => {
  const audio = { ...player.said, whatPlays };
  return <PlayedSound audio={audio} isLive={isLive}><b>as today</b></PlayedSound>;
};
const flush = () => act(async () => { for (let i = 0; i < 10; i += 1) await Promise.resolve(); }); // eslint-disable-line no-await-in-loop
const pass = async (ms) => { act(() => { jest.advanceTimersByTime(ms); }); await flush(); };
const is = async (said = {}, plays = {}) => {
  Object.assign(player.said, said);
  Object.assign(player.plays, { time: whatPlays().time }, plays);
  player.since = Date.now();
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
    since: Date.now(),
    said: {
      isPlaying: false, waitingForChunks: false, cumulativeTime: 0, totalDuration: 8,
    },
    plays: {
      urls: ['/a'], url: '/a', index: 0, time: 0, rate: 1,
      isSounding: false, hasEnded: false, isLoaded: true,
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
  await plays({ url: '/b', index: 1, time: 0 });
  await pass(100);
  expect(shown()).toBe('line');
  expect(lookedAt()).toEqual(['/a', '/b']);
});

test('the sound comes first: no look while the player needs the connection', async () => {
  await is({}, { isLoaded: false });
  await plays();
  await pass(RESTS_FIRST_MS - 100);
  expect(shown()).toBe('line');
  // Loore speaks, and the line stands still: not for long.
  await pass(200);
  expect(shown()).toBe('today');
  // A browser that never says that it has all of it: so it stays.
  await pass(60000);
  expect(shown()).toBe('today');
  expect(mockLook).not.toHaveBeenCalled();
  await is({}, { isLoaded: true });
  await pass(100);
  expect(shown()).toBe('line');
});

test('nothing ahead: the next piece is looked at when it plays, and is all there', async () => {
  // Chrome keeps the player waiting for a file that the page is loading at that
  // moment, until the page has all of it (measured on 30 December 2026 with a
  // minute of speech as the second piece: 12.9 s of silence at 60 kB a second).
  await is({}, { urls: ['/a', '/b', '/c'] });
  await plays();
  await pass(7000);
  expect(lookedAt()).toEqual(['/a']);
  await plays({
    url: '/b', index: 1, time: 0, isLoaded: false, waits: true,
  });
  // While nothing sounds the line rests, however long.
  await pass(20000);
  expect(lookedAt()).toEqual(['/a']);
  expect(shown()).toBe('line');
  await plays({ waits: false });
  await pass(2000);
  expect(lookedAt()).toEqual(['/a']);
  expect(shown()).toBe('line');
  expect(mockWave.at(mockWave.look()).who).toBe(null);
  await is({}, { isLoaded: true });
  await pass(100);
  expect(lookedAt()).toEqual(['/a', '/b']);
  act(() => { jest.advanceTimersByTime(40); });
  expect(mockWave.at(mockWave.look()).who).toBe('loore');
});

test('a later piece whose points don\'t come: the pulse and bars until they do', async () => {
  await is({}, { urls: ['/a', '/b'] });
  await pass(100);
  await plays({
    url: '/b', index: 1, time: 0, isLoaded: false,
  });
  await pass(RESTS_LATER_MS - 100);
  expect(shown()).toBe('line');
  // Only what sounds counts.
  await is({ isPlaying: false }, { isSounding: false });
  await pass(60000);
  expect(shown()).toBe('line');
  await plays();
  await pass(400);
  expect(shown()).toBe('today');
  await is({}, { isLoaded: true });
  await pass(100);
  expect(shown()).toBe('line');
});

test('a look is broken off when the player needs the connection again', async () => {
  mockLook.mockImplementation(() => new Promise(() => {}));
  const signals = () => mockLook.mock.calls.map(([, signal]) => signal.aborted);
  await is({}, { urls: ['/a', '/b'] });
  await plays();
  await pass(500);
  expect(signals()).toEqual([false]);
  // The next piece begins.
  await plays({
    url: '/b', index: 1, time: 0, isLoaded: false,
  });
  await pass(100);
  expect(signals()).toEqual([true]);
  await is({}, { isLoaded: true });
  await pass(100);
  expect(signals()).toEqual([true, false]);
  // Moved to a place of this one that the player doesn't have.
  await is({}, { isLoaded: false });
  await pass(100);
  expect(signals()).toEqual([true, true]);
  // Back at the first one: it is looked at once more.
  mockLook.mockResolvedValue(POINTS);
  await plays({ url: '/a', index: 0, isLoaded: true });
  await pass(100);
  expect(lookedAt()).toEqual(['/a', '/b', '/a']);
  expect(shown()).toBe('line');
});

test('the page closes: its look is broken off', async () => {
  mockLook.mockImplementation(() => new Promise(() => {}));
  const { unmount } = render(page());
  await pass(100);
  unmount();
  expect(mockLook.mock.calls[0][1].aborted).toBe(true);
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
  await pass(100);
  expect(shown()).toBe('line');
  await plays({ url: '/a', index: 0 });
  expect(shown()).toBe('today');
});

test('a player that doesn\'t say what plays: as today', async () => {
  render(<PlayedSound audio={{ isPlaying: true }} isLive><b>as today</b></PlayedSound>);
  await flush();
  expect(shown()).toBe('today');
});
