import {
  isExplained, keepPress, noteExplained, takePress, unlockSound,
} from './press';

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
  localStorage.clear();
  jest.useFakeTimers('modern');
});
afterEach(() => { delete window.AudioContext; jest.useRealTimers(); });

test('the press unlocks the sound; without sound in the browser there is none', () => {
  expect(unlockSound().resume).toHaveBeenCalled();
  delete window.AudioContext;
  expect(unlockSound()).toBe(null);
});

test('a press on the Voice page is used once, by the page it leads to', () => {
  expect(takePress()).toBe(null);
  keepPress();
  expect(takePress()).toBe(contexts[0]);
  expect(takePress()).toBe(null);
  keepPress();
  jest.advanceTimersByTime(60000);
  expect(takePress()).toBe(null);
  expect(contexts[1].close).toHaveBeenCalled();
});

test('a call is explained until the first one has started', () => {
  expect(isExplained()).toBe(false);
  noteExplained();
  expect(isExplained()).toBe(true);
});
