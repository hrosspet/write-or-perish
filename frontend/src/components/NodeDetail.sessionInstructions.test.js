// Loore's instruction text stands in a Text or Voice thread as one line that
// opens it, for somebody without craft mode (A.242); with craft mode it is
// the card it was. Deleting the last entry takes the line along.
const mockGet = jest.fn();
const mockDelete = jest.fn();
const mockToast = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...args) => mockGet(...args),
    post: jest.fn(() => new Promise(() => {})),
    put: jest.fn(() => Promise.resolve({ data: {} })),
    delete: (...args) => mockDelete(...args),
  },
}));
let mockUser = null;
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, setUser: () => {} }),
}));
jest.mock('../contexts/ToastContext', () => ({
  useToast: () => ({ addToast: mockToast, removeToast: () => {} }),
}));
jest.mock('../hooks/useSSE', () => ({
  useLlmTextStream: () => ({ text: '', done: false }),
}));
jest.mock('./NodeForm', () => () => <div data-testid="reply-form" />);
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
let mockForm = null;
jest.mock('./NodeFormModal', () => ({ nodeFormProps }) => {
  mockForm = nodeFormProps;
  return null;
});
jest.mock('./ModelSelector', () => () => null);
jest.mock('./SpeakerIcon', () => () => null);
jest.mock('./DownloadAudioIcon', () => () => null);
jest.mock('./FeedPicks', () => () => null);
jest.mock('./QuotedContent', () => ({ content }) => <div>{content}</div>);

import React from 'react';
import { render, screen, fireEvent, act, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import NodeDetailWrapper from './NodeDetailWrapper';

beforeAll(() => { Element.prototype.scrollIntoView = () => {}; });

const LINE = "Loore's instructions for this session";
const user = (extra) => ({
  id: 1, username: 'ines', approved: true, craft_mode: false, is_admin: false, ...extra,
});
const base = {
  username: 'ines', user: { id: 1, username: 'ines' }, user_id: 1, node_type: 'user',
  ai_usage: 'chat', privacy_level: 'private', child_count: 1,
};
const prompt = {
  ...base, id: 1, content: 'Loore is a personal AI platform where users build a body of text.',
  is_system_prompt: true, prompt_key: 'textmode', prompt_title: 'Text Mode',
  prompt_version_number: 3, user_prompt_id: 7, instructions_by_loore: true,
  context_artifacts: { prompt: { id: 7, title: 'Text Mode', version_number: 3, prompt_key: 'textmode' } },
};
const entry = {
  ...base, id: 2, content: 'Nets again tomorrow.', is_system_prompt: false, prompt_key: null,
  ancestors: [prompt], children: [], child_count: 0,
  in_read_thread: false, read_reply_above: false, glean_thread: false, thread_length: null,
};

async function open(node, viewer = user(), others = {}) {
  mockUser = viewer;
  const byUrl = { [`/nodes/${node.id}`]: node, ...others };
  mockGet.mockReset();
  mockDelete.mockReset();
  mockToast.mockReset();
  mockGet.mockImplementation((url) => Promise.resolve({ data: byUrl[url] || {} }));
  render(
    <MemoryRouter initialEntries={[`/node/${node.id}`]}>
      <Routes>
        <Route path="/node/:id" element={<NodeDetailWrapper />} />
        <Route path="/log" element={<div>the log</div>} />
      </Routes>
    </MemoryRouter>,
  );
  await screen.findByText(node.content);
}

async function deleteTheEntry() {
  const menus = screen.getAllByRole('button', { name: 'More actions' });
  fireEvent.click(menus[menus.length - 1]);
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  await act(async () => {
    fireEvent.click(screen.getAllByRole('button', { name: 'Delete' }).pop());
  });
}

test('one line in place of the card, a link to the entry itself', async () => {
  await open(entry, user(), { '/nodes/1': { ...prompt, ancestors: [], children: [] } });
  const line = screen.getByRole('link', { name: LINE });
  expect(line).toHaveAttribute('href', '/node/1');
  expect(screen.queryByText(/personal AI platform/)).not.toBeInTheDocument();

  await act(async () => { fireEvent.click(line); });
  expect(await screen.findByText(/personal AI platform/)).toBeInTheDocument();
  // Its page says what it is, and has its Edit and Delete.
  expect(screen.getByText(LINE)).toBeInTheDocument();
  expect(screen.queryByText(/Text Mode v3/)).not.toBeInTheDocument();
  // Nobody but Loore wrote it.
  expect(screen.getByRole('link', { name: 'Loore' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'ines' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Edit' })); });
  expect(await screen.findByText('Edit prompt for this thread only?')).toBeInTheDocument();
});

// The server says whose text it is: a version saved on the Prompts page is
// linked to the thread as Loore's is, and is the person's.
test("instructions the person wrote are called theirs, in the thread and on their page", async () => {
  const mine = { ...prompt, content: 'My own words.', instructions_by_loore: false };
  await open({ ...entry, ancestors: [mine] }, user(), { '/nodes/1': { ...mine, ancestors: [], children: [] } });
  const line = screen.getByRole('link', { name: 'Your instructions for this session' });
  await act(async () => { fireEvent.click(line); });
  expect(await screen.findByText('My own words.')).toBeInTheDocument();
  expect(screen.getByText('Your instructions for this session')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'ines' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Loore' })).not.toBeInTheDocument();
});

test.each([
  [false, "ines's instructions for this session"],
  [true, LINE],
])("in somebody else's public thread, written by Loore %s: under the person's name", async (byLoore, words) => {
  const shared = { ...prompt, privacy_level: 'public', instructions_by_loore: byLoore };
  const viewer = user({ id: 2, username: 'bo' });
  await open({ ...entry, privacy_level: 'public', ancestors: [shared] }, viewer,
    { '/nodes/1': { ...shared, ancestors: [], children: [] } });
  await act(async () => { fireEvent.click(screen.getByRole('link', { name: words })); });
  expect(await screen.findByText(/personal AI platform/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'ines' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Loore' })).not.toBeInTheDocument();
});

test('with craft mode the card, as before', async () => {
  await open(entry, user({ craft_mode: true }));
  expect(screen.getByText(/personal AI platform/)).toBeInTheDocument();
  expect(screen.queryByText(LINE)).not.toBeInTheDocument();
});

test('the line stands where a session was continued under another entry', async () => {
  await open({
    ...entry, id: 5, content: 'An older entry.', ancestors: [],
    children: [{ ...prompt, children: [{ ...entry, ancestors: undefined }] }],
  });
  expect(screen.getByRole('link', { name: LINE })).toBeInTheDocument();
  expect(screen.getByText('Nets again tomorrow.')).toBeInTheDocument();
  expect(screen.queryByText(/personal AI platform/)).not.toBeInTheDocument();
});

test.each([
  ["Glean's entry", { prompt_key: 'read_thread', prompt_title: 'Glean' }],
  ['the first reflection', { prompt_key: 'cohort_first_reflection' }],
])('%s stays a card', async (_name, fields) => {
  await open({ ...entry, ancestors: [{ ...prompt, ...fields }] });
  expect(screen.getByText(/personal AI platform/)).toBeInTheDocument();
  expect(screen.queryByText(LINE)).not.toBeInTheDocument();
});

test('the last entry takes the instructions along, without a second question', async () => {
  await open(entry);
  mockDelete.mockResolvedValue({ data: { scheduled: 2, orphaned_prompt_deleted: 1 } });
  await deleteTheEntry();
  expect(mockDelete).toHaveBeenCalledWith('/nodes/2', {
    params: { delete_descendants: false, delete_orphaned_prompt: 'unchanged' },
  });
  expect(mockGet).not.toHaveBeenCalledWith('/nodes/2/delete-impact', expect.anything());
  expect(await screen.findByText('the log')).toBeInTheDocument();
  expect(mockToast).toHaveBeenCalledWith(
    "Deleted, with Loore's instructions for the session.", 3000);
});

test('with something else left in the session the page goes to the Log, not to the instructions', async () => {
  await open(entry);
  mockDelete.mockResolvedValue({ data: { scheduled: 1, orphaned_prompt_deleted: null } });
  await deleteTheEntry();
  expect(await screen.findByText('the log')).toBeInTheDocument();
  expect(mockToast).toHaveBeenCalledWith('Deleted.', 3000);
});

test('instructions changed for this thread are asked about by the name on the page', async () => {
  await open(
    { ...entry, ancestors: [{
      ...prompt, prompt_title: null, user_prompt_id: null, instructions_by_loore: false,
    }] },
    user(), { '/nodes/2/delete-impact': { orphaned_system_prompt_id: 1 } },
  );
  await deleteTheEntry();
  expect(await screen.findByText('Delete your instructions too?')).toBeInTheDocument();
  mockDelete.mockResolvedValue({ data: { scheduled: 1, orphaned_prompt_deleted: null } });
  await act(async () => { fireEvent.click(screen.getByText('Keep your instructions')); });
  await waitFor(() => expect(mockDelete).toHaveBeenCalledWith('/nodes/2', {
    params: { delete_descendants: false, delete_orphaned_prompt: false },
  }));
});

test('instructions changed in another tab meanwhile are asked about, before anything is deleted', async () => {
  const changed = { ...prompt, prompt_title: null, user_prompt_id: null, instructions_by_loore: false };
  await open(entry);
  mockGet.mockImplementation((url) => (url === '/nodes/2'
    ? Promise.resolve({ data: { ...entry, ancestors: [changed] } })
    : Promise.reject(new Error(`unexpected GET ${url}`))));
  mockDelete.mockRejectedValueOnce(
    { response: { status: 409, data: { code: 'instructions_changed' } } });
  await deleteTheEntry();
  expect(await screen.findByText('Delete your instructions too?')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Your instructions for this session' })).toBeInTheDocument();
  expect(mockToast).not.toHaveBeenCalled();
  mockDelete.mockResolvedValue({ data: { scheduled: 2, orphaned_prompt_deleted: 1 } });
  await act(async () => { fireEvent.click(screen.getByText('Also delete your instructions')); });
  expect(mockDelete).toHaveBeenLastCalledWith('/nodes/2', {
    params: { delete_descendants: false, delete_orphaned_prompt: true },
  });
  expect(mockToast).toHaveBeenCalledWith(
    'Deleted, with your instructions for the session.', 3000);
});

test('with craft mode the question about the system prompt stays', async () => {
  await open(entry, user({ craft_mode: true }), {
    '/nodes/2/delete-impact': { orphaned_system_prompt_id: 1 },
  });
  await deleteTheEntry();
  expect(await screen.findByText('Delete the system prompt too?')).toBeInTheDocument();
  mockDelete.mockResolvedValue({ data: { scheduled: 2, orphaned_prompt_deleted: 1 } });
  await act(async () => { fireEvent.click(screen.getByText('Also delete the system prompt')); });
  expect(await screen.findByText('the log')).toBeInTheDocument();
  expect(mockToast).toHaveBeenCalledWith('Deleted, with the system prompt.', 3000);
});

test('a deletion the server refuses leaves the page as it is and says so', async () => {
  await open(entry);
  mockDelete.mockRejectedValue(new Error('offline'));
  await deleteTheEntry();
  expect(mockToast).toHaveBeenCalledWith('This could not be deleted. Please try again.', 8000);
  expect(screen.getByText('Nets again tomorrow.')).toBeInTheDocument();
});

// Which other entries seem to be about the same (A.243): the line itself is
// tested in SameMatterNote.test.js.
const lineAfter = (words) => expect(mockToast).toHaveBeenLastCalledWith(
  expect.objectContaining({ props: expect.objectContaining({ done: words, takenBack: 2 }) }),
  null);

test('after a deletion the server is asked about other entries', async () => {
  const found = { '/same-matter/2': { ids: [9], replies: 0, more: false } };
  await open(entry, user(), found);
  mockDelete.mockResolvedValue({
    data: { scheduled: 2, orphaned_prompt_deleted: 1, ask_same_matter: true } });
  await deleteTheEntry();
  lineAfter("Deleted, with Loore's instructions for the session.");
});

test('after AI usage None', async () => {
  await open(entry, user(), {
    '/same-matter/2': { ids: [9], replies: 0, more: false } });
  fireEvent.click(screen.getAllByRole('button', { name: 'More actions' }).pop());
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Edit' })); });
  await act(async () => mockForm.onSuccess(
    { node: { ai_usage: 'none' }, ask_same_matter: true }));
  lineAfter('Loore no longer reads this entry.');
});
