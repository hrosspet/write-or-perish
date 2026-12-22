import { renderHook, act } from '@testing-library/react';
import useAutosave, { AUTOSAVE_MS } from './useAutosave';

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

const settle = () => act(async () => {});

test('saves once after a pause, with the newest value', async () => {
  const save = jest.fn(() => Promise.resolve());
  const { result } = renderHook(() => useAutosave(save));
  act(() => result.current.changed('a'));
  act(() => { jest.advanceTimersByTime(AUTOSAVE_MS - 1); });
  act(() => result.current.changed('ab'));
  act(() => { jest.advanceTimersByTime(AUTOSAVE_MS - 1); });
  expect(save).not.toHaveBeenCalled();
  act(() => { jest.advanceTimersByTime(1); });
  await settle();
  expect(save.mock.calls).toEqual([['ab']]);
  expect(result.current.state).toBe('saved');
});

test('what changes while a save is on its way is saved after it, never at the same time', async () => {
  const answers = [];
  const save = jest.fn(() => new Promise((ok) => answers.push(ok)));
  const { result } = renderHook(() => useAutosave(save));
  act(() => { result.current.changed('a'); result.current.flush(); });
  act(() => { result.current.changed('b'); result.current.changed('c'); result.current.flush(); });
  expect(save.mock.calls).toEqual([['a']]);
  await act(async () => { answers[0](); });
  expect(save.mock.calls).toEqual([['a'], ['c']]);
  await act(async () => { answers[1](); });
  expect(result.current.state).toBe('saved');
});

test('a failure is told and the value is kept for the next try', async () => {
  const save = jest.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue();
  const { result } = renderHook(() => useAutosave(save));
  let saved;
  await act(async () => { result.current.changed('a'); saved = await result.current.flush(); });
  expect(saved).toBe(false);
  expect(result.current.state).toBe('failed');
  await act(async () => { saved = await result.current.flush(); });
  expect(saved).toBe(true);
  expect(save).toHaveBeenLastCalledWith('a');
  expect(result.current.state).toBe('saved');
});

test('leaving the page sends what is left; forget() drops it', async () => {
  const save = jest.fn(() => Promise.resolve());
  const first = renderHook(() => useAutosave(save));
  act(() => first.result.current.changed('a'));
  first.unmount();
  await settle();
  expect(save.mock.calls).toEqual([['a']]);

  const second = renderHook(() => useAutosave(save));
  act(() => { second.result.current.changed('b'); second.result.current.forget(); });
  second.unmount();
  await settle();
  expect(save).toHaveBeenCalledTimes(1);
});
