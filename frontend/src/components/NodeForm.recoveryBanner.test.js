// #389: a recording left behind in the box's draft location is offered in
// the voice page's banner; nothing is restored or deleted until the user
// chooses. A.247: the same for one that another tab or device holds, and
// what the form says when it doesn't get the recording.
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { id: 1, username: 'u', preferred_model: 'x' } }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn() }),
}));
jest.mock('./StreamingMicButton', () => ({ __esModule: true, default: () => null }));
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

import React from 'react';
import { render, screen, waitFor, fireEvent, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';
import { RECORDING_DEVICE_KEY } from '../utils/recordingDevice';
import { AUDIO_ARRIVED } from '../utils/unsentAudio';

const byThisPage = { params: { device_key: RECORDING_DEVICE_KEY } };
const draftResponse = {
  id: 7,
  content: '',
  session_id: 'sess-1',
  has_stored_chunks: true,
  updated_at: '2026-10-01T10:00:00',
};

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockDelete.mockReset();
  mockPost.mockResolvedValue({ data: { updated_at: '2026-10-01T10:00:00' } });
  mockDelete.mockResolvedValue({ data: {} });
  mockGet.mockImplementation((url) => {
    if (url.startsWith('/drafts/streaming/')) {
      return Promise.resolve({
        data: { streaming_status: 'completed', content: 'recovered words' },
      });
    }
    if (url.startsWith('/drafts/')) return Promise.resolve({ data: draftResponse });
    return Promise.resolve({ data: {} });
  });
});

const renderForm = () => render(<MemoryRouter><NodeForm /></MemoryRouter>);

test('asks before recovering and touches nothing until a choice', async () => {
  renderForm();
  expect(await screen.findByText('Unfinished Voice recording')).toBeTruthy();
  expect(screen.getByText('Recover')).toBeTruthy();
  expect(screen.getByText('Discard')).toBeTruthy();
  expect(mockPost).not.toHaveBeenCalled();
  expect(mockDelete).not.toHaveBeenCalled();
});

test('Recover transcribes the recording into the box', async () => {
  renderForm();
  fireEvent.click(await screen.findByText('Recover'));
  await waitFor(() => expect(mockPost).toHaveBeenCalledWith(
    '/drafts/streaming/sess-1/transcribe-remaining'));
  await waitFor(() => expect(screen.getByRole('textbox').value).toBe('recovered words'),
    { timeout: 5000 });
  expect(screen.queryByText('Unfinished Voice recording')).toBeNull();
  expect(mockDelete).not.toHaveBeenCalled();
});

// The place's draft: each answer in turn, the last one from then on. null:
// there is none. *elsewhere*: the recording another device holds here.
const answerDrafts = (answers, { elsewhere, status } = {}) => {
  const left = [...answers];
  mockGet.mockImplementation((url) => {
    if (url.startsWith('/drafts/streaming/')) {
      return Promise.resolve({
        data: status || { streaming_status: 'completed', content: 'recovered words' },
      });
    }
    if (!url.startsWith('/drafts/')) return Promise.resolve({ data: {} });
    const found = left.length > 1 ? left.shift() : left[0];
    const named = elsewhere ? { live_elsewhere: elsewhere } : {};
    return found
      ? Promise.resolve({ data: { ...found, ...named } })
      : Promise.reject({ response: { status: 404, data: { error: 'No draft found', ...named } } });
  });
};
const refuse = (status, data) => () => Promise.reject({ response: { status, data } });
const box = () => screen.getByRole('textbox');

test('Discard deletes the session through the discard path only', async () => {
  answerDrafts([draftResponse, null]);
  renderForm();
  fireEvent.click(await screen.findByText('Discard'));
  await waitFor(() => expect(mockDelete).toHaveBeenCalledWith(
    '/drafts/streaming/sess-1/discard', byThisPage));
  expect(mockDelete).toHaveBeenCalledTimes(1);
  expect(mockPost).not.toHaveBeenCalled();
  await waitFor(() => expect(screen.queryByText('Unfinished Voice recording')).toBeNull());
  expect(screen.getByRole('textbox').value).toBe('');
});

const renderWithSubmit = (onSubmitOverride) =>
  render(<MemoryRouter><NodeForm onSubmitOverride={onSubmitOverride} /></MemoryRouter>);

test('the banner buttons do not submit the form', async () => {
  const onSubmitOverride = jest.fn();
  renderWithSubmit(onSubmitOverride);
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'half-written thought' } });
  fireEvent.click(await screen.findByText('Discard'));
  await waitFor(() => expect(mockDelete).toHaveBeenCalled());
  expect(onSubmitOverride).not.toHaveBeenCalled();
  expect(screen.queryByText(/Content is required/)).toBeNull();
});

test('Recover keeps text typed while the banner was showing', async () => {
  const onSubmitOverride = jest.fn();
  renderWithSubmit(onSubmitOverride);
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'my typed paragraph' } });
  fireEvent.click(await screen.findByText('Recover'));
  await waitFor(() => expect(screen.getByRole('textbox').value)
    .toBe('my typed paragraph\n\nrecovered words'), { timeout: 5000 });
  expect(onSubmitOverride).not.toHaveBeenCalled();
});

test('Discard shows the typed draft the recording was hiding', async () => {
  let draftCalls = 0;
  mockGet.mockImplementation((url) => {
    if (url.startsWith('/drafts/')) {
      draftCalls += 1;
      return Promise.resolve({
        data: draftCalls === 1
          ? draftResponse
          : { id: 3, content: 'older typed words', updated_at: '2026-10-01T09:00:00' },
      });
    }
    return Promise.resolve({ data: {} });
  });
  renderForm();
  fireEvent.click(await screen.findByText('Discard'));
  await waitFor(() => expect(screen.getByRole('textbox').value).toBe('older typed words'));
});

// #1027: a text and a recording that nobody ended, at the same place.
const TYPED = { id: 3, content: 'typed words', version: '3-a', updated_at: '2026-10-01T09:00:00' };
const { id: _id, content: _content, ...INTERRUPTED } = draftResponse;

test.each([
  ['before', { ...draftResponse, older_draft: TYPED }],
  ['after', { ...TYPED, interrupted: { ...INTERRUPTED, chunk_count: 2 } }],
])('a text typed %s the recording is in the box, and Recover adds to it', async (_when, found) => {
  answerDrafts([found, null]);
  mockPost.mockImplementation((url) => Promise.resolve({
    data: url === '/drafts/' ? { id: 7, version: '7-b', updated_at: '2026-10-01T10:00:00' } : {},
  }));
  renderForm();
  expect(await screen.findByText('Unfinished Voice recording')).toBeTruthy();
  expect(box().value).toBe('typed words');
  expect(screen.queryByTestId('older-draft')).toBeNull();
  fireEvent.click(screen.getByText('Recover'));
  await waitFor(() => expect(box().value).toBe('typed words\n\nrecovered words'));
  // Saved at once, in the recording's draft; the typed one goes with it.
  await waitFor(() => expect(mockPost).toHaveBeenLastCalledWith('/drafts/',
    expect.objectContaining({
      content: 'typed words\n\nrecovered words', session_id: 'sess-1', continues: '3-a',
    })));
});

test('typed words stay when the recording beside them is discarded', async () => {
  answerDrafts([{ ...draftResponse, older_draft: TYPED }, TYPED]);
  renderForm();
  fireEvent.click(await screen.findByText('Discard'));
  await waitFor(() => expect(screen.queryByText('Unfinished Voice recording')).toBeNull());
  await waitFor(() => expect(mockGet.mock.calls.filter(([url]) => url.startsWith('/drafts/?')))
    .toHaveLength(2));
  expect(box().value).toBe('typed words');
  expect(screen.queryByTestId('older-draft')).toBeNull();
});

test('a dictation that was finished before is sent first, with its audio', async () => {
  answerDrafts([{ ...draftResponse, older_draft: { ...TYPED, session_id: 'sess-0' } }]);
  const onSubmitOverride = jest.fn().mockResolvedValue({ id: 3 });
  render(<MemoryRouter>
    <NodeForm onSubmitOverride={onSubmitOverride} onSuccess={jest.fn()} />
  </MemoryRouter>);
  await waitFor(() => expect(box().value).toBe('typed words'));
  // An entry has the audio of one recording: the other one is offered after.
  expect(screen.queryByText('Unfinished Voice recording')).toBeNull();
  fireEvent.click(screen.getByText('Send'));
  await waitFor(() => expect(onSubmitOverride).toHaveBeenCalledWith(
    expect.objectContaining({ content: 'typed words', streaming_session_id: 'sess-0' })));
  expect(await screen.findByText('Unfinished Voice recording')).toBeTruthy();
  expect(box().value).toBe('');
});

test('after Recover the next recording is offered once this one is out of the box', async () => {
  answerDrafts([draftResponse, { ...draftResponse, session_id: 'sess-2', label: 'Reflect' }]);
  renderForm();
  fireEvent.click(await screen.findByText('Recover'));
  await waitFor(() => expect(box().value).toBe('recovered words'));
  expect(screen.queryByText('Unfinished Reflect recording')).toBeNull();
  fireEvent.click(screen.getByText('Discard draft'));
  expect(await screen.findByText('Unfinished Reflect recording')).toBeTruthy();
});

test('until its text is in, what was typed is not saved as the recording\'s', async () => {
  answerDrafts([{ ...draftResponse, older_draft: TYPED }], {
    status: { streaming_status: 'recording', content: 'half of it' },
  });
  mockPost.mockResolvedValue({ data: { id: 3, updated_at: '2026-10-01T10:00:00' } });
  renderForm();
  fireEvent.change(await screen.findByDisplayValue('typed words'),
    { target: { value: 'typed words, and more' } });
  fireEvent.click(screen.getByText('Recover'));
  await waitFor(() => expect(mockPost).toHaveBeenCalledWith('/drafts/', expect.anything()),
    { timeout: 3000 });
  const [, body] = mockPost.mock.calls.find(([url]) => url === '/drafts/');
  expect(body).toMatchObject({ content: 'typed words, and more', continues: '3-a' });
  expect(body).not.toHaveProperty('session_id');
});

test('the box is read-only while the recovered audio is transcribing', async () => {
  renderForm();
  fireEvent.click(await screen.findByText('Recover'));
  expect(await screen.findByText('Transcribing recovered audio...')).toBeTruthy();
  expect(screen.getByRole('textbox').readOnly).toBe(true);
  await waitFor(() => expect(screen.getByRole('textbox').readOnly).toBe(false),
    { timeout: 5000 });
});

test('a Discard that is refused says why, and the recording stays on offer', async () => {
  mockDelete.mockImplementation(refuse(409, {
    error: 'This recording is still in progress in another tab or on another device.',
    code: 'session_live',
  }));
  renderForm();
  fireEvent.click(await screen.findByText('Discard'));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'This recording is still in progress in another tab or on another device.');
  expect(screen.getByText('Unfinished Voice recording')).toBeTruthy();
});

test('after Discard the next recording is offered', async () => {
  answerDrafts([draftResponse, { ...draftResponse, session_id: 'sess-2', label: 'Reflect' }]);
  renderForm();
  fireEvent.click(await screen.findByText('Discard'));
  expect(await screen.findByText('Unfinished Reflect recording')).toBeTruthy();
});

const ELSEWHERE = { id: 8, session_id: 'sess-8', label: 'Voice', chunk_count: 3 };
const ELSEWHERE_TITLE = 'You have a recording open in another tab or on another device.';

test('a dictation whose last audio has just reached Loore is offered', async () => {
  answerDrafts([null]);
  renderForm();
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'typed' } });
  answerDrafts([draftResponse]);
  await act(async () => { window.dispatchEvent(new Event(AUDIO_ARRIVED)); });
  expect(await screen.findByText('Unfinished Voice recording')).toBeInTheDocument();
  expect(box().value).toBe('typed');

  // While its text comes into the box, nothing else is looked for.
  let begin;
  mockPost.mockImplementationOnce(() => new Promise((resolve) => { begin = () => resolve({ data: {} }); }));
  fireEvent.click(screen.getByText('Recover'));
  await waitFor(() => expect(begin).toBeDefined());
  const looks = () => mockGet.mock.calls.filter(([url]) => url.startsWith('/drafts/?')).length;
  const before = looks();
  await act(async () => { window.dispatchEvent(new Event(AUDIO_ARRIVED)); });
  expect(looks()).toBe(before);
  begin();
  await waitFor(() => expect(box().value).toBe('typed\n\nrecovered words'), { timeout: 5000 });
});

test('a recording that another device holds can be left there', async () => {
  answerDrafts([null], { elsewhere: ELSEWHERE });
  renderForm();
  expect(await screen.findByText(ELSEWHERE_TITLE)).toBeTruthy();
  expect(screen.getByText('Continue it here, and it stops there. '
    + 'The recording is turned into text in this box.')).toBeTruthy();
  expect(screen.queryByText('Discard')).toBeNull();
  const asked = mockGet.mock.calls.map(([url]) => url).filter((url) => url.startsWith('/drafts/?'));
  expect(asked).toEqual([expect.stringMatching(
    new RegExp(`^/drafts/[?]form_key=[^&]+&device_key=${RECORDING_DEVICE_KEY}$`))]);
  fireEvent.click(screen.getByText('Leave it there'));
  expect(screen.queryByText(ELSEWHERE_TITLE)).toBeNull();
  expect(mockPost).not.toHaveBeenCalled();
  expect(mockDelete).not.toHaveBeenCalled();
});

test('"Continue here" takes it from there and turns it into text', async () => {
  answerDrafts([null], { elsewhere: ELSEWHERE });
  renderForm();
  fireEvent.click(await screen.findByText('Continue here'));
  await waitFor(() => expect(box().value).toBe('recovered words'));
  expect(mockPost.mock.calls.slice(0, 3)).toEqual([
    ['/drafts/streaming/sess-8/claim', { device_key: RECORDING_DEVICE_KEY, take_over: true }],
    [`/drafts/streaming/sess-8/release?device_key=${RECORDING_DEVICE_KEY}`],
    ['/drafts/streaming/sess-8/transcribe-remaining'],
  ]);
});

test('one that was left behind is offered first, then the one held elsewhere', async () => {
  answerDrafts([draftResponse, null], { elsewhere: ELSEWHERE });
  renderForm();
  expect(await screen.findByText('Unfinished Voice recording')).toBeTruthy();
  expect(screen.queryByText(ELSEWHERE_TITLE)).toBeNull();
  fireEvent.click(screen.getByText('Discard'));
  expect(await screen.findByText(ELSEWHERE_TITLE)).toBeTruthy();
});

test('typed text comes back when somebody goes on recording elsewhere', async () => {
  answerDrafts([draftResponse, null], { status: { live: true, content: 'half of it' } });
  renderForm();
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'typed' } });
  fireEvent.click(await screen.findByText('Recover'));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'This recording is still in progress in another tab or on another device.');
  expect(box().value).toBe('typed');
  expect(box().readOnly).toBe(false);
  expect(screen.queryByText('Unfinished Voice recording')).toBeNull();
});

test('a Recover that fails can be tried again', async () => {
  mockPost.mockImplementationOnce(refuse(500, { error: 'boom' }));
  renderForm();
  fireEvent.click(await screen.findByText('Recover'));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    "The recording couldn't be turned into text. Please try again.");
  fireEvent.click(screen.getByText('Recover'));
  await waitFor(() => expect(box().value).toBe('recovered words'));
  expect(screen.queryByRole('alert')).toBeNull();
});

test('nothing is sent or discarded while the text is still coming', async () => {
  answerDrafts([draftResponse], {
    status: { streaming_status: 'recording', content: 'half of it' },
  });
  const onSubmitOverride = jest.fn();
  renderWithSubmit(onSubmitOverride);
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'typed' } });
  fireEvent.click(await screen.findByText('Recover'));
  await waitFor(() => expect(box().value).toBe('typed\n\nhalf of it'));
  expect(screen.getByText('Send')).toBeDisabled();
  expect(screen.getByText('Discard draft')).toBeDisabled();
  fireEvent.keyDown(box(), { key: 'Enter', ctrlKey: true });
  expect(onSubmitOverride).not.toHaveBeenCalled();
});

const FINISHED = {
  ...draftResponse, content: 'words of a recording', has_stored_chunks: false,
  recovered: true, note: 'This part of a recording reached Loore after it had ended.',
};

test('the text of a finished recording is sent with its audio', async () => {
  answerDrafts([FINISHED]);
  const onSubmitOverride = jest.fn().mockResolvedValue({ id: 3 });
  render(<MemoryRouter>
    <NodeForm onSubmitOverride={onSubmitOverride} onSuccess={jest.fn()} />
  </MemoryRouter>);
  expect(await screen.findByText(FINISHED.note)).toBeTruthy();
  expect(box().value).toBe('words of a recording');
  expect(screen.queryByText('Recover')).toBeNull();
  fireEvent.click(screen.getByText('Send'));
  await waitFor(() => expect(onSubmitOverride).toHaveBeenCalledWith(
    expect.objectContaining({ streaming_session_id: 'sess-1' })));
  await waitFor(() => expect(screen.queryByText(FINISHED.note)).toBeNull());
});

test('"Discard draft" lets go of the recording: what is typed next is typed text', async () => {
  answerDrafts([FINISHED]);
  const onSubmitOverride = jest.fn().mockResolvedValue({ id: 3 });
  render(<MemoryRouter>
    <NodeForm onSubmitOverride={onSubmitOverride} onSuccess={jest.fn()} />
  </MemoryRouter>);
  fireEvent.click(await screen.findByText('Discard draft'));
  expect(screen.queryByText(FINISHED.note)).toBeNull();
  fireEvent.change(box(), { target: { value: 'typed' } });
  fireEvent.click(screen.getByText('Send'));
  await waitFor(() => expect(onSubmitOverride).toHaveBeenCalledWith(
    expect.objectContaining({ content: 'typed', streaming_session_id: undefined })));
});

test('sent or discarded in another tab meanwhile: the next Send saves it as typed', async () => {
  answerDrafts([FINISHED]);
  const onSubmitOverride = jest.fn()
    .mockImplementationOnce(refuse(409, { code: 'recording_closed', error: 'It is an entry.' }))
    .mockResolvedValue({ id: 3 });
  render(<MemoryRouter>
    <NodeForm onSubmitOverride={onSubmitOverride} onSuccess={jest.fn()} />
  </MemoryRouter>);
  await screen.findByText(FINISHED.note);
  fireEvent.click(screen.getByText('Send'));
  expect(await screen.findByText('It is an entry.')).toBeTruthy();
  expect(screen.queryByText(FINISHED.note)).toBeNull();
  fireEvent.click(screen.getByText('Send'));
  await waitFor(() => expect(onSubmitOverride).toHaveBeenLastCalledWith(
    expect.objectContaining({ streaming_session_id: undefined })));
});

test('a file chosen after a recording is sent, not the recording again', async () => {
  answerDrafts([FINISHED]);
  mockPost.mockImplementation((url) => Promise.resolve(
    { data: url === '/nodes/' ? { id: 9 } : {} }));
  const { container } = renderForm();
  await screen.findByText(FINISHED.note);
  fireEvent.change(container.querySelector('input[type=file]'), {
    target: { files: [new File(['x'], 'talk.mp3', { type: 'audio/mpeg' })] },
  });
  fireEvent.click(screen.getByText('Send'));
  await waitFor(() => expect(mockPost).toHaveBeenCalledWith(
    '/nodes/', expect.any(FormData), expect.anything()));
  expect(mockPost).toHaveBeenCalledTimes(1);
});

test('a recording without words says so; its audio goes with what is written', async () => {
  answerDrafts([draftResponse], { status: { streaming_status: 'completed', content: '' } });
  const onSubmitOverride = jest.fn().mockResolvedValue({ id: 3 });
  render(<MemoryRouter>
    <NodeForm onSubmitOverride={onSubmitOverride} onSuccess={jest.fn()} />
  </MemoryRouter>);
  fireEvent.click(await screen.findByText('Recover'));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    "Loore didn't hear any words in this recording. "
    + 'Its audio is saved with what you write and send here.');
  fireEvent.change(box(), { target: { value: 'birds in the garden' } });
  fireEvent.click(screen.getByText('Send'));
  await waitFor(() => expect(onSubmitOverride).toHaveBeenCalledWith(
    expect.objectContaining({ streaming_session_id: 'sess-1' })));
});

test('and can be discarded at once', async () => {
  // Asked again, the server names it still: nothing was written yet.
  answerDrafts([draftResponse], { status: { streaming_status: 'completed', content: '' } });
  renderForm();
  fireEvent.click(await screen.findByText('Recover'));
  await screen.findByRole('alert');
  fireEvent.click(screen.getByText('Discard draft'));
  await waitFor(() => expect(mockDelete).toHaveBeenCalledWith(
    expect.stringContaining('session_id=sess-1')));
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.queryByText('Recover')).toBeNull();
});
