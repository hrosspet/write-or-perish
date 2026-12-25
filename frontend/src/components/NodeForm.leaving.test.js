// What was typed last stays when the form closes or the page is left
// (docs/DRAFTS.md): it is saved, and without a connection it is kept in the
// page's memory. The next form at the place goes on with it, and it is saved
// when the connection is back.
import React from 'react';
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';
import { api, drafts, leftDraft, refuse, server, startServer } from '../draftServerHarness';

jest.mock('../api', () => ({
  __esModule: true, default: require('../draftServerHarness').api,
}));
const mockSignedIn = { id: 1 };
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: {
    id: mockSignedIn.id, username: 'ines', craft_mode: true,
    default_privacy_level: 'private', default_ai_usage: 'chat',
  } }),
}));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));
const mockMics = {};
jest.mock('./StreamingMicButton', () => ({
  __esModule: true,
  default: (props) => { mockMics.last = props; return null; },
}));

// What went out in requests that outlive the page, and whether the browser
// takes one.
let outlived;
let takes;
beforeEach(() => {
  jest.useFakeTimers();
  localStorage.clear();
  startServer();
  mockSignedIn.id = 1;
  outlived = [];
  takes = true;
  jest.spyOn(global, 'Blob').mockImplementation((parts, { type }) => ({ body: parts.join(''), type }));
  navigator.sendBeacon = jest.fn((url, { body, type }) => {
    if (takes) outlived.push({ url, type, ...JSON.parse(body) });
    return takes;
  });
  jest.spyOn(navigator, 'onLine', 'get').mockReturnValue(true);
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  delete navigator.sendBeacon;
  jest.restoreAllMocks();
  jest.useRealTimers();
});

const settle = () => act(async () => { for (let i = 0; i < 9; i += 1) await Promise.resolve(); });
const pass = async (ms) => { await act(async () => { jest.advanceTimersByTime(ms); }); await settle(); };
const openForm = async (props) => {
  const { unmount } = render(<MemoryRouter><NodeForm onSuccess={jest.fn()} {...props} /></MemoryRouter>);
  await settle();
  return { close: async () => { unmount(); await settle(); } };
};
const box = () => document.querySelector('form > textarea');
const write = (value) => fireEvent.change(box(), { target: { value } });
const aiUsage = () => screen.getAllByRole('combobox')
  .find((select) => [...select.options].some((option) => option.value === 'none'));
const older = () => document.querySelector('[data-testid=older-draft] textarea');
const unreachable = () => Promise.reject(new Error('Network Error'));
const connection = (works) => {
  server.onOpening = works ? (now) => now() : unreachable;
  server.onSaving = works ? (now) => now() : unreachable;
};
const backOnline = async () => {
  connection(true);
  window.dispatchEvent(new Event('online'));
  await settle();
};
// Closing the tab: does the browser ask?
const asks = () => {
  const leaving = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(leaving);
  return leaving.defaultPrevented;
};

const PLACES = [
  ['a new entry', 'new', {}, ''],
  ['a reply', 'reply 7', { parentId: 7 }, ''],
  ['an edit', 'edit 7', {
    editMode: true, nodeId: 7, initialContent: 'The entry.',
    initialPrivacyLevel: 'private', initialAiUsage: 'chat',
  }, 'The entry.'],
];

describe.each(PLACES)('%s', (_name, place, props, start) => {
  test('closed right after the last letter: it is saved', async () => {
    const form = await openForm(props);
    write('Today.');
    await form.close();
    expect(drafts(place)).toEqual(['Today.']);
  });

  test('closed without a connection: the next form has the text and what was chosen for it', async () => {
    const form = await openForm(props);
    connection(false);
    write('Today.');
    fireEvent.change(aiUsage(), { target: { value: 'none' } });
    await pass(1000);
    await form.close();
    await openForm(props);
    expect(box()).toHaveValue('Today.');
    expect(aiUsage()).toHaveValue('none');
    write('Today. More.');
    await backOnline();
    await pass(3000);
    expect(server.drafts).toMatchObject([
      { place, content: 'Today. More.', ai_usage: 'none' }]);
    expect(box()).toHaveValue('Today. More.');
    expect(older()).toBeNull();
  });

  test('closed and not opened again: it is saved when the connection is back', async () => {
    const form = await openForm(props);
    connection(false);
    write('Today.');
    await form.close();
    await pass(60000);
    expect(drafts(place)).toEqual([]);
    await backOnline();
    expect(drafts(place)).toEqual(['Today.']);
    await openForm(props);
    expect(box()).toHaveValue('Today.');
  });

  test('without a word from the browser it is tried again every three seconds', async () => {
    const form = await openForm(props);
    connection(false);
    write('Today.');
    await form.close();
    connection(true);
    await pass(3000);
    expect(drafts(place)).toEqual(['Today.']);
    server.onSaving = jest.fn();
    await pass(60000);
    expect(server.onSaving).not.toHaveBeenCalled();
  });

  test('under the draft it went on with lies another one: that is offered', async () => {
    leftDraft('Long ago.', { place });
    leftDraft('Yesterday.', { place });
    const form = await openForm(props);
    connection(false);
    write('Yesterday. Today.');
    await form.close();
    connection(true);
    server.onSaving = unreachable;
    await openForm(props);
    expect(box()).toHaveValue('Yesterday. Today.');
    expect(older()).toHaveValue('Long ago.');
  });

  test('the draft it went on with is not offered below it, one from elsewhere is', async () => {
    leftDraft('Yesterday.', { place });
    let form = await openForm(props);
    expect(box()).toHaveValue('Yesterday.');
    connection(false);
    write('Yesterday. Today.');
    await form.close();
    connection(true);
    server.onSaving = unreachable;
    form = await openForm(props);
    expect(box()).toHaveValue('Yesterday. Today.');
    expect(older()).toBeNull();
    await form.close();

    leftDraft('On the phone.', { place });
    await openForm(props);
    expect(box()).toHaveValue('Yesterday. Today.');
    expect(older()).toHaveValue('On the phone.');
    server.onSaving = (now) => now();
    await pass(3000);
    expect(drafts(place).sort()).toEqual(['On the phone.', 'Yesterday. Today.']);
  });

  test('taken over and discarded: nothing of it is saved later', async () => {
    const form = await openForm(props);
    connection(false);
    write('Today.');
    await form.close();
    await openForm(props);
    fireEvent.click(screen.getByText('Discard draft'));
    await settle();
    expect(box()).toHaveValue(start);
    expect(asks()).toBe(false);
    connection(true);
    await pass(60000);
    expect(server.drafts).toEqual([]);
  });

  test('the page is left right after the last letter: it goes out in a request that outlives it', async () => {
    await openForm(props);
    write('Today.');
    await pass(1000);
    server.onSaving = () => new Promise(() => {});
    write('Today. More.');
    fireEvent.change(aiUsage(), { target: { value: 'none' } });
    window.dispatchEvent(new Event('pagehide'));
    expect(outlived).toHaveLength(1);
    expect(outlived[0]).toMatchObject({
      url: '/api/drafts/', type: 'application/json',
      content: 'Today. More.', ai_usage: 'none', continues: expect.any(String),
      node_id: props.nodeId || null, parent_id: props.parentId || null,
      ...(props.editMode && { base_content: 'The entry.' }),
    });
    expect(outlived[0].form_key).toBe(server.drafts[0].form);
    expect(outlived[0].revision).toBeGreaterThan(server.drafts[0].revision);
  });
});

test('what is chosen in the form that goes on with it counts', async () => {
  const form = await openForm();
  connection(false);
  write('Today.');
  fireEvent.change(aiUsage(), { target: { value: 'none' } });
  await form.close();
  await openForm();
  fireEvent.change(aiUsage(), { target: { value: 'train' } });
  await backOnline();
  await pass(3000);
  expect(server.drafts).toMatchObject([{ content: 'Today.', ai_usage: 'train' }]);
});

test('two forms at one place: each has its text, and the one closed last is gone on with', async () => {
  const first = await openForm();
  connection(false);
  write('In the first form.');
  const second = await openForm();
  const boxes = document.querySelectorAll('form > textarea');
  expect([...boxes].map((one) => one.value)).toEqual(['In the first form.', '']);
  fireEvent.change(boxes[1], { target: { value: 'In the second form.' } });
  await second.close();
  await first.close();
  await openForm();
  expect(box()).toHaveValue('In the first form.');
  await backOnline();
  expect(drafts().sort()).toEqual(['In the first form.', 'In the second form.']);
  cleanup();
  await openForm();
  await settle();
  expect([box().value, older().value].sort())
    .toEqual(['In the first form.', 'In the second form.']);
});

test('somebody else is signed in by then: they do not get the text, and it says whose it is', async () => {
  const form = await openForm();
  connection(false);
  write('Mine.');
  await form.close();
  mockSignedIn.id = 2;
  await openForm();
  expect(box()).toHaveValue('');
  const saves = [];
  jest.spyOn(api, 'post').mockImplementation((url, body) => {
    saves.push(body);
    return refuse(403);
  });
  await pass(60000);
  expect(saves).toMatchObject([{ content: 'Mine.', user_id: 1 }]);
  window.dispatchEvent(new Event('pagehide'));
  expect(outlived).toMatchObject([{ content: 'Mine.', user_id: 1 }]);
});

test('a form at another place has nothing to do with it', async () => {
  const form = await openForm({ parentId: 7 });
  connection(false);
  write('Today.');
  await form.close();
  const other = await openForm();
  expect(box()).toHaveValue('');
  await other.close();
  await openForm({ parentId: 7 });
  expect(box()).toHaveValue('Today.');
});

test('the entry was changed meanwhile: the edit is offered below the new text', async () => {
  const [, place, props] = PLACES[2];
  const form = await openForm(props);
  connection(false);
  write('The entry. And more.');
  await form.close();
  server.text = 'The entry, changed.';
  connection(true);
  await openForm({ ...props, initialContent: server.text });
  await pass(5000);
  expect(box()).toHaveValue('The entry, changed.');
  expect(older()).toHaveValue('The entry. And more.');
  expect(drafts(place)).toEqual(['The entry. And more.']);
});

test('the text of a recording stays with its sound', async () => {
  const form = await openForm();
  const mic = mockMics.last;
  act(() => { mic.onRecordingStart?.(); });
  leftDraft('Said aloud.', { session_id: 's1', form: null });
  await act(async () => { mockMics.last.onComplete({ sessionId: 's1', content: 'Said aloud.' }); });
  connection(false);
  write('Said aloud. And typed.');
  await form.close();
  await openForm();
  expect(box()).toHaveValue('Said aloud. And typed.');
  await backOnline();
  await pass(3000);
  expect(server.drafts).toMatchObject([{ content: 'Said aloud. And typed.', session_id: 's1' }]);
  const saved = jest.spyOn(server.entries, 'push');
  fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  await settle();
  expect(saved).toHaveBeenCalledTimes(1);
  expect(server.drafts).toEqual([]);
});

test('in strict mode, where React closes and opens each form once more, nothing changes', async () => {
  const strict = (
    <React.StrictMode>
      <MemoryRouter><NodeForm onSuccess={jest.fn()} /></MemoryRouter>
    </React.StrictMode>
  );
  const { unmount } = render(strict);
  await settle();
  connection(false);
  write('Today.');
  fireEvent.change(aiUsage(), { target: { value: 'none' } });
  unmount();
  await settle();
  render(strict);
  await settle();
  expect(box()).toHaveValue('Today.');
  expect(aiUsage()).toHaveValue('none');
  await backOnline();
  await pass(3000);
  expect(server.drafts).toMatchObject([{ content: 'Today.', ai_usage: 'none' }]);
});

test('refused: it is not tried again by itself, and the next form has it', async () => {
  const form = await openForm();
  server.onSaving = jest.fn(() => refuse(410));
  write('Today.');
  await form.close();
  const tried = server.onSaving.mock.calls.length;
  await pass(60000);
  expect(server.onSaving.mock.calls.length).toBe(tried);
  await openForm();
  expect(box()).toHaveValue('Today.');
});

describe('Send, and the form closed while it waits', () => {
  const arrives = async () => { server.waiting.shift().arrives(); await settle(); };
  const sendAndClose = async () => {
    const form = await openForm();
    write('Today.');
    server.onSaving = unreachable;
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await settle();
    await form.close();
  };

  test('the text taken over is let go when the answer comes', async () => {
    await sendAndClose();
    await openForm();
    expect(box()).toHaveValue('Today.');
    await arrives();
    expect(box()).toHaveValue('');
    connection(true);
    await pass(60000);
    expect(server.drafts).toEqual([]);
    expect(server.entries).toHaveLength(1);
  });

  test('changed there: it stays, as a text of its own', async () => {
    await sendAndClose();
    await openForm();
    write('Today. More.');
    await arrives();
    expect(box()).toHaveValue('Today. More.');
    connection(true);
    await pass(3000);
    expect(drafts()).toEqual(['Today. More.']);
  });

  test('changed before it was closed: that is kept, with what was chosen for it', async () => {
    const form = await openForm();
    write('Today.');
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await settle();
    connection(false);
    write('Today. More.');
    fireEvent.change(aiUsage(), { target: { value: 'none' } });
    await form.close();
    await arrives();
    connection(true);
    await pass(3000);
    expect(server.drafts).toMatchObject([{ content: 'Today. More.', ai_usage: 'none' }]);
    expect(server.entries).toMatchObject([{ content: 'Today.', ai_usage: 'chat' }]);
  });

  test('changed there, and it dictates by then: the draft of the changed text stays', async () => {
    const form = await openForm();
    write('Today.');
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await settle();
    server.onSaving = unreachable;
    write('Today. More.');
    await form.close();
    await openForm();
    act(() => { mockMics.last.onRecordingStart(); });
    server.onSaving = (now) => now();
    await pass(3000);
    expect(drafts()).toEqual(['Today. More.']);
    await arrives();
    expect(drafts()).toEqual(['Today. More.']);
  });

  test('not opened again: nothing of it is saved after the answer', async () => {
    await sendAndClose();
    await arrives();
    connection(true);
    await pass(60000);
    expect(server.drafts).toEqual([]);
    expect(asks()).toBe(false);
  });
});

describe('leaving the page', () => {
  test('it is sent once for each change, and stays unsaved here until the server has answered', async () => {
    await openForm();
    write('Today.');
    server.onSaving = () => new Promise(() => {});
    window.dispatchEvent(new Event('pagehide'));
    window.dispatchEvent(new Event('pagehide'));
    expect(outlived).toHaveLength(1);
    write('Today. More.');
    jest.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    document.dispatchEvent(new Event('visibilitychange'));
    expect(outlived.map(({ content }) => content)).toEqual(['Today.', 'Today. More.']);
    // The page stays after all.
    server.onSaving = (now) => now();
    await pass(1000);
    expect(drafts()).toEqual(['Today. More.']);
    window.dispatchEvent(new Event('pagehide'));
    expect(outlived).toHaveLength(2);
  });

  test('a closed form\'s text goes out too', async () => {
    const form = await openForm();
    connection(false);
    write('Today.');
    await form.close();
    window.dispatchEvent(new Event('pagehide'));
    expect(outlived).toMatchObject([{ content: 'Today.' }]);
  });

  test('the browser asks when the text may be lost, and only then', async () => {
    const form = await openForm();
    expect(asks()).toBe(false);
    write('Today.');
    expect(asks()).toBe(false); // sent with the closing page
    await pass(1000);
    expect(asks()).toBe(false); // saved

    jest.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    expect(asks()).toBe(false); // nothing is unsaved
    write('Today. More.');
    expect(asks()).toBe(true); // no connection
    jest.spyOn(navigator, 'onLine', 'get').mockReturnValue(true);
    connection(false);
    await pass(1000);
    expect(asks()).toBe(true); // the last save failed
    await form.close();
    expect(asks()).toBe(true); // also of a closed form
    connection(true);
    await pass(3000);
    expect(asks()).toBe(false);

    await openForm();
    server.onSaving = () => new Promise(() => {});
    write('Today. More. Again.');
    await pass(1000);
    expect(asks()).toBe(true); // no answer yet
  });

  test('a text the browser does not take along: it asks', async () => {
    await openForm();
    takes = false; // too long
    write('A long text.');
    expect(asks()).toBe(true);
    navigator.sendBeacon = undefined;
    expect(asks()).toBe(true);
  });
});
