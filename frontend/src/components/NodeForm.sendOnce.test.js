// Send pressed again after a lost answer (#1008): the form sends the same
// key with the same text, so the server answers with the entry it saved,
// and the form goes on as after a first answer. docs/SEND-ONCE.md.
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { id: 1, username: 'u', default_ai_usage: 'chat' } }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn() }),
}));
let mockMicProps;
jest.mock('./StreamingMicButton', () => ({
  __esModule: true,
  default: (props) => {
    mockMicProps = props;
    return null;
  },
}));
const mockApi = {
  get: jest.fn(), post: jest.fn(), put: jest.fn(), delete: jest.fn(),
};
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockApi.get(...a),
    post: (...a) => mockApi.post(...a),
    put: (...a) => mockApi.put(...a),
    delete: (...a) => mockApi.delete(...a),
  },
}));

import React, { createRef } from 'react';
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';
import { forgetSendKey } from '../utils/sendKey';

// What axios rejects with when the connection drops: no response.
const lost = () => Promise.reject(new Error('Network Error'));
const refused = (status, data) => Promise.reject(
  Object.assign(new Error(`Request failed with status code ${status}`),
    { response: { status, data } }));
const saved = { id: 30, user_node_id: 30, tip_id: 30 };

// The answers of the sending routes, in order; the last one repeats.
let answers;
let sent;
const isSend = (url) => /^\/(nodes\/$|textmode\/|drafts\/streaming\/.*\/save-as-node$)/.test(url);

beforeEach(() => {
  localStorage.clear();
  sent = [];
  answers = [];
  mockMicProps = null;
  Object.values(mockApi).forEach((m) => m.mockReset());
  mockApi.get.mockImplementation(() => refused(404, {}));
  mockApi.put.mockResolvedValue({ data: { node: { id: 9 } } });
  mockApi.delete.mockResolvedValue({ data: {} });
  mockApi.post.mockImplementation((url, body) => {
    if (!isSend(url)) return Promise.resolve({ data: {} });
    sent.push({ url, body });
    const answer = answers.length > 1 ? answers.shift() : answers[0];
    return answer();
  });
  jest.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  console.error.mockRestore();
});

const arrives = () => Promise.resolve({ data: saved });
const open = (props = {}) => {
  const ref = createRef();
  const onSuccess = jest.fn();
  render(
    <MemoryRouter>
      <NodeForm ref={ref} parentId={null} allowAgenticPrompt onSuccess={onSuccess} {...props} />
    </MemoryRouter>,
  );
  return {
    onSuccess,
    write: (value) => fireEvent.change(screen.getByRole('textbox'), { target: { value } }),
    dictate: (content) => act(() => { mockMicProps.onComplete({ content, sessionId: 'sess-1' }); }),
    send: () => act(async () => { await ref.current.submit(); }),
  };
};

describe.each([
  ['text mode', {}, '/textmode/start'],
  ['a reply', { parentId: 7 }, '/nodes/'],
])('%s', (_name, props, route) => {
  test('the second press repeats the first, and the form goes on', async () => {
    answers = [lost, arrives];
    const form = open(props);
    form.write('A thought.');
    await form.send();
    expect(form.onSuccess).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox')).toHaveValue('A thought.');

    await form.send();
    expect(sent).toHaveLength(2);
    expect(sent[0].url).toBe(route);
    expect(sent[0].body.send_key).toEqual(expect.any(String));
    expect(sent[1]).toEqual(sent[0]);
    expect(form.onSuccess).toHaveBeenCalledTimes(1);
    expect(form.onSuccess.mock.calls[0][0]).toEqual(expect.objectContaining({ id: 30 }));
    expect(screen.getByRole('textbox')).toHaveValue('');
  });

  test('after an answer the next entry has a new key, with the same words too', async () => {
    answers = [arrives];
    const form = open(props);
    form.write('Yes.');
    await form.send();
    form.write('Yes.');
    await form.send();
    expect(sent[1].body.send_key).not.toBe(sent[0].body.send_key);
  });
});

test('a server still saving says so, and the next press has the same key', async () => {
  const text = 'This entry is still being saved. Press Send again in a moment.';
  answers = [lost, () => refused(503, { error: text, code: 'still_saving' }), arrives];
  const form = open();
  form.write('A thought.');
  await form.send();
  await form.send();
  expect(screen.getByText(text)).toBeInTheDocument();
  await form.send();
  expect(new Set(sent.map((s) => s.body.send_key)).size).toBe(1);
  expect(form.onSuccess).toHaveBeenCalledTimes(1);
});

test('a draft discarded after a lost answer takes its key along', async () => {
  answers = [lost, arrives];
  mockApi.get.mockImplementation((url) => (url.startsWith('/drafts/')
    ? Promise.resolve({ data: {
      id: 3, content: 'A thought.', updated_at: '2026-12-24T06:00:00',
    } }) : refused(404, {})));
  let form;
  await act(async () => { form = open(); });
  await form.send();
  fireEvent.click(screen.getByText('Discard draft'));
  form.write('A thought.');
  await form.send();
  expect(sent[1].body.content).toBe('A thought.');
  expect(sent[1].body.send_key).not.toBe(sent[0].body.send_key);
});

test('the box emptied by hand after a lost answer: the same words are a new entry', async () => {
  answers = [lost, arrives];
  const form = open();
  form.write('Yes.');
  await form.send();
  form.write('');
  form.write('Yes.');
  await form.send();
  expect(sent[1].body.content).toBe('Yes.');
  expect(sent[1].body.send_key).not.toBe(sent[0].body.send_key);
});

test('text changed and changed back keeps the key', async () => {
  answers = [lost, arrives];
  const form = open();
  form.write('Yes.');
  await form.send();
  form.write('Y');
  form.write('Yes.');
  await form.send();
  expect(sent[1].body.send_key).toBe(sent[0].body.send_key);
});

describe('the form opened again after a lost answer', () => {
  const draftIs = (answer) => mockApi.get.mockImplementation((url) => (
    url.startsWith('/drafts/') ? answer() : refused(404, {})));
  const thereIs = (content) => () => Promise.resolve({
    data: { id: 3, content, updated_at: '2026-12-24T06:00:00' } });
  const none = () => refused(404, { error: 'No draft found' });
  const openLoaded = async (props) => {
    let form;
    await act(async () => { form = open(props); });
    return form;
  };
  // What a reload leaves: the browser's storage, nothing of the page.
  const reload = () => {
    cleanup();
    const left = Object.entries({ ...localStorage });
    [null, 7].forEach(forgetSendKey);
    left.forEach(([name, value]) => localStorage.setItem(name, value));
  };
  const closed = { 'the page reloaded': reload, 'the form closed': cleanup };
  const keys = () => sent.map((s) => s.body.send_key);

  describe.each(Object.keys(closed))('%s', (how) => {
    test.each([[null], [7]])('without a draft the same words are a new entry (under %s)', async (parentId) => {
      answers = [lost, arrives];
      const first = await openLoaded({ parentId });
      first.write('Good morning.');
      await first.send();
      closed[how]();
      const second = await openLoaded({ parentId });
      expect(localStorage.length).toBe(0);
      second.write('Good morning.');
      await second.send();
      expect(sent[1].body.content).toBe(sent[0].body.content);
      expect(keys()[1]).not.toBe(keys()[0]);
    });

    test('with the draft there it is the same press', async () => {
      answers = [lost, arrives];
      const first = await openLoaded();
      first.write('Good morning.');
      await first.send();
      closed[how]();
      draftIs(thereIs('Good morning.'));
      const second = await openLoaded();
      expect(screen.getByRole('textbox')).toHaveValue('Good morning.');
      await second.send();
      expect(sent[1]).toEqual(sent[0]);
    });

    test.each([
      ['no connection', lost],
      ['a server error', () => refused(502, {})],
    ])('a draft that can\'t be read keeps the key: %s', async (_name, answer) => {
      answers = [lost, arrives];
      const first = await openLoaded();
      first.write('Good morning.');
      await first.send();
      closed[how]();
      draftIs(answer);
      const second = await openLoaded();
      second.write('Good morning.');
      await second.send();
      expect(keys()[1]).toBe(keys()[0]);
    });
  });

  test('Send pressed before the answer about the draft: its key stays', async () => {
    answers = [lost, arrives];
    let say;
    draftIs(() => new Promise((_resolve, reject) => {
      say = () => reject({ response: { status: 404, data: {} } });
    }));
    const form = await openLoaded();
    form.write('Good morning.');
    await form.send();
    await act(async () => { say(); });
    expect(localStorage.length).toBe(1);
    await form.send();
    expect(keys()[1]).toBe(keys()[0]);
  });

  test.each(['opens and finds no draft', 'saves the same entry'])(
    'another form at the place %s: the first one keeps its key', async (what) => {
      answers = [lost, arrives];
      const first = createRef();
      const other = createRef();
      const forms = (both) => (
        <MemoryRouter>
          <NodeForm ref={first} parentId={null} allowAgenticPrompt onSuccess={jest.fn()} />
          {both && <NodeForm ref={other} parentId={null} allowAgenticPrompt onSuccess={jest.fn()} />}
        </MemoryRouter>
      );
      let view;
      await act(async () => { view = render(forms(false)); });
      fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Good morning.' } });
      await act(async () => { await first.current.submit(); });
      if (what === 'saves the same entry') draftIs(thereIs('Good morning.'));
      await act(async () => { view.rerender(forms(true)); });
      if (what === 'saves the same entry') await act(async () => { await other.current.submit(); });
      await act(async () => { await first.current.submit(); });
      expect(new Set(keys()).size).toBe(1);
      expect(sent).toHaveLength(what === 'saves the same entry' ? 3 : 2);
    });
});

describe('a recorded entry', () => {
  test('is asked for again by its recording, key and place', async () => {
    answers = [lost, arrives];
    const form = open({ parentId: 7 });
    form.dictate('Said aloud.');
    await form.send();
    await form.send();
    expect(sent[0].url).toBe('/drafts/streaming/sess-1/save-as-node');
    expect(sent[0].body).toEqual(expect.objectContaining({
      content: 'Said aloud.', parent_id: 7, send_key: expect.any(String),
    }));
    expect(sent[1]).toEqual(sent[0]);
    expect(form.onSuccess).toHaveBeenCalledTimes(1);
  });

  test('changed after a lost answer, it is saved as text on the press after', async () => {
    const text = 'This recording is already saved as an entry, as it was when you first '
      + 'pressed Send. Press Send again to save this version as a new entry.';
    answers = [lost, () => refused(409, { error: text, code: 'recording_closed' }), arrives];
    const form = open();
    form.dictate('Said aloud.');
    await form.send();
    form.write('Said aloud, and more.');
    await form.send();
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.getByRole('textbox')).toHaveValue('Said aloud, and more.');
    await form.send();
    expect(sent[2].url).toBe('/textmode/start');
    expect(sent[2].body.content).toBe('Said aloud, and more.');
    expect(form.onSuccess).toHaveBeenCalledTimes(1);
  });
});

test('an uploaded file goes with a key, the same one again', async () => {
  answers = [lost, arrives];
  const form = open();
  const file = new File(['voice'], 'walk.m4a', { type: 'audio/mp4' });
  fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [file] } });
  await form.send();
  await form.send();
  const keys = sent.map((s) => s.body.get('send_key'));
  expect(keys[0]).toEqual(expect.any(String));
  expect(keys[1]).toBe(keys[0]);
});

test('a page that sends itself gets the key', async () => {
  const override = jest.fn().mockRejectedValueOnce(new Error('Network Error'))
    .mockResolvedValue(saved);
  const form = open({ onSubmitOverride: override });
  form.write('A thought.');
  await form.send();
  await form.send();
  const [first, second] = override.mock.calls.map(([body]) => body.send_key);
  expect(first).toEqual(expect.any(String));
  expect(second).toBe(first);
});

test('a saved edit has no key: the server compares its text', async () => {
  const form = open({ editMode: true, nodeId: 9, initialContent: 'As it was.' });
  form.write('As it is.');
  await form.send();
  expect(mockApi.put.mock.calls[0][1]).not.toHaveProperty('send_key');
  expect(localStorage.length).toBe(0);
});
