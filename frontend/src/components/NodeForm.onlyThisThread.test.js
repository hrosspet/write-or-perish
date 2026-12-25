// "Loore reads only this thread": the tick beside "Who can read this",
// what it sends, and what an AI reply was written with at the moment it
// is shared.
let mockUser;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: jest.fn() }),
}));
jest.mock('./StreamingMicButton', () => ({ __esModule: true, default: () => null }));
const mockGet = jest.fn();
const mockPost = jest.fn();
const mockPut = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: (...a) => mockPost(...a),
    put: (...a) => mockPut(...a),
    delete: jest.fn(() => Promise.resolve({ data: {} })),
  },
}));

import React, { createRef } from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import NodeForm from './NodeForm';

const TICK = 'Loore reads only this thread';
const STATEMENT = 'Loore wrote this with your profile and one of your private entries in view.';

let answer;
beforeEach(() => {
  localStorage.clear();
  mockGet.mockReset();
  mockPost.mockReset();
  mockPut.mockReset();
  mockUser = {
    id: 1, username: 'anna', default_ai_usage: 'chat', circles_enabled: true,
  };
  answer = {
    audience: {
      is_entry: true, is_author: true, circle_ids: [], usernames: ['ben'],
      reads_only_thread: false,
    },
    thread_path: null,
  };
  mockGet.mockImplementation((url) => {
    if (url === '/nodes/30/audience') return Promise.resolve({ data: answer });
    if (url === '/circles') return Promise.resolve({ data: { circles: [] } });
    return Promise.reject({ response: { status: 404 } });
  });
  mockPost.mockResolvedValue({ data: { readers: ['ben'] } });
  mockPut.mockResolvedValue({ data: { node: { id: 30 } } });
});

// The picker is drawn anew once the entry's audience has arrived.
const tick = async () => {
  await waitFor(() => expect(mockGet).toHaveBeenCalledWith('/nodes/30/audience'));
  await act(async () => {});
  // Who that resolves to: checked again when it is saved.
  await screen.findByText(/^@ben can read this/);
  return screen.findByLabelText(TICK);
};
const renderEdit = (props = {}) => {
  const ref = createRef();
  render(
    <MemoryRouter>
      <NodeForm
        ref={ref} editMode nodeId={30} initialContent="An entry."
        initialPrivacyLevel="circles" initialAiUsage="chat"
        onSuccess={() => {}} {...props}
      />
    </MemoryRouter>,
  );
  return ref;
};
const save = async (ref) => {
  await act(async () => { await ref.current.submit(); });
  await waitFor(() => expect(mockPut).toHaveBeenCalledTimes(1));
  return mockPut.mock.calls[0][1];
};

test('the tick is off, says what it does, and is sent when set', async () => {
  const ref = renderEdit();
  const box = await tick();
  expect(box).not.toBeChecked();
  expect(screen.getByText(/gets an answer written from this thread alone/))
    .toBeInTheDocument();
  await act(async () => { fireEvent.click(box); });
  expect(await save(ref)).toMatchObject({
    circle_usernames: ['ben'], circle_reads_only_thread: true,
  });
});

test('"Discard draft" returns the people and the tick the entry has', async () => {
  const ref = renderEdit();
  fireEvent.click(await tick());
  const names = () => screen.getByLabelText('Or name people for this entry only');
  fireEvent.change(names(), { target: { value: '@ben, @chidi' } });
  fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'Another text.' } });
  fireEvent.click(await screen.findByText('Discard draft'));
  await waitFor(() => expect(names()).toHaveValue('@ben'));
  expect(screen.getByLabelText(TICK)).not.toBeChecked();
  await screen.findByText(/^@ben can read this/);
  const body = await save(ref);
  expect(body).toMatchObject({ content: 'An entry.', circle_usernames: ['ben'] });
  expect(body).not.toHaveProperty('circle_reads_only_thread');
});

// The tick is the thread's: it asks nothing about the replies.
test('setting it on an entry with replies does not ask about them', async () => {
  const ref = renderEdit({ hasChildren: true });
  fireEvent.click(await tick());
  expect(await save(ref)).toMatchObject({ circle_reads_only_thread: true });
  expect(screen.queryByText('Apply to replies too?')).toBeNull();
});

test('the saved tick is shown, and taking it away is sent', async () => {
  answer.audience.reads_only_thread = true;
  const ref = renderEdit();
  const box = await tick();
  expect(box).toBeChecked();
  await act(async () => { fireEvent.click(box); });
  expect(await save(ref)).toMatchObject({ circle_reads_only_thread: false });
});

test('an entry that never had it sends nothing about it', async () => {
  const ref = renderEdit();
  await tick();
  expect(await save(ref)).not.toHaveProperty('circle_reads_only_thread');
});

test('an AI reply says what it was written with once others are to read it', async () => {
  answer = { audience: null, thread_path: null, written_with: STATEMENT };
  renderEdit({ aiReply: true, initialPrivacyLevel: 'private' });
  const circles = await screen.findByRole('button', { name: 'Circles' });
  expect(screen.queryByText(STATEMENT)).toBeNull();
  await act(async () => { fireEvent.click(circles); });
  expect(await screen.findByText(STATEMENT)).toBeInTheDocument();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Only me' })); });
  expect(screen.queryByText(STATEMENT)).toBeNull();
});
