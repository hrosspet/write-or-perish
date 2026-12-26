// The server's limits on one recording (utils/recordingLimits): audio kept
// without its text (past the length one recording may have transcribed) is
// handed to the caller, and the recording goes on; past what one recording
// may hold it stops as on Stop, finalized with the chunks the server took;
// a start refused while other recordings are in progress says so plainly.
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

const mockSse = { opts: null };
jest.mock('./useSSE', () => ({
  useDraftTranscriptionSSE: (sessionId, opts) => {
    mockSse.opts = opts;
    return {
      isConnected: true, isComplete: false, finalContent: null,
      draftContent: '', disconnect: () => {}, reset: () => {},
    };
  },
}));

const mockAddToast = jest.fn(() => 1);
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast, removeToast: () => {} }),
}));

const mockPlayErrorSound = jest.fn();
jest.mock('../utils/errorSound', () => ({
  playErrorSound: (...a) => mockPlayErrorSound(...a),
}));

jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: { id: 7 } }) }));

const mockPost = jest.fn();
const mockDelete = jest.fn(() => Promise.resolve({ data: {} }));
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    post: (...args) => mockPost(...args),
    get: () => new Promise(() => {}),
    delete: (...args) => mockDelete(...args),
  },
}));

import { renderHook, act } from '@testing-library/react';
import { useStreamingTranscription } from './useStreamingTranscription';
import { LONGEST_RECORDING_MESSAGE, RECORDING_LIMIT_MESSAGE } from '../utils/recordingLimits';
import { audio } from '../testing/fakeRecordingServer';
import { forgetRecording } from '../utils/unsentAudio';

const KEPT = ' Keep this page open: Loore tries again later.';   // (jsdom keeps nothing)
const flush = () => new Promise((r) => setTimeout(r, 0));
const callsTo = (suffix) => mockPost.mock.calls.filter(([u]) => u.includes(suffix));

beforeEach(() => {
  mockDelete.mockClear();
  mockStartRecording.mockReset();
  mockStartRecording.mockImplementation(() => Promise.resolve());
  mockStopRecording.mockReset();
  mockStopRecording.mockImplementation(() => Promise.resolve());
  mockResetRecording.mockClear();
  mockAddToast.mockClear();
  mockPlayErrorSound.mockClear();
  mockPost.mockReset();
  mockPost.mockImplementation((url) => {
    if (url === '/drafts/streaming/init') {
      return Promise.resolve({ data: { draft_id: 7, session_id: 's1' } });
    }
    return Promise.resolve({ data: {} });
  });
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(console, 'log').mockImplementation(() => {});
});

afterEach(() => forgetRecording('s1'));   // what a test's recording still sends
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

describe('audio kept without its text', () => {
  test('past the length limit: the caller is told, no error sound, the recording goes on', async () => {
    const onError = jest.fn();
    const banner = jest.fn();
    window.addEventListener('loore:spend-capped', banner);
    try {
      const { result } = await startRecording({ onError });
      expect(result.current.textEnded).toBe(false);

      act(() => {
        for (let i = 480; i < 500; i += 1) {
          mockSse.opts.onError({
            chunk_index: i, status: 'failed', code: 'recording_too_long',
            error: 'Saved as audio, not turned into text: the recording is longer than two hours.',
          });
        }
      });

      // Said by useLongRecordingWarning, which may have said it already.
      expect(result.current.textEnded).toBe(true);
      expect(mockAddToast).not.toHaveBeenCalled();
      expect(banner).not.toHaveBeenCalled();
      expect(mockPlayErrorSound).not.toHaveBeenCalled();
      expect(onError).not.toHaveBeenCalled();
      expect(mockStopRecording).not.toHaveBeenCalled();
      expect(result.current.sessionState).toBe('recording');
    } finally {
      window.removeEventListener('loore:spend-capped', banner);
    }
  });

  test('a batch whose text failed: one sound, one sentence, and the recording goes on', async () => {
    const onError = jest.fn();
    const { result } = await startRecording({ onError });

    act(() => {
      for (let i = 20; i < 40; i += 1) {
        mockSse.opts.onError({ chunk_index: i, status: 'failed', error: 'Transcription failed' });
      }
    });

    expect(mockPlayErrorSound).toHaveBeenCalledTimes(1);
    expect(mockAddToast).toHaveBeenCalledTimes(1);
    expect(mockAddToast.mock.calls[0][0]).toBe('Part of this recording could not be turned into text. Its audio is saved.');
    expect(onError).not.toHaveBeenCalled();
    expect(result.current.sessionState).toBe('recording');
  });
});

describe('a start that finds no answer', () => {
  test('is told as a start that failed, so no screen shows a recording', async () => {
    mockPost.mockImplementation(() => Promise.reject(new Error('Network Error')));
    const onError = jest.fn();
    const { result } = renderHook(() => useStreamingTranscription({ onError }));
    await act(async () => { await result.current.startStreaming(); });
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError.mock.calls[0][0]).toMatchObject({
      startup: true,
      message: "Recording didn't start: Loore can't be reached. Check your connection and try again.",
    });
    expect(result.current.sessionState).toBe('error');
  });
});

describe('several open recordings', () => {
  test('a refused start says why in plain words and opens no mic', async () => {
    const text = 'You have several recordings that are not finished. Save, finish or discard one of them, then start a new one.';
    mockPost.mockImplementation((url) => {
      if (url === '/drafts/streaming/init') {
        const err = new Error('Request failed with status code 429');
        err.response = { status: 429, data: { error: text, code: 'too_many_recordings' } };
        return Promise.reject(err);
      }
      return Promise.resolve({ data: {} });
    });
    const onError = jest.fn();
    const { result } = renderHook(() => useStreamingTranscription({ onError }));

    await act(async () => { await result.current.startStreaming(); });

    expect(mockStartRecording).not.toHaveBeenCalled();
    expect(onError).toHaveBeenCalledTimes(1);
    const err = onError.mock.calls[0][0];
    expect(err.message).toBe(text);
    expect(err.fatal).toBe(true);   // the Voice screen shows it verbatim
    expect(result.current.errorMessage).toBe(text);
  });
});

describe('a start whose microphone fails', () => {
  test.each(['NotFoundError', 'NotReadableError', 'NotAllowedError'])(
    '%s: the empty recording is discarded', async (name) => {
      const failure = new Error('could not start');
      failure.name = name;
      mockStartRecording.mockImplementation(() => Promise.reject(failure));
      const onError = jest.fn();
      const { result } = renderHook(() => useStreamingTranscription({ onError }));

      await act(async () => { await result.current.startStreaming(); });

      expect(mockDelete).toHaveBeenCalledWith('/drafts/streaming/s1/discard');
      expect(result.current.sessionState).toBe('error');
      expect(onError).toHaveBeenCalledTimes(1);
    });

  test("a start refused after many starts without audio shows the server's words", async () => {
    const text = 'Many recordings were started without any audio in the last few minutes. Wait a few minutes, then start a new one.';
    mockPost.mockImplementation((url) => {
      if (url === '/drafts/streaming/init') {
        const err = new Error('Request failed with status code 429');
        err.response = { status: 429, data: { error: text, code: 'too_many_starts' } };
        return Promise.reject(err);
      }
      return Promise.resolve({ data: {} });
    });
    const onError = jest.fn();
    const { result } = renderHook(() => useStreamingTranscription({ onError }));

    await act(async () => { await result.current.startStreaming(); });

    expect(mockStartRecording).not.toHaveBeenCalled();
    expect(onError.mock.calls[0][0].message).toBe(text);
    expect(result.current.errorMessage).toBe(text);
  });
});

describe('Loore still transcribing earlier audio', () => {
  const words = 'Loore is still working through your earlier recordings. Try again in a minute.';
  const catchingUp = () => {
    const err = new Error('Request failed with status code 503');
    err.response = { status: 503, data: { error: words, code: 'usage_catching_up' } };
    return err;
  };

  test("a start refused shows the server's words, not the usage limit", async () => {
    const banner = jest.fn();
    window.addEventListener('loore:spend-capped', banner);
    try {
      mockPost.mockImplementation((url) => {
        if (url === '/drafts/streaming/init') return Promise.reject(catchingUp());
        return Promise.resolve({ data: {} });
      });
      const onError = jest.fn();
      const { result } = renderHook(() => useStreamingTranscription({ onError }));

      await act(async () => { await result.current.startStreaming(); });

      expect(mockStartRecording).not.toHaveBeenCalled();
      const err = onError.mock.calls[0][0];
      expect(err.message).toBe(words);
      expect(err.spendCapped).toBeFalsy();
      expect(banner).not.toHaveBeenCalled();
      expect(mockAddToast).not.toHaveBeenCalled();
      expect(result.current.errorMessage).toBe(words);
    } finally {
      window.removeEventListener('loore:spend-capped', banner);
    }
  });

  test('a chunk refused meanwhile does not end the recording: it waits and goes later', async () => {
    const onError = jest.fn();
    const { result } = await startRecording({ onError });
    const taken = mockPost.getMockImplementation();
    mockPost.mockImplementation((url) => (
      url.includes('/audio-chunk') ? Promise.reject(catchingUp())
        : Promise.resolve({ data: {} })));

    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('a'), 0);
      await flush();
    });
    expect(callsTo('/audio-chunk')).toHaveLength(1);
    expect(onError).not.toHaveBeenCalled();
    expect(result.current.sessionState).toBe('recording');

    mockPost.mockImplementation(taken);
    await act(async () => { window.dispatchEvent(new Event('online')); await flush(); });
    expect(callsTo('/audio-chunk')).toHaveLength(2);
  });
});

describe('a chunk past what one recording may hold', () => {
  test.each(['recording_too_large', 'chunk_index_out_of_range', 'chunk_too_large'])(
    '%s is not retried, said once, and the recording stops as on Stop',
    async (code) => {
      const onError = jest.fn();
      const onLimitReached = jest.fn();
      const { result } = await startRecording({ onError, onLimitReached });
      mockPost.mockImplementation((url) => {
        if (url.endsWith('/audio-chunk')) {
          const err = new Error('Request failed');
          err.response = { status: code === 'chunk_index_out_of_range' ? 400 : 413, data: { code } };
          return Promise.reject(err);
        }
        return Promise.resolve({ data: {} });
      });

      await act(async () => {
        mockRecorderOpts.onChunkReady(audio('a'), 960);
        await flush();
      });
      // A chunk after it is not sent.
      await act(async () => {
        mockRecorderOpts.onChunkReady(audio('b'), 961);
        await flush();
      });

      expect(callsTo('/audio-chunk')).toHaveLength(1);
      // The caller stops as on Stop, so the recording is finalized with the
      // chunks the server took; nothing here ends it as an error.
      const said = code === 'chunk_index_out_of_range'
        ? LONGEST_RECORDING_MESSAGE : RECORDING_LIMIT_MESSAGE;
      expect(onLimitReached).toHaveBeenCalledTimes(1);
      expect(onLimitReached).toHaveBeenCalledWith(said);
      expect(mockAddToast).toHaveBeenCalledWith(said, 10000);
      expect(mockPlayErrorSound).toHaveBeenCalledTimes(1);
      expect(onError).not.toHaveBeenCalled();
      expect(mockResetRecording).not.toHaveBeenCalled();
      expect(result.current.sessionState).toBe('recording');
    },
  );

  test("the finalize announces the chunks the server took, after the server's words", async () => {
    const words = 'This recording has reached the longest Loore takes, about four hours, '
      + 'and has stopped. Everything before this is saved.';
    const onLimitReached = jest.fn();
    const hook = await startRecording({ onLimitReached });
    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('a'), 0);
      await flush();
    });
    mockPost.mockImplementation((url) => {
      if (url.endsWith('/audio-chunk')) {
        const err = new Error('Request failed');
        err.response = { status: 400, data: { error: words, code: 'chunk_index_out_of_range' } };
        return Promise.reject(err);
      }
      return Promise.resolve({ data: {} });
    });
    // Two chunks recorded; the server refuses the second.
    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('b'), 1);
      await flush();
    });
    expect(onLimitReached).toHaveBeenCalledWith(words);
    expect(mockAddToast).toHaveBeenCalledWith(words, 10000);

    await act(async () => { await hook.result.current.stopStreaming(); });

    const finalize = callsTo('/finalize');
    expect(finalize).toHaveLength(1);
    expect(finalize[0][1].total_chunks).toBe(1);
    expect(hook.result.current.sessionState).toBe('finalizing');
    expect(hook.result.current.errorMessage).toBeNull();
  });

  test('full (the server took this chunk still): the same', async () => {
    const onLimitReached = jest.fn();
    const hook = await startRecording({ onLimitReached });
    mockPost.mockImplementation((url) => Promise.resolve(url.endsWith('/audio-chunk')
      ? { status: 202, data: { recording: 'full', message: LONGEST_RECORDING_MESSAGE } } : { data: {} }));
    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('a'), 0);
      await flush();
    });
    expect(onLimitReached).toHaveBeenCalledTimes(1);
    expect(mockAddToast).toHaveBeenCalledWith(LONGEST_RECORDING_MESSAGE, 10000);
    expect(mockPlayErrorSound).toHaveBeenCalledTimes(1);

    await act(async () => { await hook.result.current.stopStreaming(); });
    expect(callsTo('/finalize')[0][1].total_chunks).toBe(1);
    expect(onLimitReached).toHaveBeenCalledTimes(1);
  });
});

describe('a recording refused more audio', () => {
  const capped = {
    status: 402,
    data: {
      error: 'monthly_spend_limit_reached',
      message: "You've reached your monthly usage limit for the free alpha. It resets at the start of next month.",
    },
  };
  const unfinished = {
    status: 429,
    data: {
      error: 'You have several recordings that are not finished. Save, finish or discard one of them, then start a new one.',
      code: 'too_many_recordings',
    },
  };

  test.each([['the usage limit', capped], ['the account bounds', unfinished]])(
    'a chunk refused for %s: the recording stops in plain words that say what is kept',
    async (_, response) => {
      const onError = jest.fn();
      const { result } = await startRecording({ onError });
      mockPost.mockImplementation((url) => {
        if (url.endsWith('/audio-chunk')) {
          const err = new Error('Request failed');
          err.response = response;
          return Promise.reject(err);
        }
        return Promise.resolve({ data: {} });
      });

      await act(async () => {
        mockRecorderOpts.onChunkReady(audio('a'), 7);
        await flush();
      });

      expect(callsTo('/audio-chunk')).toHaveLength(1);
      expect(mockStopRecording).toHaveBeenCalledTimes(1);
      expect(onError).toHaveBeenCalledTimes(1);
      const expected = response.data.message || response.data.error;
      expect(result.current.errorMessage).toBe(expected + KEPT);
    },
  );

  test('a continue refused for the usage limit says so', async () => {
    mockPost.mockImplementation((url) => {
      if (url.endsWith('/claim')) {
        const err = new Error('Request failed');
        err.response = capped;
        return Promise.reject(err);
      }
      return Promise.resolve({ data: {} });
    });
    const onError = jest.fn();
    const { result } = renderHook(() => useStreamingTranscription({ onError }));

    await act(async () => {
      await result.current.resumeStreaming('s9', 9, 4, 'audio/webm');
    });
    await act(async () => {
      mockRecorderOpts.onChunkReady(audio('a'), 0);
      await flush();
    });

    expect(callsTo('/audio-chunk')).toHaveLength(0);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError.mock.calls[0][0].message).toBe(capped.data.message);
  });

  test("a start refused for several open recordings shows the server's words", async () => {
    mockPost.mockImplementation((url) => {
      if (url === '/drafts/streaming/init') {
        const err = new Error('Request failed with status code 429');
        err.response = unfinished;
        return Promise.reject(err);
      }
      return Promise.resolve({ data: {} });
    });
    const onError = jest.fn();
    const { result } = renderHook(() => useStreamingTranscription({ onError }));

    await act(async () => { await result.current.startStreaming(); });

    expect(mockStartRecording).not.toHaveBeenCalled();
    expect(onError.mock.calls[0][0].message).toBe(unfinished.data.error);
    expect(result.current.errorMessage).toBe(unfinished.data.error);
  });
});
