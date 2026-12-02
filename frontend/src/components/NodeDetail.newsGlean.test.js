// The news glean on the thread page (NEWS_GLEAN_V1, experimental): the
// "Glean news" button sits with the thread's top-right controls and shows
// only when the server says news_glean_available; a press reads the
// thread up to the page's node.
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
  useToast: () => ({ addToast: () => {}, removeToast: () => {} }),
}));
const mockTextStream = jest.fn();
jest.mock('../hooks/useSSE', () => ({
  useLlmTextStream: (...args) => mockTextStream(...args),
}));

jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('./NodeForm', () => () => null);
jest.mock('./NodeFormModal', () => () => null);
jest.mock('./ModelSelector', () => () => null);
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./SemanticNeighbors', () => () => null);
jest.mock('./FeedPicks', () => () => null);
jest.mock('./NodeFooter', () => ({ children }) => <div>{children}</div>);
jest.mock('./QuotedContent', () => ({ content }) => <div>{content}</div>);

import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';

const USER = { id: 1, username: 'ana', craft_mode: false, is_admin: true, glean_enabled: false };

const ENTRY = {
  id: 20, username: 'ana', user: { id: 1, username: 'ana' }, node_type: 'user',
  content: 'I keep going back and forth on the battery idea.',
  ai_usage: 'chat', privacy_level: 'private',
  ancestors: [], children: [], child_count: 0,
  in_read_thread: false, read_reply_above: false, glean_thread: false,
};

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockTextStream.mockReset();
  mockTextStream.mockReturnValue({ text: '', done: false });
  localStorage.clear();
  mockGet.mockImplementation((url) => {
    if (url === '/nodes/20') return Promise.resolve({ data: ENTRY });
    if (url.endsWith('/resolve-quotes')) {
      return Promise.resolve({ data: { quotes: {}, external_quotes: {}, has_quotes: false } });
    }
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  mockPost.mockResolvedValue({ data: { prompt_node_id: 40, llm_node_id: 41 } });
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

test('no Glean news button while the server says it is not available', async () => {
  mockUser = { ...USER, news_glean_available: false };
  renderAt('/node/20');
  await screen.findByText(/battery idea/);
  expect(screen.queryByRole('button', { name: 'Glean news' })).toBeNull();
});

test('the Glean news button reads the thread up to this node', async () => {
  mockUser = { ...USER, news_glean_available: true };
  renderAt('/node/20');
  await screen.findByText(/battery idea/);
  fireEvent.click(screen.getByRole('button', { name: 'Glean news' }));
  expect(mockPost).toHaveBeenCalledWith('/read/news/from-node/20', { model: undefined });
});
