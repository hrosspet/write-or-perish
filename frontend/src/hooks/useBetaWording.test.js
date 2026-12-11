// useBetaWording: the Beta's wording on the pages shown before sign-in
// (BETA_WORDING, GET /api/public/status). False until the answer arrives
// and on any error, so the old wording shows by default and a page never
// turns from the new wording back to the old one.
let mockAnswer = null;
const mockGets = [];
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (path) => {
      mockGets.push(path);
      return mockAnswer ? mockAnswer() : new Promise(() => {});
    },
  },
}));

import { act, renderHook, waitFor } from '@testing-library/react';
import useBetaWording, { BETA_NOTE, forgetBetaWording } from './useBetaWording';

const ok = (data) => () => Promise.resolve({ data });
const failed = (status) => () => Promise.reject(
  status ? { response: { status, data: {} } } : new Error('Network Error'));

beforeEach(() => {
  forgetBetaWording();
  mockAnswer = null;
  mockGets.length = 0;
});

test('the note says what the Beta is, with no price and no date', () => {
  expect(BETA_NOTE).toBe(
    'Loore is in Beta. It is a paid product, with a free period to try it first.');
});

test('false while the answer has not arrived', () => {
  const { result } = renderHook(() => useBetaWording());
  expect(result.current).toBe(false);
  expect(mockGets).toEqual(['/public/status']);
});

test('true once the server says so', async () => {
  mockAnswer = ok({ beta_wording: true });
  const { result } = renderHook(() => useBetaWording());
  expect(result.current).toBe(false);
  await waitFor(() => expect(result.current).toBe(true));
});

test('false when the server says false', async () => {
  mockAnswer = ok({ beta_wording: false });
  const { result } = renderHook(() => useBetaWording());
  await act(async () => {});
  expect(result.current).toBe(false);
});

test.each([
  ['a network error', failed()],
  ['a server error', failed(500)],
  ['a refusal', failed(403)],
  ['an answer without the field', ok({})],
  ['an answer that is not true', ok({ beta_wording: 'yes' })],
  ['no body', ok(null)],
])('false on %s', async (_name, answer) => {
  mockAnswer = answer;
  const { result } = renderHook(() => useBetaWording());
  await act(async () => {});
  expect(result.current).toBe(false);
});

test('a page opened after the answer has it from its first render, without asking again', async () => {
  mockAnswer = ok({ beta_wording: true });
  const first = renderHook(() => useBetaWording());
  await waitFor(() => expect(first.result.current).toBe(true));
  first.unmount();
  const values = [];
  renderHook(() => {
    const v = useBetaWording();
    values.push(v);
    return v;
  });
  expect(values[0]).toBe(true);
  expect(mockGets).toEqual(['/public/status']);
});

test('pages that open together share one request', async () => {
  mockAnswer = ok({ beta_wording: true });
  const a = renderHook(() => useBetaWording());
  const b = renderHook(() => useBetaWording());
  await waitFor(() => expect(a.result.current).toBe(true));
  await waitFor(() => expect(b.result.current).toBe(true));
  expect(mockGets).toEqual(['/public/status']);
});

test('after an error the next page asks again', async () => {
  mockAnswer = failed(500);
  const first = renderHook(() => useBetaWording());
  await act(async () => {});
  expect(first.result.current).toBe(false);
  first.unmount();
  mockAnswer = ok({ beta_wording: true });
  const second = renderHook(() => useBetaWording());
  await waitFor(() => expect(second.result.current).toBe(true));
  expect(mockGets).toEqual(['/public/status', '/public/status']);
});
