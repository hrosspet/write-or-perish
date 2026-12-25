// The record button of the writing form: what its `disabled` keeps from
// happening, and the session and the state it tells the form of (A.245).
import React from 'react';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import StreamingMicButton from './StreamingMicButton';

let mockSession;
jest.mock('../hooks/useStreamingTranscription', () => ({
  useStreamingTranscription: () => mockSession,
}));
jest.mock('../hooks/useLongRecordingWarning', () => ({
  useLongRecordingWarning: () => ({ armAlertContext: () => {} }),
}));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));

beforeEach(() => {
  mockSession = {
    sessionState: 'idle', sessionId: null, duration: 65, mediaBlob: null,
    isOffline: false, isInterrupted: false, startStreaming: jest.fn(),
    stopStreaming: jest.fn(), resumeRecording: jest.fn(), cancelStreaming: jest.fn(),
    getPartialBlob: () => null,
  };
});
afterEach(cleanup);

const show = (state, props) => {
  Object.assign(mockSession, state);
  render(<StreamingMicButton {...props} />);
};
const button = (label) => screen.getByText(label).closest('button');
const notNow = { disabled: true, disabledReason: 'AI usage is None.' };

test('disabled, no recording can be started, and the reason is shown', () => {
  show({}, notNow);
  expect(button('Record')).toBeDisabled();
  expect(screen.getByTitle('AI usage is None.')).toBeInTheDocument();
});

test('a recording that runs can be stopped also when none could be started now', () => {
  show({ sessionState: 'recording' }, notNow);
  expect(button('1:05')).toBeEnabled();
  expect(screen.queryByTitle('AI usage is None.')).toBeNull();
  fireEvent.click(button('1:05'));
  expect(mockSession.stopStreaming).toHaveBeenCalledTimes(1);
});

test('nor does it keep a paused one from going on, or a failed one from being cleared', () => {
  show({ sessionState: 'recording', isInterrupted: true }, notNow);
  fireEvent.click(button('Resume'));
  expect(mockSession.resumeRecording).toHaveBeenCalledTimes(1);
  cleanup();
  show({ sessionState: 'error' }, notNow);
  fireEvent.click(button('Error - Retry'));
  expect(mockSession.cancelStreaming).toHaveBeenCalledTimes(1);
});

test('the form learns the session once the server has given it', () => {
  const onSession = jest.fn();
  const { rerender } = render(<StreamingMicButton onSession={onSession} />);
  expect(onSession).not.toHaveBeenCalled();
  Object.assign(mockSession, { sessionState: 'recording', sessionId: 's' });
  rerender(<StreamingMicButton onSession={onSession} />);
  expect(onSession.mock.calls).toEqual([['s']]);
});

test('it tells the page around it which state it is in, each one once', () => {
  const heard = jest.fn();
  const { rerender } = render(<StreamingMicButton onStateChange={heard} />);
  ['recording', 'recording', 'finalizing'].forEach((sessionState) => {
    Object.assign(mockSession, { sessionState });
    rerender(<StreamingMicButton onStateChange={heard} />);
  });
  expect(heard.mock.calls.map(([told]) => told)).toEqual(['idle', 'recording', 'finalizing']);
});
