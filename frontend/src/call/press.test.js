import { closeSound, unlockSound } from './press';

let contexts;
beforeEach(() => {
  contexts = [];
  window.AudioContext = function AudioContext() {
    Object.assign(this, {
      state: 'suspended', resume: jest.fn(), close: jest.fn(() => Promise.resolve()),
      createBufferSource: () => ({ connect() {}, start() {} }), createBuffer: () => ({}),
    });
    contexts.push(this);
  };
});
afterEach(() => {
  contexts.forEach(closeSound);
  delete window.AudioContext;
});

test('the press unlocks the sound; without sound in the browser there is none', () => {
  expect(unlockSound().resume).toHaveBeenCalled();
  delete window.AudioContext;
  expect(unlockSound()).toBe(null);
});

test('after the last call other sound plays as before', () => {
  navigator.audioSession = { type: 'ambient' };
  const first = unlockSound();
  const second = unlockSound();
  expect(navigator.audioSession.type).toBe('play-and-record');
  closeSound(first);
  expect(first.close).toHaveBeenCalled();
  expect(navigator.audioSession.type).toBe('play-and-record');
  closeSound(second);
  expect(navigator.audioSession.type).toBe('ambient');
  closeSound(null);
  delete navigator.audioSession;
});
