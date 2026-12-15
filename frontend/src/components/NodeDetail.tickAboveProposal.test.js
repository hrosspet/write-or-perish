// An entry that shows a proposal card (here the owner's own `:::share`
// block, with sharing on) renders only its text above the card with ticks,
// while a tick edits the whole entry. The tick counts the lines with its
// text over the whole entry, so a label that also appears below the card or
// inside the block does not stop it (PR #854 review). Real QuotedContent,
// MarkdownBody and react-markdown.
const mockGet = jest.fn();
const mockPut = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: jest.fn(() => Promise.resolve({ data: {} })),
    put: (...args) => mockPut(...args),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));

jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({
    user: { id: 1, username: 'peter', craft_mode: true, approved: true, share_v1_enabled: true },
  }),
}));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockAddToast, removeToast: () => {} }),
}));
jest.mock('../hooks/useSSE', () => ({
  useLlmTextStream: () => ({ text: '', done: false }),
}));
jest.mock('./NodeForm', () => () => null);
jest.mock('./NodeFormModal', () => () => null);
jest.mock('./ModelSelector', () => () => null);
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./SemanticNeighbors', () => () => null);
jest.mock('./FeedPicks', () => () => null);
jest.mock('./NodeFooter', () => ({ children }) => <div>{children}</div>);
// The card itself is not under test; it stands in as a marker.
jest.mock('./ProposalInline', () => {
  const actual = jest.requireActual('./ProposalInline');
  return { __esModule: true, ...actual, default: () => <div>(proposal card)</div> };
});

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';

// The reviewer's entry: "Done." above the card and below it.
const SPLIT = [
  '## Morning',
  '- [ ] Stretch',
  '- [ ] Done.',
  '',
  ':::share',
  'A post for later',
  ':::',
  '',
  '## Evening',
  '- [ ] Done.',
].join('\n');

const entry = (content) => ({
  id: 41, node_type: 'user', llm_model: null,
  user: { id: 1, username: 'peter' }, user_id: 1,
  content, ai_usage: 'chat', privacy_level: 'private',
  ancestors: [], children: [], child_count: 0,
  in_read_thread: false, read_reply_above: false, glean_thread: false,
});

let shown;
beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});

beforeEach(() => {
  mockGet.mockReset();
  mockPut.mockReset();
  mockAddToast.mockReset();
  localStorage.clear();
  mockGet.mockImplementation((url) => {
    if (url === '/nodes/41') return Promise.resolve({ data: entry(shown) });
    if (url.endsWith('/llm-status')) return new Promise(() => {});
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  mockPut.mockResolvedValue({ data: {} });
});

const renderEntry = async (content) => {
  shown = content;
  render(
    <MemoryRouter initialEntries={['/node/41']}>
      <Routes>
        <Route path="/node/:id" element={<NodeDetailWrapper />} />
      </Routes>
    </MemoryRouter>,
  );
  await screen.findByText('(proposal card)');
};

const rowsOf = (label) => screen.getAllByRole('checkbox')
  .filter((b) => b.closest('li').textContent.replace(/[+✓]/g, '').trim() === label);

test('a tick on "Done." above the card saves that line, also with "Done." below the card', async () => {
  await renderEntry(SPLIT);
  // Only the text above the card has checkboxes.
  expect(rowsOf('Done.')).toHaveLength(1);
  fireEvent.click(rowsOf('Done.')[0]);

  expect(rowsOf('Done.')[0]).toHaveAttribute('aria-checked', 'true');
  await waitFor(() => expect(mockPut).toHaveBeenCalledTimes(1));
  expect(mockPut).toHaveBeenCalledWith('/nodes/41', {
    content: SPLIT.replace('- [ ] Stretch\n- [ ] Done.', '- [ ] Stretch\n- [x] Done.'),
    base_content: SPLIT,
  });
  expect(mockAddToast).not.toHaveBeenCalled();
});

test('the row "+" under "Done." above the card adds below that row', async () => {
  await renderEntry(SPLIT);
  fireEvent.click(rowsOf('Done.')[0].closest('li').querySelector('button[aria-label="Add an item below"]'));
  const input = screen.getByPlaceholderText('New item…');
  fireEvent.change(input, { target: { value: 'Coffee' } });
  fireEvent.keyDown(input, { key: 'Enter' });

  await waitFor(() => expect(mockPut).toHaveBeenCalledTimes(1));
  expect(mockPut.mock.calls[0][1].content)
    .toBe(SPLIT.replace('- [ ] Stretch\n- [ ] Done.', '- [ ] Stretch\n- [ ] Done.\n- [ ] Coffee'));
});

test('a label that also appears inside the share block: only the clicked line changes', async () => {
  const inBlock = SPLIT.replace('A post for later', 'A post for later\n- [ ] Done.');
  await renderEntry(inBlock);
  fireEvent.click(rowsOf('Done.')[0]);

  await waitFor(() => expect(mockPut).toHaveBeenCalledTimes(1));
  expect(mockPut.mock.calls[0][1].content)
    .toBe(inBlock.replace('- [ ] Stretch\n- [ ] Done.', '- [ ] Stretch\n- [x] Done.'));
});

test('an indented first line, which the text above the card loses when trimmed, keeps its indent', async () => {
  const indented = `\n  - [ ] Done.\n- [ ] Done.\n\n:::share\nA post\n:::\n\n- [ ] Done.`;
  await renderEntry(indented);
  expect(rowsOf('Done.')).toHaveLength(2);
  fireEvent.click(rowsOf('Done.')[0]);

  await waitFor(() => expect(mockPut).toHaveBeenCalledTimes(1));
  expect(mockPut.mock.calls[0][1].content).toBe(indented.replace('  - [ ] Done.', '  - [x] Done.'));
});
