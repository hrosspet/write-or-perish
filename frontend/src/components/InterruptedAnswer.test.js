// An answer the person spoke over (docs/LIVE-CALL.md, "An answer that was
// spoken over"): what was said, then the line, then the rest, whole and as a
// region of its own, wherever the answer is shown.
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: jest.fn(() => Promise.resolve({ data: {} })),
    put: jest.fn(() => Promise.resolve({ data: {} })),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { id: 1, username: 'alice', craft_mode: true, approved: true } }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: () => {}, removeToast: () => {} }),
}));
jest.mock('../hooks/useSSE', () => ({ useLlmTextStream: () => ({ text: '', done: false }) }));
jest.mock('./NodeForm', () => () => null);
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('./NodeFormModal', () => () => null);
jest.mock('./ModelSelector', () => () => null);
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./FeedPicks', () => () => null);
jest.mock('./NodeFooter', () => ({ children }) => <div>{children}</div>);
jest.mock('./BubbleKebabMenu', () => () => null);

import React from 'react';
import { render, screen, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';
import Bubble from './Bubble';
import InlineQuoteBubble from './InlineQuoteBubble';
import PublicThreadPage from '../pages/PublicThreadPage';

const LINE = "You spoke here. Loore didn't say the rest:";
const SAID = 'It was late.';
const REST = 'You went home.';
const answer = (more) => ({
  id: 41, node_type: 'llm', llm_model: 'claude-opus-5.5',
  user: { id: 9, username: 'claude' }, user_id: 9, username: 'claude',
  human_owner_id: 1, parent_user_id: 1,
  content: `${SAID} ${REST}`, interrupted: { said: SAID, line: LINE, rest: REST },
  ai_usage: 'chat', privacy_level: 'private', llm_task_status: 'completed',
  created_at: '2026-12-29T10:00:00Z',
  ancestors: [], children: [], child_count: 0,
  in_read_thread: false, read_reply_above: false, glean_thread: false,
  ...more,
});

// What was said stands before the region, the line and the rest in it.
const expectApart = (said = SAID, line = LINE) => {
  const region = screen.getByRole('region', { name: line.replace(/:$/, '') });
  expect(within(region).getByText(line)).toBeInTheDocument();
  expect(within(region).getByText(REST)).toBeInTheDocument();
  expect(region.textContent).toBe(line + REST);
  expect(document.body.textContent.split(REST)).toHaveLength(2);
  if (!said) return;
  const before = screen.getByText(said);
  expect(region).not.toContainElement(before);
  expect(before.compareDocumentPosition(region)
    & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
};

beforeAll(() => { Element.prototype.scrollIntoView = () => {}; });
beforeEach(() => {
  mockGet.mockReset();
  localStorage.clear();
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => { console.error.mockRestore(); });

const openEntry = (node) => {
  mockGet.mockImplementation((url) => (
    url === '/nodes/41' ? Promise.resolve({ data: node }) : new Promise(() => {})));
  render(
    <MemoryRouter initialEntries={['/node/41']}>
      <Routes><Route path="/node/:id" element={<NodeDetailWrapper />} /></Routes>
    </MemoryRouter>,
  );
};

test('the thread shows both parts, apart', async () => {
  openEntry(answer());
  await screen.findByText(SAID);
  expectApart();
});

test('nothing was said: the line begins the answer', async () => {
  const line = 'You spoke before Loore did. It would have said:';
  openEntry(answer({ interrupted: { said: '', line, rest: REST }, content: REST }));
  await screen.findByText(REST);
  expectApart('', line);
});

test('an answer nobody spoke over is one text', async () => {
  openEntry(answer({ interrupted: null }));
  expect(await screen.findByText(`${SAID} ${REST}`)).toBeInTheDocument();
  expect(screen.queryByRole('region')).not.toBeInTheDocument();
});

test('a card shows what was said, and opened both parts', () => {
  render(<MemoryRouter><Bubble node={answer()} /></MemoryRouter>);
  expect(screen.getByText(SAID)).toBeInTheDocument();
  expect(document.body.textContent).not.toContain(REST);
  fireEvent.click(screen.getByRole('button', { name: 'Expand preview' }));
  expectApart();
});

test('a card of an answer that had not begun', () => {
  const line = 'You spoke before Loore did. It would have said:';
  render(<MemoryRouter><Bubble node={answer({ interrupted: { said: '', line, rest: REST } })} /></MemoryRouter>);
  expect(screen.getByText('You spoke before Loore did.')).toBeInTheDocument();
  expect(document.body.textContent).not.toContain(REST);
});

test('a quote of it', () => {
  render(<MemoryRouter><InlineQuoteBubble quote={answer()} onClick={() => {}} /></MemoryRouter>);
  expectApart();
});

test('a quote whose preview is full with what was said', () => {
  const said = 'long '.repeat(60).trim();
  render(<MemoryRouter><InlineQuoteBubble onClick={() => {}}
    quote={answer({ interrupted: { said, line: LINE, rest: REST } })} /></MemoryRouter>);
  expect(screen.queryByRole('region')).not.toBeInTheDocument();
  expect(document.body.textContent).toContain(`${said.slice(0, 250)}...`);
});

test('the public thread', async () => {
  const line = "@alice spoke here. Loore didn't say the rest:";
  mockGet.mockImplementation((url) => (url === '/commons/node/40'
    ? Promise.resolve({ data: { thread: {
      id: 40, content: 'My piece', username: 'alice', created_at: '2026-12-29T10:00:00Z',
      children: [{ ...answer(), interrupted: { said: SAID, line, rest: REST } }],
    } } })
    : new Promise(() => {})));
  render(
    <MemoryRouter initialEntries={['/node/40']}>
      <Routes><Route path="/node/:id" element={<PublicThreadPage />} /></Routes>
    </MemoryRouter>,
  );
  await screen.findByText('My piece');
  expectApart(SAID, line);
});
