// A.247: what a form gets of a recording that it takes over, and what it
// says when it doesn't get it.
const mockGet = jest.fn();
const mockPost = jest.fn();
const mockDelete = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: (...a) => mockPost(...a),
    delete: (...a) => mockDelete(...a),
  },
}));

import { discardRecording, draftAndRecording, recordingText } from './leftRecording';

const refusal = (status, data) => () => Promise.reject({ response: { status, data } });
const offline = () => Promise.reject(new Error('Network Error'));
const recording = { session_id: 's1' };
const seen = (status) => Promise.resolve({ data: { streaming_status: 'recording', ...status } });

let begun;
let texts;
let gone;
const take = (what = recording) => recordingText(what, {
  onStart: () => { begun += 1; }, onText: (text) => texts.push(text), isOver: () => gone,
});
// The time until the form looks again, and what it does then.
const nextLook = async () => {
  for (let i = 0; i < 10; i += 1) await Promise.resolve();
  jest.advanceTimersByTime(3000);
  for (let i = 0; i < 10; i += 1) await Promise.resolve();
};
// Lets time pass until *promise* is settled; how many minutes that took.
const minutesUntil = async (promise) => {
  let settled = false;
  promise.finally(() => { settled = true; });
  const start = Date.now();
  while (!settled) await nextLook();
  return (Date.now() - start) / 60000;
};

beforeEach(() => {
  jest.useFakeTimers();
  [mockGet, mockPost, mockDelete].forEach((mock) => mock.mockReset());
  mockPost.mockResolvedValue({ data: {} });
  begun = 0;
  texts = [];
  gone = false;
});
afterEach(() => jest.useRealTimers());

test('the text comes as it is made, then whole', async () => {
  mockGet.mockReturnValueOnce(seen({ content: '' }))
    .mockReturnValueOnce(seen({ content: 'one' }))
    .mockImplementationOnce(offline)
    .mockReturnValueOnce(seen({ content: 'one two', streaming_status: 'completed' }));
  const taken = take();
  await minutesUntil(taken);
  expect(await taken).toEqual({ text: 'one two', problem: null });
  expect(begun).toBe(1);
  expect(texts).toEqual(['one']);
});

test('a long recording is waited for as long as more of its text comes', async () => {
  let looks = 0;
  mockGet.mockImplementation(() => {
    looks += 1;
    // A batch every four minutes, eight of them; then nothing any more.
    return seen({ completed_chunks: 20 * Math.min(8, Math.floor(looks / 80)) });
  });
  const taken = take();
  const minutes = await minutesUntil(taken);
  expect(minutes).toBeGreaterThan(36);
  expect(minutes).toBeLessThan(38);
  expect(await taken).toEqual({
    text: null, stays: true,
    problem: "The text of this recording isn't ready yet. Please try again in a few minutes.",
  });
});

test('nobody asks any more once the form is gone', async () => {
  mockGet.mockReturnValue(seen({ content: 'one' }));
  const taken = take();
  await nextLook();
  gone = true;
  await minutesUntil(taken);
  const asked = mockGet.mock.calls.length;
  for (let i = 0; i < 20; i += 1) await nextLook();
  expect(mockGet).toHaveBeenCalledTimes(asked);
  expect((await taken).text).toBeNull();
});

const GOES_ON = 'This recording is still in progress in another tab or on another device.';
const ENDED = 'This recording was ended in another tab or on another device.';
const FAILED = "The recording couldn't be turned into text. Please try again.";

test.each([
  [409, { code: 'session_live', error: 'x' }, GOES_ON, false],
  [409, { code: 'recording_held', error: 'x' },
    'Open Voice to continue or discard this recording.', false],
  [400, { code: 'session_not_active', error: 'x' }, ENDED, false],
  [404, { error: 'Streaming session not found' }, ENDED, false],
  [503, { code: 'session_busy', error: 'Please try again in a moment.' },
    'Please try again in a moment.', true],
  [500, { error: 'Internal Server Error' }, FAILED, true],
])('a refusal with %i %j', async (status, data, problem, stays) => {
  mockPost.mockImplementation(refusal(status, data));
  expect(await take({ ...recording, live_elsewhere: true })).toEqual({
    text: null, problem, stays,
  });
  expect(mockPost).toHaveBeenCalledTimes(1);
  expect(begun).toBe(0);
  expect(mockGet).not.toHaveBeenCalled();
});

test('without a connection it can be tried again', async () => {
  mockPost.mockImplementation(offline);
  expect(await take()).toEqual({ text: null, problem: FAILED, stays: true });
});

test('it was sent or discarded elsewhere while its text was made', async () => {
  mockGet.mockImplementation(refusal(404, { error: 'Streaming session not found' }));
  expect(await take()).toEqual({ text: null, problem: ENDED, stays: false });
});

test('a Discard: gone, gone already, refused, failed', async () => {
  mockDelete.mockResolvedValueOnce({ data: {} });
  expect(await discardRecording('s1')).toBeNull();
  mockDelete.mockImplementationOnce(refusal(404, { error: 'Streaming session not found' }));
  expect(await discardRecording('s1')).toBeNull();
  mockDelete.mockImplementationOnce(refusal(409, { code: 'session_live', error: GOES_ON }));
  expect(await discardRecording('s1')).toBe(GOES_ON);
  mockDelete.mockImplementationOnce(refusal(502, '<html>'));
  expect(await discardRecording('s1')).toBe(
    "The recording couldn't be discarded. Please try again.");
});

test('which text a form gets, and which recording it offers', () => {
  const left = { content: '', session_id: 's1', has_stored_chunks: true };
  const held = { session_id: 's2', chunk_count: 3 };
  expect(draftAndRecording({ ...left, live_elsewhere: held }))
    .toEqual({ draft: null, recording: left });
  // A text typed before the one left behind, and one typed after it (#1027).
  const typed = { content: 'typed' };
  const over = { ...left, older_draft: typed };
  expect(draftAndRecording(over)).toEqual({ draft: typed, recording: over });
  expect(draftAndRecording({ ...typed, interrupted: left, live_elsewhere: held }))
    .toEqual({ draft: typed, recording: left });
  expect(draftAndRecording({ ...typed, live_elsewhere: held }))
    .toEqual({ draft: typed, recording: { ...held, live_elsewhere: true } });
  const ended = { ...left, content: 'said', has_stored_chunks: false };
  expect(draftAndRecording(ended)).toEqual({ draft: ended, recording: null });
  // The body of a 404.
  expect(draftAndRecording({ error: 'No draft found', live_elsewhere: held }))
    .toEqual({ draft: null, recording: { ...held, live_elsewhere: true } });
  expect(draftAndRecording()).toEqual({ draft: null, recording: null });
});
