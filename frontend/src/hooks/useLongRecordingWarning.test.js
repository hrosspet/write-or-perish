// The 59-minute warning shared by text mode and voice mode (#320, #243):
// once per recording, chime on the context armed in the record gesture,
// and the context it created is closed when the recording ends.
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: (...a) => mockAddToast(...a) }),
}));

import { renderHook, act } from '@testing-library/react';
import {
  useLongRecordingWarning, LONG_RECORDING_WARNING_SEC, TEXT_ENDS_SEC,
} from './useLongRecordingWarning';

const fakeContext = () => ({
  state: 'running',
  currentTime: 0,
  destination: {},
  resume: jest.fn(),
  close: jest.fn(),
  createOscillator: jest.fn(() => ({
    connect: jest.fn(), frequency: {}, start: jest.fn(), stop: jest.fn(),
  })),
  createGain: jest.fn(() => ({
    connect: jest.fn(),
    gain: { setValueAtTime: jest.fn(), exponentialRampToValueAtTime: jest.fn() },
  })),
});

let created;
beforeEach(() => {
  mockAddToast.mockReset();
  created = [];
  window.AudioContext = jest.fn(() => {
    const ctx = fakeContext();
    created.push(ctx);
    return ctx;
  });
});

const render = () => renderHook(
  ({ duration, active, textEnded, textLate }) => useLongRecordingWarning(duration, active, textEnded, textLate),
  { initialProps: { duration: 0, active: false } },
);

test('warns once at 59 minutes, on the context armed in the gesture', () => {
  const { result, rerender } = render();
  act(() => { result.current.armAlertContext(); });
  expect(created).toHaveLength(1);
  const armed = created[0];

  rerender({ duration: 120, active: true });
  expect(mockAddToast).not.toHaveBeenCalled();

  rerender({ duration: LONG_RECORDING_WARNING_SEC, active: true });
  rerender({ duration: LONG_RECORDING_WARNING_SEC + 30, active: true });

  expect(mockAddToast).toHaveBeenCalledTimes(1);
  expect(mockAddToast.mock.calls[0][0]).toMatch(/59 minutes/);
  // Nothing ends at an hour: the text names the two-hour transcription
  // limit (Peter, 2026-11-21), not a stop.
  expect(mockAddToast.mock.calls[0][0]).toMatch(/up to two hours/);
  expect(mockAddToast.mock.calls[0][0]).not.toMatch(/stopping soon/);
  expect(armed.createOscillator).toHaveBeenCalled();
  expect(created).toHaveLength(1); // no fresh context for the chime
});

test('a new recording (duration back to 0) can warn again', () => {
  const { rerender } = render();
  rerender({ duration: LONG_RECORDING_WARNING_SEC, active: true });
  rerender({ duration: 0, active: true });
  rerender({ duration: LONG_RECORDING_WARNING_SEC, active: true });
  expect(mockAddToast).toHaveBeenCalledTimes(2);
});

test('closes the context it created when the recording ends, once a last sound is over', () => {
  jest.useFakeTimers();
  const { result, rerender } = render();
  act(() => { result.current.armAlertContext(); });
  rerender({ duration: 5, active: true });
  expect(created[0].close).not.toHaveBeenCalled();

  rerender({ duration: 5, active: false });
  act(() => { jest.advanceTimersByTime(1000); });
  expect(created[0].close).not.toHaveBeenCalled();
  act(() => { jest.advanceTimersByTime(1000); });
  expect(created[0].close).toHaveBeenCalledTimes(1);
  jest.useRealTimers();
});

test('uses and never closes a context the caller shares', () => {
  const shared = fakeContext();
  const { result, rerender, unmount } = render();
  act(() => { result.current.armAlertContext(shared); });
  expect(created).toHaveLength(0);

  rerender({ duration: LONG_RECORDING_WARNING_SEC, active: true });
  expect(shared.createOscillator).toHaveBeenCalled();

  rerender({ duration: 0, active: false });
  unmount();
  expect(shared.close).not.toHaveBeenCalled();
});

test('at two hours it says that the text ends here, with the chime, once', () => {
  const { result, rerender } = render();
  act(() => { result.current.armAlertContext(); });
  rerender({ duration: LONG_RECORDING_WARNING_SEC, active: true });
  const chimes = created[0].createOscillator.mock.calls.length;

  rerender({ duration: TEXT_ENDS_SEC - 1, active: true });
  expect(mockAddToast).toHaveBeenCalledTimes(1);
  rerender({ duration: TEXT_ENDS_SEC, active: true });
  expect(mockAddToast).toHaveBeenCalledTimes(2);
  expect(mockAddToast.mock.calls[1][0]).toBe(
    'This recording is longer than two hours. The rest of it is saved as '
    + 'audio, but not turned into text. For more text, continue in a new recording.');
  expect(created[0].createOscillator.mock.calls.length).toBe(2 * chimes);

  // The server says it too, later: nothing more.
  rerender({ duration: TEXT_ENDS_SEC + 300, active: true, textEnded: true });
  expect(mockAddToast).toHaveBeenCalledTimes(2);
});

test('the server can say it first; the 59-minute warning does not follow', () => {
  const { rerender } = render();
  rerender({ duration: 300, active: true, textEnded: true });
  expect(mockAddToast).toHaveBeenCalledTimes(1);
  expect(mockAddToast.mock.calls[0][0]).toMatch(/longer than two hours/);
  rerender({ duration: LONG_RECORDING_WARNING_SEC, active: true, textEnded: true });
  rerender({ duration: TEXT_ENDS_SEC, active: true, textEnded: true });
  expect(mockAddToast).toHaveBeenCalledTimes(1);

  rerender({ duration: 0, active: true, textEnded: false });
  rerender({ duration: TEXT_ENDS_SEC, active: true, textEnded: false });
  expect(mockAddToast).toHaveBeenCalledTimes(2);
});

test('a text that is late: the chime, once, on the context armed in the gesture', () => {
  const { result, rerender } = render();
  act(() => { result.current.armAlertContext(); });
  rerender({ duration: 60, active: true, textLate: false });
  expect(created[0].createOscillator).not.toHaveBeenCalled();
  rerender({ duration: 60, active: true, textLate: true });
  const chime = created[0].createOscillator.mock.calls.length;
  expect(chime).toBeGreaterThan(0);
  rerender({ duration: 60, active: true, textLate: true });
  expect(created[0].createOscillator).toHaveBeenCalledTimes(chime);
  expect(mockAddToast).not.toHaveBeenCalled();
});
