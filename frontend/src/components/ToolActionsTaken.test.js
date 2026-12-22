// "Actions taken" under an AI reply. Its owner gets every detail of each
// action (search query, links, artifact kind); anyone else gets each
// action's name and outcome from the server and sees a line that names
// the action and links nowhere.
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('../api', () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn(), put: jest.fn() } }));

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ToolActionsTaken from './ToolActionsTaken';
import ProposalInline from './ProposalInline';
import api from '../api';

const renderActions = (props) => render(
  <MemoryRouter>
    <ToolActionsTaken expanded onToggle={() => {}} {...props} />
  </MemoryRouter>,
);

// The shape the server sends someone who is not the reply's owner.
const SHARED = [
  { name: 'semantic_search', status: 'success' },
  { name: 'read_full', status: 'success' },
  { name: 'read_full', status: 'error' },
  { name: 'update_artifact', status: 'success' },
  { name: 'read_artifact', status: 'success' },
  { name: 'read_todo', status: 'success' },
  { name: 'apply_todo_changes', status: 'success' },
  { name: 'apply_share', status: 'success' },
  { name: 'propose_todo', status: 'success' },
  { name: '_batch', status: 'ended' },
  { name: '_mode' },
];

test('someone else sees one plain line per action, with no links', () => {
  const { container } = renderActions({ toolCallsMeta: SHARED, detailed: false });
  expect(screen.getByText(/Actions taken \(9\)/)).toBeInTheDocument();
  const lines = Array.from(container.querySelectorAll('button ~ div > div'))
    .map(el => el.textContent);
  expect(lines).toEqual([
    '✓ Searched archive & references',
    '✓ Read in full',
    '✗ Read in full (failed)',
    '✓ Wrote an artifact',
    '✓ Read an artifact',
    '✓ Read the todo list',
    '✓ Todo changes confirmed',
    '✓ Share saved as a draft',
    '✓ Todo update proposed',
  ]);
  expect(container.querySelector('a')).toBeNull();
  expect(container.textContent).not.toMatch(/undefined|entry #/);
});

test('the owner sees the details and links as before', () => {
  const { container } = renderActions({
    detailed: true,
    toolCallsMeta: [
      { name: 'semantic_search', status: 'success', query: 'my sister' },
      { name: 'read_full', status: 'success', kind: 'external', ref_id: 7,
        url: 'https://x.com/a/status/1', author_handle: 'a' },
      { name: 'read_full', status: 'success', kind: 'node', ref_id: 9001 },
      { name: 'update_artifact', status: 'success', kind: 'memory', created: true },
      { name: 'read_artifact', status: 'error', kind: 'plans', error: 'No readable artifact' },
      { name: '_client', client: 'web' },
    ],
  });
  expect(screen.getByText(/Actions taken \(5\)/)).toBeInTheDocument();
  expect(container.textContent).toContain('“my sister”');
  expect(screen.getByText("@a's post").closest('a'))
    .toHaveAttribute('href', 'https://x.com/a/status/1');
  expect(screen.getByText('entry #9001').closest('a'))
    .toHaveAttribute('href', '/node/9001');
  expect(container.textContent).toContain('Created artifact memory');
  expect(container.textContent).toContain('— No readable artifact');
});

test('the owner sees a todo read as a link to the todo list, old and new', () => {
  // read_artifact on 'todo' since #218; read_todo in replies from before.
  const { container } = renderActions({
    detailed: true,
    toolCallsMeta: [
      { name: 'read_artifact', status: 'success', kind: 'todo', todo_id: 3 },
      { name: 'read_todo', status: 'success', todo_id: 2 },
    ],
  });
  const lines = Array.from(container.querySelectorAll('button ~ div > div'))
    .map(el => el.textContent);
  expect(lines).toEqual(['✓ Read todo list', '✓ Read todo list']);
  const hrefs = Array.from(container.querySelectorAll('a')).map(a => a.getAttribute('href'));
  expect(hrefs).toEqual(['/todo', '/todo']);
});

test('nothing to show: no block', () => {
  const { container } = renderActions({ toolCallsMeta: [{ name: '_mode' }], detailed: false });
  expect(container).toBeEmptyDOMElement();
  const none = renderActions({ toolCallsMeta: null, detailed: false });
  expect(none.container).toBeEmptyDOMElement();
});

test('collapsed: only the count', () => {
  render(
    <MemoryRouter>
      <ToolActionsTaken toolCallsMeta={SHARED} detailed={false} expanded={false} onToggle={() => {}} />
    </MemoryRouter>,
  );
  expect(screen.getByText(/Actions taken \(9\)/)).toBeInTheDocument();
  expect(screen.queryByText(/Read in full/)).toBeNull();
});

// A proposal in someone else's reply: its text shows, its accept buttons
// and their status do not.
const PROPOSAL = [
  'Here is what I would change.',
  '### Completed',
  '- Call the bank',
  '### New Tasks',
  '- Book the dentist',
  '### Feedback',
  'Voice mode is lovely.',
  '### Feedback category',
  'praise',
  ':::share insight',
  'A thought worth sharing.',
  ':::',
].join('\n');

test('a proposal shows its accept buttons to the owner only', () => {
  const meta = [{ name: 'propose_todo', status: 'success' }, { name: 'propose_feedback', status: 'success' }];
  const owner = render(
    <MemoryRouter>
      <ProposalInline content={PROPOSAL} nodeId={5} toolCallsMeta={meta} />
    </MemoryRouter>,
  );
  expect(within(owner.container).getByText('Apply changes to my Todo')).toBeInTheDocument();
  expect(within(owner.container).getByText('Send feedback')).toBeInTheDocument();
  expect(within(owner.container).getByText('Save to shares')).toBeInTheDocument();
  owner.unmount();

  const other = render(
    <MemoryRouter>
      <ProposalInline content={PROPOSAL} nodeId={5} toolCallsMeta={meta} canAct={false} />
    </MemoryRouter>,
  );
  expect(other.container.textContent).toContain('Book the dentist');
  expect(other.container.textContent).toContain('Voice mode is lovely.');
  expect(other.container.textContent).toContain('A thought worth sharing.');
  expect(other.container.querySelector('button')?.textContent || '').not.toMatch(/Apply|Send|Save/);
  expect(within(other.container).queryByText(/Apply changes|Send feedback|Save to shares|Todo updated/))
    .toBeNull();
});

// "Show changes" on an artifact write (#604): the owner opens the diff of
// the version the write saved; the server builds it from the stored ids.
const WRITE = {
  name: 'update_artifact', status: 'success', kind: 'memory', created: false,
  artifact_id: 42, previous_artifact_id: 41, version: 13, previous_version: 12,
};

test('the owner opens what an artifact write changed', async () => {
  api.get.mockReset();
  api.get.mockResolvedValue({ data: {
    kind: 'memory', title: 'Memory', version_number: 13, previous_version_number: 12,
    lines: [
      { type: 'same', text: '## Facts' },
      { type: 'del', text: '- has a dog' },
      { type: 'add', text: '- has two dogs' },
    ],
  } });
  const { container } = renderActions({ detailed: true, toolCallsMeta: [WRITE] });
  expect(container.textContent).toContain('Updated artifact memory to v13');
  expect(api.get).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Show changes' }));
  expect(api.get).toHaveBeenCalledWith('/artifacts/versions/42/changes', { params: { from: 41 } });
  await waitFor(() => expect(container.querySelector('[data-diff="add"]')).not.toBeNull());
  expect(container.querySelector('[data-diff="add"]').textContent).toContain('two');
  expect(container.querySelector('[data-diff="del"]').textContent).toContain('a dog');

  // Closing and opening again reuses what was fetched.
  fireEvent.click(screen.getByRole('button', { name: 'Hide changes' }));
  expect(container.querySelector('[data-diff]')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Show changes' }));
  expect(container.querySelector('[data-diff="add"]')).not.toBeNull();
  expect(api.get).toHaveBeenCalledTimes(1);
});

test('a creation asks for its whole text, and a gone version says so', async () => {
  api.get.mockReset();
  api.get.mockRejectedValue({ response: { status: 404 } });
  renderActions({ detailed: true, toolCallsMeta: [{
    ...WRITE, created: true, previous_artifact_id: null, version: 1, previous_version: null,
  }] });
  expect(screen.getByText(/Created artifact/).closest('div').textContent).toContain('as v1');
  fireEvent.click(screen.getByRole('button', { name: 'Show changes' }));
  expect(api.get).toHaveBeenCalledWith('/artifacts/versions/42/changes', { params: undefined });
  expect(await screen.findByText('This version is no longer available.')).toBeInTheDocument();
});

test('no changes to open for someone else, or for a write that failed', () => {
  api.get.mockReset();
  renderActions({ detailed: false, toolCallsMeta: [{ name: 'update_artifact', status: 'success' }] });
  expect(screen.queryByRole('button', { name: 'Show changes' })).toBeNull();
  renderActions({ detailed: true, toolCallsMeta: [{
    name: 'update_artifact', status: 'error', kind: 'memory',
    error: "'memory' changed since v12, now v14. Nothing was saved.",
  }] });
  expect(screen.queryByRole('button', { name: 'Show changes' })).toBeNull();
  expect(api.get).not.toHaveBeenCalled();
});

// Alchemical Mode (A.230): the tools of a meeting.
const MEETING = [
  { name: 'open_passage', status: 'success', section_title: 'On water', link: 'https://example.org/garden#water' },
  { name: 'find_in_book', status: 'success' },
  { name: 'offer_try', status: 'success' },
  { name: 'add_instruction', status: 'success', kind: 'my-instructions-pruning', line: 'a1', input: { key: 's1.1' } },
  { name: 'add_instruction', status: 'success', kind: 'my-instructions-pruning', input: { instead_of: 'a1' } },
  { name: 'already_yours', status: 'success', section_title: 'Open soil', link: 'https://example.org/garden#soil' },
  { name: 'leave_note', status: 'success' },
  { name: 'set_lock', status: 'success', input: { name: 'hive', open: true }, same: false },
  { name: 'set_lock', status: 'success', input: { name: 'hive', open: false }, same: false },
  { name: 'set_lock', status: 'success', input: { name: 'hive', open: true }, same: true },
  { name: 'set_lock', status: 'error' },
];
const linesOf = (container) => Array.from(container.querySelectorAll('button ~ div > div'))
  .map((el) => el.textContent);

test('a meeting: the owner sees the passage with its section, and where the words went', () => {
  const { container } = renderActions({ detailed: true, toolCallsMeta: MEETING });
  expect(linesOf(container)).toEqual([
    '✓ Opened a passage — On water',
    '✓ Looked in the book',
    '✓ Something to try',
    '✓ Added to My instructions',
    '✓ Crossed out a line in My instructions',
    '✓ You had found this yourself — Open soil',
    '✓ Left a note for next time',
    '✓ Opened a locked part',
    '✓ Locked a part',
    '✓ The lock stayed as it was',
    '✗ The lock stayed as it was',
  ]);
  expect(screen.getByRole('link', { name: 'On water' })).toHaveAttribute('href', 'https://example.org/garden#water');
  expect(screen.getByRole('link', { name: 'Open soil' })).toHaveAttribute('href', 'https://example.org/garden#soil');
  screen.getAllByRole('link', { name: 'My instructions' })
    .forEach((link) => expect(link).toHaveAttribute('href', '/artifacts/my-instructions-pruning'));
});

test('a shared meeting never says that a part was locked or opened: that is about how they are', () => {
  const { container } = renderActions({
    detailed: false, toolCallsMeta: MEETING.map(({ name, status }) => ({ name, status })),
  });
  expect(linesOf(container)).toEqual([
    '✓ Opened a passage', '✓ Looked in the book', '✓ Something to try', '✓ Added to My instructions',
    '✓ Added to My instructions',
    '✓ Found before the book', '✓ Left a note for next time', '✓ Action', '✓ Action', '✓ Action', '✗ Action',
  ]);
  expect(container.textContent).not.toMatch(/lock/i);
});

test('a passage that is not for the person: the owner reads which, a reader of the thread does not', () => {
  const call = {
    name: 'not_for_me', status: 'success', section_title: 'Open soil', link: 'https://example.org/garden#soil',
  };
  const { container, unmount } = renderActions({ detailed: true, toolCallsMeta: [
    call, { ...call, status: 'error' }, { ...call, status: 'error', kept: true }] });
  expect(linesOf(container)).toEqual([
    expect.stringContaining('Not for you, taken off your page — Open soil'),
    expect.stringContaining('Nothing taken off your page'),
    expect.stringContaining('Stays on your page, beside your own words — Open soil')]);
  unmount();
  expect(renderActions({ detailed: false, toolCallsMeta: [call] }).container).not.toHaveTextContent('Open soil');
});
