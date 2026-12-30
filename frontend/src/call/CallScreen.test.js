// What the Voice page shows while it records, for an account with the live
// conversation. What the conversation does is tested in engine.test.js and
// session.test.js, how the page goes on in useVoiceSession.live.test.js.
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import CallScreen from './CallScreen';

const LIVE = {
  phase: 'live', wave: null, alone: null, muted: false, mute: jest.fn(), askAgain: jest.fn(),
};
const VIEW = {
  state: 'listening', words: null, loore: null, note: null, blocked: null,
};
const onStop = jest.fn();
const onResume = jest.fn();

const screenOf = (live = {}, view = {}, more = {}) => (
  <CallScreen live={{ ...LIVE, view: { ...VIEW, ...view }, ...live }} question="What's on your mind?"
    time="0:07" isStopping={false} isPaused={false} onStop={onStop} onResume={onResume} {...more}>
    <button type="button">Text mode</button>
  </CallScreen>
);
const show = (...how) => render(screenOf(...how));
const state = () => document.querySelector('.call-state').textContent;

beforeEach(() => {
  // The line is drawn on a canvas, which jsdom doesn't have.
  jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
});
afterEach(() => { jest.clearAllMocks(); });

test('the question until somebody speaks, then the words, then the sentence Loore says', () => {
  const { rerender } = show();
  expect(screen.getByText("What's on your mind?")).toBeInTheDocument();
  expect(state()).toBe('Listening');
  rerender(screenOf({}, { words: 'I had a free evening' }));
  expect(screen.getByText('I had a free evening')).toHaveAttribute('data-who', 'you');
  expect(screen.queryByText("What's on your mind?")).not.toBeInTheDocument();
  rerender(screenOf({}, { state: 'speaking', loore: 'What did you do with it?' }));
  expect(screen.getByText('What did you do with it?')).toHaveAttribute('data-who', 'loore');
  expect(state()).toBe('Speaking');
  // Read out over Loore's voice it would only disturb.
  expect(screen.getByRole('status')).toHaveTextContent('Listening');
});

test('only a new sentence of Loore fades in', () => {
  const { rerender } = show({}, { state: 'speaking', loore: 'What did' });
  const first = screen.getByText('What did');
  rerender(screenOf({}, { state: 'speaking', loore: 'What did you do?' }));
  expect(screen.getByText('What did you do?')).toBe(first);
  rerender(screenOf({}, { state: 'speaking', loore: 'And then?' }));
  expect(screen.getByText('And then?')).not.toBe(first);
});

test('of a long entry the newest words are shown', () => {
  show({}, { words: `Once ${'word '.repeat(200)}at last` });
  expect(screen.getByText(/at last$/).textContent.length).toBeLessThan(300);
});

test('Stop, and beside it Mute, whose name is only a tooltip', () => {
  const { rerender } = show();
  expect(screen.getAllByRole('button').map((b) => b.getAttribute('aria-label') || b.textContent))
    .toEqual(['Text mode', 'Stop', 'Mute']);
  expect(screen.queryByText('Mute')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Mute' }));
  expect(LIVE.mute).toHaveBeenCalledWith(true);
  rerender(screenOf({ muted: true }, { state: 'muted' }));
  expect(state()).toBe('Muted');
  fireEvent.click(screen.getByRole('button', { name: 'Unmute' }));
  expect(LIVE.mute).toHaveBeenLastCalledWith(false);
  fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
  expect(onStop).toHaveBeenCalledTimes(1);
  // There is no second way to end it.
  expect(screen.queryByRole('button', { name: /end|call/i })).not.toBeInTheDocument();
});

test('while Stop is carried out it is not pressed twice', () => {
  show({ phase: 'stopping' }, {}, { isStopping: true });
  expect(state()).toBe('Stopping');
  const stop = screen.getByRole('button', { name: 'Stop' });
  expect(stop).toHaveAttribute('aria-busy', 'true');
  fireEvent.click(stop);
  expect(onStop).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Mute' })).toBeDisabled();
});

test('Stop as Loore began to speak: the answer goes on, nobody listens, and Stop can end it', () => {
  show({}, { state: 'speaking', loore: 'And then?', last: true }, { isStopping: true });
  expect(state()).toBe('Speaking');
  expect(screen.getByText('And then?')).toHaveAttribute('data-now', 'true');
  expect(screen.getByRole('button', { name: 'Mute' })).toBeDisabled();
  const stop = screen.getByRole('button', { name: 'Stop' });
  expect(stop).toHaveAttribute('aria-busy', 'false');
  fireEvent.click(stop);
  expect(onStop).toHaveBeenCalledTimes(1);
});

test.each([
  ['refused', 'Recording'], ['limit', 'Recording'], ['lost', 'Recording'], ['hidden', 'Recording'],
  ['until-stop', 'Listening until you press Stop'],
])('the recording goes on alone (%s): the same screen says so, with the time', (alone, word) => {
  const { rerender } = show({ phase: null, view: null, alone });
  expect(state()).toBe(`${word}0:07`);
  // No error; when Loore will answer is said, unless the state says it.
  expect(screen.queryAllByText('Loore answers when you press Stop.'))
    .toHaveLength(alone === 'until-stop' ? 0 : 1);
  rerender(screenOf({
    phase: null, view: null, alone, muted: true,
  }));
  expect(state()).toBe('Muted0:07');
});

test('the start got no answer: the screen says that the connection is slow, there and then only', () => {
  const slow = 'The connection is slow. Loore answers after Stop.';
  const { rerender } = show({ phase: null, view: null, alone: 'slow' });
  expect(state()).toBe('Recording0:07');
  expect(screen.getByRole('alert').textContent).toBe(slow);
  rerender(screenOf({ phase: 'starting', view: null }));
  expect(state()).toMatch(/^Starting/);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  rerender(screenOf({ phase: null, view: null, alone: 'refused' }));
  expect(screen.queryByText(slow)).not.toBeInTheDocument();
});

test('another app took the microphone from the recording: one button goes on with it', () => {
  show({ phase: null, view: null, alone: 'refused' }, {}, { isPaused: true });
  expect(state()).toMatch(/^Paused/);
  fireEvent.click(screen.getByRole('button', { name: 'Resume recording' }));
  expect(onResume).toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
});

test('what is wrong is said, and a blocked microphone can be asked for again', () => {
  const { rerender } = show({}, { state: 'reconnecting', words: 'I had' });
  expect(screen.getByRole('alert')).toHaveTextContent('The connection is gone for the moment.');
  rerender(screenOf({}, { state: 'no-microphone', blocked: 'The microphone is blocked.' }));
  expect(screen.getByRole('alert')).toHaveTextContent('The microphone is blocked.');
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(LIVE.askAgain).toHaveBeenCalled();
  rerender(screenOf({}, { note: "Loore couldn't answer." }));
  expect(screen.getByRole('alert')).toHaveTextContent("Loore couldn't answer.");
});
