// #320: a session ended elsewhere (another tab recovered or discarded it)
// must stop this tab's recorder and must not be reported as a finished
// recording — in voice mode onComplete sends the transcript to the LLM.
// A tab that leaves mid-recording releases its session.
let mockRecorderOpts;
const mockResetRecording = jest.fn();
const mockStopRecording = jest.fn(() => Promise.resolve());
jest.mock('./useStreamingMediaRecorder', () => ({
  useStreamingMediaRecorder: (opts) => {
    mockRecorderOpts = opts;
    return {
      status: 'recording',
      mediaBlob: null,
      duration: 0,
      interrupted: false,
      startRecording: () => Promise.resolve(),
      stopRecording: (...a) => mockStopRecording(...a),
      pauseRecording: () => {},
      resumeRecording: () => {},
      resetRecording: (...a) => mockResetRecording(...a),
      getPartialBlob: () => null,
    };
  },
}));

// A stand-in for useDraftTranscriptionSSE that keeps its own state the
// way the real hook does: on all_complete it marks itself complete (and
// sets finalContent) BEFORE it calls onAllComplete, and reset() clears
// that. The hook under test reads isComplete/finalContent back.
const mockSse = { resets: 0, isComplete: false, fireAllComplete: null };
jest.mock('./useSSE', () => {
  const React = require('react');
  return {
    useDraftTranscriptionSSE: (sessionId, opts) => {
      const [isComplete, setIsComplete] = React.useState(false);
      const [finalContent, setFinalContent] = React.useState(null);
      const optsRef = React.useRef(opts);
      React.useEffect(() => { optsRef.current = opts; });
      mockSse.isComplete = isComplete;
      mockSse.fireAllComplete = (data) => {
        setIsComplete(true);
        setFinalContent(data.content);
        if (optsRef.current.onAllComplete) optsRef.current.onAllComplete(data);
      };
      const reset = React.useCallback(() => {
        mockSse.resets += 1;
        setIsComplete(false);
        setFinalContent(null);
      }, []);
      const disconnect = React.useCallback(() => {}, []);
      return {
        isConnected: true, isComplete, finalContent, draftContent: '',
        disconnect, reset,
      };
    },
  };
});

const mockToast = { addToast: () => 1, removeToast: () => {} };
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => mockToast,
}));

jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: { id: 7 } }) }));

const mockPost = jest.fn();
const mockGet = jest.fn();
const mockDelete = jest.fn(() => Promise.resolve({ data: {} }));
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: (...args) => mockPost(...args),
    get: (...args) => mockGet(...args),
    delete: (...args) => mockDelete(...args),
  },
}));

import { renderHook, act, waitFor } from '@testing-library/react';
import { useStreamingTranscription } from './useStreamingTranscription';
import { audio } from '../testing/fakeRecordingServer';
import { AUDIO_ARRIVED, forgetRecording, isRecordedHere } from '../utils/unsentAudio';

const flush = () => new Promise((r) => setTimeout(r, 0));
const callsTo = (what) => mockPost.mock.calls.filter(([url]) => url.includes(what));
// A screen that is left without a Stop gives the recorder a second for its
// last audio (utils/recordingSender).
const released = () => waitFor(() => expect(callsTo('/release')).toHaveLength(1), { timeout: 4000 });
const wait = (ms) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });

beforeEach(() => {
  mockResetRecording.mockReset();
  mockStopRecording.mockReset();
  mockStopRecording.mockImplementation(() => Promise.resolve());
  mockSse.resets = 0;
  mockPost.mockReset();
  // A status check that never answers, unless a test says otherwise.
  mockGet.mockReset();
  mockGet.mockImplementation(() => new Promise(() => {}));
  let started = 0;
  mockPost.mockImplementation((url) => {
    if (url === '/drafts/streaming/init') {
      started += 1;
      return Promise.resolve({ data: { draft_id: 7, session_id: `s${started}` } });
    }
    return Promise.resolve({ data: {} });
  });
  navigator.sendBeacon = jest.fn(() => true);
});

// What a test's recording still sends.
afterEach(() => Promise.all(['s1', 's2'].map(forgetRecording)));

async function startRecording(options = {}) {
  const hook = renderHook(() => useStreamingTranscription(options));
  await act(async () => { await hook.result.current.startStreaming(); });
  expect(hook.result.current.sessionState).toBe('recording');
  return hook;
}

describe('all_complete before this tab finalized (#320)', () => {
  test('stops the recorder and reports a fatal error, not a completion', async () => {
    const onComplete = jest.fn();
    const onError = jest.fn();
    const { result } = await startRecording({ onComplete, onError });
    const resetsBefore = mockSse.resets;

    act(() => { mockSse.fireAllComplete({ content: 'half a thought' }); });

    expect(onComplete).not.toHaveBeenCalled();
    expect(onError).toHaveBeenCalledTimes(1);
    const err = onError.mock.calls[0][0];
    expect(err.fatal).toBe(true);
    expect(err.sessionEnded).toBe(true);
    // Stopped, not reset: the recorded audio stays for "Save audio".
    expect(mockStopRecording).toHaveBeenCalledTimes(1);
    expect(mockResetRecording).not.toHaveBeenCalled();
    // Stays 'error' although the SSE hook marked itself complete, and the
    // SSE state is cleared for the next recording.
    expect(result.current.sessionState).toBe('error');
    expect(mockSse.resets).toBeGreaterThan(resetsBefore);
    expect(mockSse.isComplete).toBe(false);
  });

  test('the next recording starts from fresh SSE state', async () => {
    const { result } = await startRecording({ onError: () => {} });
    act(() => { mockSse.fireAllComplete({ content: 'half a thought' }); });

    await act(async () => { await result.current.startStreaming(); });

    expect(result.current.sessionState).toBe('recording');
    expect(mockSse.isComplete).toBe(false);
  });

  test('after stopStreaming, all_complete is the normal completion', async () => {
    const onComplete = jest.fn();
    const onError = jest.fn();
    const { result } = await startRecording({ onComplete, onError });

    await act(async () => { await result.current.stopStreaming(); });
    expect(mockPost).toHaveBeenCalledWith(
      '/drafts/streaming/s1/finalize', expect.anything(), expect.anything());

    act(() => { mockSse.fireAllComplete({ content: 'whole thought' }); });

    expect(onError).not.toHaveBeenCalled();
    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(onComplete.mock.calls[0][0].content).toBe('whole thought');
    expect(result.current.sessionState).toBe('complete');
    expect(mockResetRecording).not.toHaveBeenCalled();
  });
});

describe('the recording was ended elsewhere (#320, A.247)', () => {
  test('stops the recorder once, in the server’s words; what was said here still goes', async () => {
    const onError = jest.fn();
    const { result } = await startRecording({ onError });
    const words = 'Part of this recording reached Loore after it had ended.';
    mockPost.mockImplementation((url) => Promise.resolve(url.endsWith('/audio-chunk')
      ? { status: 202, data: { recording: 'ended', session_id: 's9', message: words } } : { data: {} }));

    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('a'), 3);
      mockRecorderOpts.onChunkReady(audio('b'), 4);
      await flush();
    });

    expect(callsTo('/audio-chunk')).toHaveLength(2);
    expect(mockStopRecording).toHaveBeenCalledTimes(1);
    expect(mockResetRecording).not.toHaveBeenCalled();
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError.mock.calls[0][0]).toMatchObject({ sessionEnded: true, message: words });
    expect(result.current.sessionState).toBe('error');
  });
});

describe('releasing the session when the tab leaves (#320)', () => {
  const releaseUrl = '/api/drafts/streaming/s1/release';

  test('pagehide mid-recording releases the session', async () => {
    await startRecording();

    act(() => { window.dispatchEvent(new Event('pagehide')); });

    expect(navigator.sendBeacon).toHaveBeenCalledTimes(1);
    expect(navigator.sendBeacon.mock.calls[0][0]).toMatch(releaseUrl);
  });

  test('pagehide after finalize does not release', async () => {
    const { result } = await startRecording();
    await act(async () => { await result.current.stopStreaming(); });

    act(() => { window.dispatchEvent(new Event('pagehide')); });

    expect(navigator.sendBeacon).not.toHaveBeenCalled();
  });

  test('cancelStreaming mid-recording stops, sends the last audio and releases', async () => {
    const { result } = await startRecording();
    mockStopRecording.mockImplementationOnce(async () => {
      mockRecorderOpts.onChunkReady(audio('the last words'), 0);
    });
    act(() => { result.current.cancelStreaming(); });
    // Not reset before its last audio is out.
    expect(mockResetRecording).not.toHaveBeenCalled();
    await released();
    expect(mockResetRecording).toHaveBeenCalledTimes(1);
    const order = mockPost.mock.calls.map(([url]) => url.split('/').pop().split('?')[0]);
    expect(order).toEqual(['init', 'audio-chunk', 'release']);
    expect(result.current.sessionState).toBe('idle');
  });

  test('cancelStreaming after completion does not release', async () => {
    const { result } = await startRecording();
    await act(async () => { await result.current.stopStreaming(); });
    act(() => { mockSse.fireAllComplete({ content: 'done' }); });
    act(() => { result.current.cancelStreaming(); });
    await wait(1500);
    expect(callsTo('/release')).toEqual([]);
  });

  test('unmounting mid-recording releases (text mode SPA navigation)', async () => {
    const hook = await startRecording();
    hook.unmount();
    expect(mockStopRecording).toHaveBeenCalledTimes(1);
    await released();
  });

  test('cancel then unmount (voice page) releases once', async () => {
    const hook = await startRecording();
    act(() => { hook.result.current.cancelStreaming(); });
    hook.unmount();
    await released();
    await wait(1500);
    expect(callsTo('/release')).toHaveLength(1);
  });

  test('unmount then cancel (the voice page’s own order) keeps the last audio too', async () => {
    const hook = await startRecording();
    const { cancelStreaming } = hook.result.current;
    mockStopRecording.mockImplementationOnce(async () => {
      mockRecorderOpts.onChunkReady(audio('the last words'), 0);
    });
    hook.unmount();
    act(() => { cancelStreaming(); });
    expect(mockResetRecording).not.toHaveBeenCalled();
    await released();
    expect(callsTo('/audio-chunk')).toHaveLength(1);
  });

  test('unmounting after finalize does not release', async () => {
    const hook = await startRecording();
    await act(async () => { await hook.result.current.stopStreaming(); });
    hook.unmount();
    await wait(1500);
    expect(callsTo('/release')).toEqual([]);
    expect(navigator.sendBeacon).not.toHaveBeenCalled();
  });

  test('left after Stop: a form opened again at the place hears when all of it is there', async () => {
    const arrived = jest.fn();
    window.addEventListener(AUDIO_ARRIVED, arrived);
    const hook = await startRecording();
    let finalized;
    mockPost.mockImplementation((url) => (url.endsWith('/finalize')
      ? new Promise((resolve) => { finalized = () => resolve({ data: {} }); })
      : Promise.resolve({ data: {} })));
    let stopped;
    act(() => { stopped = hook.result.current.stopStreaming(); });
    await waitFor(() => expect(callsTo('/finalize')).toHaveLength(1));
    hook.unmount();
    expect(isRecordedHere('s1')).toBe(true);
    expect(arrived).not.toHaveBeenCalled();
    finalized();
    await stopped;
    expect(isRecordedHere('s1')).toBe(false);
    expect(arrived).toHaveBeenCalledTimes(1);
    window.removeEventListener(AUDIO_ARRIVED, arrived);
  });

  test('left while the browser asks for the microphone: the empty recording goes, nothing is said', async () => {
    const onError = jest.fn();
    let initialized;
    mockPost.mockImplementation((url) => (url === '/drafts/streaming/init'
      ? new Promise((resolve) => { initialized = () => resolve({ data: { draft_id: 7, session_id: 's1' } }); })
      : Promise.resolve({ data: {} })));
    const hook = renderHook(() => useStreamingTranscription({ onError }));
    let started;
    act(() => { started = hook.result.current.startStreaming(); });
    hook.unmount();
    initialized();
    await started;
    expect(mockDelete).toHaveBeenCalledWith('/drafts/streaming/s1/discard');
    expect(onError).not.toHaveBeenCalled();
  });

  test('falls back to a POST without sendBeacon', async () => {
    delete navigator.sendBeacon;
    await startRecording();

    act(() => { window.dispatchEvent(new Event('pagehide')); });

    // With this page's device key (#388).
    expect(mockPost).toHaveBeenCalledWith(
      expect.stringMatching(/^\/drafts\/streaming\/s1\/release\?device_key=\w+/));
  });
});

// #374: while finalizing (stop pressed, transcript not back yet) the hook
// polls the status endpoint, because iOS can kill the SSE stream without an
// error event. A return to the page checks at once. One return can fire
// several events and the 5 s timer can overlap it, so only one check runs at
// a time and onComplete runs once per recording.
describe('finalizing poll on a return to the page (#374)', () => {
  let visibility = 'visible';
  beforeAll(() => {
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => visibility,
    });
  });

  const statusUrl = '/drafts/streaming/s1/status';
  const statusCalls = () => mockGet.mock.calls.filter(([u]) => u === statusUrl);

  const becomeVisible = () => {
    visibility = 'visible';
    document.dispatchEvent(new Event('visibilitychange'));
  };
  const pageShow = (persisted) => {
    const event = new Event('pageshow');
    Object.defineProperty(event, 'persisted', { value: persisted });
    window.dispatchEvent(event);
  };
  const goOnline = () => window.dispatchEvent(new Event('online'));

  // The status endpoint's answer, held back until the test releases it.
  const deferredAnswer = () => {
    let resolve;
    const promise = new Promise((res) => { resolve = res; });
    return { promise, resolve };
  };
  const completedAnswer = (content = 'whole thought') => ({
    data: { streaming_status: 'completed', content, llm_node_id: 42 },
  });
  const processingAnswer = () => ({ data: { streaming_status: 'finalizing' } });

  // Let the awaited api.get callbacks run.
  const settle = async () => {
    await act(async () => {
      for (let i = 0; i < 5; i += 1) await Promise.resolve();
    });
  };

  async function startFinalizing(options = {}) {
    const hook = await startRecording(options);
    await act(async () => { await hook.result.current.stopStreaming(); });
    expect(hook.result.current.sessionState).toBe('finalizing');
    return hook;
  }

  beforeEach(() => {
    visibility = 'visible';
    jest.spyOn(console, 'log').mockImplementation(() => {});
    jest.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    jest.useRealTimers();
    console.log.mockRestore();
    console.error.mockRestore();
  });

  test('a recording that left nothing but a warning is over, too', async () => {
    mockGet.mockImplementation(() => Promise.resolve({
      data: { streaming_status: 'completed', content: '', warning: 'No sound.' },
    }));
    const onComplete = jest.fn();
    await startFinalizing({ onComplete });
    act(() => becomeVisible());
    await settle();
    expect(onComplete).toHaveBeenCalledWith(expect.objectContaining({
      content: '', warning: 'No sound.', llmNodeId: null,
    }));
  });

  test('being shown again, a cache restore and going online each check at once', async () => {
    mockGet.mockImplementation(() => Promise.resolve(processingAnswer()));
    await startFinalizing();
    // Nothing yet: the first timed check is 5 s away.
    expect(statusCalls()).toHaveLength(0);

    act(() => becomeVisible());
    await settle();
    expect(statusCalls()).toHaveLength(1);

    act(() => pageShow(true));
    await settle();
    expect(statusCalls()).toHaveLength(2);

    act(() => goOnline());
    await settle();
    expect(statusCalls()).toHaveLength(3);
  });

  test("a first load's pageshow and a hidden visibilitychange do not check", async () => {
    await startFinalizing();

    act(() => pageShow(false));
    act(() => {
      visibility = 'hidden';
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await settle();

    expect(statusCalls()).toHaveLength(0);
  });

  test('a completed answer on return completes the recording', async () => {
    const onComplete = jest.fn();
    mockGet.mockImplementation(() => Promise.resolve(completedAnswer()));
    const { result } = await startFinalizing({ onComplete });

    act(() => pageShow(true));
    await settle();

    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(onComplete.mock.calls[0][0]).toMatchObject({
      sessionId: 's1', content: 'whole thought', llmNodeId: 42,
    });
    expect(result.current.sessionState).toBe('complete');
  });

  test('two events from one return run one check and call onComplete once', async () => {
    const onComplete = jest.fn();
    const answer = deferredAnswer();
    mockGet.mockImplementation(() => answer.promise);
    const { result } = await startFinalizing({ onComplete });

    // A back/forward-cache restore: visibilitychange, then pageshow.
    act(() => becomeVisible());
    act(() => pageShow(true));
    expect(statusCalls()).toHaveLength(1);

    await act(async () => { answer.resolve(completedAnswer()); });
    await settle();

    expect(statusCalls()).toHaveLength(1);
    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(result.current.sessionState).toBe('complete');
  });

  test('onComplete runs once even when later events land before the re-render', async () => {
    const onComplete = jest.fn();
    mockGet.mockImplementation(() => Promise.resolve(completedAnswer()));
    await startFinalizing({ onComplete });

    // All events and answers inside one act: the effect's cleanup
    // (cancelled = true) cannot run between them.
    await act(async () => {
      becomeVisible();
      pageShow(true);
      goOnline();
      for (let i = 0; i < 5; i += 1) await Promise.resolve();
    });

    expect(onComplete).toHaveBeenCalledTimes(1);
  });

  test("a return while the 5 s timer's check is in flight does not start a second one", async () => {
    jest.useFakeTimers();
    const onComplete = jest.fn();
    const answer = deferredAnswer();
    mockGet.mockImplementation(() => answer.promise);
    await startFinalizing({ onComplete });

    act(() => { jest.advanceTimersByTime(5000); });
    expect(statusCalls()).toHaveLength(1);

    act(() => goOnline());
    expect(statusCalls()).toHaveLength(1);

    await act(async () => { answer.resolve(completedAnswer()); });
    await settle();
    expect(onComplete).toHaveBeenCalledTimes(1);

    // Finished: the timer is not re-armed.
    act(() => { jest.advanceTimersByTime(20000); });
    expect(statusCalls()).toHaveLength(1);
  });

  test('a check that fails or is not completed does not block the next one', async () => {
    jest.useFakeTimers();
    const onComplete = jest.fn();
    await startFinalizing({ onComplete });

    mockGet.mockImplementationOnce(() => Promise.reject(new Error('network')));
    act(() => goOnline());
    await settle();
    expect(statusCalls()).toHaveLength(1);

    mockGet.mockImplementationOnce(() => Promise.resolve(processingAnswer()));
    act(() => goOnline());
    await settle();
    expect(statusCalls()).toHaveLength(2);

    // The 5 s timer was re-armed after the last unfinished check.
    mockGet.mockImplementationOnce(() => Promise.resolve(completedAnswer()));
    await act(async () => { jest.advanceTimersByTime(5000); });
    await settle();
    expect(statusCalls()).toHaveLength(3);
    expect(onComplete).toHaveBeenCalledTimes(1);
  });

  // A.249: no wait after Stop goes on for ever.
  test('the server gives the recording back: said once, and the wait is over', async () => {
    jest.useFakeTimers();
    const onError = jest.fn();
    const onComplete = jest.fn();
    mockGet.mockImplementation(() => Promise.resolve({ data: { streaming_status: 'recording', content: 'half' } }));
    const { result } = await startFinalizing({ onComplete, onError });
    await act(async () => { jest.advanceTimersByTime(5000); });
    await settle();
    expect(result.current.sessionState).toBe('error');
    expect(onError.mock.calls.map(([err]) => [err.message, err.fatal])).toEqual([
      ["Loore couldn't finish your recording. What you said is kept: open Voice to continue or discard it.", true],
    ]);
    await act(async () => { jest.advanceTimersByTime(60000); });
    expect(statusCalls()).toHaveLength(1);
    expect(onComplete).not.toHaveBeenCalled();
  });

  test('its last event was lost and the recording is gone: said after the third look', async () => {
    jest.useFakeTimers();
    const onError = jest.fn();
    mockGet.mockImplementation(() => Promise.reject(Object.assign(new Error('404'), { response: { status: 404 } })));
    const { result } = await startFinalizing({ onError });
    for (let i = 0; i < 2; i += 1) {
      await act(async () => { jest.advanceTimersByTime(5000); });
      await settle();
    }
    expect(onError).not.toHaveBeenCalled();
    await act(async () => { jest.advanceTimersByTime(5000); });
    await settle();
    expect(onError.mock.calls.map(([err]) => err.message)).toEqual([
      'This recording is finished. What you said is in your Log.']);
    expect(result.current.sessionState).toBe('error');
  });

  test('no text a minute after Loore has all of it: said until it is there', async () => {
    jest.useFakeTimers();
    mockGet.mockImplementation(() => Promise.resolve(processingAnswer()));
    const { result } = await startFinalizing();
    const look = async (times) => {
      for (let i = 0; i < times; i += 1) {
        await act(async () => { jest.advanceTimersByTime(5000); });
        await settle();
      }
    };
    await look(11);
    expect([result.current.notice, result.current.textLate]).toEqual([null, false]);
    await look(1);
    expect(result.current.notice).toEqual({
      text: 'The text of your recording is taking longer than usual. What you said is saved, '
        + "and Loore keeps trying. You don't have to wait here.",
      signIn: false,
    });
    expect(result.current.textLate).toBe(true);
    // Nothing answers: it stays.
    mockGet.mockImplementation(() => Promise.reject(new Error('Network Error')));
    await look(3);
    expect(result.current.textLate).toBe(true);
    mockGet.mockImplementation(() => Promise.resolve(completedAnswer()));
    await look(1);
    expect([result.current.notice, result.current.textLate]).toEqual([null, false]);

    // Not at once for the next recording.
    mockGet.mockImplementation(() => Promise.resolve(processingAnswer()));
    await act(async () => { await result.current.startStreaming(); });
    await act(async () => { await result.current.stopStreaming(); });
    await look(11);
    expect(result.current.textLate).toBe(false);
    await look(1);
    expect(result.current.textLate).toBe(true);
  });

  test('a page that slept while the text was made does not call it late', async () => {
    jest.useFakeTimers();
    mockGet.mockImplementation(() => Promise.resolve(completedAnswer()));
    const { result } = await startFinalizing();
    const seen = [];
    jest.setSystemTime(Date.now() + 10 * 60 * 1000);
    act(() => becomeVisible());
    seen.push(result.current.textLate);
    await settle();
    seen.push(result.current.textLate);
    expect(seen).toEqual([false, false]);
    expect(result.current.sessionState).toBe('complete');
  });

  test('before the server has the Stop, a recording is only waited for', async () => {
    jest.useFakeTimers();
    const onError = jest.fn();
    mockGet.mockImplementation(() => Promise.resolve({ data: { streaming_status: 'recording', content: '' } }));
    const hook = await startRecording({ onError });
    // The connection is gone: the finalize is asked again and again.
    mockPost.mockImplementation(() => Promise.reject(new Error('Network Error')));
    act(() => { hook.result.current.stopStreaming(); });
    for (let i = 0; i < 6; i += 1) {
      await act(async () => { jest.advanceTimersByTime(5000); });
      await settle();
    }
    expect(statusCalls().length).toBeGreaterThan(3);
    expect(onError).not.toHaveBeenCalled();
    expect(hook.result.current.sessionState).toBe('finalizing');
  });

  test('the next recording completes again: the guards start cleared', async () => {
    const onComplete = jest.fn();
    mockGet.mockImplementation(() => Promise.resolve(completedAnswer('first')));
    const { result } = await startFinalizing({ onComplete });
    act(() => pageShow(true));
    await settle();
    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(result.current.sessionState).toBe('complete');

    mockGet.mockImplementation(() => Promise.resolve(completedAnswer('second')));
    await act(async () => { await result.current.startStreaming(); });
    await act(async () => { await result.current.stopStreaming(); });
    expect(result.current.sessionState).toBe('finalizing');

    act(() => becomeVisible());
    act(() => pageShow(true));
    await settle();

    expect(onComplete).toHaveBeenCalledTimes(2);
    expect(onComplete.mock.calls[1][0].content).toBe('second');
    expect(result.current.sessionState).toBe('complete');
  });
});
