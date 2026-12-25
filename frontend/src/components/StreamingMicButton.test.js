// StreamingMicButton names its recording to the caller as soon as there is one, so that a caller which keeps no recording
// (the wish for a person's own Home) can discard one it is left in the middle of.
import React from 'react';
import { render } from '@testing-library/react';
import { useStreamingTranscription } from '../hooks/useStreamingTranscription';
import StreamingMicButton from './StreamingMicButton';

jest.mock('../hooks/useStreamingTranscription', () => ({ useStreamingTranscription: jest.fn() }));
jest.mock('../hooks/useLongRecordingWarning', () => ({ useLongRecordingWarning: () => ({ armAlertContext: () => {} }) }));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: () => {} }) }));

test('the recording is named once it has begun', () => {
  const onSession = jest.fn();
  const state = { sessionState: 'idle', sessionId: null, duration: 0, getPartialBlob: () => null };
  useStreamingTranscription.mockImplementation(() => ({ ...state }));
  const { rerender } = render(<StreamingMicButton onSession={onSession} />);
  expect(onSession).not.toHaveBeenCalled();
  Object.assign(state, { sessionState: 'recording', sessionId: 's1' });
  rerender(<StreamingMicButton onSession={onSession} />);
  rerender(<StreamingMicButton onSession={onSession} />);
  expect(onSession.mock.calls).toEqual([['s1']]);
});

// ...and it tells the page around it which state it is in.
test('each state is told once', () => {
  const heard = jest.fn();
  const state = { sessionState: 'idle', sessionId: null, duration: 0, getPartialBlob: () => null };
  useStreamingTranscription.mockImplementation(() => ({ ...state }));
  const { rerender } = render(<StreamingMicButton onStateChange={heard} />);
  ['recording', 'recording', 'finalizing'].forEach((sessionState) => {
    Object.assign(state, { sessionState });
    rerender(<StreamingMicButton onStateChange={heard} />);
  });
  expect(heard.mock.calls.map(([told]) => told)).toEqual(['idle', 'recording', 'finalizing']);
});
