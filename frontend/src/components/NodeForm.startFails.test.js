// #1032 in the writing form, with its real Record button and recorder's hook:
// a recording that can't start says why, the text stays, and Record works
// again once Loore is reached.
import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';

const mockStartRecording = jest.fn();
jest.mock('../hooks/useStreamingMediaRecorder', () => ({
  useStreamingMediaRecorder: () => ({
    status: 'idle', mediaBlob: null, mediaUrl: null, duration: 0,
    chunkCount: 0, error: null, interrupted: false,
    startRecording: mockStartRecording,
    stopRecording: jest.fn(() => Promise.resolve()), pauseRecording: jest.fn(),
    resumeRecording: jest.fn(), resetRecording: jest.fn(),
    getTotalChunks: () => 0, getPartialBlob: () => null,
  }),
}));
jest.mock('../hooks/useSSE', () => ({
  useDraftTranscriptionSSE: () => ({
    isConnected: false, isComplete: false, finalContent: null,
    draftContent: null, disconnect: jest.fn(), reset: jest.fn(),
  }),
}));
jest.mock('../hooks/useLongRecordingWarning', () => ({
  useLongRecordingWarning: () => ({ armAlertContext: () => {} }),
}));
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { id: 1, username: 'ines', default_ai_usage: 'chat' } }),
}));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));
const mockStart = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: () => Promise.reject({ response: { status: 404 } }),
    post: (url) => (url === '/drafts/streaming/init'
      ? mockStart() : Promise.resolve({ data: { updated_at: '2026-12-25T01:00:00Z' } })),
    delete: () => Promise.resolve({ data: {} }),
  },
}));

const settle = () => act(async () => {});
const press = async (name) => {
  fireEvent.click(screen.getByText(name));
  await settle();
};

beforeEach(() => { jest.spyOn(console, 'error').mockImplementation(() => {}); });
afterEach(() => console.error.mockRestore());

test('a dictation that cannot start', async () => {
  render(<MemoryRouter><NodeForm onSuccess={jest.fn()} /></MemoryRouter>);
  await settle();
  const box = document.querySelector('form > textarea');
  fireEvent.change(box, { target: { value: 'Typed before.' } });

  mockStart.mockRejectedValueOnce(new Error('Network Error'));
  await press('Record');
  expect(screen.getByText(
    "Recording didn't start: Loore can't be reached. Check your connection and try again.",
  )).toBeInTheDocument();
  expect(box).toHaveValue('Typed before.');
  expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled();
  expect(mockStartRecording).not.toHaveBeenCalled();

  mockStart.mockResolvedValueOnce({ data: { draft_id: 5, session_id: 's' } });
  await press('Error - Retry');
  await press('Record');
  expect(mockStartRecording).toHaveBeenCalledTimes(1);
  expect(box).toHaveValue('Typed before.');
});
