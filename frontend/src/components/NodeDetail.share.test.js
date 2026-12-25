// "Is there something in this to give?" in an entry's menu (A.235): only
// with the feature, only on an entry the person wrote and that is private,
// and it starts a look at this one entry, then goes to the Share page.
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
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast, removeToast: () => {} }),
}));
jest.mock('../hooks/useSSE', () => ({ useLlmTextStream: () => ({ text: '', done: false }) }));
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('./NodeForm', () => () => null);
jest.mock('./NodeFormModal', () => () => null);
jest.mock('./ModelSelector', () => () => null);
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./FeedPicks', () => () => null);
jest.mock('./NodeFooter', () => ({ children }) => <div>{children}</div>);
jest.mock('./QuotedContent', () => ({ content }) => <div>{content}</div>);

import React from 'react';
import { act, render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';
import { ENTRY_LABEL } from '../utils/shareSuggestionsPlace';

const entry = (overrides = {}) => ({
  id: 30, node_type: 'user', username: 'ines', user: { id: 1, username: 'ines' }, user_id: 1,
  content: 'Tools out the evening before.', ai_usage: 'chat', privacy_level: 'private',
  ancestors: [], children: [], child_count: 0, ...overrides,
});

beforeAll(() => { Element.prototype.scrollIntoView = () => {}; });

let node;
beforeEach(() => {
  mockUser = { id: 1, username: 'ines', craft_mode: false, is_admin: false, share_suggest_available: true };
  node = entry();
  mockGet.mockReset();
  mockPost.mockReset();
  mockAddToast.mockReset();
  localStorage.clear();
  mockGet.mockImplementation((url) => (url === '/nodes/30'
    ? Promise.resolve({ data: node })
    : url.endsWith('/resolve-quotes')
      ? Promise.resolve({ data: { quotes: {}, external_quotes: {}, has_quotes: false } })
      : Promise.reject(new Error(`unexpected GET ${url}`))));
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => { console.error.mockRestore(); });

const openMenu = async () => {
  render(
    <MemoryRouter initialEntries={['/node/30']}>
      <Routes>
        <Route path="/node/:id" element={<NodeDetailWrapper />} />
        <Route path="/share" element={<div>the Share page</div>} />
      </Routes>
    </MemoryRouter>,
  );
  await screen.findByText(/the evening before/);
  fireEvent.click(screen.getAllByRole('button', { name: 'More actions' }).at(-1));
};

test('it starts a look at this entry and goes to the Share page', async () => {
  mockPost.mockResolvedValue({ data: { id: 3, state: 'queued' } });
  await openMenu();
  expect(mockPost).not.toHaveBeenCalled();
  await act(async () => { fireEvent.click(screen.getByText(ENTRY_LABEL)); });
  expect(mockPost).toHaveBeenCalledWith('/share-suggestions/looks', { node_id: 30 });
  expect(await screen.findByText('the Share page')).toBeInTheDocument();
});

test('a refusal is said where the person is', async () => {
  mockPost.mockRejectedValue({ response: { status: 409, data: {
    error: 'The AI usage of this entry is None, so Loore does not read it.' } } });
  await openMenu();
  await act(async () => { fireEvent.click(screen.getByText(ENTRY_LABEL)); });
  expect(mockAddToast.mock.calls[0][0]).toBe('The AI usage of this entry is None, so Loore does not read it.');
  expect(screen.queryByText('the Share page')).not.toBeInTheDocument();
});

test.each([
  ['without the feature', () => { mockUser = { ...mockUser, share_suggest_available: false }; }],
  ['on a public entry', () => { node = entry({ privacy_level: 'public' }); }],
  ['on a reply of Loore', () => { node = entry({
    node_type: 'llm', llm_model: 'claude-opus-5.5', user: { id: 2, username: 'claude-opus-5.5' },
    user_id: 2, parent_user_id: 1, llm_task_status: 'completed' }); }],
])('not there %s', async (_, set) => {
  set();
  await openMenu();
  expect(screen.queryByText(ENTRY_LABEL)).not.toBeInTheDocument();
});
