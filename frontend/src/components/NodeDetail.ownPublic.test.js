// One's own public entry says "Public" in its footer, in the thread and in
// the Log, for somebody without craft mode (#990). A private one says
// nothing, nor does somebody else's; with craft mode it is as before.
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: (...args) => mockGet(...args), post: jest.fn(() => new Promise(() => {})) },
}));
let mockUser;
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser, setUser: () => {} }) }));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: () => {}, removeToast: () => {} }),
}));
jest.mock('../hooks/useSSE', () => ({ useLlmTextStream: () => ({ text: '', done: false }) }));
jest.mock('./NodeForm', () => () => null);
jest.mock('./NodeFormModal', () => () => null);
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('./ModelSelector', () => () => null);
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./FeedPicks', () => () => null);
jest.mock('./QuotedContent', () => ({ content }) => <div>{content}</div>);

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';
import Log from './Log';

const entry = (id, privacy, extra = {}) => ({
  id, node_type: 'user', llm_model: null, username: 'ines', user: { id: 1, username: 'ines' },
  user_id: 1, content: `Entry ${id}`, ai_usage: 'chat', privacy_level: privacy,
  created_at: '2026-12-23T10:00:00Z', ancestors: [], children: [], child_count: 0, ...extra,
});
const aiReply = (id, privacy, extra = {}) => entry(id, privacy, {
  node_type: 'llm', llm_model: 'gpt-5', username: 'gpt-5', user: { id: 9, username: 'gpt-5' },
  user_id: 9, parent_user_id: 1, human_owner_username: 'ines', llm_task_status: 'completed', ...extra,
});
const others = (id, privacy) => entry(id, privacy, {
  username: 'bo', user: { id: 2, username: 'bo' }, user_id: 2,
});

beforeAll(() => { Element.prototype.scrollIntoView = () => {}; });
beforeEach(() => { mockUser = { id: 1, username: 'ines', craft_mode: false }; });

const open = async (node) => {
  mockGet.mockImplementation((url) => (url === `/nodes/${node.id}`
    ? Promise.resolve({ data: node }) : Promise.resolve({ data: {} })));
  render(
    <MemoryRouter initialEntries={[`/node/${node.id}`]}>
      <Routes><Route path="/node/:id" element={<NodeDetailWrapper />} /></Routes>
    </MemoryRouter>,
  );
  await screen.findByText(node.content);
};
const marks = () => screen.queryAllByText('Public').length;

test("the entry's own page, the cards above and below, an AI reply that was made public", async () => {
  await open(entry(10, 'public', {
    ancestors: [entry(8, 'public'), others(9, 'public')],
    children: [
      entry(11, 'private'), aiReply(12, 'public'), aiReply(13, 'private'), others(14, 'public'),
    ],
  }));
  // 8, 10 and 12.
  expect(marks()).toBe(3);
});

test('a private thread says nothing', async () => {
  await open(entry(10, 'private', { ancestors: [entry(8, 'private')], children: [aiReply(12, 'private')] }));
  expect(marks()).toBe(0);
});

test("somebody else's public thread says nothing, also to somebody signed out", async () => {
  await open(others(20, 'public'));
  expect(marks()).toBe(0);
  mockUser = null;
  await open(entry(21, 'public'));
  expect(marks()).toBe(0);
});

test('with craft mode as before', async () => {
  mockUser = { ...mockUser, craft_mode: true };
  await open(entry(10, 'public'));
  expect(marks()).toBe(0);
});

describe('the Log', () => {
  const card = (id, extra) => ({
    id, thread_root_id: id, newest_node_id: id, preview: `Card ${id}`, node_type: 'user',
    child_count: 0, created_at: '2026-12-23T10:00:00Z', username: 'ines', ...extra,
  });
  const openLog = async () => {
    mockGet.mockResolvedValue({ data: { has_more: false, nodes: [
      card(1, { privacy_level: 'public' }), card(2, { privacy_level: 'private' }),
      // Somebody else's reply under a deleted entry: the server names no level.
      card(3, { username: 'bo' }),
    ] } });
    render(<MemoryRouter><Log onSearchClick={() => {}} /></MemoryRouter>);
    await screen.findByText('Card 3');
  };
  test("one's own public entry", async () => {
    await openLog();
    expect(marks()).toBe(1);
    expect(screen.getByText('Public').parentElement).toHaveTextContent(/^ines.*Public/);
  });
  test('with craft mode as before', async () => {
    mockUser = { ...mockUser, craft_mode: true };
    await openLog();
    expect(marks()).toBe(0);
  });
});
