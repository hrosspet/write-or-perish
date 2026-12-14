// Peter, 2026-12-14: "account ai usage None means no AI requests go out".
// While the account's Default AI usage is None the writing form offers no
// Chat or Train (the server's sentence says why), a new entry is None even
// where a Chat choice is remembered, an entry already marked Chat keeps
// and shows its mark, and Record and Upload are off, naming the Account
// page's setting. An account that allows AI is unchanged.
let mockAccount = 'none';
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({
    user: {
      id: 1, username: 'u', default_ai_usage: mockAccount,
      default_privacy_level: 'private', voice_mode_enabled: true,
    },
  }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn() }),
}));
jest.mock('./StreamingMicButton', () => ({
  __esModule: true,
  default: ({ disabled }) => <button type="button" disabled={disabled}>Record</button>,
}));
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: jest.fn(() => Promise.resolve({ data: {} })),
    put: jest.fn(() => Promise.resolve({ data: { node: {} } })),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));

import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm, { AUDIO_NEEDS_AI_ACCOUNT } from './NodeForm';
import { ACCOUNT_AI_OFF_TEXT, accountAiOff } from '../utils/aiUsage';

beforeEach(() => {
  mockAccount = 'none';
  localStorage.clear();
  mockGet.mockReset();
  mockGet.mockRejectedValue({ response: { status: 404 } });
});

const aiUsageSelect = () => screen.getAllByRole('combobox')
  .find((s) => [...s.options].some((o) => o.value === 'none'));
const values = (select) => [...select.options].map((o) => o.value);

const renderNew = () => render(
  <MemoryRouter><NodeForm onSuccess={jest.fn()} /></MemoryRouter>);

test('the sentence is the server\'s', () => {
  expect(ACCOUNT_AI_OFF_TEXT).toBe(
    "Your account's AI usage is set to None, so nothing is sent to an AI. "
    + 'You can change this on your Account page.');
  expect(accountAiOff({ default_ai_usage: 'none' })).toBe(true);
  expect(accountAiOff({ default_ai_usage: 'chat' })).toBe(false);
  expect(accountAiOff({})).toBe(false);
  expect(accountAiOff(null)).toBe(false);
});

test('a new entry is None, offers no Chat or Train, and says why', () => {
  localStorage.setItem('loore_last_ai_usage', 'chat');
  renderNew();
  const select = aiUsageSelect();
  expect(select.value).toBe('none');
  expect(values(select)).toEqual(['none']);
  expect(screen.getByText(ACCOUNT_AI_OFF_TEXT)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Record' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Upload' }).parentElement)
    .toHaveAttribute('title', AUDIO_NEEDS_AI_ACCOUNT);
});

test('an entry marked Chat keeps and shows its mark; nothing can be recorded', () => {
  render(
    <MemoryRouter>
      <NodeForm editMode nodeId={7} initialContent="older entry"
        initialPrivacyLevel="private" initialAiUsage="chat" onSuccess={jest.fn()} />
    </MemoryRouter>,
  );
  const select = aiUsageSelect();
  expect(select.value).toBe('chat');
  expect(values(select)).toEqual(['none', 'chat']);
  expect(screen.getByText(ACCOUNT_AI_OFF_TEXT)).toBeInTheDocument();
});

test('a reply keeps its thread\'s setting; nothing can be recorded', async () => {
  // Nothing is sent while the account is None; the thread works again once
  // the account allows AI.
  mockGet.mockImplementation((url) => (url === '/nodes/7'
    ? Promise.resolve({ data: {
      id: 7, privacy_level: 'private', ai_usage: 'chat', reply_ai_usage: 'chat',
      user: { id: 1 }, node_type: 'user',
    } })
    : Promise.reject({ response: { status: 404 } })));
  render(<MemoryRouter><NodeForm parentId={7} onSuccess={jest.fn()} /></MemoryRouter>);
  await waitFor(() => expect(aiUsageSelect().value).toBe('chat'));
  expect(values(aiUsageSelect())).toEqual(['none', 'chat']);
  expect(screen.getByRole('button', { name: 'Record' })).toBeDisabled();
});

test('control: an account that allows AI offers every value', () => {
  mockAccount = 'chat';
  renderNew();
  const select = aiUsageSelect();
  expect(select.value).toBe('chat');
  expect(values(select)).toEqual(['none', 'chat', 'train']);
  expect(screen.queryByText(ACCOUNT_AI_OFF_TEXT)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Record' })).not.toBeDisabled();
});
