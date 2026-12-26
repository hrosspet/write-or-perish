// #388: each recording page has its own device key. "Continue recording"
// claims the session first; the device that recorded it before then stops,
// says the recording continued elsewhere, and still sends what it holds
// (A.247). The chunks of the one that continues are numbered from the index
// the claim names.
const mockStartRecording = jest.fn(() => Promise.resolve());
const mockStopRecording = jest.fn(() => Promise.resolve());
const mockResetRecording = jest.fn();
let mockRecorderOpts;
jest.mock('./useStreamingMediaRecorder', () => ({
  useStreamingMediaRecorder: (opts) => {
    mockRecorderOpts = opts;
    return {
      status: 'recording',
      mediaBlob: null,
      duration: 0,
      interrupted: false,
      startRecording: (...a) => mockStartRecording(...a),
      stopRecording: (...a) => mockStopRecording(...a),
      pauseRecording: () => {},
      resumeRecording: () => {},
      resetRecording: (...a) => mockResetRecording(...a),
      getPartialBlob: () => null,
    };
  },
}));

const mockSse = { opts: null, sessionId: null };
jest.mock('./useSSE', () => ({
  useDraftTranscriptionSSE: (sessionId, opts) => {
    mockSse.opts = opts;
    mockSse.sessionId = sessionId;
    return {
      isConnected: true, isComplete: false, finalContent: null,
      draftContent: '', disconnect: () => {}, reset: () => {},
    };
  },
}));

jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: () => 1, removeToast: () => {} }),
}));

jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: { id: 7 } }) }));

const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: (...args) => mockPost(...args),
    get: () => new Promise(() => {}),
  },
}));

import { renderHook, act, waitFor } from '@testing-library/react';
import { useStreamingTranscription } from './useStreamingTranscription';
import { RECORDING_DEVICE_KEY } from '../utils/recordingDevice';
import { audio } from '../testing/fakeRecordingServer';
import { forgetRecording, isRecordedHere } from '../utils/unsentAudio';

const flush = () => new Promise((r) => setTimeout(r, 0));

const refusal = (status, code) => {
  const err = new Error(`Request failed with status code ${status}`);
  err.response = { status, data: { code } };
  return err;
};
const CONTINUED = 'This recording was continued in another tab or on another device.';
// Every chunk is taken, with the word that another device went on.
const continuedElsewhere = (url) => Promise.resolve(url.endsWith('/audio-chunk')
  ? { status: 202, data: { recording: 'continued_elsewhere', message: CONTINUED } } : { data: {} });

const callsTo = (suffix) => mockPost.mock.calls.filter(([u]) => u.includes(suffix));

beforeEach(() => {
  mockStartRecording.mockReset();
  mockStartRecording.mockImplementation(() => Promise.resolve());
  mockStopRecording.mockReset();
  mockStopRecording.mockImplementation(() => Promise.resolve());
  mockResetRecording.mockClear();
  mockPost.mockReset();
  mockPost.mockImplementation((url) => {
    if (url === '/drafts/streaming/init') {
      return Promise.resolve({ data: { draft_id: 7, session_id: 's1' } });
    }
    if (url.endsWith('/claim')) {
      return Promise.resolve({ data: { next_chunk_index: 10000 } });
    }
    return Promise.resolve({ data: {} });
  });
  navigator.sendBeacon = jest.fn(() => true);
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(console, 'log').mockImplementation(() => {});
});

// What a test's recording still sends.
afterEach(() => Promise.all(['s1', 's9'].map(forgetRecording)));
afterEach(() => {
  console.warn.mockRestore();
  console.error.mockRestore();
  console.log.mockRestore();
});

async function startRecording(options = {}) {
  const hook = renderHook(() => useStreamingTranscription(options));
  await act(async () => { await hook.result.current.startStreaming(); });
  expect(hook.result.current.sessionState).toBe('recording');
  return hook;
}

describe('the device key is sent with the recording', () => {
  test('init, every chunk, finalize and the transcription stream carry it', async () => {
    expect(RECORDING_DEVICE_KEY).toMatch(/^[\w-]{16,64}$/);
    const { result } = await startRecording();
    expect(callsTo('/streaming/init')[0][1].device_key).toBe(RECORDING_DEVICE_KEY);
    expect(mockSse.opts.deviceKey).toBe(RECORDING_DEVICE_KEY);

    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('a'), 0);
      await flush();
    });
    expect(callsTo('/audio-chunk')[0][1].get('device_key')).toBe(RECORDING_DEVICE_KEY);

    await act(async () => { await result.current.stopStreaming(); });
    expect(callsTo('/finalize')[0][1].device_key).toBe(RECORDING_DEVICE_KEY);
  });

  test('a release carries it', async () => {
    await startRecording();
    act(() => { window.dispatchEvent(new Event('pagehide')); });
    expect(navigator.sendBeacon.mock.calls[0][0]).toMatch(
      `/api/drafts/streaming/s1/release?device_key=${RECORDING_DEVICE_KEY}`);
  });
});

describe('another device continued this recording', () => {
  test('a chunk’s answer stops the recorder once, and the rest is still sent', async () => {
    const onError = jest.fn();
    const { result } = await startRecording({ onError });
    mockPost.mockImplementation(continuedElsewhere);

    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('a'), 3);
      mockRecorderOpts.onChunkReady(audio('b'), 4);
      await flush();
    });

    expect(callsTo('/audio-chunk')).toHaveLength(2);
    // Stopped, not reset: the audio stays for "Save audio".
    expect(mockStopRecording).toHaveBeenCalledTimes(1);
    expect(mockResetRecording).not.toHaveBeenCalled();
    expect(onError).toHaveBeenCalledTimes(1);
    const err = onError.mock.calls[0][0];
    expect(err.fatal).toBe(true);
    expect(err.sessionEnded).toBe(true);
    expect(err.message).toBe(CONTINUED);
    expect(result.current.sessionState).toBe('error');
    expect(result.current.errorMessage).toBe(CONTINUED);
  });

  test('the transcription stream saying so stops the recorder', async () => {
    const onError = jest.fn();
    const { result } = await startRecording({ onError });

    act(() => { mockSse.opts.onTakenOver({ code: 'session_taken_over' }); });

    expect(mockStopRecording).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError.mock.calls[0][0].message).toMatch(/continued in another tab/);
    expect(result.current.sessionState).toBe('error');
  });

  test('Stop whose last chunk learns it does not finalize', async () => {
    const onError = jest.fn();
    const { result } = await startRecording({ onError });
    mockPost.mockImplementation(continuedElsewhere);
    mockStopRecording.mockImplementationOnce(() => {
      mockRecorderOpts.onChunkReady(audio('last'), 6);
      return Promise.resolve();
    });

    await act(async () => { await result.current.stopStreaming(); });

    expect(callsTo('/audio-chunk')).toHaveLength(1);
    expect(callsTo('/finalize')).toHaveLength(0);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError.mock.calls[0][0].message).toBe(CONTINUED);
    expect(result.current.sessionState).toBe('error');
  });

  test('a refused finalize says so in the server’s words', async () => {
    const onError = jest.fn();
    const { result } = await startRecording({ onError });
    const refused = refusal(409, 'session_taken_over');
    refused.response.data.error = CONTINUED;
    mockPost.mockImplementation((url) => (
      url.endsWith('/finalize') ? Promise.reject(refused) : Promise.resolve({ data: {} })
    ));

    await act(async () => { await result.current.stopStreaming(); });

    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError.mock.calls[0][0].sessionEnded).toBe(true);
    expect(result.current.errorMessage).toBe(CONTINUED);
  });

  test('learned when back online: the chunks from before go, and the recorder stops', async () => {
    const onError = jest.fn();
    const { result } = await startRecording({ onError });
    mockPost.mockImplementation((url) => (
      url.endsWith('/audio-chunk')
        ? Promise.reject(new Error('Network Error')) : Promise.resolve({ data: {} })
    ));
    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('a'), 3);
      mockRecorderOpts.onChunkReady(audio('b'), 4);
      await flush();
    });
    expect(callsTo('/audio-chunk')).toHaveLength(1);
    expect(mockStopRecording).not.toHaveBeenCalled();

    mockPost.mockImplementation(continuedElsewhere);
    await act(async () => {
      window.dispatchEvent(new Event('online'));
      await flush();
    });

    expect(callsTo('/audio-chunk')).toHaveLength(3);
    expect(mockStopRecording).toHaveBeenCalledTimes(1);
    expect(result.current.sessionState).toBe('error');
    expect(result.current.errorMessage).toBe(CONTINUED);
  });
});

describe('Continue recording claims the session once the recorder runs', () => {
  test('claims after the recorder started, and numbers chunks from the index the claim names', async () => {
    const { result } = renderHook(() => useStreamingTranscription({}));

    await act(async () => {
      await result.current.resumeStreaming('s9', 9, 4, 'audio/webm');
    });

    const claim = callsTo('/drafts/streaming/s9/claim');
    expect(claim).toHaveLength(1);
    expect(claim[0][1]).toEqual({ device_key: RECORDING_DEVICE_KEY });
    // The recorder started first; its clock goes on from the listed count.
    expect(mockStartRecording).toHaveBeenCalledWith(
      { durationOffset: 60, forceMimeFamily: 'audio/webm' });
    expect(result.current.sessionState).toBe('recording');

    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('a'), 0);
      await flush();
    });
    expect(callsTo('/audio-chunk')[0][1].get('chunk_index')).toBe('10000');
    await act(async () => { await result.current.stopStreaming(); });
    expect(callsTo('/finalize')[0][1].total_chunks).toBe(10001);
  });

  test('"Continue here" takes it from the device that holds it; the clock goes on from what was recorded', async () => {
    const { result } = renderHook(() => useStreamingTranscription({}));
    await act(async () => {
      await result.current.resumeStreaming('s9', 9, 700, 'audio/webm', { recordedSeconds: 6130, takeOver: true });
    });
    expect(callsTo('/claim')[0][1]).toEqual({ device_key: RECORDING_DEVICE_KEY, take_over: true });
    expect(mockStartRecording).toHaveBeenCalledWith({ durationOffset: 6130, forceMimeFamily: 'audio/webm' });
  });

  test('"Continue here" says that the other device stops', async () => {
    const { result } = renderHook(() => useStreamingTranscription({}));
    await act(async () => {
      await result.current.resumeStreaming('s9', 9, 4, 'audio/webm', { takeOver: true });
    });
    expect(callsTo('/drafts/streaming/s9/claim')[0][1])
      .toEqual({ device_key: RECORDING_DEVICE_KEY, take_over: true });
  });

  test('a chunk ready before the claim answers waits for it', async () => {
    let answerClaim;
    mockPost.mockImplementation((url) => {
      if (url.endsWith('/claim')) {
        return new Promise((resolve) => { answerClaim = resolve; });
      }
      return Promise.resolve({ data: {} });
    });
    const { result } = renderHook(() => useStreamingTranscription({}));
    let resumed;
    await act(async () => {
      resumed = result.current.resumeStreaming('s9', 9, 4, 'audio/webm');
      await flush();
    });
    expect(result.current.sessionState).toBe('initializing');

    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('a'), 0);
      await flush();
    });
    expect(callsTo('/audio-chunk')).toHaveLength(0);

    await act(async () => {
      answerClaim({ data: { next_chunk_index: 6 } });
      await resumed;
      await flush();
    });
    expect(callsTo('/audio-chunk')).toHaveLength(1);
    expect(callsTo('/audio-chunk')[0][1].get('chunk_index')).toBe('6');
    expect(result.current.sessionState).toBe('recording');
  });

  test('Stop while the claim is out waits for it, then finalizes', async () => {
    let answerClaim;
    mockPost.mockImplementation((url) => {
      if (url.endsWith('/claim')) {
        return new Promise((resolve) => { answerClaim = resolve; });
      }
      return Promise.resolve({ data: {} });
    });
    const onError = jest.fn();
    const { result } = renderHook(() => useStreamingTranscription({ onError }));
    let resumed;
    await act(async () => {
      resumed = result.current.resumeStreaming('s9', 9, 4, 'audio/webm');
      await flush();
    });

    let stopped;
    await act(async () => {
      stopped = result.current.stopStreaming();
      await flush();
    });
    // 'finalizing', but the stream stays off until the claim made this page
    // the writer (the server would say session_taken_over).
    expect(result.current.sessionState).toBe('finalizing');
    expect(mockSse.opts.enabled).toBe(false);
    expect(callsTo('/finalize')).toHaveLength(0);

    await act(async () => {
      answerClaim({ data: { next_chunk_index: 4 } });
      await resumed;
      await stopped;
    });

    expect(callsTo('/finalize')).toHaveLength(1);
    expect(onError).not.toHaveBeenCalled();
    expect(result.current.errorMessage).toBeNull();
    expect(result.current.sessionState).toBe('finalizing');
    expect(mockSse.opts.enabled).toBe(true);
  });

  test('Stop while a claim is out that is then refused does not finalize', async () => {
    let refuseClaim;
    mockPost.mockImplementation((url) => {
      if (url.endsWith('/claim')) {
        return new Promise((_resolve, reject) => { refuseClaim = reject; });
      }
      return Promise.resolve({ data: {} });
    });
    const onError = jest.fn();
    const { result } = renderHook(() => useStreamingTranscription({ onError }));
    let resumed;
    let stopped;
    await act(async () => {
      resumed = result.current.resumeStreaming('s9', 9, 4, 'audio/webm');
      await flush();
    });
    await act(async () => {
      stopped = result.current.stopStreaming();
      await flush();
    });

    await act(async () => {
      refuseClaim(refusal(409, 'session_live'));
      await resumed;
      await stopped;
    });

    expect(callsTo('/finalize')).toHaveLength(0);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError.mock.calls[0][0].message).toMatch(/still in progress/);
    expect(result.current.sessionState).toBe('error');
  });

  test('a recorder that cannot start never claims the session', async () => {
    const denied = new Error('Permission denied');
    denied.name = 'NotAllowedError';
    mockStartRecording.mockImplementationOnce(() => Promise.reject(denied));
    const onError = jest.fn();
    const { result } = renderHook(() => useStreamingTranscription({ onError }));

    await act(async () => {
      await result.current.resumeStreaming('s9', 9, 4, 'audio/webm');
    });

    expect(callsTo('/claim')).toHaveLength(0);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(result.current.sessionState).toBe('error');
  });

  test.each([
    ['session_live', 409, /still in progress in another tab or on another device/],
    ['session_not_active', 400, /already ended/],
    ['session_not_found', 404, /already ended/],
    [undefined, 500, /could not be continued/],
  ])('a refused claim (%s) stops the recorder, sends nothing and says why', async (code, status, text) => {
    mockPost.mockImplementation((url) => (
      url.endsWith('/claim') ? Promise.reject(refusal(status, code)) : Promise.resolve({ data: {} })
    ));
    const onError = jest.fn();
    const { result } = renderHook(() => useStreamingTranscription({ onError }));

    await act(async () => {
      await result.current.resumeStreaming('s9', 9, 4, 'audio/webm');
    });
    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('a'), 0);
      await flush();
    });

    expect(mockResetRecording).toHaveBeenCalled();
    expect(callsTo('/audio-chunk')).toHaveLength(0);
    expect(onError).toHaveBeenCalledTimes(1);
    const err = onError.mock.calls[0][0];
    expect(err.fatal).toBe(true);
    expect(err.message).toMatch(text);
    expect(result.current.sessionState).toBe('error');
  });

  test('a page that lost the session may claim it back', async () => {
    const onError = jest.fn();
    const { result } = await startRecording({ onError });
    act(() => { mockSse.opts.onTakenOver({}); });
    expect(onError).toHaveBeenCalledTimes(1);
    // Not before what it recorded until then has gone.
    await waitFor(() => expect(isRecordedHere('s1')).toBe(false), { timeout: 4000 });

    await act(async () => {
      await result.current.resumeStreaming('s1', 7, 4, 'audio/webm');
    });
    expect(result.current.sessionState).toBe('recording');

    // A later refusal is reported again, not swallowed as already handled.
    act(() => { mockSse.opts.onTakenOver({}); });
    expect(onError).toHaveBeenCalledTimes(2);
  });
});
