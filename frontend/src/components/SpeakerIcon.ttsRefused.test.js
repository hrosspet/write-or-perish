// A speech request the server refuses is never silent (#883): the question
// an uninvited person's thread opens with has one audio file for everyone,
// and without it POST /tts answers 409 `question_audio_missing`. The press
// then says so in the server's sentence, with the error sound, as a failed
// generation does; no stream starts.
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
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { voice_mode_enabled: true } }),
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
let mockPostError = null;
let mockPosts = 0;
jest.mock('../api', () => ({
  // No audio file and no chunks for the node.
  get: () => Promise.resolve({ status: 404, data: {} }),
  post: () => {
    mockPosts += 1;
    return Promise.reject(mockPostError);
  },
}));

import React from 'react';
import { render, fireEvent, act } from '@testing-library/react';
import SpeakerIcon from './SpeakerIcon';
import { playErrorSound } from '../utils/errorSound';

const refused = (status, data) => {
  const err = new Error(`Request failed with status code ${status}`);
  err.response = { status, data };
  return err;
};

beforeEach(() => {
  mockPosts = 0;
  mockSSEOptions = null;
  jest.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => {
  console.error.mockRestore();
});

const press = async () => {
  const view = render(<SpeakerIcon nodeId={7} content="What brought you here?" />);
  await act(async () => { fireEvent.click(view.getByRole('button')); });
  return view;
};

test('the question with no audio file says so in the server\'s sentence', async () => {
  mockPostError = refused(409, {
    error: 'This question has no audio yet.', code: 'question_audio_missing',
  });
  const { getByRole } = await press();

  expect(mockPosts).toBe(1);
  expect(playErrorSound).toHaveBeenCalledTimes(1);
  expect(mockAddToast).toHaveBeenCalledWith('This question has no audio yet.', 6000);
  // No stream, no spinner: the icon is ready to be pressed again.
  expect(mockSSEOptions.enabled).toBe(false);
  expect(mockAudio.setGeneratingTTS).not.toHaveBeenCalledWith(true);
  expect(getByRole('button')).toHaveAttribute('title', 'Play audio');
});

test('a refusal without a code of its own says that the speech failed', async () => {
  mockPostError = refused(409, { error: 'Original audio exists – TTS not required' });
  await press();

  expect(playErrorSound).toHaveBeenCalledTimes(1);
  expect(mockAddToast).toHaveBeenCalledWith(
    expect.stringContaining("couldn't read this aloud"), 6000);
});

test('a 402 is left to the app\'s own banner or dialog', async () => {
  mockPostError = refused(402, {
    error: 'monthly_spend_limit_reached', message: 'You have reached the limit.',
  });
  const { getByRole } = await press();

  expect(playErrorSound).not.toHaveBeenCalled();
  expect(mockAddToast).not.toHaveBeenCalled();
  expect(getByRole('button')).toHaveAttribute('title', 'Play audio');
});
