// The recorder tells the page around it which state it is in.
import React from 'react';
import { render } from '@testing-library/react';
import StreamingMicButton from './StreamingMicButton';

let mockState = 'idle';
jest.mock('../hooks/useStreamingTranscription', () => ({
  useStreamingTranscription: () => ({
    sessionState: mockState, duration: 0, mediaBlob: null, isOffline: false, isInterrupted: false,
    startStreaming: () => {}, stopStreaming: () => {}, resumeRecording: () => {}, cancelStreaming: () => {},
    getPartialBlob: () => null,
  }),
}));
jest.mock('../hooks/useLongRecordingWarning', () => ({
  useLongRecordingWarning: () => ({ armAlertContext: () => {} }),
}));
jest.mock('../hooks/useOnlineStatus', () => ({ useOnlineStatus: () => true }));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: () => {} }) }));

test('each state is told once', () => {
  const heard = jest.fn();
  const { rerender } = render(<StreamingMicButton onStateChange={heard} />);
  ['recording', 'recording', 'finalizing'].forEach((state) => {
    mockState = state;
    rerender(<StreamingMicButton onStateChange={heard} />);
  });
  expect(heard.mock.calls.map(([state]) => state)).toEqual(['idle', 'recording', 'finalizing']);
});
