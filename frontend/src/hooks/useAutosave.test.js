import { renderHook, act } from '@testing-library/react';
import useAutosave, { AUTOSAVE_MS, forgetUnsaved } from './useAutosave';

beforeEach(() => { jest.useFakeTimers(); forgetUnsaved(); });
afterEach(() => jest.useRealTimers());

const settle = () => act(async () => {});
const KEY = '1 lines';
const leaving = () => {
  const event = new Event('beforeunload', { cancelable: true });
  act(() => { window.dispatchEvent(event); });
  return event.defaultPrevented; // whether the browser asks
};

test('saves once after a pause, with the newest value', async () => {
  const save = jest.fn(() => Promise.resolve());
  const { result } = renderHook(() => useAutosave(save, KEY));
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
  const { result } = renderHook(() => useAutosave(save, KEY));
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
  const { result } = renderHook(() => useAutosave(save, KEY));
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
  const first = renderHook(() => useAutosave(save, KEY));
  act(() => first.result.current.changed('a'));
  first.unmount();
  await settle();
  expect(save.mock.calls).toEqual([['a']]);

  const second = renderHook(() => useAutosave(save, KEY));
  act(() => { second.result.current.changed('b'); second.result.current.forget(); });
  second.unmount();
  await settle();
  expect(save).toHaveBeenCalledTimes(1);
});

describe('text that is not saved yet', () => {
  const offline = () => jest.fn().mockRejectedValue(new Error('offline'));
  const typed = async (save, value, key = KEY) => {
    const field = renderHook(() => useAutosave(save, key));
    await act(async () => { field.result.current.changed(value); await field.result.current.flush(); });
    return field;
  };

  test('is there when the field is opened again, and sent; once saved it is not kept', async () => {
    (await typed(offline(), 'mine')).unmount();
    await settle();
    const save = jest.fn(() => Promise.resolve());
    const again = renderHook(() => useAutosave(save, KEY));
    expect(again.result.current.kept).toBe('mine');
    await settle();
    expect(save.mock.calls).toEqual([['mine']]);
    expect(again.result.current.state).toBe('saved');
    again.unmount();
    expect(renderHook(() => useAutosave(save, KEY)).result.current.kept).toBeNull();
  });

  test('belongs to its account and field, and is gone after signing out', async () => {
    (await typed(offline(), 'mine')).unmount();
    await settle();
    const keptBy = (key) => {
      const { result, unmount } = renderHook(() => useAutosave(offline(), key));
      const { kept } = result.current;
      unmount();
      return kept;
    };
    expect([keptBy('1 message 7'), keptBy('2 lines')]).toEqual([null, null]);
    forgetUnsaved();
    expect(keptBy(KEY)).toBeNull();
    expect(leaving()).toBe(false);
  });

  test('opened again while it is still being sent: it is there, and that page hears of the save', async () => {
    let answer;
    const first = renderHook(() => useAutosave(() => new Promise((ok) => { answer = ok; }), KEY));
    act(() => { first.result.current.changed('mine'); });
    first.unmount();
    const save = jest.fn(() => Promise.resolve());
    const again = renderHook(() => useAutosave(save, KEY));
    expect(again.result.current.kept).toBe('mine');
    await act(async () => { answer(); });
    expect(save.mock.calls).toEqual([['mine']]);
    expect(again.result.current.state).toBe('saved');
  });

  test('is not kept for something the server no longer has', async () => {
    const gone = Object.assign(new Error('409'), { response: { status: 409, data: {} } });
    (await typed(jest.fn().mockRejectedValue(gone), 'mine')).unmount();
    await settle();
    expect(renderHook(() => useAutosave(offline(), KEY)).result.current.kept).toBeNull();
  });

  test('leaving the site asks after a failed save, also from another page of the app', async () => {
    const save = offline();
    const field = await typed(save, 'mine');
    expect(leaving()).toBe(true);
    field.unmount();
    await settle();
    expect(leaving()).toBe(true);
    await settle();
    // Back online it is sent from there, and nothing has to ask.
    save.mockResolvedValue();
    await act(async () => { window.dispatchEvent(new Event('online')); });
    expect(save).toHaveBeenLastCalledWith('mine');
    expect(leaving()).toBe(false);
  });

  test('leaving the site asks while newer text waits behind a slow save, not for the save alone', async () => {
    const { result } = renderHook(() => useAutosave(() => new Promise(() => {}), KEY));
    act(() => { result.current.changed('a'); result.current.flush(); });
    expect(leaving()).toBe(false);
    act(() => { result.current.changed('ab'); });
    expect(leaving()).toBe(true);
  });
});
