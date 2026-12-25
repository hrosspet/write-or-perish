// The form below an entry follows that entry's AI usage when it is changed on
// the same page, and the reply window starts with what the page holds. The
// real page, forms and windows; only the server is a stand-in.
let mockUser;
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: () => {} }),
}));
jest.mock('../hooks/useSSE', () => ({ useLlmTextStream: () => ({ text: '', done: false }) }));
jest.mock('./StreamingMicButton', () => ({ __esModule: true, default: () => null }));
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('./ModelSelector', () => () => null);
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./FeedPicks', () => () => null);
const mockApi = { get: jest.fn(), post: jest.fn(), put: jest.fn(), delete: jest.fn() };
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockApi.get(...a), post: (...a) => mockApi.post(...a),
    put: (...a) => mockApi.put(...a), delete: (...a) => mockApi.delete(...a),
  },
}));

import React from 'react';
import { render, screen, fireEvent, act, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';

const bubble = (id, fields) => ({
  id, node_type: 'user', llm_model: null, username: 'ines', user_id: 1,
  user: { id: 1, username: 'ines' }, content: `Entry ${id}.`, preview: `Entry ${id}.`,
  ai_usage: 'chat', privacy_level: 'private', child_count: 0, children: [], ...fields,
});
const page = (fields) => ({
  ...bubble(41), reply_ai_usage: 'chat', ancestors: [], in_read_thread: false,
  read_reply_above: false, glean_thread: false, ...fields,
});

let entries;
beforeAll(() => { Element.prototype.scrollIntoView = () => {}; });
beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('loore_auto_generate', 'false');
  mockUser = {
    id: 1, username: 'ines', craft_mode: false, approved: true,
    default_privacy_level: 'private', default_ai_usage: 'chat',
  };
  entries = {};
  jest.spyOn(console, 'error').mockImplementation(() => {});
  mockApi.get.mockReset().mockImplementation((url) => {
    const id = url.match(/^\/nodes\/(\d+)$/)?.[1];
    if (id && entries[id]) return Promise.resolve({ data: entries[id] });
    if (url.endsWith('/llm-status')) return new Promise(() => {});
    return Promise.reject({ response: { status: 404 } });
  });
  mockApi.post.mockReset().mockImplementation(() => Promise.resolve({ data: { id: 90 } }));
  mockApi.delete.mockReset().mockImplementation(() => Promise.resolve({ data: {} }));
  // The server's answer to a saved edit: the entry's own fields, and
  // reply_ai_usage when the request names the AI usage.
  mockApi.put.mockReset().mockImplementation((url, body) => {
    const id = url.match(/\d+$/)[0];
    const looked_through = entries[id].in_read_thread;
    entries[id] = {
      ...entries[id], content: body.content, ai_usage: body.ai_usage,
      privacy_level: body.privacy_level,
      ...(!looked_through && { reply_ai_usage: body.ai_usage }),
    };
    const { ancestors, children, child_count, reply_ai_usage, ...own } = entries[id];
    return Promise.resolve({
      data: {
        node: { ...own, ...('ai_usage' in body && { reply_ai_usage }) }, descendants_updated: 0,
      },
    });
  });
});
afterEach(() => console.error.mockRestore());

const settle = async () => { for (let i = 0; i < 6; i += 1) await act(async () => {}); };
const open = async (entry) => {
  entries[entry.id] = entry;
  render(
    <MemoryRouter initialEntries={[`/node/${entry.id}`]}>
      <Routes><Route path="/node/:id" element={<NodeDetailWrapper />} /></Routes>
    </MemoryRouter>,
  );
  await settle();
};
const forms = () => [...document.querySelectorAll('form')].filter((f) => f.querySelector('textarea'));
const edit = async (change) => {
  fireEvent.click(screen.getAllByLabelText('More actions')[0]);
  fireEvent.click(await screen.findByText('Edit'));
  await settle();
  const form = forms().find((f) => f.querySelector('textarea').value.startsWith('Entry'));
  change(form);
  await act(async () => { fireEvent.submit(form); });
  await settle();
};
const pick = (value) => (form) => fireEvent.change(
  within(form).getAllByRole('combobox')
    .find((select) => [...select.options].some((option) => option.value === value)),
  { target: { value } });
const rewrite = (form) => fireEvent.change(
  form.querySelector('textarea'), { target: { value: 'Entry 41, rewritten.' } });
const setAiUsage = (value) => edit(pick(value));
// The entry is changed on another device: this page doesn't know.
const elsewhere = (fields) => { entries[41] = { ...entries[41], ...fields }; };
// The page has asked for the entry; the reply form's own request, asked with
// it, is answered when the returned function is called: as it was then.
const openWithLateAnswer = async (entry) => {
  let answer;
  let asked = 0;
  const get = mockApi.get.getMockImplementation();
  mockApi.get.mockImplementation((url) => {
    if (url === '/nodes/41') asked += 1;
    return url === '/nodes/41' && asked === 2
      ? new Promise((resolve) => { answer = resolve; }) : get(url);
  });
  await open(entry);
  return async (fields = {}) => {
    await act(async () => { answer({ data: { ...entry, ...fields } }); });
    await settle();
  };
};
const reply = async (form = forms()[0]) => {
  fireEvent.change(form.querySelector('textarea'), { target: { value: 'My reply.' } });
  await act(async () => { fireEvent.submit(form); });
  await settle();
  return mockApi.post.mock.calls.find(([url]) => /^\/(nodes|textmode)/.test(url))[1];
};

describe.each([['with craft mode', true], ['without craft mode', false]])('%s', (_name, craft) => {
  beforeEach(() => { mockUser.craft_mode = craft; });

  test('the entry is set to None: what is written below it is None too', async () => {
    await open(page());
    await setAiUsage('none');
    expect(await reply()).toMatchObject({ content: 'My reply.', ai_usage: 'none' });
  });

  test('and back to Chat', async () => {
    await open(page({ ai_usage: 'none', reply_ai_usage: 'none' }));
    await setAiUsage('chat');
    expect(await reply()).toMatchObject({ ai_usage: 'chat' });
  });

  test('set to None on another device, then its text is edited here', async () => {
    await open(page());
    elsewhere({ ai_usage: 'none', reply_ai_usage: 'none' });
    await edit(rewrite);
    expect(entries[41]).toMatchObject({ content: 'Entry 41, rewritten.', ai_usage: 'none' });
    expect(await reply()).toMatchObject({ ai_usage: 'none' });
  });

  test('the reply form asked for the entry before the edit, and is answered after it', async () => {
    const answered = await openWithLateAnswer(page({ privacy_level: 'circles' }));
    await edit((form) => { pick('none')(form); pick('private')(form); });
    await answered();
    expect(await reply()).toMatchObject({ ai_usage: 'none', privacy_level: 'private' });
  });

  test('set to what the page showed before, while the reply form knew better', async () => {
    // Opened up on another device just after the page was loaded.
    const answered = await openWithLateAnswer(page({ ai_usage: 'none', reply_ai_usage: 'none' }));
    const open_up = { privacy_level: 'circles', ai_usage: 'chat', reply_ai_usage: 'chat' };
    elsewhere(open_up);
    await answered(open_up);
    await edit((form) => { pick('none')(form); pick('private')(form); });
    expect(await reply()).toMatchObject({ ai_usage: 'none', privacy_level: 'private' });
  });

  test('the entry above it is set to None with its replies', async () => {
    const answered = await openWithLateAnswer(page({
      ai_usage: 'none', reply_ai_usage: 'none', ancestors: [bubble(40)],
    }));
    entries[40] = page({ id: 40, content: 'Entry 40.' });
    const open_up = { ai_usage: 'chat', reply_ai_usage: 'chat' };
    elsewhere(open_up);
    await answered(open_up);
    mockApi.put.mockImplementationOnce(() => {
      elsewhere({ ai_usage: 'none', reply_ai_usage: 'none' });
      return Promise.resolve({ data: { node: { id: 40 }, descendants_updated: 1 } });
    });
    await setAiUsage('none');
    expect(mockApi.put.mock.calls[0][0]).toBe('/nodes/40');
    expect(await reply()).toMatchObject({ parent_id: 41, ai_usage: 'none' });
  });

  test('a Glean set to None: what is written below it stays with the thread', async () => {
    await open(page({
      node_type: 'llm', llm_model: 'm', parent_user_id: 1, in_read_thread: true,
      reply_ai_usage: 'train',
    }));
    await setAiUsage('none');
    expect(await reply()).toMatchObject({ ai_usage: 'train' });
  });
});

test('the reply window starts with the settings of the entry it was opened for', async () => {
  // Its own request for that entry doesn't answer.
  mockUser.default_privacy_level = 'public';
  await open(page({ children: [bubble(42, { ai_usage: 'none' })], child_count: 1 }));
  fireEvent.click(screen.getAllByLabelText('More actions')[1]);
  fireEvent.click(await screen.findByText('Reply'));
  await settle();
  expect(await reply(forms()[1])).toMatchObject({
    parent_id: 42, ai_usage: 'none', privacy_level: 'private',
  });
});
