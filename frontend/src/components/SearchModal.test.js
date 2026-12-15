// Search results show stored text as text (#445). The backend escapes
// `snippet` and `preview` and adds <mark> around matches; the modal turns
// those runs into React text, so nothing in a result becomes an element
// except the highlights. The marker below is inert.
let mockUser = { is_admin: false, default_ai_usage: 'chat' };
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser }),
}));
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: (...args) => mockGet(...args) },
}));

import React from 'react';
import {
  render, screen, fireEvent, waitFor, act,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import SearchModal, {
  SEARCH_NEEDS_AI_TEXT, SEARCH_NEEDS_AI_TITLE,
  SEARCH_ONE_PROVIDER_TITLE, searchOneProviderText,
} from './SearchModal';

const PROBE_ESCAPED = '&lt;i data-loore-probe=&quot;1&quot;&gt;probe&lt;/i&gt;';

const result = (fields) => ({
  id: 1, node_type: 'user', created_at: '2026-02-01T00:00:00Z',
  child_count: 0, score: 0.9, snippet: null, preview: '', ...fields,
});

// Types a search; keyword search (admins without search by meaning)
// starts on Enter, which a search by meaning does not need.
async function search(results) {
  mockGet.mockResolvedValue({ data: { results, total: results.length } });
  const view = render(<MemoryRouter><SearchModal onClose={() => {}} /></MemoryRouter>);
  const box = screen.getByPlaceholderText('Search your entries...');
  fireEvent.change(box, { target: { value: 'equinox' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  await waitFor(() => expect(mockGet).toHaveBeenCalled());
  await waitFor(() => expect(screen.queryByText('Searching...')).toBeNull());
  return view;
}

beforeEach(() => {
  mockGet.mockReset();
  mockUser = { is_admin: false, default_ai_usage: 'chat' };
});

test('a highlighted snippet keeps its <mark>s and shows stored markup as text', async () => {
  const { container } = await search([result({
    snippet: `Notes ${PROBE_ESCAPED} on <mark>equinox</mark> &amp; tides`,
  })]);
  const line = await screen.findByText((_, el) => el.tagName === 'DIV'
    && el.textContent === 'Notes <i data-loore-probe="1">probe</i> on equinox & tides');
  expect(line.querySelector('mark').textContent).toBe('equinox');
  expect(container.querySelector('[data-loore-probe]')).toBeNull();
  expect(container.querySelector('i')).toBeNull();
});

test('a preview (semantic results have no snippet) is shown as text', async () => {
  const { container } = await search([result({ preview: `${PROBE_ESCAPED} &amp; more` })]);
  await screen.findByText('<i data-loore-probe="1">probe</i> & more');
  expect(container.querySelector('[data-loore-probe]')).toBeNull();
  expect(container.querySelector('mark')).toBeNull();
});

test('an unescaped tag from an old or broken server still renders as text', async () => {
  const { container } = await search([result({ preview: '<i data-loore-probe="1">probe</i>' })]);
  await screen.findByText('<i data-loore-probe="1">probe</i>');
  expect(container.querySelector('[data-loore-probe]')).toBeNull();
});

// An account whose Default AI usage is None has no search by meaning
// (#684): the modal says why instead of offering the search box.
describe('an account set to None', () => {
  const pause = () => new Promise((resolve) => { setTimeout(resolve, 400); });

  test('sees why there is no search, and nothing is asked', async () => {
    mockUser = { is_admin: false, default_ai_usage: 'none' };
    const onClose = jest.fn();
    render(<MemoryRouter><SearchModal onClose={onClose} /></MemoryRouter>);
    expect(screen.getByText(SEARCH_NEEDS_AI_TITLE)).toBeTruthy();
    expect(screen.getByText(SEARCH_NEEDS_AI_TEXT)).toBeTruthy();
    expect(screen.queryByPlaceholderText('Search your entries...')).toBeNull();
    await pause();
    expect(mockGet).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Account settings'));
    expect(onClose).toHaveBeenCalled();
  });

  test('on the References page too', () => {
    mockUser = { is_admin: false, default_ai_usage: 'none' };
    render(<MemoryRouter><SearchModal onClose={() => {}} scope="external" /></MemoryRouter>);
    expect(screen.getByText(SEARCH_NEEDS_AI_TEXT)).toBeTruthy();
    expect(screen.queryByPlaceholderText('Search your references...')).toBeNull();
  });

  test('an admin keeps keyword search, without the Semantic switch', async () => {
    mockUser = { is_admin: true, default_ai_usage: 'none' };
    await search([]);
    expect(mockGet.mock.calls.map(([path]) => path)).toEqual(['/search']);
    expect(screen.queryByText('Semantic')).toBeNull();
    expect(screen.queryByText('Keyword')).toBeNull();
  });

  test("the server's refusal shows the same explanation", async () => {
    const error = jest.spyOn(console, 'error').mockImplementation(() => {});
    mockGet.mockRejectedValue({ response: { status: 403, data: {
      error: 'x', code: 'ai_usage_none', scope: 'account' } } });
    render(<MemoryRouter><SearchModal onClose={() => {}} /></MemoryRouter>);
    fireEvent.change(screen.getByPlaceholderText('Search your entries...'),
      { target: { value: 'equinox' } });
    await screen.findByText(SEARCH_NEEDS_AI_TEXT);
    expect(screen.queryByPlaceholderText('Search your entries...')).toBeNull();
    expect(error).not.toHaveBeenCalled();
    error.mockRestore();
  });
});

// An account that answered "Anthropic only" has no search by meaning:
// the search model is OpenAI's, and nothing of the account goes there.
describe('an account that keeps to Anthropic', () => {
  const pause = () => new Promise((resolve) => { setTimeout(resolve, 400); });
  const kept = { default_ai_usage: 'chat', search_kept_to_provider: 'anthropic' };

  test('sees why there is no search, and nothing is asked', async () => {
    mockUser = { is_admin: false, ...kept };
    const onClose = jest.fn();
    render(<MemoryRouter><SearchModal onClose={onClose} /></MemoryRouter>);
    expect(screen.getByText(SEARCH_ONE_PROVIDER_TITLE)).toBeTruthy();
    expect(screen.getByText(searchOneProviderText('anthropic'))).toBeTruthy();
    expect(searchOneProviderText('anthropic')).toBe('Search by meaning is off for this account, in the app and in '
      + "the AI's search of your archive. Search data would be computed by "
      + 'OpenAI, and you chose to keep your background work with Anthropic. '
      + 'You can change this under Background tasks in Account settings on '
      + 'loore.org.');
    expect(screen.queryByText(SEARCH_NEEDS_AI_TEXT)).toBeNull();
    expect(screen.queryByPlaceholderText('Search your entries...')).toBeNull();
    await pause();
    expect(mockGet).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Account settings'));
    expect(onClose).toHaveBeenCalled();
  });

  test('on the References page too', () => {
    mockUser = { is_admin: false, ...kept };
    render(<MemoryRouter><SearchModal onClose={() => {}} scope="external" /></MemoryRouter>);
    expect(screen.getByText(searchOneProviderText('anthropic'))).toBeTruthy();
    expect(screen.queryByPlaceholderText('Search your references...')).toBeNull();
  });

  test('an admin keeps keyword search, without the Semantic switch', async () => {
    mockUser = { is_admin: true, ...kept };
    await search([]);
    expect(mockGet.mock.calls.map(([path]) => path)).toEqual(['/search']);
    expect(screen.queryByText('Semantic')).toBeNull();
    expect(screen.queryByText('Keyword')).toBeNull();
  });

  test("the server's refusal shows the same explanation", async () => {
    const error = jest.spyOn(console, 'error').mockImplementation(() => {});
    mockGet.mockRejectedValue({ response: { status: 403, data: {
      error: 'x', code: 'search_one_provider', provider: 'anthropic' } } });
    render(<MemoryRouter><SearchModal onClose={() => {}} /></MemoryRouter>);
    fireEvent.change(screen.getByPlaceholderText('Search your entries...'),
      { target: { value: 'equinox' } });
    await screen.findByText(searchOneProviderText('anthropic'));
    expect(screen.queryByPlaceholderText('Search your entries...')).toBeNull();
    expect(error).not.toHaveBeenCalled();
    error.mockRestore();
  });
});

test('control: an account set to Chat searches by meaning', async () => {
  await search([]);
  expect(mockGet.mock.calls.map(([path]) => path)).toEqual(['/search/semantic']);
  expect(screen.queryByText(SEARCH_NEEDS_AI_TEXT)).toBeNull();
  expect(screen.queryByText(SEARCH_ONE_PROVIDER_TITLE)).toBeNull();
});

// Keyword search (admins) reads the archive newest first for a limited
// time per request: it starts on Enter, never while typing, says how far
// back it read, and goes further only on "Search further".
describe('keyword search', () => {
  const admin = () => { mockUser = { is_admin: true, default_ai_usage: 'none' }; };
  const scanAnswer = (fields) => ({ data: {
    results: [], total: 0, has_more: true, next_cursor: 'c1',
    searched_back_to: '2026-03-12T08:00:00Z', exhausted: false,
    search_type: 'keyword', ...fields,
  } });
  const open = (props = {}) => render(
    <MemoryRouter><SearchModal onClose={() => {}} {...props} /></MemoryRouter>);
  const input = (placeholder = 'Search your entries...') => screen.getByPlaceholderText(placeholder);
  const type = (value, placeholder) => fireEvent.change(input(placeholder), { target: { value } });
  const enter = (placeholder) => fireEvent.keyDown(input(placeholder), { key: 'Enter' });
  const deferred = () => {
    let resolve;
    const promise = new Promise((res) => { resolve = res; });
    return { promise, resolve };
  };

  afterEach(() => { jest.useRealTimers(); });

  test('starts on Enter; typing alone sends nothing', async () => {
    admin();
    jest.useFakeTimers();
    mockGet.mockResolvedValue(scanAnswer({}));
    open();
    expect(screen.getByText('Press Enter to search your entries')).toBeTruthy();
    type('equinox');
    act(() => { jest.advanceTimersByTime(1000); });
    expect(mockGet).not.toHaveBeenCalled();
    enter();
    expect(mockGet).toHaveBeenCalledTimes(1);
    const [path, { params, signal }] = mockGet.mock.calls[0];
    expect(path).toBe('/search');
    expect(params).toEqual({ q: 'equinox', per_page: 20, page: 1 });
    expect(signal).toBeInstanceOf(AbortSignal);
    await act(async () => {});
    expect(screen.getByText('Nothing yet. Searched back to Mar 12, 2026.')).toBeTruthy();
  });

  test('date changes alone send nothing', () => {
    admin();
    jest.useFakeTimers();
    const { container } = open();
    fireEvent.click(screen.getByText('Dates'));
    fireEvent.change(container.querySelector('input[type="date"]'),
      { target: { value: '2026-01-01' } });
    act(() => { jest.advanceTimersByTime(1000); });
    expect(mockGet).not.toHaveBeenCalled();
  });

  test('"Search further" sends the cursor of the search it continues and appends', async () => {
    admin();
    mockGet.mockResolvedValueOnce(scanAnswer({
      results: [result({ id: 1, preview: 'first find' })], total: 1 }));
    open();
    type('equinox');
    enter();
    await screen.findByText('first find');
    expect(screen.getByRole('status').textContent).toBe('Searched back to Mar 12, 2026');
    expect(screen.queryByText(/Show more/)).toBeNull();

    // The words changed since: "Search further" goes on with the first search.
    type('something else');
    mockGet.mockResolvedValueOnce(scanAnswer({
      results: [result({ id: 2, preview: 'second find' })], total: 1,
      next_cursor: null, exhausted: true, has_more: false,
      searched_back_to: '2025-01-05T00:00:00Z' }));
    fireEvent.click(screen.getByRole('button', { name: 'Search further back' }));
    await screen.findByText('second find');
    expect(screen.getByText('first find')).toBeTruthy();
    expect(mockGet.mock.calls[1][1].params).toEqual(
      { q: 'equinox', per_page: 20, cursor: 'c1' });
    expect(screen.getByRole('status').textContent).toBe('Searched everything');
    expect(screen.queryByText('Search further')).toBeNull();
    expect(screen.queryByText('No results found')).toBeNull();
  });

  test('exhausted with nothing found: "No results found"', async () => {
    admin();
    mockGet.mockResolvedValue(scanAnswer({
      next_cursor: null, exhausted: true, has_more: false }));
    open();
    type('equinox');
    enter();
    await screen.findByText('No results found');
    expect(screen.queryByText('Search further')).toBeNull();
  });

  test('nothing found yet but not exhausted: says how far, offers more', async () => {
    admin();
    mockGet.mockResolvedValue(scanAnswer({}));
    open();
    type('equinox');
    enter();
    await screen.findByText('Nothing yet. Searched back to Mar 12, 2026.');
    expect(screen.getByRole('button', { name: 'Search further back' })).toBeTruthy();
    expect(screen.queryByText('No results found')).toBeNull();
  });

  test('without a date yet the line says some were searched', async () => {
    admin();
    mockGet.mockResolvedValue(scanAnswer({ searched_back_to: null }));
    open({ scope: 'external' });
    type('equinox', 'Search your references...');
    enter('Search your references...');
    await screen.findByText('Nothing yet. Searched some of your references.');
    expect(mockGet.mock.calls[0][1].params.scope).toBe('external');
  });

  test('a failed search says so, never "No results found"', async () => {
    admin();
    mockGet.mockRejectedValue({ response: { status: 503, data: { error: 'x' } } });
    open();
    type('equinox');
    enter();
    expect((await screen.findByRole('alert')).textContent).toBe('Search failed. Try again.');
    expect(screen.queryByText('No results found')).toBeNull();
    expect(screen.queryByText(/Nothing yet/)).toBeNull();
  });

  test('a failed continuation keeps the results and can be tried again', async () => {
    admin();
    mockGet.mockResolvedValueOnce(scanAnswer({
      results: [result({ id: 1, preview: 'first find' })], total: 1 }));
    open();
    type('equinox');
    enter();
    await screen.findByText('first find');
    mockGet.mockRejectedValueOnce(new Error('timeout of 60000ms exceeded'));
    fireEvent.click(screen.getByText('Search further'));
    expect((await screen.findByRole('alert')).textContent).toBe('Search failed. Try again.');
    expect(screen.getByText('first find')).toBeTruthy();
    const again = screen.getByText('Search further');
    expect(again.disabled).toBe(false);
    mockGet.mockResolvedValueOnce(scanAnswer({
      results: [result({ id: 2, preview: 'second find' })], total: 1, next_cursor: 'c2' }));
    fireEvent.click(again);
    await screen.findByText('second find');
    expect(mockGet.mock.calls[2][1].params.cursor).toBe('c1');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  test('the button works once at a time and never loads by itself', async () => {
    admin();
    // Whatever is watched counts as scrolled into view at once (the old
    // modal loaded the next page that way).
    const observed = [];
    window.IntersectionObserver = class {
      constructor(callback) { this.callback = callback; }

      observe(el) {
        observed.push(el);
        this.callback([{ isIntersecting: true, target: el }]);
      }

      disconnect() {}
    };
    mockGet.mockResolvedValueOnce(scanAnswer({
      results: [result({ id: 1, preview: 'first find' })], total: 1 }));
    open();
    type('equinox');
    enter();
    await screen.findByText('first find');
    // Nothing more is asked until the button is pressed.
    await act(async () => { await new Promise((r) => { setTimeout(r, 50); }); });
    expect(mockGet).toHaveBeenCalledTimes(1);
    expect(observed).toEqual([]);
    delete window.IntersectionObserver;

    const pending = deferred();
    mockGet.mockReturnValueOnce(pending.promise);
    const button = screen.getByText('Search further');
    fireEvent.click(button);
    fireEvent.click(button);
    expect(mockGet).toHaveBeenCalledTimes(2);
    const busy = screen.getByRole('button', { name: 'Searching further back' });
    expect(busy.textContent).toBe('Searching...');
    expect(busy.disabled).toBe(true);
    await act(async () => { pending.resolve(scanAnswer({})); });
    expect(screen.getByText('Search further').disabled).toBe(false);
  });

  test('a newer search aborts the older one and ignores its answer', async () => {
    admin();
    const older = deferred();
    mockGet.mockReturnValueOnce(older.promise);
    open();
    type('old words');
    enter();
    mockGet.mockResolvedValueOnce(scanAnswer({
      results: [result({ id: 2, preview: 'new find' })], total: 1 }));
    type('new words');
    enter();
    expect(mockGet.mock.calls[0][1].signal.aborted).toBe(true);
    expect(mockGet.mock.calls[1][1].signal.aborted).toBe(false);
    await screen.findByText('new find');
    await act(async () => {
      older.resolve(scanAnswer({ results: [result({ id: 1, preview: 'old find' })], total: 1 }));
    });
    expect(screen.queryByText('old find')).toBeNull();
    expect(screen.getByText('new find')).toBeTruthy();
  });

  test('closing the modal aborts the request', () => {
    admin();
    mockGet.mockReturnValueOnce(new Promise(() => {}));
    const { unmount } = open();
    type('equinox');
    enter();
    unmount();
    expect(mockGet.mock.calls[0][1].signal.aborted).toBe(true);
  });

  test('rows that could not be read are counted in one quiet line', async () => {
    admin();
    mockGet.mockResolvedValueOnce(scanAnswer({
      results: [result({ id: 1, preview: 'first find' })], total: 1, unreadable: 1 }));
    open();
    type('equinox');
    enter();
    await screen.findByText('1 entry could not be read.');
    mockGet.mockResolvedValueOnce(scanAnswer({
      results: [], total: 0, unreadable: 2, searched_back_to: null }));
    fireEvent.click(screen.getByText('Search further'));
    await screen.findByText('3 entries could not be read.');
    // An answer without a date keeps the one before it.
    expect(screen.getByRole('status').textContent).toBe('Searched back to Mar 12, 2026');
  });

  test('a search by dates only still pages, on a click only', async () => {
    admin();
    mockGet.mockResolvedValueOnce({ data: {
      results: [result({ id: 1, preview: 'in range' })], page: 1, per_page: 20,
      total: 2, has_more: true, search_type: 'keyword' } });
    const { container } = open();
    fireEvent.click(screen.getByText('Dates'));
    fireEvent.change(container.querySelector('input[type="date"]'),
      { target: { value: '2026-01-01' } });
    enter();
    await screen.findByText('in range');
    expect(mockGet.mock.calls[0][1].params).toEqual(
      { from: '2026-01-01', per_page: 20, page: 1 });
    expect(screen.queryByRole('status')).toBeNull();
    await act(async () => { await new Promise((r) => { setTimeout(r, 50); }); });
    expect(mockGet).toHaveBeenCalledTimes(1);
    mockGet.mockResolvedValueOnce({ data: {
      results: [result({ id: 2, preview: 'also in range' })], page: 2, per_page: 20,
      total: 2, has_more: false, search_type: 'keyword' } });
    fireEvent.click(screen.getByText('Show more (1 of 2)'));
    await screen.findByText('also in range');
    expect(mockGet.mock.calls[1][1].params).toEqual(
      { from: '2026-01-01', per_page: 20, page: 2 });
    expect(screen.queryByText(/Show more/)).toBeNull();
  });

  test('switching to Keyword clears the results; typing then sends nothing', async () => {
    mockUser = { is_admin: true, default_ai_usage: 'chat' };
    jest.useFakeTimers();
    mockGet.mockResolvedValue({ data: {
      results: [result({ id: 1, preview: 'by meaning' })], total: 1 } });
    open();
    type('equinox');
    await act(async () => { jest.advanceTimersByTime(300); });
    expect(mockGet.mock.calls.map(([path]) => path)).toEqual(['/search/semantic']);
    expect(screen.getByText('by meaning')).toBeTruthy();
    fireEvent.click(screen.getByText('Semantic'));
    expect(screen.queryByText('by meaning')).toBeNull();
    expect(screen.getByText('Press Enter to search your entries')).toBeTruthy();
    type('equinoxes');
    await act(async () => { jest.advanceTimersByTime(1000); });
    expect(mockGet).toHaveBeenCalledTimes(1);
  });
});

test('search by meaning still waits 300 ms after typing; Enter does not skip it', async () => {
  jest.useFakeTimers();
  try {
    mockGet.mockResolvedValue({ data: { results: [], total: 0 } });
    render(<MemoryRouter><SearchModal onClose={() => {}} /></MemoryRouter>);
    fireEvent.change(screen.getByPlaceholderText('Search your entries...'),
      { target: { value: 'equinox' } });
    act(() => { jest.advanceTimersByTime(299); });
    expect(mockGet).not.toHaveBeenCalled();
    fireEvent.keyDown(screen.getByPlaceholderText('Search your entries...'), { key: 'Enter' });
    expect(mockGet).not.toHaveBeenCalled();
    await act(async () => { jest.advanceTimersByTime(1); });
    expect(mockGet).toHaveBeenCalledTimes(1);
    expect(mockGet.mock.calls[0][0]).toBe('/search/semantic');
  } finally {
    jest.useRealTimers();
  }
});
