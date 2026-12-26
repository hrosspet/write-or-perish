// Send pressed again after a lost answer (#1008), for an entry shared with
// a circle: the readers are chosen with the entry (POST /nodes/) or in a
// second step (PUT /nodes/<id>/audience, after a route that takes none).
// The server says with `audience_set` whether that step is still to come.
// docs/SEND-ONCE.md.
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({
    user: { id: 1, username: 'anna', default_ai_usage: 'chat', circles_enabled: true },
  }),
}));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockToast }),
}));
jest.mock('./StreamingMicButton', () => ({ __esModule: true, default: () => null }));
const mockGet = jest.fn();
const mockPost = jest.fn();
const mockPut = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: (...a) => mockPost(...a),
    put: (...a) => mockPut(...a),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));

import React, { createRef } from 'react';
import { cleanup, render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';

const CIRCLES = { circles: [
  { id: 1, name: 'Close friends', members: [{ username: 'ben' }], shared_count: 1 },
] };
const lost = () => Promise.reject(new Error('Network Error'));
const answers = (data) => () => Promise.resolve({
  data: { id: 41, user_node_id: 41, tip_id: 41, ...data } });
const keysKept = () => Object.keys(localStorage)
  .filter((name) => name.startsWith('loore_send_key'));

const readersKept = () => Object.keys(localStorage)
  .filter((name) => name.startsWith('loore_draft_readers'));

let draft;
let settings; // what the form saved with the draft (A.245)
let sent;
let toSend;
let readers;
beforeEach(() => {
  localStorage.clear();
  draft = null;
  settings = { privacy_level: null, ai_usage: null };
  sent = [];
  [mockGet, mockPost, mockPut, mockToast].forEach((m) => m.mockReset());
  readers = () => Promise.resolve({ data: { thread_path: null, audience: {
    circle_ids: [1], usernames: [], reads_only_thread: false } } });
  mockGet.mockImplementation((url) => {
    if (url === '/nodes/41/audience') return readers();
    if (url === '/nodes/40') {
      return Promise.resolve({ data: {
        id: 40, node_type: 'user', user: { id: 1, username: 'anna' }, user_id: 1,
        privacy_level: 'private', ai_usage: 'chat', audience: null,
      } });
    }
    if (url === '/circles') return Promise.resolve({ data: CIRCLES });
    if (draft && url.startsWith('/drafts/?')) {
      return Promise.resolve({ data: {
        id: 3, content: draft, updated_at: '2026-12-25T00:20:00', ...settings } });
    }
    return Promise.reject({ response: { status: 404 } });
  });
  mockPost.mockImplementation((url, body) => {
    if (url === '/circles/audience-preview') return Promise.resolve({ data: { readers: ['ben'] } });
    if (url === '/drafts/') {
      Object.keys(settings).forEach((name) => { if (name in body) settings[name] = body[name]; });
      return Promise.resolve({ data: { id: 3, updated_at: '2026-12-25T00:20:00' } });
    }
    if (!/^\/(nodes\/$|textmode\/)/.test(url)) return Promise.resolve({ data: {} });
    sent.push({ url, body });
    return toSend.shift()();
  });
  mockPut.mockResolvedValue({ data: { id: 41 } });
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => console.error.mockRestore());

const show = (props) => {
  const ref = createRef();
  const onSuccess = jest.fn();
  render(
    <MemoryRouter>
      <NodeForm ref={ref} parentId={null} onSuccess={onSuccess} {...props} />
    </MemoryRouter>,
  );
  return { ref, onSuccess };
};
const SENTENCE = '@ben can read this entry and reply to it. No other user can.';
// The form hears of the readers right after the sentence shows them.
const heard = () => act(async () => { await new Promise((done) => { setTimeout(done, 30); }); });
// The readers are checked first (audience-preview), so a press takes
// longer than the submit call.
const sending = (ref) => async () => {
  const before = sent.length;
  await act(async () => { ref.current.submit(); });
  await waitFor(() => expect(sent).toHaveLength(before + 1));
  await heard();
};
const open = async (props) => {
  const { ref, onSuccess } = show(props);
  if (props.parentId) await waitFor(() => expect(mockGet).toHaveBeenCalledWith('/nodes/40'));
  fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'A new entry.' } });
  fireEvent.click(await screen.findByRole('button', { name: 'Circles' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Close friends' }));
  await screen.findByText(SENTENCE);
  await heard();
  return { onSuccess, send: sending(ref) };
};

test('an entry saved and shared with its readers isn\'t shared again', async () => {
  toSend = [lost, answers({ audience_set: true })];
  const form = await open({ parentId: 40 });
  await form.send();
  await form.send();
  expect(sent).toHaveLength(2);
  expect(sent[1]).toEqual(sent[0]);
  expect(sent[0].body).toEqual(expect.objectContaining({
    circle_ids: [1], send_key: expect.any(String) }));
  expect(mockPut).not.toHaveBeenCalled();
  expect(form.onSuccess).toHaveBeenCalledTimes(1);
  expect(keysKept()).toEqual([]);
  // The readers are part of the press: nothing to look up or to say.
  expect(mockGet.mock.calls.flat()).not.toContain('/nodes/41/audience');
  expect(mockToast).not.toHaveBeenCalled();
});

describe('a route without readers (Text mode)', () => {
  const textMode = () => open({ allowAgenticPrompt: true });

  test('the second press shares the entry when the first could not', async () => {
    toSend = [lost, answers({ audience_set: false })];
    const form = await textMode();
    await form.send();
    expect(mockPut).not.toHaveBeenCalled();
    // The key stays until the entry is shared: a page closed in between
    // comes back with the draft and the key, and finds the entry.
    let during;
    mockPut.mockImplementation(() => {
      during = keysKept();
      return Promise.resolve({ data: { id: 41 } });
    });
    await form.send();
    expect(sent.map((s) => s.url)).toEqual(['/textmode/start', '/textmode/start']);
    expect(mockPut.mock.calls).toEqual([
      ['/nodes/41/audience', { circle_ids: [1], circle_usernames: [], if_unset: true }]]);
    expect(during).toHaveLength(1);
    expect(keysKept()).toEqual([]);
    expect(form.onSuccess).toHaveBeenCalledTimes(1);
  });

  const audience = (more, path = null) => () => Promise.resolve({ data: {
    thread_path: path, audience: more && {
      circle_ids: [1], usernames: [], reads_only_thread: false, ...more } } });
  test.each([
    ['shared as the form shows it', audience({}), false],
    ['shared with another circle', audience({ circle_ids: [2] }), true],
    ['shared with a person more', audience({ usernames: ['frank'] }), true],
    ['shared so that Loore reads only this thread', audience({ reads_only_thread: true }), true],
    ['shared with the discussion above it', audience({}, { count: 1, shared: true }), true],
    ['taken back since', audience(null), true],
    ['shared, nobody knows with whom', lost, true],
  ])('and leaves an entry alone that is %s', async (_, now, said) => {
    readers = now;
    toSend = [lost, answers({ audience_set: true })];
    const form = await textMode();
    await form.send();
    await form.send();
    expect(mockPut).not.toHaveBeenCalled();
    expect(form.onSuccess).toHaveBeenCalledTimes(1);
    expect(mockToast.mock.calls.map(([text]) => text)).toEqual(said ? [
      'The entry is saved and was shared before. Open it to see who can read it.'] : []);
  });

  test('no answer about sharing: it isn\'t said that nobody can read it', async () => {
    toSend = [answers({ audience_set: false })];
    mockPut.mockImplementation(lost);
    const form = await textMode();
    await form.send();
    expect(mockToast).toHaveBeenCalledTimes(1);
    expect(mockToast.mock.calls[0][0]).toBe(
      'The entry is saved. Loore got no answer about sharing it. Open the entry to see who can read it.');
  });

  test('a refused sharing says that no other user can read it', async () => {
    toSend = [answers({ audience_set: false })];
    mockPut.mockImplementation(() => Promise.reject(Object.assign(
      new Error('400'), { response: { status: 400, data: { error: 'Nobody is in this circle.' } } })));
    const form = await textMode();
    await form.send();
    expect(mockToast.mock.calls[0][0]).toBe(
      'The entry is saved and no other user can read it. Sharing it did not work: Nobody is in this circle.');
  });
});

// The form was closed (or the page) after a press without an answer, and
// opened again: the draft comes with its key and with its readers.
describe('a form opened again with the draft', () => {
  const again = async (props) => {
    cleanup();
    draft = 'A new entry.';
    const { ref, onSuccess } = show(props);
    await waitFor(() => expect(screen.getAllByRole('textbox')[0]).toHaveValue(draft));
    await heard();
    return { onSuccess, send: sending(ref) };
  };
  const chosen = () => screen.getByRole('button', { name: 'Circles' }).getAttribute('aria-pressed') === 'true'
    || !!screen.queryByRole('button', { name: 'Close friends' });

  test.each([
    ['a reply under one\'s own entry', { parentId: 40 }, true],
    ['Text mode', { allowAgenticPrompt: true }, false],
  ])('%s: Send is the same press', async (_, props, set) => {
    toSend = [lost, answers({ audience_set: set })];
    const first = await open(props);
    fireEvent.click(screen.getByLabelText(/Loore reads only this thread/));
    if (props.parentId) fireEvent.click(await screen.findByLabelText(/Share also the discussion/));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'train' } });
    await first.send();
    const second = await again(props);
    await screen.findByText(SENTENCE);
    await heard();
    await second.send();
    expect(sent[1]).toEqual(sent[0]);
    expect(sent[0].body.send_key).toEqual(expect.any(String));
    const step = { circle_ids: [1], circle_usernames: [], circle_reads_only_thread: true };
    expect(sent[1].body.ai_usage).toBe('train');
    if (set) expect(sent[1].body).toEqual(expect.objectContaining({ ...step, share_path: true }));
    expect(mockPut.mock.calls).toEqual(set ? [] : [
      ['/nodes/41/audience', { ...step, if_unset: true }]]);
    expect(second.onSuccess).toHaveBeenCalledTimes(1);
    expect(mockToast).not.toHaveBeenCalled();
    expect([...keysKept(), ...readersKept()]).toEqual([]);
  });

  test('the first form shares the entry meanwhile: the second one shares nothing', async () => {
    let arrives;
    toSend = [
      () => new Promise((resolve) => { arrives = () => resolve({ data: { user_node_id: 41, audience_set: false } }); }),
      answers({ audience_set: false })];
    const { send } = await open({ allowAgenticPrompt: true });
    await send();
    const second = await again({ allowAgenticPrompt: true });
    await screen.findByText(SENTENCE);
    await heard();
    // The entry is found by the second press before the first PUT is in.
    let shared;
    mockPut.mockReturnValueOnce(new Promise((resolve) => { shared = () => resolve({ data: { id: 41 } }); }));
    mockPut.mockResolvedValue({ data: { id: 41, already_set: true } });
    await act(async () => { arrives(); });
    await waitFor(() => expect(mockPut).toHaveBeenCalledTimes(1));
    await second.send();
    expect(sent[1]).toEqual(sent[0]);
    expect(mockPut).toHaveBeenCalledTimes(2);
    expect(mockPut.mock.calls[1]).toEqual(mockPut.mock.calls[0]);
    await act(async () => { shared(); });
    expect(mockToast).not.toHaveBeenCalled();
    expect(second.onSuccess).toHaveBeenCalledTimes(1);
  });

  test('taken back before the second form\'s request: it says to look', async () => {
    readers = () => Promise.resolve({ data: { thread_path: null, audience: null } });
    toSend = [answers({ audience_set: false })];
    mockPut.mockResolvedValue({ data: { id: 41, already_set: true } });
    const { send } = await open({ allowAgenticPrompt: true });
    await send();
    expect(mockToast.mock.calls.map(([text]) => text)).toEqual([
      'The entry is saved and was shared before. Open it to see who can read it.']);
  });

  test('names typed for this entry come back too', async () => {
    toSend = [lost];
    const { send } = await open({ parentId: 40 });
    fireEvent.change(screen.getByLabelText('Or name people for this entry only'), { target: { value: '@ben, ' } });
    await heard();
    await send();
    await again({ parentId: 40 });
    expect(screen.getByLabelText('Or name people for this entry only')).toHaveValue('@ben, ');
  });

  const keep = (user, circleIds) => localStorage.setItem('loore_draft_readers:new',
    JSON.stringify({ user, circleIds, namesText: '' }));

  test('a circle deleted since is no longer chosen', async () => {
    keep(1, [1, 9]);
    settings.privacy_level = 'circles';
    await again({});
    await waitFor(() => expect(JSON.parse(localStorage.getItem('loore_draft_readers:new')).circleIds).toEqual([1]));
  });

  // The server says the level (A.245): the people come only with Circles.
  test.each([
    ['without a draft', { level: 'circles' }, { noDraft: true }],
    ['a typed draft for which no level was chosen', { level: null }, {}],
    ['Only me, where the thread became stricter', { level: 'private' }, {}],
    ['a recording that was not for Circles', { level: null, session_id: 's' }, {}],
  ])('people aren\'t taken: %s', async (_, { level, ...more }, { noDraft, ...props }) => {
    keep(1, [1]);
    settings = { ...settings, ...more, privacy_level: level };
    if (noDraft) {
      show(props);
      await heard();
    } else {
      await again(props);
    }
    expect(chosen()).toBe(false);
    if (noDraft || level) expect(readersKept()).toEqual([]);
  });

  test.each([
    ['chosen on another device', null],
    ['kept by another account in this browser', 2],
  ])('Circles without its people (%s): Send asks for them', async (_, user) => {
    if (user) keep(user, [1]);
    settings.privacy_level = 'circles';
    mockPost.mockImplementation((url) => (url === '/circles/audience-preview'
      ? Promise.resolve({ data: { readers: [] } }) : Promise.reject(new Error(`sent to ${url}`))));
    toSend = [];
    cleanup();
    draft = 'A new entry.';
    const { ref, onSuccess } = show({});
    await waitFor(() => expect(screen.getAllByRole('textbox')[0]).toHaveValue(draft));
    await screen.findByRole('button', { name: 'Close friends' });
    expect(screen.queryByText(SENTENCE)).toBeNull();
    await act(async () => { ref.current.submit(); });
    expect(await screen.findByText(/^No other user could read this entry yet/)).toBeInTheDocument();
    expect(sent).toEqual([]);
    expect(onSuccess).not.toHaveBeenCalled();
  });

  test('a recording for Circles comes with its people', async () => {
    keep(1, [1]);
    settings = { ...settings, session_id: 's', privacy_level: 'circles' };
    await again({});
    await screen.findByText(SENTENCE);
  });

  // The place keeps the people of the text typed there before. A recording
  // made on the Voice page, broken off and recovered here, isn't for them.
  test('a recording recovered in the form is not shared with the people of the draft before it', async () => {
    keep(1, [1]);
    draft = 'Said for myself.';
    settings = { ...settings, session_id: 's', has_stored_chunks: true };
    const drafts = mockGet.getMockImplementation();
    mockGet.mockImplementation((url) => (url === '/drafts/streaming/s/status'
      ? Promise.resolve({ data: { streaming_status: 'completed', content: draft } }) : drafts(url)));
    const { ref } = show({});
    fireEvent.click(await screen.findByRole('button', { name: /Recover/ }));
    await waitFor(() => expect(screen.getAllByRole('textbox')[0]).toHaveValue(draft), { timeout: 6000 });
    await heard();
    expect(chosen()).toBe(false);
    await act(async () => { await ref.current.submit(); });
    await heard();
    expect(mockPost).toHaveBeenCalledWith('/drafts/streaming/s/save-as-node',
      expect.objectContaining({ privacy_level: 'private' }));
    expect(mockPut).not.toHaveBeenCalled();
  }, 15000);

  describe('a recording for Circles on offer', () => {
    // `now`: the recording's settings as the server names them with its text.
    const recover = async (left, now, props = {}) => {
      settings = { ...settings, ...left };
      const drafts = mockGet.getMockImplementation();
      mockGet.mockImplementation((url) => (url === '/drafts/streaming/s/status'
        ? Promise.resolve({ data: { streaming_status: 'completed', content: 'Said aloud.', recorded: now } })
        : drafts(url)));
      const { ref } = show(props);
      return { ref, press: async () => {
        fireEvent.click(await screen.findByRole('button', { name: /Recover/ }));
        await waitFor(() => expect(screen.getAllByRole('textbox')[0]).toHaveValue('Said aloud.'), { timeout: 6000 });
        await heard();
      } };
    };
    const forCircles = { privacy_level: 'circles', ai_usage: 'chat' };
    const left = { session_id: 's', has_stored_chunks: true, recorded: forCircles, privacy_level: 'circles' };

    // Whether "Close friends" is chosen, in every form that shows it.
    const people = async () => (await screen.findAllByRole('button', { name: 'Close friends' }))
      .map((button) => button.getAttribute('aria-pressed'));

    test('it comes with the people kept with it', async () => {
      keep(1, [1]);
      draft = 'Said';
      await (await recover(left, forCircles)).press();
      expect(await people()).toEqual(['true']);
      await screen.findByText(SENTENCE);
    }, 15000);

    // The entry above it changed meanwhile, or the form shows no selectors:
    // the server then says Private for it (draft_settings.recorded_for_form).
    const now = { ...forCircles, privacy_level: 'private' };
    test.each([
      ['since it was offered', left, {}],
      ['before', { ...left, privacy_level: null, recorded: now }, {}],
      ['before, in a form without selectors', { ...left, privacy_level: null, recorded: now },
        { hidePowerFeatures: true }],
    ])('it became Private %s: nobody is named, and Send saves it so', async (_, offered, props) => {
      keep(1, [1]);
      draft = 'Said';
      const { ref, press } = await recover(offered, now, props);
      await press();
      expect(screen.queryByRole('button', { name: 'Close friends' })).toBeNull();
      expect(screen.queryByText(SENTENCE)).toBeNull();
      await act(async () => { await ref.current.submit(); });
      await heard();
      expect(mockPost).toHaveBeenCalledWith('/drafts/streaming/s/save-as-node',
        expect.objectContaining({ privacy_level: 'private' }));
      expect(mockPut).not.toHaveBeenCalled();
    }, 15000);

    test('the people of a text that was discarded beside it are not its people', async () => {
      keep(1, [1]);
      draft = 'For my friends.';
      const { press } = await recover({ privacy_level: 'circles', interrupted: { id: 9, content: '', ...left } }, forCircles);
      await waitFor(() => expect(screen.getAllByRole('textbox')[0]).toHaveValue(draft));
      await screen.findByText(SENTENCE);
      fireEvent.click(screen.getByText('Discard draft'));
      await heard();
      await press();
      // Circles, with nobody chosen: Send asks for them.
      expect(await people()).toEqual(['false']);
    }, 15000);

    test('nor in a second form of the place that was open too', async () => {
      const boxes = () => screen.getAllByRole('textbox').filter((box) => box.tagName === 'TEXTAREA');
      keep(1, [1]);
      draft = 'Said';
      await recover(left, forCircles);
      show({});
      await waitFor(() => expect(screen.getAllByRole('button', { name: /Recover/ })).toHaveLength(2));
      fireEvent.change(boxes()[0], { target: { value: 'Something else.' } });
      fireEvent.change(boxes()[0], { target: { value: '' } });
      expect(readersKept()).toEqual([]);
      const offers = screen.getAllByRole('button', { name: /Recover/ });
      fireEvent.click(offers[offers.length - 1]);
      await waitFor(() => expect(boxes()[1]).toHaveValue('Said aloud.'), { timeout: 6000 });
      await heard();
      expect(await people()).toEqual(['false']);
    }, 15000);
  });

  test('"Discard draft" forgets the people too', async () => {
    await open({});
    fireEvent.click(screen.getByText('Discard draft'));
    await heard();
    expect(chosen()).toBe(false);
    expect([...keysKept(), ...readersKept()]).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Circles' }));
    await screen.findByRole('button', { name: 'Close friends' });
    await heard();
    expect(screen.queryByText(SENTENCE)).toBeNull();
  });

  test.each([
    ['the text is emptied', () => fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: '' } })],
    ['the person chooses Only me', () => fireEvent.click(screen.getByRole('button', { name: 'Only me' }))],
  ])('readers are forgotten when %s', async (_, how) => {
    await open({});
    expect(readersKept()).toEqual(['loore_draft_readers:new']);
    how();
    await heard();
    expect(readersKept()).toEqual([]);
  });
});
