// What a page of the web app does with audio an earlier page could not
// send: sends it, says so, and asks before a sign-out would delete it.
import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import UnsentAudio from './UnsentAudio';
import { ThemeProvider } from '../contexts/ThemeContext';
import { ToastProvider } from '../contexts/ToastContext';
import { fakeIndexedDB, fakeLocks } from '../testing/fakeBrowserStore';
import { accountDeleted, holdRecording, keepChunk } from '../utils/unsentAudio';
import { RECORDING_DEVICE_KEY } from '../utils/recordingDevice';

const mockServer = { answer: null, asked: [] };
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: (url, body) => {
      mockServer.asked.push(url);
      return mockServer.answer(url, body);
    },
  },
}));
let mockUser = { id: 7 };
let mockLoading = false;
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser, loading: mockLoading }) }));

const ARRIVED = /^The rest of your recording has reached Loore: open Voice to continue or discard it\.$/;
const taken = () => Promise.resolve({ status: 202, data: {} });
const refuse = (status, data = {}) => () => Promise.reject(Object.assign(new Error('no'), { response: { status, data } }));
const wait = (ms = 60) => act(async () => { await new Promise((resolve) => { setTimeout(resolve, ms); }); });
const keep = (sessionId = 's1', chunkIndex = 0, deviceKey = 'k') => keepChunk({
  userId: 7, sessionId, chunkIndex, sha256: 'd', deviceKey, blob: new Blob(['audio'], { type: 'audio/webm' }),
});
const followed = jest.fn();
const page = () => render(
  <ThemeProvider>
    <ToastProvider>
      <UnsentAudio />
      <a href="/auth/logout" onClick={(event) => { followed(); event.preventDefault(); }}>Logout</a>
    </ToastProvider>
  </ThemeProvider>,
);

let disk;
beforeEach(() => {
  disk = fakeIndexedDB();
  window.indexedDB = disk;
  Object.defineProperty(navigator, 'locks', { configurable: true, value: fakeLocks() });
  mockServer.asked = [];
  mockServer.answer = taken;
  mockUser = { id: 7 };
  followed.mockReset();
  jest.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => { console.warn.mockRestore(); delete window.indexedDB; });

test('kept audio is sent when the app opens, and that is said once', async () => {
  await keep('s1', 0);
  await keep('s1', 1);
  await keep('s2', 0);
  page();
  await wait();
  expect(screen.getAllByText(ARRIVED)).toHaveLength(1);
  expect(disk.rows('chunks')).toEqual([]);
});

test('in Voice, whose page has the buttons, it sends nobody to Voice', async () => {
  window.history.pushState({}, '', '/voice');
  await keep();
  page();
  await wait();
  expect(screen.getByText('The rest of your recording has reached Loore.')).toBeInTheDocument();
  window.history.pushState({}, '', '/');
});

test('without kept audio nothing is asked of the server and nothing said', async () => {
  page();
  await wait();
  expect(mockServer.asked).toEqual([]);
  expect(screen.queryByText(ARRIVED)).toBeNull();
});

test('nobody signed in: it stays; signed in again: it goes', async () => {
  await keep();
  mockUser = null;
  const { rerender } = page();
  await wait();
  expect(mockServer.asked).toEqual([]);
  mockUser = { id: 7 };
  rerender(
    <ThemeProvider><ToastProvider><UnsentAudio /></ToastProvider></ThemeProvider>,
  );
  await wait();
  expect(screen.getByText(ARRIVED)).toBeInTheDocument();
});

test('a deleted account’s audio goes when nothing can restore the account', async () => {
  await keep();
  await accountDeleted({ user_id: 7, delete_on: new Date(Date.now() + 20).toISOString() });
  await wait();
  mockUser = null;
  mockLoading = true;     // it may be signed in again
  const { rerender } = page();
  await wait();
  expect(disk.rows('chunks')).toHaveLength(1);
  mockLoading = false;
  rerender(
    <ThemeProvider><ToastProvider><UnsentAudio /></ToastProvider></ThemeProvider>,
  );
  await wait();
  expect(disk.rows('chunks')).toEqual([]);
  expect(mockServer.asked).toEqual([]);
});

test('no answer: tried again when the connection is back', async () => {
  await keep();
  mockServer.answer = () => Promise.reject(new Error('Network Error'));
  page();
  await wait();
  expect(mockServer.asked).toHaveLength(1);
  expect(screen.queryByText(ARRIVED)).toBeNull();
  mockServer.answer = taken;
  act(() => { window.dispatchEvent(new Event('online')); });
  await wait();
  expect(screen.getByText(ARRIVED)).toBeInTheDocument();
});

test('what a recording of this page left unsent goes once the page let go of it', async () => {
  const letGo = holdRecording('s1');
  await keep('s1', 0, RECORDING_DEVICE_KEY);
  page();
  await wait();
  expect(mockServer.asked).toEqual([]);
  act(() => { letGo(); });
  await wait();
  expect(mockServer.asked[0]).toBe('/drafts/streaming/s1/audio-chunk');
});

test('the server’s own sentence is said when the audio became a recording of its own', async () => {
  await keep();
  mockServer.answer = () => Promise.resolve({ status: 202, data: { session_id: 's9', message: 'Kept as a draft of its own.' } });
  page();
  await wait();
  expect(screen.getByText('Kept as a draft of its own.')).toBeInTheDocument();
  expect(screen.queryByText(ARRIVED)).toBeNull();
});

test('audio the server can’t read is offered as a file, and stays until it is discarded', async () => {
  const create = URL.createObjectURL;
  URL.createObjectURL = () => 'blob:the-audio';
  await keep();
  mockServer.answer = refuse(400, { code: 'init_parse_failed' });
  page();
  await wait();
  const save = screen.getByText('Save the audio');
  expect(save).toHaveAttribute('href', 'blob:the-audio');
  expect(save).toHaveAttribute('download', 'recording.webm');
  // Whether the file was saved, the page can't know: here it wasn't.
  save.addEventListener('click', (event) => event.preventDefault());
  fireEvent.click(save);
  await wait();
  expect(disk.rows('audio')).toHaveLength(1);
  fireEvent.click(screen.getByText('Discard'));
  await wait();
  expect(disk.rows('audio')).toEqual([]);
  expect(disk.rows('chunks')).toEqual([]);
  expect(screen.queryByText('Save the audio')).toBeNull();
  URL.createObjectURL = create;
});

test('signing out with nothing unsent asks nothing', async () => {
  page();
  await wait();
  fireEvent.click(screen.getByText('Logout'));
  await wait();
  expect(followed).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('signing out with unsent audio asks first: staying keeps it, agreeing deletes it', async () => {
  await keep();
  mockServer.answer = refuse(503, { code: 'maintenance' });
  page();
  await wait();
  fireEvent.click(screen.getByText('Logout'));
  await wait();
  expect(followed).not.toHaveBeenCalled();
  expect(screen.getByRole('dialog')).toHaveTextContent('Some audio you recorded hasn\'t reached Loore yet.');
  fireEvent.click(screen.getByText('Stay signed in'));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(disk.rows('chunks')).toHaveLength(1);

  fireEvent.click(screen.getByText('Logout'));
  await wait();
  fireEvent.click(screen.getByText('Sign out and delete it'));
  await wait();
  expect(disk.rows('chunks')).toEqual([]);
  expect(followed).toHaveBeenCalledTimes(1);
});

test('another account’s kept audio does not hold a sign-out up', async () => {
  await keep();
  mockUser = { id: 8 };
  page();
  await wait();
  fireEvent.click(screen.getByText('Logout'));
  await wait();
  expect(followed).toHaveBeenCalledTimes(1);
  expect(disk.rows('chunks')).toHaveLength(1);
});
