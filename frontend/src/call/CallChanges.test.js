import React from 'react';
import {
  act, fireEvent, render, screen,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../api';
import CallChanges from './CallChanges';

jest.mock('../api', () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn(), put: jest.fn() } }));

const TEXT = 'Here you are.\n\n### Completed\n- Water the plants\n\n### New Tasks\n- Buy milk\n'
  + '\n### Feedback\nThe button is hard to find.';
const PROPOSAL = {
  node_id: 12,
  content: TEXT,
  kinds: ['propose_todo'],
  tool_calls_meta: [{ name: 'propose_todo', apply_status: 'pending_approval' },
    { name: 'propose_feedback', apply_status: 'superseded' }],
};
const HELD = {
  proposals: [], changes: [], look: jest.fn(), edit: jest.fn(),
};
const show = (held, approvals = null) => render(
  <MemoryRouter>
    <CallChanges held={{ ...HELD, ...held }} approvals={approvals} onError={jest.fn()} />
  </MemoryRouter>);

beforeEach(() => { jest.clearAllMocks(); });

test('nothing when nothing changes', () => {
  const { container } = show({});
  expect(container.innerHTML).toBe('');
});

test('a quiet line for each text that is being written', () => {
  show({ changes: [{ kind: 'memory', state: 'writing', text: 'Updating memory…' }] });
  expect(screen.getByText('Updating memory…')).toHaveAttribute('data-state', 'writing');
  // Not read out: Loore may be speaking.
  expect(screen.queryByRole('status')).toBeNull();
});

test('a proposal as it looks everywhere, unfolded, with its button; only the living kind', async () => {
  api.post.mockResolvedValue({ data: {} });
  show({ proposals: [PROPOSAL] });
  expect(screen.getByText('Buy milk')).toBeInTheDocument();
  expect(screen.getByText('Water the plants')).toBeInTheDocument();
  expect(screen.queryByText('The button is hard to find.')).toBeNull();
  expect(screen.queryByText('Here you are.')).toBeNull();
  await act(async () => { fireEvent.click(screen.getByText('Apply changes to my Todo')); });
  expect(api.post).toHaveBeenCalledWith('/todo/apply-draft', { llm_node_id: 12 });
  expect(screen.getByText('Todo update started…')).toBeInTheDocument();
});

test('a yes that was said shows there too', () => {
  show({ proposals: [{ ...PROPOSAL, tool_calls_meta: [{ name: 'propose_todo', apply_status: 'started' }] }] });
  expect(screen.getByText('Todo update started…')).toBeInTheDocument();
  expect(screen.queryByText('Apply changes to my Todo')).toBeNull();
});

test('a change that waits because of text others wrote: approved or rejected there', () => {
  const item = {
    id: 3, node_id: 12, tool: 'update_artifact', kinds: ['saved_reference'], title: 'Update your Intentions',
    lines: [{ type: 'add', text: 'Swim.' }],
  };
  const decide = jest.fn((_, approve, onDecided) => onDecided());
  show({}, { pending: [item], busy: {}, errors: {}, decide });
  expect(screen.getByText(/text you didn't write \(a saved reference\)/)).toBeInTheDocument();
  fireEvent.click(screen.getByText('Approve'));
  expect(decide).toHaveBeenCalledWith(item, true, expect.any(Function));
  expect(HELD.look).toHaveBeenCalled();
});
