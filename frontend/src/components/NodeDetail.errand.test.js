// An offer of an errand under a reply, and the person's word on what came
// back (A.240). Real QuotedContent and react-markdown.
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
let mockUserId = 1;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: { id: mockUserId, username: 'ines', craft_mode: true, approved: true } }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: () => {} }),
}));
jest.mock('../hooks/useSSE', () => ({ useLlmTextStream: () => ({ text: '', done: false }) }));
jest.mock('./NodeForm', () => () => null);
jest.mock('./NodeFormModal', () => () => null);
jest.mock('./ModelSelector', () => () => null);
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./FeedPicks', () => () => null);
jest.mock('./NodeFooter', () => ({ children }) => <div>{children}</div>);

import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';

const LINE = 'I could find out what you would be liable for, before you sign.';
const REPLY = `You put it back again.\n\n### Errand\n${LINE}`;
let shown;

beforeAll(() => { Element.prototype.scrollIntoView = () => {}; });
let mockErrand;
beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockUserId = 1;
  localStorage.clear();
  mockErrand = { id: 7, state: 'back', fine: false, next_id: null, meaning: '' };
});

const open = async (content, meta) => {
  shown = {
    id: 41, node_type: 'llm', llm_model: 'claude-opus-5-5', llm_task_status: 'completed',
    user: { id: 1, username: 'ines' }, user_id: 1, human_owner_id: 1,
    parent_user_id: 1, content, tool_calls_meta: meta, ai_usage: 'chat', privacy_level: 'private',
    ancestors: [], children: [], child_count: 0,
  };
  mockGet.mockImplementation((url) => {
    if (url === '/nodes/41') return Promise.resolve({ data: shown });
    if (url === '/errands/7') {
      return mockErrand ? Promise.resolve({ data: mockErrand }) : Promise.reject(new Error('404'));
    }
    return new Promise(() => {});
  });
  render(
    <MemoryRouter initialEntries={['/node/41']}>
      <Routes>
        <Route path="/node/:id" element={<NodeDetailWrapper />} />
        <Route path="/errands/:id" element={<div>the errand</div>} />
      </Routes>
    </MemoryRouter>,
  );
  await screen.findByText(/You put it back again|What came back/);
};

test('the offer stands under the reply, and "Write the note" opens the note', async () => {
  await open(REPLY, [{ name: 'propose_errand', status: 'success', apply_status: 'pending_approval' }]);
  expect(await screen.findAllByText(LINE)).toHaveLength(1);
  expect(screen.queryByText('Errand')).toBeNull();
  mockPost.mockResolvedValue({ data: { id: 7 } });
  fireEvent.click(screen.getByRole('button', { name: 'Write the note' }));
  expect(await screen.findByText('the errand')).toBeInTheDocument();
  expect(mockPost).toHaveBeenCalledWith('/errands', { node_id: 41 });
});

test('"Not now" leaves the sentence and takes the buttons', async () => {
  await open(REPLY, [{ name: 'propose_errand', status: 'success', apply_status: 'pending_approval' }]);
  mockPost.mockResolvedValue({ data: { ok: true } });
  fireEvent.click(await screen.findByRole('button', { name: 'Not now' }));
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Write the note' })).toBeNull());
  expect(mockPost).toHaveBeenCalledWith('/errands/aside', { node_id: 41 });
  expect(screen.getByText(LINE)).toBeInTheDocument();
});

test('once the note exists the offer leads to it', async () => {
  await open(REPLY, [{ name: 'propose_errand', status: 'success', apply_status: 'completed', errand_id: 7 }]);
  expect(await screen.findByRole('link', { name: 'Open the errand' })).toHaveAttribute('href', '/errands/7');
  expect(screen.queryByRole('button', { name: 'Write the note' })).toBeNull();
});

test('with errands off the reply is plain text, nothing is hidden', async () => {
  await open(REPLY, null);
  expect(screen.getByText('Errand')).toBeInTheDocument();
  expect(screen.getByText(LINE)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Write the note' })).toBeNull();
});

test('a proposal in the same reply keeps its card beside the offer', async () => {
  await open(`You put it back again.\n\n### New Tasks\n- [ ] Ring the town hall\n\n### Errand\n${LINE}`, [
    { name: 'propose_todo', status: 'success', apply_status: 'pending_approval' },
    { name: 'propose_errand', status: 'success', apply_status: 'pending_approval' }]);
  expect(await screen.findAllByText(LINE)).toHaveLength(1);
  expect(screen.getByText('Ring the town hall')).toBeInTheDocument();
});

test('under what came back the person says whether it is enough', async () => {
  await open('### What came back\n\nYou would be liable.', [{ name: '_errand', status: 'success', errand_id: 7, part: 'result' }]);
  expect(await screen.findByRole('button', { name: "That's what I needed" })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'The note, and what it looked at' })).toHaveAttribute('href', '/errands/7');
  expect(screen.queryByText(/Actions taken/)).toBeNull();
});

test('under what it means for them too: that is where they see what is missing', async () => {
  await open('You put it back again.', [{ name: '_errand', status: 'success', errand_id: 7, part: 'meaning' }]);
  expect(await screen.findByRole('button', { name: 'Send it again with what is missing' })).toBeInTheDocument();
});

const CAME_BACK = `### What came back

You would be liable.

**How sure this is.** Quite sure.

**In more detail**

- Whoever signs pays.

**What it rests on**

Loore opened these pages: every quoted sentence stands there.

1. Volunteers are free up to a limit.

   “Liable only for intent.”

   [Section 31a](https://law.example/31a)

2. A second one.

**A draft**

> Dear \\[name\\],

**Now yours.** Whether you sign.`;
const RESULT_META = [{ name: '_errand', status: 'success', errand_id: 7, part: 'result' }];

test("under the answer stand Loore's words, then the rest, its long parts folded", async () => {
  mockErrand = { id: 7, state: 'back', fine: false, next_id: null, meaning: 'On 2 December you signed\\.' };
  await open(CAME_BACK, RESULT_META);
  expect(await screen.findByText('What this means for you')).toBeInTheDocument();
  const text = document.body.textContent;
  const order = ['You would be liable.', 'On 2 December you signed.', 'Quite sure.', 'In more detail',
    '2 findings with their sources', 'A draft', 'Whether you sign.', "That's what I needed"];
  expect(order.map((words) => text.indexOf(words))).toEqual(
    order.map((words) => text.indexOf(words)).sort((a, b) => a - b));
  expect(text).not.toMatch(/What it rests on/);
  const folded = [...document.querySelectorAll('details.errand-section')];
  expect(folded.map((el) => [el.open, el.querySelector('summary').textContent])).toEqual([
    [false, 'In more detail'], [false, '2 findings with their sources'], [false, 'A draft']]);
  expect(folded[1].querySelector('a')).toHaveAttribute('href', 'https://law.example/31a');
});

test('while Loore still writes it, the place under the answer says so', async () => {
  mockErrand = { id: 7, state: 'away', step: 'meaning' };
  await open(CAME_BACK, RESULT_META);
  expect(await screen.findByText('Loore is writing it.')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: "That's what I needed" })).toBeNull();
});

test('when the errand was deleted, all of the entry is still there', async () => {
  mockErrand = null;
  await open(CAME_BACK, RESULT_META);
  expect(await screen.findByText('2 findings with their sources')).toBeInTheDocument();
  expect(screen.queryByText('What this means for you')).toBeNull();
});
