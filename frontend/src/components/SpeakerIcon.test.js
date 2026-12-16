// A TTS stream whose generation is already complete sends every chunk at
// once (#376). The first chunk has to load the player's queue before the
// next one is appended, or the appended chunks are lost when it loads.
let mockSSEOptions = null;
jest.mock('../hooks/useSSE', () => ({
  useTTSStreamSSE: (id, options) => {
    mockSSEOptions = options;
    return { disconnect: jest.fn() };
  },
}));
jest.mock('../hooks/useAsyncTaskPolling', () => ({
  useAsyncTaskPolling: () => ({ status: null, data: null, error: null }),
}));
// The signed-in user; a test may set the account's Default AI usage.
const mockDefaultUser = { voice_mode_enabled: true };
let mockUser = mockDefaultUser;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser }),
}));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast }),
}));
jest.mock('../utils/errorSound', () => ({ playErrorSound: jest.fn() }));
const mockAudio = {
  loadAudio: jest.fn(),
  loadAudioQueue: jest.fn(),
  updateChapters: jest.fn(),
  appendChunkToQueue: jest.fn(),
  setGeneratingTTS: jest.fn(),
  warmup: jest.fn(),
  currentAudio: null,
  isPlaying: false,
};
jest.mock('../contexts/AudioContext', () => ({
  useAudio: () => mockAudio,
}));
// Plain functions: CRA's resetMocks would clear jest.fn implementations.
let mockResolveChapters;
// Stored speech the /audio route answers with (null: none), and every
// POST made.
let mockStoredTtsUrl = null;
// A stored recording the /audio route answers with (null: none).
let mockStoredOriginalUrl = null;
// The server's refusal of the next POST (null: it is accepted).
let mockPostRefusal = null;
const mockPosts = [];
jest.mock('../api', () => ({
  get: (url) => {
    if (url.endsWith('/tts-chapters')) {
      // The chapters request is still in flight while the chunks arrive.
      return new Promise((resolve) => { mockResolveChapters = resolve; });
    }
    if (url.endsWith('/audio') && (mockStoredTtsUrl || mockStoredOriginalUrl)) {
      return Promise.resolve({
        status: 200,
        data: { tts_url: mockStoredTtsUrl, original_url: mockStoredOriginalUrl },
      });
    }
    return Promise.resolve({ status: 404, data: {} });
  },
  post: (url) => {
    mockPosts.push(url);
    if (mockPostRefusal) {
      const err = new Error('Request failed with status code 403');
      err.response = { status: 403, data: { error: mockPostRefusal } };
      return Promise.reject(err);
    }
    return Promise.resolve({ status: 202, data: {} });
  },
}));

import React from 'react';
import { render, fireEvent, act } from '@testing-library/react';
import SpeakerIcon, {
  ACCOUNT_SPEECH_REFUSED_TEXT, REFERENCE_SPEECH_REFUSED_TEXT, ROW_SPEECH_REFUSED_TEXT,
} from './SpeakerIcon';
import { playErrorSound } from '../utils/errorSound';

const chunk = (i) => ({
  chunk_index: i,
  audio_url: `https://loore.test/media/n/tts_chunk_${i}.mp3?v=1`,
  duration: 2.0,
  section_index: 0,
});

test('chunks that arrive at once all reach the queue, in order', async () => {
  const { getByRole } = render(<SpeakerIcon nodeId={5} content="# Title" />);
  await act(async () => { fireEvent.click(getByRole('button')); });

  act(() => {
    mockSSEOptions.onChunkReady(chunk(0));
    mockSSEOptions.onChunkReady(chunk(1));
    mockSSEOptions.onAllComplete({ tts_url: '/media/n/tts.mp3?v=1' });
  });

  expect(mockAudio.loadAudioQueue).toHaveBeenCalledTimes(1);
  expect(mockAudio.loadAudioQueue.mock.calls[0][0]).toEqual([chunk(0).audio_url]);
  expect(mockAudio.appendChunkToQueue).toHaveBeenCalledWith(chunk(1).audio_url, 2.0);
  expect(mockAudio.loadAudioQueue.mock.invocationCallOrder[0])
    .toBeLessThan(mockAudio.appendChunkToQueue.mock.invocationCallOrder[0]);

  // The chapters are applied to the playing queue once they arrive.
  const chapters = [{ title: 'Title', start_time: 0, chunk_index: 0 }];
  await act(async () => { mockResolveChapters({ status: 200, data: { chapters } }); });
  expect(mockAudio.updateChapters).toHaveBeenCalledWith(5, 'node', chapters);
});

test('a profile streams with chapters from its own route', async () => {
  mockAudio.updateChapters.mockClear();
  const { getByRole } = render(<SpeakerIcon profileId={9} content="# Title" aiUsage="chat" />);
  await act(async () => { fireEvent.click(getByRole('button')); });

  act(() => { mockSSEOptions.onChunkReady(chunk(0)); });
  const chapters = [{ title: 'Title', start_time: 0, chunk_index: 0 }];
  await act(async () => { mockResolveChapters({ status: 200, data: { chapters } }); });
  expect(mockAudio.updateChapters).toHaveBeenCalledWith(9, 'profile', chapters);
});

// AI usage 'none' and nothing stored: no new speech for an entry, a
// model's reply or a profile version (the server refuses it as well,
// speech_allowed).
test.each([
  [{ nodeId: 5 }],
  [{ profileId: 9 }],
])('the icon is off where AI usage is none and nothing is stored (%o)', (ids) => {
  const { getByRole } = render(
    <SpeakerIcon {...ids} content="text" aiUsage="none" />);
  expect(getByRole('button')).toBeDisabled();
  expect(getByRole('button')).toHaveAttribute('title', 'TTS disabled — No AI access');
});

test('the icon is on for a profile version AI may read', () => {
  const { getByRole } = render(
    <SpeakerIcon profileId={9} content="text" aiUsage="chat" />);
  expect(getByRole('button')).not.toBeDisabled();
});

// A saved reference has no AI usage of its own: the account's Default AI
// usage decides (the server refuses new speech as well). Speech already
// stored plays: playing a file sends nothing to a model.
describe('a saved reference follows the account', () => {
  // The tests above made POSTs of their own.
  beforeEach(() => { mockPosts.length = 0; });
  afterEach(() => {
    mockUser = mockDefaultUser;
    mockStoredTtsUrl = null;
    mockPosts.length = 0;
    mockAudio.loadAudio.mockClear();
    mockAddToast.mockClear();
  });

  test('None and nothing stored: the icon is off and nothing is sent', async () => {
    mockUser = { voice_mode_enabled: true, default_ai_usage: 'none' };
    const { getByRole } = render(<SpeakerIcon itemId={3} content="text" />);
    expect(getByRole('button')).toBeDisabled();
    expect(getByRole('button')).toHaveAttribute('title', 'TTS disabled — No AI access');
    await act(async () => { fireEvent.click(getByRole('button')); });
    expect(mockPosts).toEqual([]);
  });

  test.each(['chat', 'train'])('%s: the icon is on and new speech is asked for', async (account) => {
    mockUser = { voice_mode_enabled: true, default_ai_usage: account };
    const { getByRole } = render(<SpeakerIcon itemId={3} content="text" />);
    expect(getByRole('button')).not.toBeDisabled();
    await act(async () => { fireEvent.click(getByRole('button')); });
    expect(mockPosts).toEqual(['/external/items/3/tts']);
  });

  test('a user object without the setting leaves it to the server', () => {
    const { getByRole } = render(<SpeakerIcon itemId={3} content="text" />);
    expect(getByRole('button')).not.toBeDisabled();
  });

  test('None with stored speech: it plays, and no new speech is asked for', async () => {
    mockUser = { voice_mode_enabled: true, default_ai_usage: 'none' };
    mockStoredTtsUrl = 'https://loore.test/media/i/tts.mp3';
    const { getByRole } = render(<SpeakerIcon itemId={3} content="# Page" hasTts />);
    expect(getByRole('button')).not.toBeDisabled();
    await act(async () => { fireEvent.click(getByRole('button')); });
    await act(async () => { mockResolveChapters({ status: 200, data: { chapters: [] } }); });
    expect(mockAudio.loadAudio).toHaveBeenCalledWith(
      expect.objectContaining({ url: mockStoredTtsUrl, id: 3, type: 'item' }));
    expect(mockPosts).toEqual([]);
  });

  test('None, and the stored speech is gone: the refusal is said, nothing is sent', async () => {
    mockUser = { voice_mode_enabled: true, default_ai_usage: 'none' };
    const { getByRole } = render(<SpeakerIcon itemId={3} content="text" hasTts />);
    await act(async () => { fireEvent.click(getByRole('button')); });
    expect(mockPosts).toEqual([]);
    expect(mockAddToast).toHaveBeenCalledWith(REFERENCE_SPEECH_REFUSED_TEXT, 6000);
  });
});

// Peter, 2026-12-14: "account ai usage None means no AI requests go out.
// Already created AI content should be able to be viewed / heard". Speech
// or a recording already stored plays with the entry or the account set to
// None; new speech is never asked for there.
describe('stored audio plays where no new speech may be made', () => {
  beforeEach(() => { mockPosts.length = 0; });
  afterEach(() => {
    mockUser = mockDefaultUser;
    mockStoredTtsUrl = null;
    mockStoredOriginalUrl = null;
    mockPostRefusal = null;
    mockPosts.length = 0;
    mockAudio.loadAudio.mockClear();
    mockAddToast.mockClear();
  });

  test.each([
    ['an entry', { nodeId: 5 }, 'node'],
    ['a profile version', { profileId: 9 }, 'profile'],
  ])('%s set to none with stored speech plays it', async (_what, ids, type) => {
    mockStoredTtsUrl = 'https://loore.test/media/n/tts.mp3';
    const { getByRole } = render(
      <SpeakerIcon {...ids} content="# Kept" aiUsage="none" hasTts />);
    expect(getByRole('button')).not.toBeDisabled();
    expect(getByRole('button')).toHaveAttribute('title', 'Play audio');
    await act(async () => { fireEvent.click(getByRole('button')); });
    await act(async () => { mockResolveChapters({ status: 200, data: { chapters: [] } }); });
    expect(mockAudio.loadAudio).toHaveBeenCalledWith(
      expect.objectContaining({ url: mockStoredTtsUrl, type }));
    expect(mockPosts).toEqual([]);
  });

  test('an entry set to none with a stored recording plays it', async () => {
    mockStoredOriginalUrl = 'https://loore.test/media/n/original.mp4';
    const { getByRole } = render(
      <SpeakerIcon nodeId={5} content="note" aiUsage="none" hasRecording />);
    expect(getByRole('button')).not.toBeDisabled();
    await act(async () => { fireEvent.click(getByRole('button')); });
    expect(mockAudio.loadAudio).toHaveBeenCalledWith(
      expect.objectContaining({ url: mockStoredOriginalUrl, type: 'node' }));
    expect(mockPosts).toEqual([]);
  });

  test('an account set to None plays the stored speech of a Chat entry', async () => {
    mockUser = { voice_mode_enabled: true, default_ai_usage: 'none' };
    mockStoredTtsUrl = 'https://loore.test/media/n/tts.mp3';
    const { getByRole } = render(
      <SpeakerIcon nodeId={5} content="# Kept" aiUsage="chat" hasTts />);
    await act(async () => { fireEvent.click(getByRole('button')); });
    await act(async () => { mockResolveChapters({ status: 200, data: { chapters: [] } }); });
    expect(mockAudio.loadAudio).toHaveBeenCalledWith(
      expect.objectContaining({ url: mockStoredTtsUrl }));
    expect(mockPosts).toEqual([]);
  });

  test.each([
    ['an entry', { nodeId: 5 }],
    ['a profile version', { profileId: 9 }],
  ])('an account set to None: %s with nothing stored is off, nothing is sent', async (_what, ids) => {
    mockUser = { voice_mode_enabled: true, default_ai_usage: 'none' };
    const { getByRole } = render(<SpeakerIcon {...ids} content="text" aiUsage="chat" />);
    expect(getByRole('button')).toBeDisabled();
    expect(getByRole('button')).toHaveAttribute('title', 'TTS disabled — No AI access');
    await act(async () => { fireEvent.click(getByRole('button')); });
    expect(mockPosts).toEqual([]);
  });

  test('the stored speech is gone (or only part was made): the reason is said, nothing is sent', async () => {
    const { getByRole, unmount } = render(
      <SpeakerIcon nodeId={5} content="text" aiUsage="none" hasTts />);
    await act(async () => { fireEvent.click(getByRole('button')); });
    expect(mockPosts).toEqual([]);
    expect(mockAddToast).toHaveBeenCalledWith(ROW_SPEECH_REFUSED_TEXT, 6000);
    unmount();

    mockAddToast.mockClear();
    mockUser = { voice_mode_enabled: true, default_ai_usage: 'none' };
    const again = render(<SpeakerIcon nodeId={6} content="text" aiUsage="chat" hasTts />);
    await act(async () => { fireEvent.click(again.getByRole('button')); });
    expect(mockPosts).toEqual([]);
    expect(mockAddToast).toHaveBeenCalledWith(ACCOUNT_SPEECH_REFUSED_TEXT, 6000);
  });

  test("a refusal the page could not foresee shows the server's words", async () => {
    mockPostRefusal = 'AI usage is set to none here, so no speech can be generated.';
    const { getByRole } = render(
      <SpeakerIcon nodeId={5} content="text" aiUsage="chat" isPublic />);
    await act(async () => { fireEvent.click(getByRole('button')); });
    expect(mockPosts).toEqual(['/nodes/5/tts']);
    expect(mockAddToast).toHaveBeenCalledWith(mockPostRefusal, 6000);
  });

  test('the reference text is the account text', () => {
    expect(REFERENCE_SPEECH_REFUSED_TEXT).toBe(ACCOUNT_SPEECH_REFUSED_TEXT);
  });
});

// The server's `error` event: generation failed (every attempt at a chunk
// gave no playable audio). The stream is turned off, so it doesn't
// reconnect every 3 s, and the spinner stops.
test('a failed generation stops the stream and the spinner, and says so', async () => {
  const { getByRole } = render(
    <SpeakerIcon profileId={9} content="# Title" aiUsage="chat" />);
  await act(async () => { fireEvent.click(getByRole('button')); });
  expect(mockSSEOptions.enabled).toBe(true);
  expect(getByRole('button')).toHaveAttribute('title', 'Generating audio...');

  act(() => { mockSSEOptions.onError({ message: 'TTS generation failed' }); });

  expect(mockSSEOptions.enabled).toBe(false);
  expect(getByRole('button')).toHaveAttribute('title', 'Play audio');
  expect(mockAudio.setGeneratingTTS).toHaveBeenLastCalledWith(false);
  expect(playErrorSound).toHaveBeenCalledTimes(1);
  expect(mockAddToast).toHaveBeenCalledWith(
    expect.stringContaining("couldn't read this aloud"), 6000);
});

test('a failure mid-stream lets the audio that arrived play, then says so', async () => {
  const { getByRole, rerender } = render(<SpeakerIcon nodeId={5} content="# Title" />);
  await act(async () => { fireEvent.click(getByRole('button')); });
  act(() => { mockSSEOptions.onChunkReady(chunk(0)); });
  // The player now plays this entry's queue.
  mockAudio.currentAudio = { id: 5, type: 'node' };
  mockAudio.queueFinishedCount = 0;
  mockAudio.waitingForChunks = false;
  rerender(<SpeakerIcon nodeId={5} content="# Title" />);

  act(() => { mockSSEOptions.onError({ message: 'TTS generation failed' }); });

  expect(mockSSEOptions.enabled).toBe(false);
  expect(getByRole('button')).toHaveAttribute('title', 'Play audio');
  expect(mockAudio.loadAudioQueue).toHaveBeenCalledTimes(1);
  expect(playErrorSound).not.toHaveBeenCalled();

  // The queued audio plays to its end: now the failure is announced.
  mockAudio.queueFinishedCount = 1;
  rerender(<SpeakerIcon nodeId={5} content="# Title" />);
  expect(playErrorSound).toHaveBeenCalledTimes(1);
  expect(mockAddToast).toHaveBeenCalledWith(
    expect.stringContaining("couldn't read the rest aloud"), 6000);

  mockAudio.currentAudio = null;
  delete mockAudio.queueFinishedCount;
  delete mockAudio.waitingForChunks;
});
