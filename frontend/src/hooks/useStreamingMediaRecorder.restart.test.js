// The browser's recorder can stop by itself while somebody is speaking: with
// an error, without one, or it goes on and hands nothing over. It is started
// again; what was lost meanwhile, or that it can't be started, is told at
// once. Played with a turned clock and a recorder whose audio has a size.
import { renderHook, act } from '@testing-library/react';
import { useStreamingMediaRecorder } from './useStreamingMediaRecorder';

const BYTES_PER_SECOND = 16000;
let recorders;
let microphones;
let microphoneRefused;

class FakeRecorder {
  static isTypeSupported(m) { return m.startsWith('audio/webm'); }
  constructor(stream, opts) {
    this.state = 'inactive'; this.mimeType = opts.mimeType;
    this.header = true; this.deaf = false;
    recorders.push(this);
  }
  start(slice) {
    this.state = 'recording'; this.from = Date.now();
    this.timer = setInterval(() => this.hand(), slice);
  }
  // Hands over what it holds. A deaf one records nothing.
  hand() {
    if (this.deaf) return;
    const seconds = (Date.now() - this.from) / 1000;
    this.from = Date.now();
    if (this.ondataavailable) {
      this.ondataavailable({ data: new Blob(['x'.repeat(Math.round(seconds * BYTES_PER_SECOND))], { type: this.mimeType }) });
    }
  }
  requestData() { this.hand(); }
  pause() { this.state = 'paused'; clearInterval(this.timer); }
  end() { clearInterval(this.timer); this.state = 'inactive'; }
  stop() {
    const recording = this.state === 'recording';
    this.end();
    setTimeout(() => { if (recording) this.hand(); if (this.onstop) this.onstop(); }, 0);
  }
  // As the specification has it: error, the audio so far, stop.
  fail({ keepsAudio = true, says = true } = {}) {
    this.end();
    if (says && this.onerror) this.onerror({ error: new Error('capture failed') });
    if (keepsAudio) this.hand();
    if (this.onstop) this.onstop();
  }
}

const microphone = () => {
  const track = { readyState: 'live', stopped: false, stop() { this.stopped = true; }, addEventListener() {}, removeEventListener() {} };
  const stream = { track, getTracks: () => [track], getAudioTracks: () => [track] };
  microphones.push(stream);
  return stream;
};

let saved;
let pieces;
let told;
let hook;
beforeEach(() => {
  jest.useFakeTimers();
  recorders = []; microphones = []; pieces = []; told = []; microphoneRefused = false;
  saved = { recorder: global.MediaRecorder, devices: navigator.mediaDevices, create: URL.createObjectURL, revoke: URL.revokeObjectURL };
  global.MediaRecorder = FakeRecorder;
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: {
      getUserMedia: async () => {
        if (microphoneRefused) throw new Error('microphone in use');
        return microphone();
      },
    },
  });
  URL.createObjectURL = () => 'blob:x'; URL.revokeObjectURL = () => {};
  ['log', 'warn', 'error'].forEach((k) => jest.spyOn(console, k).mockImplementation(() => {}));
});
afterEach(() => {
  hook.unmount();
  ['log', 'warn', 'error'].forEach((k) => console[k].mockRestore());
  global.MediaRecorder = saved.recorder;
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: saved.devices });
  URL.createObjectURL = saved.create; URL.revokeObjectURL = saved.revoke;
  jest.useRealTimers();
});

const speak = async (seconds) => {
  for (let s = 0; s < seconds; s += 1) {
    await act(async () => { jest.advanceTimersByTime(1000); });
  }
};
const start = async () => {
  hook = renderHook(() => useStreamingMediaRecorder({
    onChunkReady: (blob, index) => pieces.push({ index, seconds: blob.size / BYTES_PER_SECOND }),
    onInterruption: (reason) => told.push(`paused: ${reason}`),
    onGap: (seconds) => told.push(`gap: ${seconds}`),
  }));
  await act(async () => { await hook.result.current.startRecording(); });
};
const recorded = () => Math.round(pieces.reduce((sum, p) => sum + p.seconds, 0));
const last = () => recorders[recorders.length - 1];

test('after an error a fresh recorder goes on, and nobody has to do anything', async () => {
  await start();
  await speak(67);
  await act(async () => { last().fail(); });
  await speak(60);

  expect(recorders).toHaveLength(2);
  expect(hook.result.current.status).toBe('recording');
  expect(hook.result.current.interrupted).toBe(false);
  expect(told).toEqual([]);
  expect(pieces.map((p) => p.index)).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8]);
  expect(recorded()).toBe(127);
  expect(Math.round(hook.result.current.duration)).toBe(127);
  expect(microphones[0].track.stopped).toBe(true);

  let stopped = false;
  await act(async () => { hook.result.current.stopRecording().then(() => { stopped = true; }); });
  await speak(1);
  expect(stopped).toBe(true);
  expect(hook.result.current.status).toBe('recorded');
});

test('beside a live conversation: it hears the new stream, muted if the person is, and a cut goes on from it', async () => {
  const heard = [];
  hook = renderHook(() => useStreamingMediaRecorder({
    onChunkReady: (blob, index) => pieces.push({ index, seconds: blob.size / BYTES_PER_SECOND }),
    onNewStream: (stream) => heard.push(stream),
  }));
  await act(async () => { await hook.result.current.startRecording({ audio: { echoCancellation: true } }); });
  await speak(5);
  act(() => hook.result.current.setMuted(true));
  expect(microphones[0].track.enabled).toBe(false);
  await act(async () => { last().fail(); });
  await speak(1);
  expect(heard).toEqual([microphones[1]]);
  expect(hook.result.current.getStream()).toBe(microphones[1]);
  expect(microphones[1].track.enabled).toBe(false);
  act(() => hook.result.current.setMuted(false));
  await speak(4);
  let next;
  await act(async () => { const cut = hook.result.current.cutRecording(); jest.advanceTimersByTime(1); next = await cut; });
  expect(next).toBe(pieces.length);
  expect(recorders).toHaveLength(3);
  await speak(20);
  await act(async () => { hook.result.current.stopRecording(); });
  await speak(1);
  expect(pieces.map((p) => p.index)).toEqual(pieces.map((_, i) => i));
  expect(recorded()).toBe(30);
  expect(heard).toHaveLength(1);
});

test('a recorder that stops without a word is started again as well', async () => {
  await start();
  await speak(20);
  await act(async () => { last().fail({ says: false }); });
  await speak(30);
  expect(recorders).toHaveLength(2);
  expect(hook.result.current.status).toBe('recording');
  expect(recorded()).toBe(50);
  expect(told).toEqual([]);
});

test('the audio an error took with it is told, once', async () => {
  await start();
  await speak(43);
  await act(async () => { last().fail({ keepsAudio: false }); });
  await speak(60);
  expect(hook.result.current.status).toBe('recording');
  expect(told).toEqual(['gap: 13']);
  expect(Math.round(hook.result.current.duration)).toBe(90);
});

test('a recorder that hands nothing over is replaced, and the lost time is told', async () => {
  await start();
  await speak(300);
  last().deaf = true;
  await speak(120);
  expect(recorders).toHaveLength(2);
  expect(told).toHaveLength(1);
  const [, lost] = told[0].match(/^gap: (\d+)$/);
  expect(Number(lost)).toBeGreaterThanOrEqual(45);
  expect(Number(lost)).toBeLessThan(50);
  expect(hook.result.current.status).toBe('recording');
  expect(Math.abs(recorded() - hook.result.current.duration)).toBeLessThan(16);
});

test('one that holds its audio back loses nothing, and nothing is said', async () => {
  await start();
  await speak(60);
  const rec = last();
  clearInterval(rec.timer);
  await speak(60);
  expect(recorders).toHaveLength(2);
  expect(told).toEqual([]);
  expect(Math.abs(recorded() - hook.result.current.duration)).toBeLessThan(16);
});

test('a second failure before any audio came: held paused, told at once, and Resume works', async () => {
  await start();
  await speak(40);
  await act(async () => { last().fail(); });
  await act(async () => { last().fail({ keepsAudio: false }); });
  expect(hook.result.current.status).toBe('paused');
  expect(hook.result.current.interrupted).toBe(true);
  expect(told).toEqual(['paused: recorder']);
  await speak(600);
  expect(told).toEqual(['paused: recorder']);
  expect(Math.round(hook.result.current.duration)).toBe(40);

  await act(async () => { await hook.result.current.resumeRecording(); });
  await speak(30);
  expect(hook.result.current.status).toBe('recording');
  expect(hook.result.current.interrupted).toBe(false);
  expect(recorded()).toBe(70);
});

test('the microphone is refused after a failure: held paused and told, everything before is there', async () => {
  await start();
  await speak(40);
  microphoneRefused = true;
  await act(async () => { last().fail(); });
  expect(hook.result.current.status).toBe('paused');
  expect(told).toEqual(['paused: recorder']);
  expect(recorded()).toBe(40);

  let stopped = false;
  await act(async () => { hook.result.current.stopRecording().then(() => { stopped = true; }); });
  await speak(1);
  expect(stopped).toBe(true);
  expect(hook.result.current.getTotalChunks()).toBe(3);
});

test('Stop pressed while the microphone is taken again ends the recording', async () => {
  await start();
  await speak(20);
  let grant;
  navigator.mediaDevices.getUserMedia = () => new Promise((resolve) => { grant = () => resolve(microphone()); });
  await act(async () => { last().fail(); });
  let stopped = false;
  await act(async () => { hook.result.current.stopRecording().then(() => { stopped = true; }); });
  await speak(1);
  expect(stopped).toBe(true);
  expect(hook.result.current.status).toBe('recorded');
  await act(async () => { grant(); });
  await speak(60);
  expect(recorders).toHaveLength(1);
  expect(microphones[1].track.stopped).toBe(true);
  expect(hook.result.current.status).toBe('recorded');
});

test('Pause pressed while the microphone is taken again pauses it', async () => {
  await start();
  await speak(20);
  let grant;
  navigator.mediaDevices.getUserMedia = () => new Promise((resolve) => { grant = () => resolve(microphone()); });
  await act(async () => { last().fail(); });
  await act(async () => { hook.result.current.pauseRecording(); });
  expect(hook.result.current.status).toBe('paused');
  await act(async () => { grant(); });
  await speak(60);
  expect(recorders).toHaveLength(1);
  expect(told).toEqual([]);

  navigator.mediaDevices.getUserMedia = async () => microphone();
  await act(async () => { await hook.result.current.resumeRecording(); });
  await speak(30);
  expect(hook.result.current.status).toBe('recording');
  expect(Math.round(hook.result.current.duration)).toBe(50);
});

test('Stop pressed right after a failure waits for the last audio', async () => {
  await start();
  await speak(20);
  const rec = last();
  await act(async () => { rec.end(); rec.onerror({ error: new Error('capture failed') }); });
  let stopped = false;
  await act(async () => { hook.result.current.stopRecording().then(() => { stopped = true; }); });
  expect(stopped).toBe(false);
  await act(async () => { rec.hand(); rec.onstop(); });
  expect(stopped).toBe(true);
  expect(recorded()).toBe(20);
  expect(hook.result.current.status).toBe('recorded');
  await speak(60);
  expect(recorders).toHaveLength(1);
  expect(told).toEqual([]);
});

test('Stop pressed right after a failure ends also when no stop event comes', async () => {
  await start();
  await speak(20);
  await act(async () => { last().end(); last().onerror({ error: new Error('capture failed') }); });
  let stopped = false;
  await act(async () => { hook.result.current.stopRecording().then(() => { stopped = true; }); });
  await speak(2);
  expect(stopped).toBe(true);
  expect(hook.result.current.status).toBe('recorded');
});

test.each([['its last audio comes', true], ['nothing comes any more', false]])(
  'after a failure a live conversation stops it, then the recording does, and both end: %s', async (_, comes) => {
    await start();
    await speak(20);
    const rec = last();
    await act(async () => { rec.end(); rec.onerror({ error: new Error('capture failed') }); });
    const ended = [];
    await act(async () => {
      ['conversation', 'recording'].forEach((who) => {
        hook.result.current.stopRecording().then(() => { ended.push(who); });
      });
    });
    expect(ended).toEqual([]);
    if (comes) {
      await act(async () => { rec.hand(); });
      await act(async () => { rec.onstop(); });
    }
    await speak(2);
    expect(ended).toEqual(['conversation', 'recording']);
    expect(hook.result.current.status).toBe('recorded');
    // Once more, when it is long over.
    let again = false;
    await act(async () => { hook.result.current.stopRecording().then(() => { again = true; }); });
    expect(again).toBe(true);
    expect(recorders).toHaveLength(1);
  });

test('an error without a stop event: replaced all the same', async () => {
  await start();
  await speak(20);
  await act(async () => { last().end(); last().onerror({ error: new Error('capture failed') }); });
  await speak(30);
  expect(recorders).toHaveLength(2);
  expect(hook.result.current.status).toBe('recording');
  expect(told).toEqual(['gap: 6']);
});

test('a microphone that is never granted (a hidden page on an iPhone) counts as refused', async () => {
  await start();
  await speak(20);
  let grant;
  navigator.mediaDevices.getUserMedia = () => new Promise((resolve) => { grant = () => resolve(microphone()); });
  await act(async () => { last().fail(); });
  await speak(4);
  expect(told).toEqual([]);
  await speak(2);
  expect(told).toEqual(['paused: recorder']);
  expect(hook.result.current.status).toBe('paused');
  await act(async () => { grant(); });
  expect(microphones[1].track.stopped).toBe(true);
  expect(hook.result.current.status).toBe('paused');
});

test('Resume that gets no microphone says so and stays paused', async () => {
  await start();
  await speak(20);
  await act(async () => { hook.result.current.pauseRecording(); });
  microphoneRefused = true;
  await act(async () => { await hook.result.current.resumeRecording(); });
  expect(hook.result.current.status).toBe('paused');
  expect(told).toEqual(['paused: resume']);
  microphoneRefused = false;
  await act(async () => { await hook.result.current.resumeRecording(); });
  await speak(15);
  expect(hook.result.current.status).toBe('recording');
  expect(recorded()).toBe(35);
});

test('leaving the page while recording is no interruption, and the last audio is handed over', async () => {
  await start();
  await speak(20);
  const rec = last();
  hook.unmount();
  rec.hand();
  if (rec.onstop) rec.onstop();
  expect(recorded()).toBe(20);
  expect(told).toEqual([]);
});
