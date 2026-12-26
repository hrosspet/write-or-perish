// #341: a capped user's record press is refused by POST /drafts/streaming/init
// (402). The recorder must never ask for the mic, must land back in idle
// (not 'error'), and must say why with a toast.
const mockStartRecording = jest.fn();
jest.mock('./useStreamingMediaRecorder', () => ({
  useStreamingMediaRecorder: () => ({
    status: 'idle', mediaBlob: null, duration: 0, interrupted: false,
    startRecording: mockStartRecording,
    stopRecording: jest.fn(), pauseRecording: jest.fn(),
    resumeRecording: jest.fn(), resetRecording: jest.fn(),
    getPartialBlob: () => null,
  }),
}));
jest.mock('./useSSE', () => ({
  useDraftTranscriptionSSE: () => ({
    isConnected: false, isComplete: false, finalContent: null,
    draftContent: null, disconnect: jest.fn(), reset: jest.fn(),
  }),
}));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast, removeToast: jest.fn() }),
}));
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: { id: 7 } }) }));
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { post: (...args) => mockPost(...args), get: jest.fn(), delete: jest.fn() },
}));

import { renderHook, act } from '@testing-library/react';
import { useStreamingTranscription } from './useStreamingTranscription';

const capError = () => {
  const err = new Error('Request failed with status code 402');
  err.response = {
    status: 402,
    data: { error: 'monthly_spend_limit_reached', message: 'limit' },
  };
  return err;
};

beforeEach(() => {
  mockStartRecording.mockReset();
  mockAddToast.mockReset();
  mockPost.mockReset();
});

test('a 402 from init never opens the mic and returns to idle with a toast', async () => {
  mockPost.mockRejectedValue(capError());
  const onError = jest.fn();
  const { result } = renderHook(() => useStreamingTranscription({ onError }));

  await act(async () => { await result.current.startStreaming(); });

  expect(mockPost).toHaveBeenCalledWith('/drafts/streaming/init', expect.anything());
  expect(mockStartRecording).not.toHaveBeenCalled();
  expect(result.current.sessionState).toBe('idle');
  expect(mockAddToast).toHaveBeenCalledTimes(1);
  expect(mockAddToast.mock.calls[0][0]).toMatch(/monthly limit on AI use/);
  expect(onError).toHaveBeenCalledTimes(1);
  expect(onError.mock.calls[0][0].spendCapped).toBe(true);
});

// Payments (#438): no transcription without a subscription, dictation
// included. Like the cap: no mic, back to idle; the banner (raised by the
// api.js interceptor) says why, so no toast here.
test('a 402 subscription_required from init never opens the mic', async () => {
  const err = new Error('Request failed with status code 402');
  err.response = {
    status: 402,
    data: {
      error: 'subscription_required',
      message: "Your subscription has ended, so Loore doesn't transcribe recordings. Typing works as before.",
    },
  };
  mockPost.mockRejectedValue(err);
  const onError = jest.fn();
  const { result } = renderHook(() => useStreamingTranscription({ onError }));

  await act(async () => { await result.current.startStreaming(); });

  expect(mockStartRecording).not.toHaveBeenCalled();
  expect(result.current.sessionState).toBe('idle');
  expect(mockAddToast).not.toHaveBeenCalled();
  expect(onError.mock.calls[0][0].subscriptionRequired).toBe(true);
});

test('any other init failure still ends in the error state, as a start that failed', async () => {
  mockPost.mockRejectedValue(new Error('Network Error'));
  const onError = jest.fn();
  const { result } = renderHook(() => useStreamingTranscription({ onError }));

  await act(async () => { await result.current.startStreaming(); });

  expect(mockStartRecording).not.toHaveBeenCalled();
  expect(result.current.sessionState).toBe('error');
  expect(mockAddToast).not.toHaveBeenCalled();
  expect(onError).toHaveBeenCalledTimes(1);
  const err = onError.mock.calls[0][0];
  expect(err.spendCapped).toBeUndefined();
  expect(err).toMatchObject({ startup: true, fatal: true });
  expect(err.message).toMatch(/^Recording didn't start: Loore can't be reached\./);
});

// 2026-10-01: a Voice recording where AI may not read (AI usage 'none' on
// the account or the thread) is refused by init with 403
// {"code": "ai_usage_none", "scope"}. Like the cap: no mic, back to idle,
// and the parent learns why (it shows the explanation, so no toast here).
const aiUsageError = (scope) => {
  const err = new Error('Request failed with status code 403');
  err.response = {
    status: 403,
    data: { error: 'Voice mode needs AI', code: 'ai_usage_none', scope },
  };
  return err;
};

test.each(['account', 'thread'])(
  'an ai_usage_none refusal (%s) never opens the mic and returns to idle',
  async (scope) => {
    mockPost.mockRejectedValue(aiUsageError(scope));
    const onError = jest.fn();
    const { result } = renderHook(() => useStreamingTranscription({
      onError, label: 'Voice', aiUsage: 'none',
    }));

    await act(async () => { await result.current.startStreaming(); });

    expect(mockStartRecording).not.toHaveBeenCalled();
    expect(result.current.sessionState).toBe('idle');
    expect(mockAddToast).not.toHaveBeenCalled();
    expect(onError).toHaveBeenCalledTimes(1);
    const err = onError.mock.calls[0][0];
    expect(err.aiUsageRefused).toBe(true);
    expect(err.aiUsageScope).toBe(scope);
    expect(err.startup).toBe(true);
  },
);

// #648: a Voice recording that would continue a thread already too long for
// another reply is refused by init with 409 {"code": "thread_too_long"}.
// Like the AI-usage refusal: no mic, back to idle, no toast here; the
// parent says it aloud and shows the limit.
test('a thread_too_long refusal never opens the mic and returns to idle', async () => {
  const refusal = new Error('Request failed with status code 409');
  refusal.response = {
    status: 409,
    data: { error: 'This thread is too long', code: 'thread_too_long' },
  };
  mockPost.mockRejectedValue(refusal);
  const onError = jest.fn();
  const { result } = renderHook(() => useStreamingTranscription({
    onError, label: 'Voice', aiUsage: 'chat',
  }));

  await act(async () => { await result.current.startStreaming(); });

  expect(mockStartRecording).not.toHaveBeenCalled();
  expect(result.current.sessionState).toBe('idle');
  expect(mockAddToast).not.toHaveBeenCalled();
  expect(onError).toHaveBeenCalledTimes(1);
  const err = onError.mock.calls[0][0];
  expect(err.threadTooLong).toBe(true);
  expect(err.approvalPending).toBeUndefined();
  expect(err.startup).toBe(true);
});

// Peter, 2026-11-12: a Voice recording in a thread where a change the AI
// proposed waits for the user's approval is refused by init with 409
// {"code": "approval_pending", "pending"}. No mic, back to idle, and the
// parent shows the change (no toast here).
test('an approval_pending refusal never opens the mic and returns to idle', async () => {
  const err409 = new Error('Request failed with status code 409');
  err409.response = {
    status: 409,
    data: { error: 'A change to your data waits', code: 'approval_pending', pending: 1 },
  };
  mockPost.mockRejectedValue(err409);
  const onError = jest.fn();
  const { result } = renderHook(() => useStreamingTranscription({
    onError, label: 'Voice', aiUsage: 'chat',
  }));

  await act(async () => { await result.current.startStreaming(5); });

  expect(mockStartRecording).not.toHaveBeenCalled();
  expect(result.current.sessionState).toBe('idle');
  expect(mockAddToast).not.toHaveBeenCalled();
  expect(onError).toHaveBeenCalledTimes(1);
  const err = onError.mock.calls[0][0];
  expect(err.approvalPending).toBe(true);
  expect(err.threadTooLong).toBeUndefined();
  expect(err.startup).toBe(true);
});
