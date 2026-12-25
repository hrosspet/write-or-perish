// The place has a draft that the form hasn't: its question got no answer, or
// gets it after something was typed (docs/DRAFTS.md). Nothing typed goes over
// that draft, and both are there in the end.
import React from 'react';
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';
import { FIRST_RETRY_MS, LONGEST_RETRY_MS } from '../hooks/useDraft';
import { LONGEST_WAIT_MS } from '../utils/openForms';
import { drafts, leftDraft, refuse, server, startServer } from '../draftServerHarness';

jest.mock('../api', () => ({
  __esModule: true, default: require('../draftServerHarness').api,
}));
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: {
    id: 1, username: 'ines', default_privacy_level: 'private', default_ai_usage: 'chat',
  } }),
}));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));
const mockMics = {};
jest.mock('./StreamingMicButton', () => ({
  __esModule: true,
  default: (props) => { mockMics.last = props; return null; },
}));

beforeEach(() => {
  jest.useFakeTimers();
  localStorage.clear();
  startServer();
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  console.error.mockRestore();
  jest.useRealTimers();
});

const settle = () => act(async () => { for (let i = 0; i < 5; i += 1) await Promise.resolve(); });
const pass = async (ms) => { await act(async () => { jest.advanceTimersByTime(ms); }); await settle(); };
const openForm = async (props) => {
  render(<MemoryRouter><NodeForm onSuccess={jest.fn()} {...props} /></MemoryRouter>);
  await settle();
};
const box = () => document.querySelector('form > textarea');
const write = (value) => fireEvent.change(box(), { target: { value } });
const older = () => document.querySelector('[data-testid=older-draft] textarea');
const notice = () => screen.queryByText(/^Loore couldn't check for an earlier draft here/);
const press = async (name) => { fireEvent.click(screen.getByRole('button', { name })); await settle(); };
const unreachable = () => Promise.reject(new Error('Network Error'));
// The question for the draft is answered when the returned function is called.
const slowOpening = () => {
  let answers;
  server.onOpening = (now) => new Promise((resolve) => { answers = () => resolve(now()); });
  return async () => { await act(async () => { answers(); }); await settle(); };
};

const PLACES = [
  ['a new entry', 'new', {}, ''],
  ['a reply', 'reply 7', { parentId: 7 }, ''],
  ['an edit', 'edit 7', { editMode: true, nodeId: 7, initialContent: 'The entry.' }, 'The entry.'],
];

describe.each(PLACES)('%s', (_name, place, props, start) => {
  test('no answer: it says so, asks again, and shows the draft in the empty form', async () => {
    leftDraft('Yesterday.', { place });
    let asked = 0;
    server.onOpening = () => { asked += 1; return unreachable(); };
    await openForm(props);
    expect(notice()).toHaveTextContent('Loore couldn\'t check for an earlier draft here. '
      + 'It tries again by itself, and you can write meanwhile.');
    expect(box()).toHaveValue(start);
    // Twice as long after each time, at most every thirty seconds.
    for (const wait of [FIRST_RETRY_MS, 6000, 12000, 24000, LONGEST_RETRY_MS, LONGEST_RETRY_MS]) {
      const before = asked;
      await pass(wait - 1);
      expect(asked).toBe(before);
      await pass(1);
      expect(asked).toBe(before + 1);
    }
    server.onOpening = (now) => now();
    await pass(LONGEST_RETRY_MS);
    expect(notice()).toBeNull();
    expect(box()).toHaveValue('Yesterday.');
    expect(drafts(place)).toEqual(['Yesterday.']);
  });

  test('what is typed meanwhile is a draft of its own, and both are there in the end', async () => {
    leftDraft('Yesterday.', { place });
    server.onOpening = unreachable;
    await openForm(props);
    write('Today.');
    await pass(1000);
    expect(drafts(place)).toEqual(['Today.', 'Yesterday.']);
    server.onOpening = (now) => now();
    await pass(FIRST_RETRY_MS);
    expect(notice()).toBeNull();
    expect(box()).toHaveValue('Today.');
    expect(document.querySelector('[data-testid=older-draft] textarea')).toHaveValue('Yesterday.');
    write('Today. More.');
    await pass(1000);
    expect(drafts(place)).toEqual(['Today. More.', 'Yesterday.']);
  });
});

test('typed before the draft is in: the draft is offered below, not put over it', async () => {
  leftDraft('Yesterday.');
  const draftIsIn = slowOpening();
  await openForm();
  write('Today.');
  await draftIsIn();
  expect(box()).toHaveValue('Today.');
  expect(older()).toHaveValue('Yesterday.');
});

test('Record pressed before the draft is in: the draft is offered, and the dictation is one of its own', async () => {
  leftDraft('Yesterday.');
  const draftIsIn = slowOpening();
  await openForm();
  await act(async () => { mockMics.last.onRecordingStart(); });
  await draftIsIn();
  expect(box()).toHaveValue('');
  expect(older()).toHaveValue('Yesterday.');
  await act(async () => { mockMics.last.onSession('s1'); });
  leftDraft('Said aloud.', { session_id: 's1', form: null });
  await act(async () => { mockMics.last.onComplete({ sessionId: 's1', content: 'Said aloud.' }); });
  expect(box()).toHaveValue('Said aloud.');
  await pass(1000);
  expect(drafts()).toEqual(['Said aloud.', 'Yesterday.']);
  await press('Send');
  expect(server.entries.map(({ content }) => content)).toEqual(['Said aloud.']);
  expect(drafts()).toEqual(['Yesterday.']);
});

test('Save pressed before the draft is in: the draft is not the text that was saved', async () => {
  leftDraft('Yesterday.', { place: 'edit 7' });
  const draftIsIn = slowOpening();
  const onSuccess = jest.fn();
  await openForm({ editMode: true, nodeId: 7, initialContent: 'The entry.', onSuccess });
  await press('Send');
  await draftIsIn();
  expect(box()).toHaveValue('The entry.');
  expect(older()).toHaveValue('Yesterday.');
  await act(async () => { server.waiting.shift().arrives(); });
  await settle();
  expect(server.edits.map(({ content }) => content)).toEqual(['The entry.']);
  expect(onSuccess).toHaveBeenCalled();
  expect(drafts('edit 7')).toEqual(['Yesterday.']);
});

test('a file chosen before the draft is in, and removed: what is typed then is a draft of its own', async () => {
  leftDraft('Yesterday.');
  const draftIsIn = slowOpening();
  await openForm();
  fireEvent.change(document.querySelector('input[type=file]'),
    { target: { files: [new File(['sound'], 'a.mp3', { type: 'audio/mpeg' })] } });
  await draftIsIn();
  expect(older()).toHaveValue('Yesterday.');
  fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
  expect(box()).toHaveValue('');
  write('Today.');
  await pass(1000);
  expect(drafts()).toEqual(['Today.', 'Yesterday.']);
});

test('back online, it asks at once; no draft there: the line goes', async () => {
  server.onOpening = unreachable;
  await openForm();
  expect(notice()).toBeInTheDocument();
  server.onOpening = (now) => now();
  await act(async () => { window.dispatchEvent(new Event('online')); });
  await settle();
  expect(notice()).toBeNull();
  expect(box()).toHaveValue('');
});

test('back online while it is asking: when that fails it asks again at once', async () => {
  leftDraft('Yesterday.');
  let fails;
  server.onOpening = () => new Promise((_, reject) => { fails = () => reject(new Error('Network Error')); });
  await openForm();
  await act(async () => { window.dispatchEvent(new Event('online')); });
  server.onOpening = (now) => now();
  await act(async () => { fails(); });
  await settle();
  await pass(0);
  expect(notice()).toBeNull();
  expect(box()).toHaveValue('Yesterday.');
});

test('a server that cannot answer now is asked again', async () => {
  leftDraft('Yesterday.');
  server.onOpening = () => refuse(503);
  await openForm();
  expect(notice()).toBeInTheDocument();
  server.onOpening = (now) => now();
  await pass(FIRST_RETRY_MS);
  expect(notice()).toBeNull();
  expect(box()).toHaveValue('Yesterday.');
});

test('a recording left behind is offered in its banner, the draft under it below the form', async () => {
  const under = leftDraft('Typed before.');
  server.onOpening = () => Promise.resolve({ data: {
    id: 90, content: '', version: '90-', updated_at: '2026-12-25T01:00:00Z',
    session_id: 's9', has_stored_chunks: true,
    older_draft: { ...under, version: '1-', updated_at: '2026-12-25T01:00:00Z' },
  } });
  await openForm();
  expect(screen.getByRole('button', { name: 'Recover' })).toBeInTheDocument();
  expect(box()).toHaveValue('');
  expect(older()).toHaveValue('Typed before.');
});

test.each(['', 'Today.'])('a recording without a text yet keeps no draft back that lies under it, "%s" typed', async (typed) => {
  const under = leftDraft('Typed before.');
  server.onOpening = () => Promise.resolve({ data: {
    id: 90, content: '', version: '90-', updated_at: '2026-12-25T01:00:00Z',
    session_id: 's9', has_stored_chunks: false,
    older_draft: { ...under, version: '1-', updated_at: '2026-12-25T01:00:00Z' },
  } });
  render(<MemoryRouter><NodeForm onSuccess={jest.fn()} /></MemoryRouter>);
  if (typed) write(typed);
  await settle();
  expect(box()).toHaveValue(typed);
  expect(older()).toHaveValue('Typed before.');
});

test('a refusal is no reason to ask again', async () => {
  let asked = 0;
  server.onOpening = () => { asked += 1; return refuse(403); };
  await openForm();
  expect(notice()).toBeNull();
  await pass(10 * LONGEST_RETRY_MS);
  expect(asked).toBe(1);
});

test('a form closed stops asking', async () => {
  let asked = 0;
  server.onOpening = () => { asked += 1; return unreachable(); };
  await openForm();
  cleanup();
  await pass(10 * LONGEST_RETRY_MS);
  expect(asked).toBe(1);
});

test('the last letters of a closed form are in before the next form asks', async () => {
  await openForm();
  write('The last let');
  await pass(1000);
  write('The last letters.');
  cleanup();
  await openForm();
  await settle();
  expect(box()).toHaveValue('The last letters.');
  expect(drafts()).toEqual(['The last letters.']);
});

test('it waits five seconds at most before it asks', async () => {
  await openForm();
  write('The last letters.');
  const { api } = jest.requireActual('../draftServerHarness');
  const save = jest.spyOn(api, 'post').mockReturnValue(new Promise(() => {}));
  cleanup();
  leftDraft('Yesterday.');
  await openForm();
  expect(box()).toHaveValue('The last letters.');
  await pass(LONGEST_WAIT_MS - 1);
  expect(older()).toBeNull();
  await pass(1);
  expect(older()).toHaveValue('Yesterday.');
  save.mockRestore();
});
