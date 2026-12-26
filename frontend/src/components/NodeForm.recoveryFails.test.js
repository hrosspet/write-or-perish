// The text of a left recording doesn't come (docs/DRAFTS.md): the box and its
// settings are as they were, the recording is offered again, and what is typed
// is sent as an entry of its own. "Discard draft" beside a dictation: what was
// typed before it doesn't come back with its text.
import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';
import { startServer } from '../draftServerHarness';

jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: {
    id: 1, username: 'ines', craft_mode: true,
    default_privacy_level: 'private', default_ai_usage: 'chat',
  } }),
}));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));
const mockMics = {};
jest.mock('./StreamingMicButton', () => ({
  __esModule: true,
  default: (props) => { mockMics.last = props; return null; },
}));
const mockServer = {};
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (url) => (url.startsWith('/drafts/streaming/')
      ? mockServer.status() : mockServer.draft()),
    post: (url, body) => {
      mockServer.posted.push([url, body]);
      if (url.endsWith('/transcribe-remaining')) return mockServer.transcribe();
      if (url.endsWith('/settings')) return Promise.resolve({ data: {} });
      if (url === '/drafts/') {
        return Promise.resolve({ data: { id: 2, version: '2-b', updated_at: '2026-12-25T01:00:00Z' } });
      }
      return mockServer.entry();
    },
    delete: (url) => { mockServer.deleted.push(url); return Promise.resolve({ data: {} }); },
  },
}));

const state = (streaming_status, content = '', more = {}) =>
  () => Promise.resolve({ data: { streaming_status, content, ...more } });
const refuse = (status, data = {}) => () => Promise.reject({ response: { status, data } });
const unreachable = () => Promise.reject(new Error('Network Error'));

beforeEach(() => {
  jest.useFakeTimers();
  localStorage.clear();
  startServer();
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  Object.assign(mockServer, {
    posted: [],
    deleted: [],
    recorded: 'none',
    draft: () => Promise.resolve({ data: {
      id: 1, content: '', session_id: 's', has_stored_chunks: true, version: '1-a',
      privacy_level: null, ai_usage: mockServer.recorded, updated_at: '2026-12-24T10:00:00Z',
    } }),
    transcribe: () => Promise.resolve({ data: {} }),
    status: state('recording', 'Said'),
    entry: () => new Promise(() => {}), // its answer takes its time
  });
});
afterEach(() => {
  jest.restoreAllMocks();
  jest.useRealTimers();
});

const settle = () => act(async () => { for (let i = 0; i < 9; i += 1) await Promise.resolve(); });
const pass = async (ms) => { await act(async () => { jest.advanceTimersByTime(ms); }); await settle(); };
const box = () => document.querySelector('form > textarea');
const send = () => screen.getByRole('button', { name: 'Send' });
const openForm = async () => {
  const form = render(<MemoryRouter><NodeForm onSuccess={jest.fn()} /></MemoryRouter>);
  await settle();
  fireEvent.change(box(), { target: { value: 'Typed before.' } });
  await pass(1000);
  return form;
};
const recover = async () => {
  fireEvent.click(screen.getByText('Recover'));
  await settle();
};
// It is turned into text, and the first words are in.
const begun = async () => {
  await recover();
  await pass(3000);
  expect(box()).toHaveValue('Typed before.\n\nSaid');
  expect(send()).toBeDisabled();
};
const answers = async (status) => { mockServer.status = status; await pass(3000); };
// Presses Send; where the entry goes.
const sent = async () => {
  mockServer.posted = [];
  fireEvent.click(send());
  await settle();
  return mockServer.posted;
};
// With the form's own settings, and with the stricter one of the recording.
const typedAlone = expect.objectContaining(
  { content: 'Typed before.', privacy_level: 'private', ai_usage: 'chat' });
const withIts = (content) => expect.objectContaining(
  { content, privacy_level: 'private', ai_usage: 'none' });

const choose = async (aiUsage) => {
  fireEvent.change(screen.getAllByRole('combobox')
    .find(({ options }) => [...options].some(({ value }) => value === 'none')), { target: { value: aiUsage } });
  await settle();
};
const nothing = () => {};
const FAILURES = [
  ['the request for it fails', async (meanwhile = nothing) => {
    await meanwhile();
    mockServer.transcribe = refuse(500);
    await recover();
  }],
  ['what became of it is not known for minutes', async (meanwhile = nothing) => {
    await begun();
    await meanwhile();
    await answers(unreachable);
    expect(send()).toBeDisabled();
    await pass(5 * 60 * 1000);
  }],
  ['it takes too long', async (meanwhile = nothing) => {
    await begun();
    await meanwhile();
    await pass(5 * 60 * 1000);
  }],
];
describe.each(FAILURES)('%s', (_name, fails) => {
  test('the box is as it was, and what is typed there is an entry of its own', async () => {
    await openForm();
    await fails();
    expect(box()).toHaveValue('Typed before.');
    expect(screen.getByText('Recover')).toBeInTheDocument();
    expect(mockServer.posted.filter(([, body]) => body?.privacy_level)).toEqual([]);
    expect(await sent()).toEqual([['/nodes/', typedAlone]]);
    expect(mockServer.deleted).toEqual([]);
  });

  test('the recording can be recovered again, and is saved with its text', async () => {
    await openForm();
    await fails();
    mockServer.transcribe = () => Promise.resolve({ data: {} });
    await recover();
    await answers(state('completed', 'Said aloud.'));
    expect(box()).toHaveValue('Typed before.\n\nSaid aloud.');
    expect(await sent()).toEqual([['/drafts/streaming/s/save-as-node',
      withIts('Typed before.\n\nSaid aloud.')]]);
  });

  test('what was chosen meanwhile is for the text that is there', async () => {
    await openForm();
    await fails(() => choose('none'));
    expect(await sent()).toEqual([['/nodes/', expect.objectContaining(
      { content: 'Typed before.', privacy_level: 'private', ai_usage: 'none' })]]);
  });
});

test('discarded as soon as its text is in, before that is saved: the recording goes too', async () => {
  await openForm();
  await begun();
  await answers(state('completed', 'Said aloud.'));
  fireEvent.click(screen.getByText('Discard draft'));
  await settle();
  expect(mockServer.deleted).toEqual([expect.stringMatching(/&revision=2&shown=2-b&draft_id=2&session_id=s$/)]);
});

test('recovered while Send waits for its answer: the recording stays with its text', async () => {
  await openForm();
  let saved;
  mockServer.entry = () => new Promise((resolve) => { saved = resolve; });
  await sent();
  await recover();
  await answers(state('completed', 'Said aloud.'));
  await act(async () => { saved({ data: { id: 5 } }); });
  await settle();
  expect(mockServer.deleted).toEqual([expect.not.stringContaining('session_id')]);
  expect(box()).toHaveValue('Typed before.\n\nSaid aloud.');
});

test.each([
  ['at once', async () => {
    mockServer.transcribe = refuse(409, { code: 'session_live' });
    await recover();
  }],
  ['later', async () => { await begun(); await answers(state('recording', 'Said', { live: true })); }],
])('it goes on in another tab, seen %s: the box is as it was', async (_when, goesOn) => {
  await openForm();
  mockServer.draft = refuse(404); // the form asks once more
  await goesOn();
  expect(box()).toHaveValue('Typed before.');
  expect(screen.queryByText('Recover')).toBeNull();
  expect(await sent()).toEqual([['/nodes/', typedAlone]]);
});

test('its end failed, but it has a text: the entry gets that and its sound', async () => {
  await openForm();
  await begun();
  await answers(state('failed', 'Said aloud.'));
  expect(box()).toHaveValue('Typed before.\n\nSaid aloud.');
  expect(await sent()).toEqual([['/drafts/streaming/s/save-as-node',
    withIts('Typed before.\n\nSaid aloud.')]]);
});

test('the rest of the form waits for the text, Send also by the keyboard', async () => {
  await openForm();
  await begun();
  expect(box()).toHaveAttribute('readonly');
  expect(screen.getByText('Discard draft')).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
  expect(mockMics.last.disabled).toBe(true);
  mockServer.posted = [];
  fireEvent.click(send());
  fireEvent.keyDown(box(), { key: 'Enter', metaKey: true });
  await settle();
  expect(mockServer.posted).toEqual([]);
  await answers(state('completed', 'Said aloud.'));
  expect(screen.getByText('Discard draft')).toBeEnabled();
  await choose('chat');
  expect(mockMics.last.disabled).toBe(false);
  mockServer.posted = [];
  fireEvent.keyDown(box(), { key: 'Enter', metaKey: true });
  await settle();
  expect(mockServer.posted.map(([url]) => url)).toEqual(['/drafts/streaming/s/save-as-node']);
});

describe('the form is closed meanwhile: the recording stays at its place with its text', () => {
  test('while the text is made', async () => {
    const { unmount } = await openForm();
    await begun();
    mockServer.posted = [];
    unmount();
    await answers(state('completed', 'Said aloud.'));
    await pass(5000);
    expect(mockServer.posted).toEqual([]);
  });

  test('before that has begun: with what was chosen in the form', async () => {
    mockServer.recorded = 'chat';
    const { unmount } = await openForm();
    await choose('none');
    let begins;
    mockServer.transcribe = () => new Promise((resolve) => { begins = resolve; });
    mockServer.status = jest.fn(state('completed', 'Said aloud.'));
    await recover();
    unmount();
    mockServer.posted = [];
    begins({ data: {} });
    await settle();
    await pass(5000);
    expect(mockServer.status).not.toHaveBeenCalled();
    expect(mockServer.posted).toEqual([
      ['/drafts/streaming/s/settings', { ai_usage: 'none', only_stricter: ['ai_usage'] }]]);
  });
});

test.each([
  ['a text', ({ arrives }) => arrives({ data: { streaming_status: 'completed', content: 'Said aloud.' } })],
  ['an error', ({ fails }) => fails(new Error('Network Error'))],
])('%s that comes after it was given up changes nothing', async (_what, comes) => {
  await openForm();
  await recover();
  const late = {};
  await answers(() => new Promise((arrives, fails) => { Object.assign(late, { arrives, fails }); }));
  await pass(5 * 60 * 1000);
  await pass(3000);
  fireEvent.change(box(), { target: { value: 'Typed before. And on.' } });
  await act(async () => { comes(late); });
  await settle();
  expect(box()).toHaveValue('Typed before. And on.');
  expect(screen.getByText('Recover')).toBeInTheDocument();
});

test('"Discard draft" during a dictation: what was typed before it does not come back with its text', async () => {
  await openForm();
  act(() => { mockMics.last.onRecordingStart(); });
  act(() => { mockMics.last.onTranscriptUpdate('Said'); });
  expect(box()).toHaveValue('Typed before.\n\nSaid');
  fireEvent.click(screen.getByText('Discard draft'));
  await settle();
  expect(box()).toHaveValue('');
  act(() => { mockMics.last.onTranscriptUpdate('Said aloud'); });
  expect(box()).toHaveValue('Said aloud');
  act(() => { mockMics.last.onComplete({ content: 'Said aloud.', sessionId: 's' }); });
  expect(box()).toHaveValue('Said aloud.');
});
