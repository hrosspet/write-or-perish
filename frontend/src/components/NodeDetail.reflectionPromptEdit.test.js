// First letters (Peter, 2026-12-18): the first reflection's prompt stays
// collapsed in its thread, its beginning shown and the whole of it one
// press away, and the person edits it there as any thread's prompt: Edit,
// the "for this thread only" question, then the edit form, which detaches
// the prompt version (nodes.py detach_prompt).
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: jest.fn(() => new Promise(() => {})),
    put: jest.fn(() => Promise.resolve({ data: {} })),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));
let mockUser = null;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, setUser: () => {} }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn(), removeToast: () => {} }),
}));
jest.mock('../hooks/useSSE', () => ({
  useLlmTextStream: () => ({ text: '', done: false }),
}));
jest.mock('./NodeForm', () => () => <div data-testid="reply-form" />);
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('./NodeFormModal', () => ({ nodeFormProps }) => (
  <div
    data-testid="edit-form"
    data-node={String(nodeFormProps.nodeId)}
    data-detach={String(!!nodeFormProps.detachPrompt)}
  >
    {nodeFormProps.initialContent}
  </div>
));
jest.mock('./ModelSelector', () => () => null);
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./FeedPicks', () => () => null);
jest.mock('./NodeFooter', () => ({ children }) => <div>{children}</div>);
jest.mock('./QuotedContent', () => ({ content }) => <div>{content}</div>);

import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});

const STARTED = {
  state: 'running', days: 14, started_at: '2026-12-10T10:00:00Z',
  ends_at: '2026-12-24T10:00:00Z', ending_soon: false, price: null,
};

const mara = {
  id: 1, username: 'mara', approved: true, craft_mode: false, is_admin: false,
  glean_enabled: false, payments_enabled: true,
  subscription: { state: 'none', ai_replies: true },
  cohort: { role: 'invited', code: 'CODE1234' }, free_period: STARTED,
};

// Her filled prompt: long enough that the card shows its beginning only.
const PROMPT = 'You are talking with Mara, whom Peter invited with a letter.\n'
  + 'This is her first conversation in Loore, and it is private.\n'
  + 'The letter written for her:\n'
  + 'Dear Mara, I read your thread on boats and on the tools you build. '.repeat(6)
  + '\nWhen she is ready, ask her: What would you build if nobody watched?';

const root = {
  id: 1, username: 'mara', user_id: 1, node_type: 'user', content: PROMPT,
  is_system_prompt: true, prompt_key: 'cohort_first_reflection',
  prompt_title: 'First reflection', prompt_version_number: 1,
  context_artifacts: { prompt: { id: 7, title: 'First reflection', version_number: 1,
    prompt_key: 'cohort_first_reflection' } },
  ai_usage: 'chat', privacy_level: 'private', child_count: 1,
};

// The first message, open on its page under the prompt.
const opening = {
  id: 2, node_type: 'llm', llm_model: 'gpt-6-luna', llm_task_status: 'completed',
  user: { id: 9, username: 'gpt-6-luna' }, user_id: 9, parent_user_id: 1,
  content: 'Welcome. Are you ready?', ai_usage: 'chat', privacy_level: 'private',
  ancestors: [root],
  children: [], child_count: 0, in_read_thread: false, read_reply_above: false,
  glean_thread: false, thread_length: null,
};

async function openReflection() {
  mockUser = mara;
  mockGet.mockReset();
  mockGet.mockImplementation((url) => {
    if (url === '/nodes/2') return Promise.resolve({ data: opening });
    if (url === '/nodes/1') return Promise.resolve({ data: { ...root, children: [] } });
    return Promise.resolve({ data: {} });
  });
  render(
    <MemoryRouter initialEntries={['/node/2']}>
      <Routes>
        <Route path="/node/:id" element={<NodeDetailWrapper />} />
      </Routes>
    </MemoryRouter>,
  );
  await screen.findByText('Welcome. Are you ready?');
}

test('the prompt shows collapsed, its beginning and a way to open it whole', async () => {
  await openReflection();
  expect(screen.getByText(/You are talking with Mara/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Expand preview' })).toBeInTheDocument();
});

test('she edits the prompt in the thread, for this thread only', async () => {
  await openReflection();
  // The prompt's card is the first in the thread: its menu is the first.
  fireEvent.click(screen.getAllByRole('button', { name: 'More actions' })[0]);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
  });
  expect(await screen.findByText('Edit prompt for this thread only?')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Edit for this thread' }));
  const form = await screen.findByTestId('edit-form');
  expect(form).toHaveAttribute('data-node', '1');
  expect(form).toHaveAttribute('data-detach', 'true');
  expect(form.textContent).toContain('What would you build if nobody watched?');
});
