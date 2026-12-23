// Where a thread shows what Loore changed (A.242): under the card of the
// reply that announces it, and in the reply's own page; nowhere while the
// server sends no list (LOORE_CHANGES_V1 off).
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: (...args) => mockGet(...args), post: jest.fn(() => new Promise(() => {})) },
}));
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { id: 1, username: 'ines', craft_mode: false }, setUser: () => {} }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: () => {} }),
}));
jest.mock('../hooks/useSSE', () => ({ useLlmTextStream: () => ({ text: '', done: false }) }));
jest.mock('./NodeForm', () => () => <div data-testid="reply-form" />);
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('./NodeFormModal', () => () => null);
jest.mock('./ModelSelector', () => () => null);
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./FeedPicks', () => () => null);
jest.mock('./QuotedContent', () => ({ content }) => <div>{content}</div>);
jest.mock('./LooreChanges', () => ({ nodeId }) => <div data-testid="changes">{nodeId}</div>);

import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';

beforeAll(() => { Element.prototype.scrollIntoView = () => {}; });

const reply = {
  id: 3, node_type: 'llm', llm_model: 'gpt-5', llm_task_status: 'completed',
  username: 'gpt-5', user: { id: 9, username: 'gpt-5' }, user_id: 9, parent_user_id: 1,
  content: 'Adding a line to your intentions.', ai_usage: 'chat', privacy_level: 'private',
  ancestors: [], children: [], child_count: 0, thread_length: null,
};
const entry = {
  id: 4, node_type: 'user', username: 'ines', user: { id: 1, username: 'ines' }, user_id: 1,
  content: 'Thanks.', ai_usage: 'chat', privacy_level: 'private',
  ancestors: [reply], children: [], child_count: 0, thread_length: null,
};
const open = async (node) => {
  mockGet.mockImplementation((url) => Promise.resolve({ data: url === `/nodes/${node.id}` ? node : {} }));
  render(
    <MemoryRouter initialEntries={[`/node/${node.id}`]}>
      <Routes><Route path="/node/:id" element={<NodeDetailWrapper />} /></Routes>
    </MemoryRouter>,
  );
  await screen.findByText(node.content);
};
const shown = () => screen.queryAllByTestId('changes').map((el) => el.textContent);

test('under the card of the reply above, and of one below', async () => {
  await open({
    ...entry, loore_changes: [3, 6],
    children: [{ ...reply, id: 6, content: 'And one more.' }],
  });
  expect(shown()).toEqual(['3', '6']);
  const card = screen.getByText('Adding a line to your intentions.');
  expect(card.compareDocumentPosition(screen.getAllByTestId('changes')[0])
    & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test("on the reply's own page, above what was there already", async () => {
  await open({
    ...reply, loore_changes: [3],
    tool_calls_meta: [{ name: 'update_artifact', status: 'success', kind: 'intentions', artifact_id: 77 }],
  });
  expect(shown()).toEqual(['3']);
  expect(screen.getByText(/Actions taken \(1\)/)).toBeInTheDocument();
});

test('a reply that has just finished here: from its record', async () => {
  const wrote = { name: 'update_artifact', status: 'success', artifact_id: 77 };
  await open({ ...reply, loore_changes: [], tool_calls_meta: [wrote] });
  expect(shown()).toEqual(['3']);
});

test('approved in the dialog: seen already, not shown again', async () => {
  await open({ ...reply, loore_changes: [], tool_calls_meta: [
    { name: 'update_artifact', status: 'success', approval: 'approved' }] });
  expect(shown()).toEqual([]);
});

test('nothing without the list', async () => {
  await open({ ...reply, tool_calls_meta: [{ name: 'update_artifact', status: 'success' }] });
  expect(shown()).toEqual([]);
});
