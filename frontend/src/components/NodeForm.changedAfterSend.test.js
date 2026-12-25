// A text changed after Send (#1014, docs/DRAFTS.md), in the form itself: what
// the real pages in changedAfterSend.test.js don't show. Two forms at one
// place, the settings chosen for a draft, dictations, an uploaded file, and a
// draft that lies under another one.
import React from 'react';
import { render, screen, fireEvent, act, cleanup, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';
import { drafts, leftDraft, server, startServer } from '../draftServerHarness';

jest.mock('../api', () => ({
  __esModule: true, default: require('../draftServerHarness').api,
}));
let mockUser;
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
const mockToasts = { addToast: jest.fn() };
jest.mock('../contexts/ToastContext', () => ({ useToast: () => mockToasts }));
const mockMics = {};
jest.mock('./StreamingMicButton', () => ({
  __esModule: true,
  default: (props) => { mockMics.last = props; return null; },
}));

beforeEach(() => {
  jest.useFakeTimers();
  localStorage.clear();
  startServer();
  mockUser = {
    id: 1, username: 'ines', craft_mode: true,
    default_privacy_level: 'private', default_ai_usage: 'chat',
  };
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  console.error.mockRestore();
  jest.useRealTimers();
});

const settle = () => act(async () => { for (let i = 0; i < 5; i += 1) await Promise.resolve(); });
const pass = async (ms) => { await act(async () => { jest.advanceTimersByTime(ms); }); await settle(); };
// A form of a new entry, as one of several on the page.
const openForm = async (props) => {
  const went = { on: jest.fn(), meanwhile: jest.fn() };
  const { container, unmount } = render(
    <MemoryRouter>
      <NodeForm onSuccess={went.on} onSavedMeanwhile={went.meanwhile} {...props} />
    </MemoryRouter>,
  );
  await settle();
  const inside = within(container);
  return {
    ...went,
    container,
    mic: mockMics.last,
    close: unmount,
    inside,
    box: () => container.querySelector('form > textarea'),
    write: (value) => fireEvent.change(container.querySelector('form > textarea'), { target: { value } }),
    choose: (own, value) => fireEvent.change(
      inside.getAllByRole('combobox').find((select) => [...select.options].some((o) => o.value === own)),
      { target: { value } }),
    send: async () => { fireEvent.click(inside.getByRole('button', { name: 'Send' })); await settle(); },
    notice: () => inside.queryByText(/^What you sent is saved/),
  };
};
const arrives = async () => { server.waiting.shift().arrives(); await settle(); };
// The next deletion reaches the server only when it `ends()`.
const slowDeletion = () => {
  const { api } = jest.requireActual('../draftServerHarness');
  const now = api.delete;
  let through;
  const spy = jest.spyOn(api, 'delete').mockImplementation((url) =>
    new Promise((resolve) => { through = () => resolve(now(url)); }));
  return { ends: async () => { through(); await settle(); spy.mockRestore(); } };
};
const entries = () => server.entries.map(({ content, privacy_level, ai_usage }) =>
  [content, privacy_level, ai_usage]);

test('only a setting is changed after Send: the text stays with it, as another entry', async () => {
  const first = await openForm();
  first.write('Good morning.');
  await pass(1000);
  await first.send();
  first.close();
  const again = await openForm();
  again.choose('none', 'none');
  await settle();
  await arrives();
  expect(first.meanwhile).toHaveBeenCalledTimes(1);
  expect(first.on).not.toHaveBeenCalled();
  expect(again.box()).toHaveValue('Good morning.');
  expect(again.notice()).toBeInTheDocument();
  expect(server.drafts).toMatchObject([{ content: 'Good morning.', ai_usage: 'none' }]);
  await again.send();
  expect(entries()).toEqual([
    ['Good morning.', 'private', 'chat'], ['Good morning.', 'private', 'none']]);
});

test('the changed text keeps what was chosen for it, also at the next opening', async () => {
  const first = await openForm();
  first.write('Good morning.');
  first.choose('none', 'none');
  await settle();
  await first.send();
  first.write('Good morning. It snows.');
  await arrives();
  first.close();
  const again = await openForm();
  expect(again.box()).toHaveValue('Good morning. It snows.');
  await again.send();
  expect(entries()).toEqual([
    ['Good morning.', 'private', 'none'], ['Good morning. It snows.', 'private', 'none']]);
});

// Nothing of it comes back as a draft at the next opening.
test.each([
  ['a space is typed', async (form) => { form.write('Good morning. '); }],
  ['a setting is chosen and taken back', async (form) => {
    form.choose('none', 'none');
    await settle();
    form.choose('none', 'chat');
    await settle();
  }],
])('%s after Send: it is still the same text, and goes', async (_name, change) => {
  const form = await openForm();
  form.write('Good morning.');
  await pass(1000);
  await form.send();
  await change(form);
  await arrives();
  await pass(5000);
  expect(form.on).toHaveBeenCalledTimes(1);
  expect(form.notice()).toBeNull();
  expect(form.box()).toHaveValue('');
  form.close();
  await settle();
  expect(drafts()).toEqual([]);
});

test('a space typed after Send in a form that is closed then: nothing is left either', async () => {
  const form = await openForm();
  form.write('Good morning.');
  await pass(1000);
  await form.send();
  form.write('Good morning. ');
  form.close();
  await settle();
  expect(drafts()).toEqual(['Good morning. ']);
  await arrives();
  expect(drafts()).toEqual([]);
});

test('an edit that stays goes on from the settings just saved', async () => {
  const form = await openForm({
    editMode: true, nodeId: 7, initialContent: 'The entry.',
    initialPrivacyLevel: 'private', initialAiUsage: 'chat',
  });
  form.choose('public', 'public');
  form.write('The entry, longer.');
  await form.send();
  form.write('The entry, longer still.');
  await arrives();
  form.choose('none', 'none');
  await settle();
  await form.send();
  expect(server.edits).toMatchObject([
    { content: 'The entry, longer.', privacy_level: 'public', ai_usage: 'chat' },
    { content: 'The entry, longer still.', base_content: 'The entry, longer.',
      privacy_level: 'public', ai_usage: 'none' },
  ]);
});

test('two forms open side by side: each one stays with its own text', async () => {
  const [left, right] = [await openForm(), await openForm()];
  left.write('On the left.');
  right.write('On the right.');
  await pass(1000);
  expect(drafts().sort()).toEqual(['On the left.', 'On the right.']);
  await left.send();
  await arrives();
  expect(left.on).toHaveBeenCalledTimes(1);
  expect(left.notice()).toBeNull();
  expect(right.box()).toHaveValue('On the right.');
  expect(right.notice()).toBeNull();
  expect(drafts()).toEqual(['On the right.']);
});

test('the changed text is sent before the first answer: two entries, each answer to its form', async () => {
  const first = await openForm();
  first.write('Good morning.');
  await pass(1000);
  await first.send();
  first.close();
  const again = await openForm();
  again.write('Good morning. It snows.');
  await again.send();
  await arrives();
  // Its own Send waits still: nothing in it changes but the line.
  expect(again.box()).toHaveValue('Good morning. It snows.');
  const key = localStorage.getItem('loore_send_key:new');
  expect(key).toBe(server.entries[1].send_key);
  await arrives();
  expect(again.on).toHaveBeenCalledTimes(1);
  expect(entries().map(([content]) => content)).toEqual(
    ['Good morning.', 'Good morning. It snows.']);
  expect(localStorage.getItem('loore_send_key:new')).toBeNull();
  expect(drafts()).toEqual([]);
});

test('a form goes on in the draft it shows', async () => {
  leftDraft('Yesterday.');
  const form = await openForm();
  form.write('Yesterday. And today.');
  await pass(1000);
  expect(drafts()).toEqual(['Yesterday. And today.']);
});

test('the changed text is sent too and its answer is lost: pressed again, it is saved once', async () => {
  const first = await openForm();
  first.write('Good morning.');
  await pass(1000);
  await first.send();
  first.close();
  const again = await openForm();
  again.write('Good morning. It snows.');
  await again.send();
  await arrives();
  server.waiting.shift().fails();
  await settle();
  await again.send();
  await arrives();
  expect(again.on).toHaveBeenCalledTimes(1);
  expect(entries().map(([content]) => content)).toEqual(
    ['Good morning.', 'Good morning. It snows.']);
});

test('the deletion of what was sent takes long: the changed text is saved meanwhile', async () => {
  const form = await openForm();
  form.write('Good morning.');
  await pass(1000);
  const slow = slowDeletion();
  await form.send();
  form.write('Good morning. It snows.');
  await arrives();
  expect(drafts()).toEqual(['Good morning. It snows.']);
  await slow.ends();
  expect(drafts()).toEqual(['Good morning. It snows.']);
});

test('the next form asks for a draft after the deletion of what was sent', async () => {
  const form = await openForm();
  form.write('Good morning.');
  await pass(1000);
  const slow = slowDeletion();
  await form.send();
  await arrives();
  form.close();
  const next = await openForm();
  await slow.ends();
  expect(next.box()).toHaveValue('');
});

test('Send and "Discard draft" leave the draft that lies under the one shown', async () => {
  leftDraft('An older one.');
  leftDraft('The newest.');
  const form = await openForm();
  expect(form.box()).toHaveValue('The newest.');
  expect(form.inside.getByLabelText('Older draft')).toHaveValue('An older one.');
  expect(form.inside.getByText(/^An older draft from .*, not sent\. Copy what you need into the form\.$/))
    .toBeInTheDocument();
  await form.send();
  await arrives();
  expect(drafts()).toEqual(['An older one.']);
  form.close();

  leftDraft('Newer again.');
  const next = await openForm();
  fireEvent.click(next.inside.getByRole('button', { name: 'Discard draft' }));
  await settle();
  expect(drafts()).toEqual(['An older one.']);
  expect(next.inside.getByLabelText('Older draft')).toHaveValue('An older one.');
  // Discarded itself, it goes alone.
  next.write('Typed since.');
  await pass(1000);
  fireEvent.click(next.inside.getByRole('button', { name: 'Discard' }));
  await settle();
  expect(drafts()).toEqual(['Typed since.']);
  expect(next.inside.queryByLabelText('Older draft')).toBeNull();
});

const dictate = async (form, session, content) => {
  await act(async () => { form.mic.onRecordingStart(); });
  await act(async () => { mockMics.last.onSession(session); });
  leftDraft(content, { session_id: session, form: null });
  await act(async () => { mockMics.last.onComplete({ sessionId: session, content }); });
};
describe('a dictation', () => {
  test('more is typed after Send: it stays, as a typed draft', async () => {
    const form = await openForm();
    await dictate(form, 's1', 'Said aloud.');
    await pass(1000);
    expect(server.drafts).toMatchObject([{ content: 'Said aloud.', session_id: 's1' }]);
    const { form: form_key, revision } = server.drafts[0];
    await form.send();
    expect(server.entries).toMatchObject([{ form_key, revision }]);
    form.write('Said aloud. And typed.');
    await arrives();
    expect(form.box()).toHaveValue('Said aloud. And typed.');
    expect(server.drafts).toMatchObject([{ content: 'Said aloud. And typed.', session_id: null }]);
    // The sound is with the first entry: the second one is a plain one.
    await form.send();
    await arrives();
    expect(entries().map(([content]) => content)).toEqual(
      ['Said aloud.', 'Said aloud. And typed.']);
    expect(server.entries[1]).not.toHaveProperty('form_key');
    expect(drafts()).toEqual([]);
  });

  test('more is typed after Send, and the form is closed: it stays a draft', async () => {
    const form = await openForm();
    await dictate(form, 's1', 'Said aloud.');
    await pass(1000);
    await form.send();
    form.write('Said aloud. And typed.');
    form.close();
    await settle();
    await arrives();
    expect(server.drafts).toMatchObject([{ content: 'Said aloud. And typed.', session_id: null }]);
  });

  test('begun in the form opened again: the answer leaves it alone', async () => {
    const first = await openForm();
    first.write('Good morning.');
    await pass(1000);
    await first.send();
    first.close();
    const again = await openForm();
    await act(async () => { again.mic.onRecordingStart(); });
    await arrives();
    expect(first.on).not.toHaveBeenCalled();
    await act(async () => { mockMics.last.onTranscriptUpdate('Said'); });
    await act(async () => { mockMics.last.onSession('s2'); });
    leftDraft('Said aloud.', { session_id: 's2', form: null });
    await act(async () => { mockMics.last.onComplete({ sessionId: 's2', content: 'Said aloud.' }); });
    expect(again.box()).toHaveValue('Good morning.\n\nSaid aloud.');
    await pass(1000);
    expect(drafts()).toEqual(['Good morning.\n\nSaid aloud.']);
  });
});

describe('an audio file', () => {
  const file = () => new File(['sound'], 'walk.m4a', { type: 'audio/m4a' });
  const pick = async (form) => {
    fireEvent.change(document.querySelector('input[type=file]'), { target: { files: [file()] } });
    await settle();
    return form;
  };

  test('chosen beside a typed text: "Remove" brings the text back', async () => {
    const form = await openForm();
    form.write('Typed before.');
    await pick(form);
    expect(form.box()).toHaveValue('');
    fireEvent.click(form.inside.getByRole('button', { name: 'Remove' }));
    expect(form.box()).toHaveValue('Typed before.');
  });

  test('chosen in the form opened again after Send: the form stays with it', async () => {
    const first = await openForm();
    first.write('Good morning.');
    await pass(1000);
    await first.send();
    first.close();
    const again = await pick(await openForm());
    await arrives();
    expect(first.on).not.toHaveBeenCalled();
    expect(again.notice()).toBeInTheDocument();
    expect(again.inside.getByText(/walk\.m4a/)).toBeInTheDocument();
  });

  test('sent beside another form: what was typed and emptied there stays a draft', async () => {
    const other = await openForm();
    other.write('Typed there.');
    await pass(1000);
    other.write('');
    const form = await openForm();
    fireEvent.change(form.container.querySelector('input[type=file]'), { target: { files: [file()] } });
    await form.send();
    await arrives();
    await pass(2000);
    expect(form.on).toHaveBeenCalledTimes(1);
    expect(drafts()).toEqual(['Typed there.']);
  });

  test('sent: the text typed before it stays a draft', async () => {
    const form = await openForm();
    form.write('Typed before.');
    await pick(form);
    await form.send();
    await arrives();
    await pass(2000);
    expect(form.on).toHaveBeenCalledTimes(1);
    expect(drafts()).toEqual(['Typed before.']);
  });

  test('sent: the text dictated before it stays a draft, with its sound', async () => {
    const form = await openForm();
    await dictate(form, 's1', 'Said aloud.');
    await pass(1000);
    await pick(form);
    await form.send();
    expect(server.entries).toMatchObject([{ audio_file: expect.any(File) }]);
    await arrives();
    await pass(2000);
    expect(form.on).toHaveBeenCalledTimes(1);
    expect(server.drafts).toMatchObject([{ content: 'Said aloud.', session_id: 's1' }]);
  });
});
