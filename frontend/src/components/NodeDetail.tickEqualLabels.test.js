// Peter, 2026-12-08: "if I tick an item, all items get ticked (and vice
// versa)". The entry had six checklist lines, four of them "- [ ] Done."
// under different headings. The entry here renders through the real
// QuotedContent, MarkdownBody and react-markdown: a tick changes only the
// line that was clicked, and the save sends exactly that text.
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
  useUser: () => ({ user: { id: 1, username: 'peter', craft_mode: true, approved: true } }),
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

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';

const DAY = [
  '# Plan',
  '',
  '## Morning',
  '- [ ] Stretch',
  '- [ ] Done.',
  '',
  '## Work',
  '- [ ] Done.',
  '',
  '## Evening',
  '- [ ] Read',
  '- [ ] Done.',
  '',
  '## Night',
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
  shown = DAY;
  mockGet.mockImplementation((url) => {
    if (url === '/nodes/41') return Promise.resolve({ data: entry(shown) });
    if (url.endsWith('/llm-status')) return new Promise(() => {});
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  mockPut.mockResolvedValue({ data: {} });
});

const renderEntry = () => render(
  <MemoryRouter initialEntries={['/node/41']}>
    <Routes>
      <Route path="/node/:id" element={<NodeDetailWrapper />} />
    </Routes>
  </MemoryRouter>,
);

// The checkboxes of the rows that say "Done.".
const doneBoxes = () => screen.getAllByRole('checkbox')
  .filter((b) => b.closest('li').textContent.replace(/[+✓]/g, '').trim() === 'Done.');

test('ticking the 2nd "Done." ticks and saves only that line', async () => {
  renderEntry();
  await screen.findByText('Stretch');
  expect(doneBoxes()).toHaveLength(4);
  fireEvent.click(doneBoxes()[1]);

  expect(doneBoxes().map((b) => b.getAttribute('aria-checked'))).toEqual(['false', 'true', 'false', 'false']);
  await waitFor(() => expect(mockPut).toHaveBeenCalledTimes(1));
  expect(mockPut).toHaveBeenCalledWith('/nodes/41', {
    content: DAY.replace('## Work\n- [ ] Done.', '## Work\n- [x] Done.'),
    base_content: DAY,
  });
  expect(mockAddToast).not.toHaveBeenCalled();
});

test('unticking one of four ticked "Done." unticks only that one', async () => {
  shown = DAY.replace(/- \[ \] Done\./g, '- [x] Done.');
  renderEntry();
  await screen.findByText('Stretch');
  fireEvent.click(doneBoxes()[3]);

  expect(doneBoxes().map((b) => b.getAttribute('aria-checked'))).toEqual(['true', 'true', 'true', 'false']);
  await waitFor(() => expect(mockPut).toHaveBeenCalledTimes(1));
  expect(mockPut.mock.calls[0][1].content).toBe(shown.replace('## Night\n- [x] Done.', '## Night\n- [ ] Done.'));
});

test('two quick ticks on two equal lines are saved one after the other, each on its own line', async () => {
  renderEntry();
  await screen.findByText('Stretch');
  fireEvent.click(doneBoxes()[0]);
  fireEvent.click(doneBoxes()[2]);

  await waitFor(() => expect(mockPut).toHaveBeenCalledTimes(2));
  const first = DAY.replace('## Morning\n- [ ] Stretch\n- [ ] Done.', '## Morning\n- [ ] Stretch\n- [x] Done.');
  expect(mockPut.mock.calls[0][1]).toEqual({ content: first, base_content: DAY });
  expect(mockPut.mock.calls[1][1]).toEqual({
    content: first.replace('- [ ] Read\n- [ ] Done.', '- [ ] Read\n- [x] Done.'),
    base_content: first,
  });
});

// The row "+" on an entry (the control the artifacts page shares, 2026-12-09):
// under the 3rd of four "Done." it adds below that row only, in one save.
test('the row "+" under the 3rd "Done." adds below that row only', async () => {
  renderEntry();
  await screen.findByText('Stretch');
  const plus = doneBoxes()[2].closest('li').querySelector('button[aria-label="Add an item below"]');
  fireEvent.click(plus);
  expect(screen.getAllByPlaceholderText('New item…')).toHaveLength(1);
  const input = screen.getByPlaceholderText('New item…');
  fireEvent.change(input, { target: { value: 'Journal' } });
  expect(mockPut).not.toHaveBeenCalled();
  fireEvent.keyDown(input, { key: 'Enter' });

  await waitFor(() => expect(mockPut).toHaveBeenCalledTimes(1));
  expect(mockPut).toHaveBeenCalledWith('/nodes/41', {
    content: DAY.replace('- [ ] Read\n- [ ] Done.', '- [ ] Read\n- [ ] Done.\n- [ ] Journal'),
    base_content: DAY,
  });
  expect(await screen.findByText('Journal')).toBeInTheDocument();
});
