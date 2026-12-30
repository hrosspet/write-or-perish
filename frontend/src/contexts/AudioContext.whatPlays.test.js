// What the player says of the file it plays, for the line on the Voice page
// (call/PlayedSound.js): above all whether it still needs the connection.
import React from 'react';
import { act, render } from '@testing-library/react';
import { AudioProvider, useAudio } from './AudioContext';
import { ToastProvider } from './ToastContext';

let audio;
let players;
const Page = () => { audio = useAudio(); return null; };

// As a browser's: *src* reads as a whole address, and *has* are the seconds of
// the file that are there.
class Player {
  constructor(src = '') {
    Object.assign(this, {
      src, currentTime: 0, duration: 60, playbackRate: 1, paused: true, ended: false, has: [],
      addEventListener: () => {}, removeEventListener: () => {}, load: () => {},
    });
    players.push(this);
  }

  set src(url) { this.address = url && new URL(url, document.baseURI).href; }

  get src() { return this.address; }

  get buffered() {
    return { length: this.has.length, start: (i) => this.has[i][0], end: (i) => this.has[i][1] };
  }

  play() { this.paused = false; return Promise.resolve(); }

  pause() { this.paused = true; }
}

const realAudio = window.Audio;
beforeEach(() => {
  players = [];
  window.Audio = Player;
  render(<ToastProvider><AudioProvider><Page /></AudioProvider></ToastProvider>);
});
afterEach(() => { window.Audio = realAudio; });

const load = (urls, durations) => act(async () => {
  audio.loadAudioQueue(urls, { title: 'x', url: urls[0] }, durations);
});

test.each([
  ['all of it', 0, [[0, 60]], true],
  ['some of it', 0, [[0, 20]], false],
  ['nothing yet', 0, [], false],
  ['to its end from where it was moved to', 45, [[0, 10], [40, 60]], true],
  ['its end, but not the place where it plays', 20, [[0, 10], [40, 60]], false],
])('it needs the connection no more once it has the file to its end: %s', async (_, at, has, is) => {
  await load(['/media/a.mp3'], [60]);
  Object.assign(players[0], { currentTime: at, has });
  expect(audio.whatPlays()).toMatchObject({ url: '/media/a.mp3', index: 0, time: at, isLoaded: is });
});

test('a new reply, while the player still holds the file of the last one', async () => {
  await load(['/media/a.mp3'], [60]);
  players[0].has = [[0, 60]];
  // Its durations are asked for first.
  await load(['/media/b.mp3'], null);
  expect(audio.whatPlays()).toMatchObject({ url: '/media/b.mp3', isLoaded: false });
});
