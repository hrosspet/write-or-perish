// The reflection's signals: only for an invited account, only in its
// reflection thread (known from the thread's root on the Text page, asked
// once on the Voice page), and only the kind: no text, ever.
const mockGet = jest.fn();
const mockPost = jest.fn();
jest.mock('../../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: (...a) => mockPost(...a),
  },
}));
let mockUser = null;
jest.mock('../../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser }),
}));

import React from 'react';
import { render, act } from '@testing-library/react';
import { isReflectionThread, useReflectionSignals } from './reflectionSignals';

let draft = null;
function Probe(props) {
  draft = useReflectionSignals(props);
  return null;
}

const INVITED = { id: 5, username: 'mara', cohort: { role: 'invited', code: 'C' } };

beforeEach(() => {
  mockGet.mockReset().mockResolvedValue({ data: { tracking: true } });
  mockPost.mockReset().mockResolvedValue({});
  mockUser = INVITED;
});

const posted = () => mockPost.mock.calls.map(([url, body]) => [url, body]);

test('not invited, or not the reflection: nothing is asked or sent', async () => {
  mockUser = { id: 6, username: 'ben', cohort: null };
  let view;
  await act(async () => { view = render(<Probe nodeId={44} phase="ready" heardCount={0} />); });
  await act(async () => { view.rerender(<Probe nodeId={44} phase="recording" heardCount={1} />); });
  draft();
  mockUser = INVITED;
  await act(async () => { view.rerender(<Probe nodeId={44} isReflection={false} phase="recording" heardCount={2} />); });
  draft();
  await act(async () => {});
  expect(mockGet).not.toHaveBeenCalled();
  expect(mockPost).not.toHaveBeenCalled();
});

test('Voice: asked once; a recording started and a reply heard to its end', async () => {
  let view;
  await act(async () => { view = render(<Probe nodeId="44" phase="playback" heardCount={0} />); });
  expect(mockGet).toHaveBeenCalledWith('/cohort/reflection/tracking', { params: { node: 44 } });
  await act(async () => { view.rerender(<Probe nodeId="44" phase="playback" heardCount={1} />); });
  await act(async () => { view.rerender(<Probe nodeId="44" phase="recording" heardCount={1} />); });
  await act(async () => { view.rerender(<Probe nodeId="44" phase="processing" heardCount={1} />); });
  expect(posted()).toEqual([
    ['/cohort/reflection/signals', { node_id: 44, kind: 'reply_heard' }],
    ['/cohort/reflection/signals', { node_id: 44, kind: 'recording_started' }],
  ]);
  expect(mockGet).toHaveBeenCalledTimes(1);
});

test('Voice: a recording started before the answer waits for it', async () => {
  let answer;
  mockGet.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
  let view;
  await act(async () => { view = render(<Probe nodeId={46} phase="ready" heardCount={0} />); });
  await act(async () => { view.rerender(<Probe nodeId={46} phase="recording" heardCount={0} />); });
  expect(mockPost).not.toHaveBeenCalled();
  await act(async () => { answer({ data: { tracking: true } }); });
  expect(posted()).toEqual([
    ['/cohort/reflection/signals', { node_id: 46, kind: 'recording_started' }],
  ]);
  // Not again on the next render.
  await act(async () => { view.rerender(<Probe nodeId={46} phase="recording" heardCount={0} />); });
  expect(mockPost).toHaveBeenCalledTimes(1);
});

test('Voice: what waited is dropped when the answer is another thread', async () => {
  let answer;
  mockGet.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
  let view;
  await act(async () => { view = render(<Probe nodeId={47} phase="ready" heardCount={0} />); });
  await act(async () => { view.rerender(<Probe nodeId={47} phase="recording" heardCount={0} />); });
  await act(async () => { answer({ data: { tracking: false } }); });
  expect(mockPost).not.toHaveBeenCalled();
});

test('Voice: the server says it is another thread, so nothing is sent', async () => {
  mockGet.mockResolvedValue({ data: { tracking: false } });
  let view;
  await act(async () => { view = render(<Probe nodeId={45} phase="ready" heardCount={0} />); });
  await act(async () => { view.rerender(<Probe nodeId={45} phase="recording" heardCount={1} />); });
  expect(mockPost).not.toHaveBeenCalled();
});

test('Text: the first input of a reply, once per node, from the thread\'s root', async () => {
  const node = { id: 50, ancestors: [{ id: 40, prompt_key: 'cohort_first_reflection' }, { id: 44 }] };
  expect(isReflectionThread(node)).toBe(true);
  expect(isReflectionThread({ id: 51, ancestors: [{ id: 1, prompt_key: 'textmode' }] })).toBe(false);
  expect(isReflectionThread(null)).toBe(false);
  let view;
  await act(async () => { view = render(<Probe nodeId={50} isReflection={isReflectionThread(node)} />); });
  draft();
  draft();
  await act(async () => { view.rerender(<Probe nodeId={52} isReflection />); });
  draft();
  await act(async () => {});
  expect(mockGet).not.toHaveBeenCalled();
  expect(posted()).toEqual([
    ['/cohort/reflection/signals', { node_id: 50, kind: 'draft_started' }],
    ['/cohort/reflection/signals', { node_id: 52, kind: 'draft_started' }],
  ]);
});

test('a failing request is never in the way', async () => {
  mockPost.mockImplementation(() => { throw new Error('offline'); });
  let view;
  await act(async () => { view = render(<Probe nodeId={50} isReflection />); });
  expect(() => draft()).not.toThrow();
  await act(async () => { view.rerender(<Probe nodeId={50} isReflection phase="recording" />); });
});
