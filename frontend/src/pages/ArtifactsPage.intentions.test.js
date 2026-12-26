// The Intentions page's buttons (docs/INTRODUCTIONS.md): "This is mine",
// "Delete" with its undo, publishing one intention, and the switch at the
// top. Without Introductions the page is as it always was.
import {
  act, fireEvent, render, screen, waitFor, within,
} from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import api from '../api';
import ArtifactsPage from './ArtifactsPage';
import { MATCHING, WORDS } from '../utils/intentionsPage';

jest.mock('../components/MarkdownBody', () => ({ children }) => <div data-testid="markdown">{children}</div>);
jest.mock('../components/VersionHistoryDrawer', () => () => null);
jest.mock('../components/ArtifactsNav', () => () => null);
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: jest.fn(), post: jest.fn(), put: jest.fn(), patch: jest.fn(), delete: jest.fn(),
  },
}));
const mockAddToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockAddToast }) }));
let mockUser;
jest.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: mockUser, setUser: jest.fn() }) }));

const SAIL = '## Sail across\n*active*\nOne long trip.\n- in their words: "I will"';
const TEACH = '## Teach strangers\n*inferred, unconfirmed*\nAgain and again.';
const BUILD = '## Build boats\n*inferred, unconfirmed*\nWith their hands.';
const TEACH_MINE = TEACH.replace('inferred, unconfirmed', 'active');
const list = (endorsed, inferred) => ['# Endorsed', ...endorsed, '', '# Inferred', ...inferred].join('\n');

const artifact = (content, id) => ({
  id, kind: 'intentions', title: 'Intentions', content, description: 'd', generated_by: 'user',
  created_at: `2026-12-2${id}T10:00:00Z`, privacy_level: 'private', ai_usage: 'chat', deletable: false,
});
const inferred = (key, name) => ({ key, name, kind: 'inferred' });
const endorsed = (key, name, text, published = null) => ({ key, name, kind: 'endorsed', text, published });
const OPEN = { refusal: null, max_chars: 2000 };
const state = (content, entries, more = {}) => ({
  artifact: artifact(content, 1), entries, published_apart: [], publishing: OPEN, ...more,
});
const PIECE = {
  id: 7, text: 'My words.', url: '/@ann/my-words', published_at: '2026-12-22T09:00:00Z', changed: false,
  others_read: 'all', words_of: '2026-12-22T09:00:00Z',
};
const SAIL_TEXT = 'Sail across\n\nOne long trip.';
const sail = (published) => endorsed('s', 'Sail across', SAIL_TEXT, published);
const FIRST = state(list([SAIL], [TEACH, BUILD]), [
  sail(null), inferred('t', 'Teach strangers'), inferred('b', 'Build boats')]);

let onServer;
const answer = (next) => { onServer = next; return Promise.resolve({ data: next }); };
const refused = (status, data) => Promise.reject(Object.assign(new Error(`${status}`), { response: { status, data } }));
const elsewhere = () => refused(409, { code: 'content_changed', error: 'x' });

beforeEach(() => {
  jest.clearAllMocks();
  mockUser = {
    username: 'ann', introductions_available: true, intention_matching: false, default_ai_usage: 'chat',
  };
  onServer = FIRST;
  api.get.mockImplementation((url) => {
    if (url === '/artifacts') return Promise.resolve({ data: { artifacts: [FIRST.artifact], deleted_kinds: [] } });
    if (url === '/intentions') return Promise.resolve({ data: onServer });
    if (url.endsWith('/versions')) return Promise.resolve({ data: { versions: [{ id: 1 }] } });
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  api.post.mockResolvedValue({ data: {} });
  window.scrollBy = jest.fn();
});

const open = async (path = '/artifacts/intentions') => {
  const view = render(
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="/artifacts/:kind" element={<ArtifactsPage />} /></Routes>
    </MemoryRouter>,
  );
  // Two answers, one after the other: the list, and then its buttons, whose
  // place is kept empty until they are there.
  await waitFor(() => {
    expect(view.container).toHaveTextContent('Intentions');
    expect(view.container.querySelector('.own-acts:empty')).toBeNull();
    // Files of their own, fetched when they are shown (utils/whenOpened).
    if (mockUser.introductions_available) screen.getByRole('switch', { name: MATCHING.label });
  });
  return view;
};
const press = (name) => act(async () => { fireEvent.click(screen.getByRole('button', { name })); });
const actions = () => api.post.mock.calls.filter(([url]) => url.startsWith('/intentions'));
const reads = () => api.get.mock.calls.filter(([url]) => url === '/intentions').length;

test('without Introductions the page has none of it and asks the server for none of it', async () => {
  mockUser = { username: 'ann' };
  const { container } = await open();
  expect(screen.getByText('Teach strangers')).toBeInTheDocument();
  expect(screen.queryByRole('switch')).toBeNull();
  expect(screen.queryByRole('button', { name: /This is mine|Publish|^Delete/ })).toBeNull();
  expect(container.querySelector('[class*="own"]')).toBeNull();
  expect(reads()).toBe(0);
});

test('the switch stands above the list, and above an empty one', async () => {
  const { unmount } = await open();
  expect(screen.getByRole('switch', { name: MATCHING.label })).not.toBeChecked();
  unmount();
  const get = api.get.getMockImplementation();
  api.get.mockImplementation((url) => (url === '/artifacts'
    ? Promise.resolve({ data: { artifacts: [], deleted_kinds: [] } }) : get(url)));
  await open();
  expect(screen.getByText(/Nothing here yet/)).toBeInTheDocument();
  expect(screen.getByRole('switch', { name: MATCHING.label })).toBeInTheDocument();
});

test('an inferred one can be endorsed or deleted, an endorsed one published', async () => {
  await open();
  expect(screen.getAllByRole('button', { name: /^This is mine/ }).map((b) => b.textContent)).toEqual([
    'This is mine “Teach strangers”', 'This is mine “Build boats”']);
  expect(screen.getAllByRole('button', { name: /^Delete/ })).toHaveLength(2);
  expect(screen.getAllByRole('button', { name: /^Publish/ })).toHaveLength(1);
});

test('"This is mine" shows the list the server answers, and says where the entry is', async () => {
  await open();
  api.post.mockImplementation(() => answer(state(list([SAIL, TEACH_MINE], [BUILD]), [
    sail(null), endorsed('t2', 'Teach strangers', 'x'), inferred('b', 'Build boats')])));
  await press('This is mine “Teach strangers”');
  expect(actions()).toEqual([['/intentions/entries/t/endorse']]);
  expect(screen.getByText(WORDS.moved('Teach strangers')).parentElement).toHaveFocus();
  expect(screen.getByRole('button', { name: 'Publish “Teach strangers”' })).toBeInTheDocument();
  // The answer was the state: nothing is read again.
  expect(reads()).toBe(1);
});

test('"Delete" leaves a line with an undo in its place', async () => {
  await open();
  api.post.mockImplementation(() => answer({
    ...state(list([SAIL], [BUILD]), [sail(null), inferred('b', 'Build boats')]), deleted: { id: 31 },
  }));
  await press('Delete “Teach strangers”');
  expect(screen.queryByText('Teach strangers')).toBeNull();
  expect(screen.getByText(WORDS.deleted('Teach strangers'))).toBeInTheDocument();
  api.post.mockImplementation(() => answer(FIRST));
  await press('Undo');
  expect(actions().map(([url]) => url)).toEqual(['/intentions/entries/t/delete', '/intentions/deleted/31/restore']);
  expect(screen.getByText('Teach strangers')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
});

test('the last inferred one deleted: its line keeps a place', async () => {
  onServer = state(list([], [TEACH]), [inferred('t', 'Teach strangers')]);
  await open();
  api.post.mockImplementation(() => answer({ ...state('# Endorsed\n\n# Inferred\n', []), deleted: { id: 31 } }));
  await press('Delete “Teach strangers”');
  expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument();
  expect(screen.queryByTestId('markdown')).toBeNull();
});

test('pressed on an older page: the list is loaded again, nothing else is tried', async () => {
  await open();
  api.post.mockImplementation(elsewhere);
  onServer = state(list([SAIL, TEACH_MINE], [BUILD]), [
    sail(null), endorsed('t2', 'Teach strangers', 'x'), inferred('b', 'Build boats')]);
  await press('Delete “Teach strangers”');
  expect(actions()).toHaveLength(1);
  expect(mockAddToast).toHaveBeenCalledWith(WORDS.changedElsewhere, expect.any(Number));
  expect(screen.queryByRole('button', { name: 'Delete “Teach strangers”' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Publish “Teach strangers”' })).toBeInTheDocument();
});

test('a press that failed says so at the entry, and can be tried again', async () => {
  await open();
  api.post.mockImplementation(() => Promise.reject(new Error('offline')));
  await press('Delete “Teach strangers”');
  expect(screen.getByRole('alert')).toHaveTextContent(WORDS.failed);
  expect(screen.getByRole('button', { name: 'Delete “Teach strangers”' })).toBeEnabled();
});

test('the buttons could not be loaded: the list stays readable', async () => {
  const get = api.get.getMockImplementation();
  api.get.mockImplementation((url) => (url === '/intentions' ? Promise.reject(new Error('x')) : get(url)));
  await open();
  expect(screen.getByText('Teach strangers')).toBeInTheDocument();
  expect(screen.getByRole('alert')).toHaveTextContent(WORDS.loadFailed);
  api.get.mockImplementation(get);
  await press(WORDS.tryAgain);
  expect(screen.getByRole('button', { name: 'Delete “Teach strangers”' })).toBeInTheDocument();
});

// ── Publishing ──────────────────────────────────────────────────────────

const field = () => screen.getByRole('textbox', { name: WORDS.field });
const type = (text) => fireEvent.change(field(), { target: { value: text } });

test('the dialog shows the text others will read, and publishes what stands in it', async () => {
  await open();
  await press('Publish “Sail across”');
  const dialog = screen.getByRole('dialog', { name: WORDS.publishTitle });
  expect(field()).toHaveValue(SAIL_TEXT);
  expect(dialog).toHaveTextContent('/@ann');
  type('My words.');
  api.post.mockImplementation(() => answer({ ...FIRST, entries: [sail(PIECE), ...FIRST.entries.slice(1)] }));
  await act(async () => { fireEvent.click(within(dialog).getByRole('button', { name: 'Publish' })); });
  expect(actions()).toEqual([['/intentions/entries/s/publish', { text: 'My words.' }]]);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByRole('link', { name: 'Published December 22, 2026' })).toHaveAttribute('href', '/@ann/my-words');
});

test('nothing is published by closing it, or empty, or too long', async () => {
  onServer = { ...FIRST, publishing: { refusal: null, max_chars: 20 } };
  await open();
  await press('Publish “Sail across”');
  const go = within(screen.getByRole('dialog')).getByRole('button', { name: 'Publish' });
  expect(screen.getByRole('alert')).toHaveTextContent(WORDS.tooLong(SAIL_TEXT.length - 20));
  expect(go).toBeDisabled();
  type('  ');
  expect(go).toBeDisabled();
  type('Short.');
  expect(go).toBeEnabled();
  // Something is written: a press beside the dialog does not lose it.
  fireEvent.mouseDown(screen.getByRole('dialog').parentElement);
  expect(field()).toHaveValue('Short.');
  fireEvent.keyDown(field(), { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(actions()).toEqual([]);
});

const withPiece = (piece, more) => ({ ...FIRST, entries: [sail({ ...PIECE, ...piece }), ...FIRST.entries.slice(1)], ...more });

test('changing starts from what others read now', async () => {
  onServer = withPiece();
  await open();
  await press(WORDS.change);
  expect(screen.getByRole('dialog', { name: WORDS.changeTitle })).toBeInTheDocument();
  expect(field()).toHaveValue('My words.');
  expect(screen.queryByText(WORDS.replaces)).toBeNull();
  type('Other words.');
  expect(screen.getByText(WORDS.replaces)).toBeInTheDocument();
});

test('taking back asks once more in place', async () => {
  onServer = withPiece();
  await open();
  await press(WORDS.takeBack);
  expect(api.delete).not.toHaveBeenCalled();
  await press(WORDS.keepPublished);
  await press(WORDS.takeBack);
  api.delete.mockImplementation(() => answer(FIRST));
  await press(WORDS.takeBack);
  expect(api.delete).toHaveBeenCalledWith('/intentions/published/7');
  expect(screen.getByRole('button', { name: 'Publish “Sail across”' })).toBeInTheDocument();
});

test('an entry changed since: update it from the new text, or leave it', async () => {
  onServer = withPiece({ changed: true, others_read: 'other' });
  await open();
  const since = WORDS.changedSince(PIECE.published_at);
  expect(screen.getByText(since)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: WORDS.showTheirs })).toBeInTheDocument();
  await press(WORDS.update);
  expect(field()).toHaveValue(SAIL_TEXT);
  expect(screen.getByText(WORDS.readsNow).parentElement).toHaveTextContent('My words.');
  await press(WORDS.cancel);
  api.post.mockImplementation(() => answer(withPiece()));
  await press(WORDS.keep);
  // A request of its own, which never publishes.
  expect(actions()).toEqual([['/intentions/entries/s/keep', { text: 'My words.' }]]);
  expect(screen.queryByText(since)).toBeNull();
});

test('what others read is said where it differs, and can be opened', async () => {
  jest.useFakeTimers({ doNotFake: ['setTimeout', 'setInterval', 'clearTimeout', 'clearInterval', 'performance'] });
  jest.setSystemTime(new Date('2026-12-23T12:00:00Z'));
  try {
    onServer = withPiece({ others_read: 'added', published_at: '2026-10-14T09:00:00Z', words_of: '2026-10-14T09:00:00Z' });
    const { unmount } = await open();
    expect(screen.getByText('Others read the words of October 14, without what was added since.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: WORDS.change })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: WORDS.takeBack })).toBeInTheDocument();
    expect(screen.queryByText('My words.')).toBeNull();
    expect(screen.queryByRole('link', { name: /^Published/ })).toBeNull();
    const show = screen.getByRole('button', { name: 'Show their version' });
    expect(show).toHaveAttribute('aria-expanded', 'false');
    await press('Show their version');
    expect(screen.getByText('My words.').tagName).toBe('BLOCKQUOTE');
    expect(screen.getByRole('link', { name: 'Published October 14, 2026' })).toHaveAttribute('href', PIECE.url);
    await press('Hide their version');
    expect(screen.queryByText('My words.')).toBeNull();
    unmount();
    // Another year is named.
    onServer = withPiece({ others_read: 'notes', published_at: '2025-10-14T09:00:00Z', words_of: '2025-10-14T09:00:00Z' });
    await open();
    expect(screen.getByText('Others read the words of October 14, 2025, without the notes.')).toBeInTheDocument();
  } finally {
    jest.useRealTimers();
  }
});

test('changed on its own page since: what they read has no day', async () => {
  const since = (more) => withPiece({ text: 'Newer words.', words_of: null, ...more });
  for (const [more, sentence] of [
    [{ others_read: 'notes' }, 'Others read these words, without the notes.'],
    [{ others_read: 'other' }, 'Others read words that differ from these.'],
    [{ others_read: 'other', changed: true },
      'This intention changed after you published it. Others read words that differ from these.'],
  ]) {
    onServer = since(more);
    const { unmount } = await open();
    expect(screen.getByText(sentence)).toBeInTheDocument();
    await press(WORDS.showTheirs);
    expect(screen.getByText('Newer words.')).toBeInTheDocument();
    unmount();
  }
});

test('nothing is said where they read all of it, or where nobody can read it', async () => {
  onServer = withPiece();
  const { unmount } = await open();
  expect(screen.queryByText(/^Others read/)).toBeNull();
  expect(screen.queryByRole('button', { name: WORDS.showTheirs })).toBeNull();
  expect(screen.getByRole('link', { name: WORDS.published(PIECE.published_at) })).toBeInTheDocument();
  unmount();
  onServer = withPiece({ others_read: 'added', url: null });
  await open();
  expect(screen.queryByText(/^Others read/)).toBeNull();
  expect(screen.queryByRole('button', { name: WORDS.showTheirs })).toBeNull();
  expect(screen.getByText(WORDS.notReadable)).toBeInTheDocument();
});

test('leave it as it is, on a page older than another tab: what is so now is shown', async () => {
  onServer = withPiece({ changed: true, others_read: 'other' });
  await open();
  onServer = FIRST;                              // taken back there
  api.post.mockImplementation(elsewhere);
  await press(WORDS.keep);
  expect(actions()).toEqual([['/intentions/entries/s/keep', { text: 'My words.' }]]);
  expect(mockAddToast).toHaveBeenCalledWith(WORDS.changedElsewhere, expect.any(Number));
  expect(screen.queryByText(WORDS.changedSince(PIECE.published_at))).toBeNull();
  expect(screen.getByRole('button', { name: 'Publish “Sail across”' })).toBeInTheDocument();
});

test('a text that is refused keeps the dialog and what was written', async () => {
  await open();
  await press('Publish “Sail across”');
  type('See {quote:9}');
  const go = () => within(screen.getByRole('dialog')).getByRole('button', { name: 'Publish' });
  api.post.mockImplementation(() => refused(409, {
    code: 'quotes_not_public', error: 'It quotes an entry.', quoted: [{ id: 9, preview: 'Private one' }],
  }));
  await act(async () => { fireEvent.click(go()); });
  expect(screen.getByRole('alert')).toHaveTextContent('It quotes an entry.');
  expect(screen.getByRole('link', { name: 'Private one' })).toHaveAttribute('href', '/node/9');
  api.post.mockImplementation(elsewhere);
  await act(async () => { fireEvent.click(go()); });
  expect(screen.getByRole('alert')).toHaveTextContent(WORDS.changedWhileWriting);
  expect(field()).toHaveValue('See {quote:9}');
  expect(go()).toBeDisabled();
});

test('public sharing off: the dialog says so, and what is published can be taken back', async () => {
  const off = { refusal: { code: 'public_sharing_off', text: 'Public sharing is off.' }, max_chars: 2000 };
  onServer = {
    ...FIRST, publishing: off, published_apart: [{ id: 8, text: 'Older words.', url: null, published_at: 'x' }],
  };
  await open();
  await press('Publish “Sail across”');
  expect(screen.getByRole('dialog')).toHaveTextContent('Public sharing is off.');
  expect(screen.getByRole('link', { name: WORDS.settings })).toHaveAttribute('href', '/account');
  expect(screen.queryByRole('textbox')).toBeNull();
  await press(WORDS.close);
  expect(screen.getByRole('heading', { name: WORDS.apart })).toBeInTheDocument();
  expect(screen.getByText(WORDS.notReadable)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: WORDS.takeBack })).toBeInTheDocument();
});

test('without public pages nothing offers to publish', async () => {
  onServer = { ...FIRST, publishing: null };
  await open();
  expect(screen.queryByRole('button', { name: /^Publish/ })).toBeNull();
  expect(screen.getAllByRole('button', { name: /^This is mine/ })).toHaveLength(2);
});
