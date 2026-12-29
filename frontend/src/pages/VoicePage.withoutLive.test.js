// Without the switch (user.live_call) the Voice page is as it was before the
// live conversation: its markup in every phase, and what it asks of the
// server and of the microphone. The snapshot was made by this file with the
// code of the release that takes the live conversation in, before it did
// (85aa77f82). When the page is changed on purpose for everyone, it is made
// again (-u).
let mockUser;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, markHasOwnEntries: () => {} }),
}));
jest.mock('../contexts/ToastContext', () => {
  const toast = { addToast: () => 1, removeToast: () => {} };
  return { useToast: () => toast };
});
const mockRequests = [];
jest.mock('../api', () => {
  const answers = {
    '/drafts/interrupted': [],
    '/voice/availability': { allowed: true },
    '/drafts/streaming/init': { draft_id: 7, session_id: 's1' },
  };
  const told = (body) => (body instanceof FormData ? [...body.entries()].map(
    ([name, value]) => [name, value instanceof Blob ? `${value.size} bytes ${value.type}` : value])
    : body);
  const ask = (method) => (url, ...rest) => {
    mockRequests.push([method, url, ...(rest.length ? [told(rest[0])] : [])]);
    return Promise.resolve({ data: answers[url] || {} });
  };
  return {
    __esModule: true,
    default: { get: ask('GET'), post: ask('POST'), delete: ask('DELETE'), patch: ask('PATCH') },
  };
});
jest.mock('../contexts/AudioContext', () => {
  const audio = {
    isPlaying: false, currentAudio: null, currentTime: 0, duration: 0, waitingForChunks: false,
    generatingTTS: false,
  };
  ['stop', 'pause', 'play', 'warmup', 'setGeneratingTTS', 'loadAudio', 'loadAudioQueue',
    'appendChunkToQueue', 'renameChapter', 'seekTo', 'skipBackward', 'skipForward', 'setQueueComplete',
  ].forEach((name) => { audio[name] = () => {}; });
  return { useAudio: () => audio, useOptionalAudio: () => audio };
});

import React from 'react';
import {
  act, fireEvent, render, screen,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import VoicePage from './VoicePage';

class FakeRecorder {
  static latest = null;

  static isTypeSupported(type) { return type.startsWith('audio/webm'); }

  constructor(stream, options) {
    Object.assign(this, { state: 'inactive', mimeType: options.mimeType });
    mockRequests.push(['MediaRecorder', JSON.stringify(options)]);
    FakeRecorder.latest = this;
  }

  start(ms) { this.state = 'recording'; mockRequests.push(['recorder.start', ms]); }

  pause() { this.state = 'paused'; if (this.onpause) this.onpause(); }

  resume() { this.state = 'recording'; if (this.onresume) this.onresume(); }

  requestData() { mockRequests.push(['recorder.requestData']); }

  chunk(letters) {
    this.ondataavailable({ data: new Blob([letters], { type: this.mimeType }) });
  }

  stop() {
    this.state = 'inactive';
    mockRequests.push(['recorder.stop']);
    this.chunk('last');
    if (this.onstop) this.onstop();
  }
}

const track = () => ({
  readyState: 'live', enabled: true, stop() { mockRequests.push(['track.stop']); },
  addEventListener() {}, removeEventListener() {},
});
const flush = () => act(async () => { for (let i = 0; i < 30; i += 1) await Promise.resolve(); }); // eslint-disable-line no-await-in-loop

let source;
beforeEach(() => {
  jest.useFakeTimers('modern');
  jest.setSystemTime(1.8e12);
  jest.spyOn(Math, 'random').mockReturnValue(0.5);
  jest.spyOn(console, 'log').mockImplementation(() => {});
  mockRequests.length = 0;
  mockUser = { id: 1, username: 'alice', default_ai_usage: 'chat', approved: true };
  localStorage.clear();
  sessionStorage.clear();
  window.MediaRecorder = FakeRecorder;
  global.MediaRecorder = FakeRecorder;
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: {
      getUserMedia: async (constraints) => {
        mockRequests.push(['getUserMedia', constraints]);
        const only = track();
        return { active: true, getTracks: () => [only], getAudioTracks: () => [only] };
      },
      addEventListener() {}, removeEventListener() {},
    },
  });
  URL.createObjectURL = () => 'blob:fake';
  URL.revokeObjectURL = () => {};
  window.EventSource = class {
    constructor(url) {
      this.url = url;
      this.on = {};
      source = this;
      mockRequests.push(['EventSource', url]);
    }

    addEventListener(type, listener) { this.on[type] = listener; }

    removeEventListener() {}

    close() { mockRequests.push(['EventSource closed', this.url]); }
  };
  navigator.sendBeacon = (url) => { mockRequests.push(['beacon', url]); return true; };
});
afterEach(() => { jest.useRealTimers(); jest.restoreAllMocks(); });

test.each([
  ['on a new thread', '/voice'],
  ['in a thread', '/voice?parent=12'],
])('the page, its requests and the microphone are as they were: %s', async (_, path) => {
  const steps = [];
  const look = async (name) => {
    await flush();
    steps.push(`── ${name}`, document.body.innerHTML.replace(/></g, '>\n<'));
  };
  render(<MemoryRouter initialEntries={[path]}><VoicePage /></MemoryRouter>);
  await look('ready');
  fireEvent.click(screen.getByRole('button', { name: 'Record' }));
  await look('recording');
  await act(async () => { jest.advanceTimersByTime(15000); FakeRecorder.latest.chunk('sound'); });
  await look('recording, 15 seconds later');
  await act(async () => { jest.advanceTimersByTime(15000); FakeRecorder.latest.chunk('sounds'); });
  // The Stop ring has no name on that page.
  fireEvent.click(screen.getAllByRole('button').pop());
  await look('stopping');
  await act(async () => {
    source.on.all_complete({ data: JSON.stringify({ content: 'I was at the river.' }) });
  });
  await look('processing');
  expect(steps.join('\n')).toMatchSnapshot('markup');
  // The recording device's key is another one in every tab.
  const [, , { device_key: key }] = mockRequests.find(([, url]) => url === '/drafts/streaming/init');
  expect(mockRequests.map((one) => JSON.stringify(one)).join('\n').split(key).join('KEY'))
    .toMatchSnapshot('requests');
  // And it did record, or there would be little to compare.
  expect(mockRequests.filter(([method, url]) => method === 'POST'
    && url === '/drafts/streaming/s1/audio-chunk')).toHaveLength(3);
});
