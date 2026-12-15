// First letters (#849): after the free days end, the first reflection is
// read, and the reply form gives way to the way to subscribe, only while
// the account is not let in (subscription state "none"), when the server
// refuses a new turn. Review of #897: an account that subscribed after its
// free days and then cancelled ("lapsed") writes as before, and so does
// one subscribed now; both keep the reply form.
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

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});

const ENDED = {
  state: 'ended', days: 14, started_at: '2026-11-26T10:00:00Z',
  ends_at: '2026-12-10T10:00:00Z', ending_soon: false, price: null,
};

const person = (subscription) => ({
  id: 1, username: 'mara', approved: true, craft_mode: false, is_admin: false,
  glean_enabled: false, payments_enabled: true, subscription,
  cohort: { role: 'invited', code: 'CODE1234' }, free_period: ENDED,
});

// The first reflection's first message, completed, open on its page.
const opening = {
  id: 2, node_type: 'llm', llm_model: 'gpt-6-luna', llm_task_status: 'completed',
  user: { id: 9, username: 'gpt-6-luna' }, user_id: 9, parent_user_id: 1,
  content: 'Welcome. Are you ready?', ai_usage: 'chat', privacy_level: 'private',
  ancestors: [{
    id: 1, username: 'mara', user_id: 1, node_type: 'user', content: 'The prompt',
    is_system_prompt: true, prompt_key: 'cohort_first_reflection', ai_usage: 'chat',
    privacy_level: 'private', child_count: 1,
  }],
  children: [], child_count: 0, in_read_thread: false, read_reply_above: false,
  glean_thread: false, thread_length: null,
};

async function openReflection(user) {
  mockUser = user;
  mockGet.mockReset();
  mockGet.mockImplementation((url) => (url === '/nodes/2'
    ? Promise.resolve({ data: opening })
    : Promise.resolve({ data: {} })));
  render(
    <MemoryRouter initialEntries={['/node/2']}>
      <Routes>
        <Route path="/node/:id" element={<NodeDetailWrapper />} />
      </Routes>
    </MemoryRouter>,
  );
  await screen.findByText('Welcome. Are you ready?');
}

test('not let in after the free days: the way to subscribe in the reply form\'s place', async () => {
  await openReflection(person({ state: 'none', ai_replies: false }));
  expect(screen.getByTestId('first-reflection-ended')).toBeInTheDocument();
  expect(screen.queryByTestId('reply-form')).toBeNull();
});

test('subscribed after the free days, then cancelled ("lapsed"): the reply form stays', async () => {
  await openReflection(person({ state: 'lapsed', status: 'ended', ai_replies: false }));
  expect(screen.getByTestId('reply-form')).toBeInTheDocument();
  expect(screen.queryByTestId('first-reflection-ended')).toBeNull();
});

test('subscribed now after the free days: the reply form stays', async () => {
  await openReflection(person({ state: 'active', status: 'active', ai_replies: true }));
  expect(screen.getByTestId('reply-form')).toBeInTheDocument();
  expect(screen.queryByTestId('first-reflection-ended')).toBeNull();
});
