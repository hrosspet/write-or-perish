// Loore's voice (/account/voice): pressing a card only plays it, "Use this
// voice" is what saves; the voice in use can always be found and heard; the
// default is marked and can be gone back to; what fails is said.
const mockSetUser = jest.fn();
const mockPauseReading = jest.fn();
let mockDialogOpen;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { username: 'ana' }, setUser: mockSetUser }),
}));
jest.mock('../contexts/AudioContext', () => ({
  useAudio: () => ({ isPlaying: false, pause: mockPauseReading }),
}));
jest.mock('../contexts/AppDialogContext', () => ({
  useAppDialogOpen: () => mockDialogOpen,
}));
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), put: jest.fn() },
}));

import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import api from '../api';
import VoiceChoicePage from './VoiceChoicePage';

// GET /api/voices as backend/routes/voices.py answers it.
const voice = (id, name, sex, home, kind = 'standard') => ({
  id, name, sex, home, kind, sample: `/api/voices/${id}.mp3?v=abc`, volume: 0.8, seconds: 9.6,
});
const ADA = 'en-GB-AdaMultilingualNeural';
const OLLIE = 'en-GB-OllieMultilingualNeural';
const SERAPHINA = 'de-DE-SeraphinaMultilingualNeural';
const AVA_HD = 'en-US-Ava-DragonHDLatestNeural';
const AVA_HD_2 = 'en-US-Ava-DragonHDOmniLatestNeural';
const OFFER = {
  current: null,
  default: SERAPHINA,
  text: 'That walk by the river after the rain.',
  voices: [
    voice(AVA_HD, 'Ava HD', 'woman', 'US English', 'hd'),
    voice(AVA_HD_2, 'Ava HD 2', 'woman', 'US English', 'hd'),
    voice(ADA, 'Ada', 'woman', 'British English'),
    voice(OLLIE, 'Ollie', 'man', 'British English'),
    voice('en-US-FableTurboMultilingualNeural', 'Fable', null, 'US English'),
    voice(SERAPHINA, 'Seraphina', 'woman', 'German'),
  ],
};
const without = (id) => OFFER.voices.map((v) => (v.id === id ? { ...v, sample: null, volume: 1, seconds: null } : v));
const file = (id) => `/api/voices/${id}.mp3?v=abc`;

let play;
let pause;
beforeEach(() => {
  mockDialogOpen = false;
  mockSetUser.mockReset();
  mockPauseReading.mockReset();
  api.get.mockReset();
  api.put.mockReset();
  play = jest.spyOn(window.HTMLMediaElement.prototype, 'play').mockImplementation(function started() {
    act(() => { fireEvent.play(this); });
    return Promise.resolve();
  });
  pause = jest.spyOn(window.HTMLMediaElement.prototype, 'pause').mockImplementation(function stopped() {
    act(() => { fireEvent.pause(this); });
  });
  jest.spyOn(window.HTMLMediaElement.prototype, 'load').mockImplementation(() => {});
});
afterEach(() => jest.restoreAllMocks());

const open = async (offer = {}) => {
  if (!api.get.getMockImplementation()) api.get.mockResolvedValue({ data: { ...OFFER, ...offer } });
  render(
    <MemoryRouter initialEntries={['/account/voice']}>
      <Routes>
        <Route path="/account/voice" element={<VoiceChoicePage />} />
        <Route path="/account" element={<p>The Account page</p>} />
      </Routes>
    </MemoryRouter>,
  );
  await act(async () => {});
};
const card = (name) => screen.getByRole('button', { name: new RegExp(`^(Play|Pause) ${name}, (?!the voice in use)`) });
const names = () => screen.getAllByRole('listitem').map((li) => li.querySelector('b').firstChild.textContent);
const inUse = () => screen.getByRole('button', { name: /, the voice in use$/ });
const player = () => within(screen.getByRole('region', { name: 'Player' }));
const press = async (what) => { await act(async () => { fireEvent.click(what, { detail: 1 }); }); };
const key = async (k, on = document.body) => { await act(async () => { fireEvent.keyDown(on, { key: k }); }); };
const sound = () => document.querySelector('audio');

test('a card names the voice, plays its sample as loud as the others, and saves nothing', async () => {
  await open();
  await press(card('Ada'));
  expect(sound()).toHaveAttribute('src', file(ADA));
  expect(sound().volume).toBe(0.8);
  expect(play).toHaveBeenCalledTimes(1);
  expect(mockPauseReading).toHaveBeenCalled(); // what Loore was reading stops
  expect(card('Ada')).toHaveAccessibleName('Pause Ada, woman, British English');
  expect(player().getByText('Ada')).toBeInTheDocument();

  await press(card('Ada'));
  expect(pause).toHaveBeenCalled();
  expect(card('Ada')).toHaveAccessibleName('Play Ada, woman, British English');
  expect(api.put).not.toHaveBeenCalled();
});

test('the words of the samples are there; no prices, seconds, or technical names', async () => {
  await open();
  expect(screen.getByText('“That walk by the river after the rain.”')).toBeInTheDocument();
  await press(card('Ada'));
  expect(document.body).not.toHaveTextContent(/\$|\bsec|9\.6|mp3|Neural|Dragon|Multilingual/);
});

test('without a choice the default is in use, and marked as the default', async () => {
  await open();
  expect(inUse()).toHaveTextContent('Seraphina');
  expect(card('Seraphina')).toHaveAccessibleName('Play Seraphina, woman, German, the default, in use');
  expect(screen.queryByRole('button', { name: /Back to the default/ })).toBeNull();
  expect(player().getByRole('button', { name: 'Use this voice' })).toBeDisabled();
});

test('"Use this voice" makes it the one in use, and the way back to the default sends no name', async () => {
  const user = { username: 'ana', speech_voice: ADA };
  api.put.mockResolvedValue({ data: { user } });
  await open();
  await press(card('Ada'));
  await press(player().getByRole('button', { name: 'Use this voice' }));
  expect(api.put).toHaveBeenLastCalledWith('/dashboard/user', { speech_voice: ADA });
  expect(mockSetUser).toHaveBeenCalledWith(user);
  expect(screen.getByText("From now on, Loore reads to you in Ada's voice.")).toBeInTheDocument();
  expect(inUse()).toHaveTextContent('Ada');
  expect(card('Ada')).toHaveAccessibleName(/, in use$/);

  // Pressed once more, the button of the voice in use sends nothing.
  await press(player().getByRole('button', { name: 'In use' }));
  expect(api.put).toHaveBeenCalledTimes(1);

  await press(screen.getByRole('button', { name: 'Back to the default, Seraphina' }));
  expect(api.put).toHaveBeenLastCalledWith('/dashboard/user', { speech_voice: null });
  expect(inUse()).toHaveTextContent('Seraphina');
});

test('a choice that was not saved goes back, with a sentence', async () => {
  let refuse;
  api.put.mockReturnValue(new Promise((_, reject) => { refuse = reject; }));
  await open({ current: OLLIE });
  await press(card('Ada'));
  await press(screen.getByRole('button', { name: 'Use Ada' }));
  expect(inUse()).toHaveTextContent('Ada');
  await press(screen.getByRole('button', { name: 'Back to the default, Seraphina' })); // while it is saved: nothing
  expect(api.put).toHaveBeenCalledTimes(1);

  await act(async () => { refuse(new Error('Network Error')); });
  expect(screen.getByRole('alert')).toHaveTextContent("That wasn't saved. Loore still reads in Ollie's voice. Please try again.");
  expect(inUse()).toHaveTextContent('Ollie');
  expect(player().getByRole('button', { name: 'Use this voice' })).toBeEnabled();
  expect(mockSetUser).not.toHaveBeenCalled();
});

test('a chosen voice that is no longer offered: the page says so, and the default can be kept', async () => {
  api.put.mockResolvedValue({ data: {} });
  await open({ current: 'de-DE-GoneMultilingualNeural' });
  expect(screen.getByRole('note')).toHaveTextContent('The voice you chose is no longer offered. Loore reads in the default voice, Seraphina, until you choose another.');
  expect(inUse()).toHaveTextContent('Seraphina');
  await press(screen.getByRole('button', { name: 'Keep Seraphina' }));
  expect(api.put).toHaveBeenCalledWith('/dashboard/user', { speech_voice: null });
  expect(screen.queryByRole('note')).toBeNull();
});

test('a sample that cannot be played is said, and the others still play', async () => {
  await open();
  play.mockImplementationOnce(() => Promise.reject(Object.assign(new Error('no'), { name: 'NotSupportedError' })));
  await press(card('Ada'));
  expect(screen.getByRole('alert')).toHaveTextContent("Ada can't be played right now.");
  await press(card('Ollie'));
  expect(screen.getByRole('alert')).toBeEmptyDOMElement();
  expect(card('Ollie')).toHaveAccessibleName(/^Pause/);
});

test('a voice without a sample yet can be used, and says that it cannot be played', async () => {
  await open({ current: ADA, voices: without(ADA) });
  await press(card('Ollie'));
  await press(card('Ada'));
  expect(pause).toHaveBeenCalled();
  expect(play).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('alert')).toHaveTextContent("Ada can't be played right now.");
  expect(player().getByRole('button', { name: 'In use' })).toBeInTheDocument();
});

test('playing all passes by a voice without a sample', async () => {
  await open({ voices: without(SERAPHINA) });
  await press(card('Fable'));
  await press(player().getByRole('button', { name: /^Play all/ }));
  await act(async () => { fireEvent.ended(sound()); });
  expect(sound()).toHaveAttribute('src', file(AVA_HD));
});

test('women, men, all; the steady voices stand before the HD voices', async () => {
  await open();
  expect(names()).toEqual(['Ada', 'Ollie', 'Fable', 'Seraphina', 'Ava HD', 'Ava HD 2']);
  await press(screen.getByRole('button', { name: 'Men' }));
  expect(names()).toEqual(['Ollie']);
  expect(screen.queryByRole('heading', { name: 'HD voices' })).toBeNull();
  // The voice in use is still there to be heard, and is found again.
  await press(inUse());
  expect(names()).toHaveLength(6);
  expect(card('Seraphina')).toHaveAccessibleName(/^Pause/);
  await press(screen.getByRole('button', { name: 'Women' }));
  expect(names()).toEqual(['Ada', 'Seraphina', 'Ava HD', 'Ava HD 2']);
});

test('the voice in use is heard beside a candidate, which keeps its place', async () => {
  await open();
  await press(card('Ada'));
  await press(inUse());
  expect(sound()).toHaveAttribute('src', file(SERAPHINA));
  expect(player().getByText('The voice in use')).toBeInTheDocument();
  expect(player().getByRole('button', { name: 'Use Ada' })).toBeEnabled();
  await press(player().getByRole('button', { name: 'Back to Ada' }));
  expect(sound()).toHaveAttribute('src', file(ADA));
});

test('the keys: space, the arrows, C, Enter and U; none while a dialog is open', async () => {
  api.put.mockResolvedValue({ data: {} });
  await open();
  await key(' ');
  expect(sound()).toHaveAttribute('src', file(ADA));
  await key('ArrowRight');
  expect(sound()).toHaveAttribute('src', file(OLLIE));
  await key('c');
  expect(sound()).toHaveAttribute('src', file(SERAPHINA));
  await key('Enter');
  expect(sound()).toHaveAttribute('src', file(OLLIE));
  await key('ArrowLeft');
  await key('ArrowLeft');
  expect(screen.getByText('This is the first voice.')).toBeInTheDocument();
  expect(api.put).not.toHaveBeenCalled();
  await key('u');
  expect(api.put).toHaveBeenCalledWith('/dashboard/user', { speech_voice: ADA });
});

test('with a dialog open the page takes no keys', async () => {
  mockDialogOpen = true;
  await open();
  await key(' ');
  expect(play).not.toHaveBeenCalled();
});

test('the list is one stop for the Tab key, which goes along with the arrow keys', async () => {
  await open();
  const stops = () => screen.getAllByRole('listitem')
    .map((li) => li.querySelector('button')).filter((b) => b.tabIndex === 0);
  expect(stops()).toEqual([card('Ada')]);
  card('Ada').focus();
  await act(async () => { fireEvent.click(card('Ada'), { detail: 0 }); }); // Enter
  await key('ArrowRight', card('Ada'));
  expect(card('Ollie')).toHaveFocus();
  expect(stops()).toEqual([card('Ollie')]);

  // "Use" goes away once it is pressed: the keyboard stays at the card.
  api.put.mockResolvedValue({ data: {} });
  screen.getByRole('button', { name: 'Use Ollie' }).focus();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Use Ollie' }), { detail: 0 }); });
  expect(card('Ollie')).toHaveFocus();
});

test('"Play all from here" goes on by itself and ends with the last voice', async () => {
  await open();
  await press(card('Seraphina'));
  await press(player().getByRole('button', { name: /^Play all/ }));
  await act(async () => { fireEvent.ended(sound()); });
  expect(sound()).toHaveAttribute('src', file(AVA_HD));
  await act(async () => { fireEvent.ended(sound()); });
  expect(sound()).toHaveAttribute('src', file(AVA_HD_2));
  await act(async () => { fireEvent.ended(sound()); });
  expect(screen.getByText('That was the last voice.')).toBeInTheDocument();
  expect(player().getByRole('button', { name: /^Play all/ })).toHaveAttribute('aria-pressed', 'false');
});

test.each([
  ['answers 404', () => api.get.mockRejectedValue({ response: { status: 404 } })],
  ['offers no voices', () => api.get.mockResolvedValue({ data: { current: null, default: null, voices: [] } })],
])('while the server %s the address leads to the Account page', async (_, answer) => {
  answer();
  await open();
  expect(screen.getByText('The Account page')).toBeInTheDocument();
});

test('voices that did not load can be asked for again', async () => {
  api.get.mockRejectedValueOnce({ response: { status: 500 } }).mockResolvedValue({ data: OFFER });
  render(<MemoryRouter><VoiceChoicePage /></MemoryRouter>);
  expect(screen.getByText('Loading the voices…')).toBeInTheDocument();
  await act(async () => {});
  expect(screen.getByRole('alert')).toHaveTextContent("The voices didn't load.");
  await press(screen.getByRole('button', { name: 'Try again' }));
  expect(names()).toHaveLength(6);
});
