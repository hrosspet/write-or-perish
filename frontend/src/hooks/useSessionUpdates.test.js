// #392: the updates modal never opens on /welcome. A session that starts
// there doesn't ask for updates at all; any other session asks once.
const mockGet = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: { get: (...args) => mockGet(...args) },
}));

import { renderHook, waitFor, act } from '@testing-library/react';
import {
  useSessionUpdates, skipUpdatesOnce, QUIET_FLAG, BEFORE_TERMS_TIMEOUT_MS,
} from './useSessionUpdates';
import { changelogLinkHref, takeChangelogMark } from '../utils/fromChangelog';

const READY = { id: 1, approved: true, terms_up_to_date: true };
const UNREAD = {
  changelog: [], notifications: [],
  polls: [{ id: 3, question: "What's one thing you wish Loore did?" }],
};

const renderAt = (pathname, user = READY) => renderHook(
  ({ u, path }) => useSessionUpdates(u, path),
  { initialProps: { u: user, path: pathname } },
);

beforeEach(() => {
  window.sessionStorage.clear();
  mockGet.mockReset();
  mockGet.mockResolvedValue({ data: UNREAD });
});

test('a session that starts on /welcome never asks', async () => {
  const { result, rerender } = renderAt('/welcome');
  expect(mockGet).not.toHaveBeenCalled();
  expect(result.current[0]).toBeNull();

  // "Reflect" leads to the homepage: still nothing this session.
  rerender({ u: READY, path: '/' });
  rerender({ u: { ...READY }, path: '/voice' });
  await act(async () => {});
  expect(mockGet).not.toHaveBeenCalled();
  expect(result.current[0]).toBeNull();
});

test('accepting the terms on /welcome does not ask either', async () => {
  const { rerender } = renderAt('/welcome', { ...READY, terms_up_to_date: false });
  rerender({ u: READY, path: '/welcome' });
  await act(async () => {});
  expect(mockGet).not.toHaveBeenCalled();
});

test('any other first page asks once and opens on something unread', async () => {
  const { result, rerender } = renderAt('/');
  expect(mockGet).toHaveBeenCalledTimes(1);
  expect(mockGet).toHaveBeenCalledWith('/updates');
  await waitFor(() => expect(result.current[0]).toEqual(UNREAD));

  rerender({ u: { ...READY }, path: '/log' });
  expect(mockGet).toHaveBeenCalledTimes(1);

  act(() => { result.current[1](); });
  expect(result.current[0]).toBeNull();
});

test('nothing unread opens nothing', async () => {
  mockGet.mockResolvedValue({
    data: { changelog: [], notifications: [], polls: [] },
  });
  const { result } = renderAt('/');
  await act(async () => {});
  expect(mockGet).toHaveBeenCalledTimes(1);
  expect(result.current[0]).toBeNull();
});

test('waits for an approved user with current terms (no changelog unread before them)', async () => {
  mockGet.mockResolvedValue({ data: { changelog: [], notifications: [], polls: [] } });
  const { result, rerender } = renderAt('/', null);
  expect(result.current[2]).toBe(false);
  rerender({ u: { ...READY, terms_up_to_date: false }, path: '/' });
  // Before the terms: one ask, for the changelog only (A.226).
  expect(mockGet).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(result.current[2]).toBe(false));
  expect(result.current[0]).toBeNull();
  mockGet.mockResolvedValue({ data: UNREAD });
  rerender({ u: READY, path: '/' });
  expect(mockGet).toHaveBeenCalledTimes(2);
  expect(mockGet).toHaveBeenLastCalledWith('/updates');
  await waitFor(() => expect(result.current[0]).toEqual(UNREAD));
});

// A.226 (Peter, 2026-12-21): the changelog before the terms.
const NOT_ACCEPTED = { ...READY, terms_up_to_date: false };
const BETA = { id: 'beta', title: 'Loore enters its Beta', date: '2026-12-21', body: 'Why the terms change.' };
const OLDER = { id: 'older', title: 'Something older', date: '2026-12-01', body: 'Text.' };
const EVERYTHING = {
  changelog: [BETA, OLDER],
  notifications: [{ id: 7, type: 'profile_ready', title: 'Profile updated' }],
  polls: [{ id: 3, question: "What's one thing you wish Loore did?" }],
};

describe('before the terms', () => {
  test('asks once, waits until answered, keeps only the changelog', async () => {
    mockGet.mockResolvedValue({ data: EVERYTHING });
    const { result, rerender } = renderAt('/log', NOT_ACCEPTED);
    // Due from the first render: no terms dialog for a moment before it.
    expect(result.current[2]).toBe(true);
    expect(mockGet).toHaveBeenCalledTimes(1);
    expect(mockGet.mock.calls[0][0]).toBe('/updates');
    await waitFor(() => expect(result.current[2]).toBe(false));
    expect(result.current[0]).toEqual({
      changelog: [BETA, OLDER], notifications: [], polls: [], beforeTerms: true,
    });
    // Moving about does not ask again.
    rerender({ u: { ...NOT_ACCEPTED }, path: '/' });
    expect(mockGet).toHaveBeenCalledTimes(1);
  });

  test('after the terms, the usual ask leaves out what was shown before them', async () => {
    mockGet.mockResolvedValue({ data: EVERYTHING });
    const { result, rerender } = renderAt('/log', NOT_ACCEPTED);
    await waitFor(() => expect(result.current[0]).not.toBeNull());
    act(() => { result.current[1](); });
    // "Later" on both: the server still has them unread.
    rerender({ u: READY, path: '/log' });
    expect(mockGet).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(result.current[0]).toEqual({
      changelog: [], notifications: EVERYTHING.notifications, polls: EVERYTHING.polls,
    }));
    expect(result.current[2]).toBe(false);
  });

  test('a section marked read is not shown again, and nothing else unread opens nothing', async () => {
    mockGet.mockResolvedValueOnce({ data: { changelog: [BETA], notifications: [], polls: [] } });
    const { result, rerender } = renderAt('/', NOT_ACCEPTED);
    await waitFor(() => expect(result.current[0]).not.toBeNull());
    act(() => { result.current[1](); });
    // "Got it": the server no longer lists it.
    mockGet.mockResolvedValueOnce({ data: { changelog: [], notifications: [], polls: [] } });
    rerender({ u: READY, path: '/' });
    await act(async () => {});
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(result.current[0]).toBeNull();
  });

  test('a section closed before the terms (Later, Escape) stays out of the ask after them', async () => {
    mockGet.mockResolvedValueOnce({ data: { changelog: [BETA], notifications: [], polls: [] } });
    const { result, rerender } = renderAt('/', NOT_ACCEPTED);
    await waitFor(() => expect(result.current[0]).not.toBeNull());
    act(() => { result.current[1](); });
    mockGet.mockResolvedValueOnce({ data: { changelog: [BETA], notifications: [], polls: [] } });
    rerender({ u: READY, path: '/' });
    await act(async () => {});
    expect(mockGet).toHaveBeenCalledTimes(2);
    expect(result.current[0]).toBeNull();
  });

  test('no changelog unread: nothing before the terms', async () => {
    mockGet.mockResolvedValue({ data: UNREAD });
    const { result } = renderAt('/', NOT_ACCEPTED);
    await waitFor(() => expect(result.current[2]).toBe(false));
    expect(result.current[0]).toBeNull();
  });

  test('the ask takes longer than the limit: the terms without the changelog, a late answer changes nothing', async () => {
    jest.useFakeTimers();
    try {
      let answer;
      mockGet.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
      const { result } = renderAt('/', NOT_ACCEPTED);
      expect(result.current[2]).toBe(true);
      act(() => { jest.advanceTimersByTime(BEFORE_TERMS_TIMEOUT_MS - 1); });
      expect(result.current[2]).toBe(true);
      act(() => { jest.advanceTimersByTime(1); });
      expect(result.current[2]).toBe(false);
      expect(result.current[0]).toBeNull();
      await act(async () => { answer({ data: EVERYTHING }); });
      expect(result.current[0]).toBeNull();
      expect(result.current[2]).toBe(false);
    } finally {
      jest.useRealTimers();
    }
  });

  test('the ask fails: the terms come without it', async () => {
    mockGet.mockRejectedValue(new Error('offline'));
    const { result } = renderAt('/', NOT_ACCEPTED);
    expect(result.current[2]).toBe(true);
    await waitFor(() => expect(result.current[2]).toBe(false));
    expect(result.current[0]).toBeNull();
  });

  test.each([
    ['not approved', { ...NOT_ACCEPTED, approved: false }],
    ['blocked', { ...NOT_ACCEPTED, account_blocked: true }],
  ])('%s: no ask, nothing to wait for', async (_, user) => {
    const { result } = renderAt('/', user);
    expect(result.current[2]).toBe(false);
    await act(async () => {});
    expect(mockGet).not.toHaveBeenCalled();
  });

  test.each(['/welcome', '/invitation/abc', '/confirm-account-deletion', '/account-restore', '/prepared-account'])(
    'a session that starts on %s asks neither before the terms nor after them', async (path) => {
      const { result, rerender } = renderAt(path, NOT_ACCEPTED);
      await act(async () => {});
      expect(result.current[2]).toBe(false);
      rerender({ u: READY, path: '/' });
      await act(async () => {});
      expect(mockGet).not.toHaveBeenCalled();
      expect(result.current[0]).toBeNull();
    });
});

test.each(['/confirm-account-deletion', '/account-restore'])(
  'a session that starts on %s never asks', async (path) => {
    const { result, rerender } = renderAt(path);
    rerender({ u: READY, path: '/' });
    await act(async () => {});
    expect(mockGet).not.toHaveBeenCalled();
    expect(result.current[0]).toBeNull();
  });

test('restore: the full reload onto the landing page stays silent, then asks again', async () => {
  // On /account-restore nobody is signed in yet.
  const first = renderAt('/account-restore', null);
  first.unmount();
  // window.location.assign: a new session, now signed in, on the next page.
  const landing = renderAt('/');
  await act(async () => {});
  expect(mockGet).not.toHaveBeenCalled();
  expect(landing.result.current[0]).toBeNull();
  landing.unmount();
  // The next visit asks as usual.
  renderAt('/');
  expect(mockGet).toHaveBeenCalledTimes(1);
});

describe('a tab opened by a link in a changelog section', () => {
  const loadAt = (address) => {
    window.history.replaceState(null, '', address);
    takeChangelogMark();
  };
  afterEach(() => loadAt('/'));

  test('asks nothing there, nor on the pages after it; the next load asks', async () => {
    loadAt(changelogLinkHref('/vision'));
    const { result, rerender, unmount } = renderAt('/vision');
    rerender({ u: READY, path: '/' });
    await act(async () => {});
    expect(mockGet).not.toHaveBeenCalled();
    expect(result.current[0]).toBeNull();
    unmount();
    // A reload: the mark is off the address.
    loadAt(window.location.href);
    renderAt('/vision');
    expect(mockGet).toHaveBeenCalledTimes(1);
  });

  test('before the terms: nothing to wait for, no changelog, and no ask after them', async () => {
    loadAt(changelogLinkHref('/vision'));
    const { result, rerender } = renderAt('/vision', NOT_ACCEPTED);
    await waitFor(() => expect(result.current[2]).toBe(false));
    rerender({ u: NOT_ACCEPTED, path: '/log' });
    expect(result.current[2]).toBe(false);
    rerender({ u: READY, path: '/log' });
    await act(async () => {});
    expect(mockGet).not.toHaveBeenCalled();
    expect(result.current[0]).toBeNull();
  });
});

test('skipUpdatesOnce: the next load does not ask, the one after does', async () => {
  skipUpdatesOnce();
  const a = renderAt('/');
  await act(async () => {});
  expect(mockGet).not.toHaveBeenCalled();
  expect(window.sessionStorage.getItem(QUIET_FLAG)).toBeNull();
  a.unmount();
  renderAt('/');
  expect(mockGet).toHaveBeenCalledTimes(1);
});
