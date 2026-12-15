// Peter, 2026-12-14: "account ai usage None means no AI requests go out".
// While the account's Default AI usage is None the thread page offers no
// control that would start a request (LLM Response, Auto-generate), also
// under entries marked Chat or Train; their text is shown as before. An
// account that allows AI is unchanged.
const mockGet = jest.fn();
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: (...args) => mockPost(...args),
    put: jest.fn(() => Promise.resolve({ data: {} })),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));

let mockUser;
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser }) }));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: () => {} }),
}));
jest.mock('../hooks/useSSE', () => ({
  useLlmTextStream: () => ({ text: '', done: false }),
}));
jest.mock('./NodeForm', () => () => null);
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('./NodeFormModal', () => () => null);
jest.mock('./ModelSelector', () => () => null);
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./SemanticNeighbors', () => () => null);
jest.mock('./FeedPicks', () => () => null);
jest.mock('./NodeFooter', () => ({ children }) => <div>{children}</div>);
jest.mock('./QuotedContent', () => ({ content }) => <div>{content}</div>);

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';

const ME = {
  id: 1, username: 'peter', craft_mode: true, is_admin: false, glean_enabled: false,
};

const entry = (id, content, aiUsage) => ({
  id, node_type: 'user', llm_model: null,
  user: { id: 1, username: 'peter' }, user_id: 1,
  content, ai_usage: aiUsage, privacy_level: 'private',
  ancestors: [], children: [], child_count: 0,
  in_read_thread: false, read_reply_above: false, glean_thread: false,
  thread_length: null,
});

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});

let routes;
beforeEach(() => {
  routes = {};
  mockGet.mockReset();
  mockPost.mockReset();
  localStorage.clear();
  mockGet.mockImplementation((url) => {
    if (url in routes) return Promise.resolve({ data: routes[url] });
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  jest.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => {
  console.error.mockRestore();
});

const renderAt = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/node/:id" element={<NodeDetailWrapper />} />
    </Routes>
  </MemoryRouter>,
);

test.each(['chat', 'train'])(
  'an account set to None: an entry marked %s shows, and nothing starts a request',
  async (usage) => {
    mockUser = { ...ME, default_ai_usage: 'none' };
    routes['/nodes/10'] = entry(10, 'An older entry.', usage);
    renderAt('/node/10');
    await screen.findByText('An older entry.');
    expect(screen.queryByText('LLM Response')).not.toBeInTheDocument();
    expect(screen.queryByText('Auto-generate')).not.toBeInTheDocument();
    expect(mockPost).not.toHaveBeenCalled();
  },
);

test('control: an account that allows AI still offers LLM Response', async () => {
  mockUser = { ...ME, default_ai_usage: 'chat' };
  routes['/nodes/10'] = entry(10, 'An older entry.', 'chat');
  renderAt('/node/10');
  await screen.findByText('An older entry.');
  expect(screen.getByText('LLM Response')).toBeInTheDocument();
  expect(screen.getByText('Auto-generate')).toBeInTheDocument();
});
