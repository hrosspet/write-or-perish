import { renderHook, act } from '@testing-library/react';
import api from '../api';
import { POLL_MS, useIntroductions } from './useIntroductions';
import {
  ASKED, CARD, DONE, SENDER, archived, introduction, overview, refused, request, search,
} from '../utils/introductionsFixtures';

jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: jest.fn(), post: jest.fn(), put: jest.fn(), patch: jest.fn(), delete: jest.fn(),
  },
}));

let shown = 'visible';
Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => shown });
const look = (state) => act(async () => {
  shown = state;
  document.dispatchEvent(new Event('visibilitychange'));
});
const pass = (ms) => act(async () => { jest.advanceTimersByTime(ms); });
const answers = (data) => api.get.mockResolvedValue({ data: overview(data) });
const open = async () => {
  const hook = renderHook(() => useIntroductions());
  await act(async () => {});
  return hook;
};

beforeEach(() => {
  jest.useFakeTimers();
  jest.resetAllMocks();
  shown = 'visible';
});
afterEach(() => jest.useRealTimers());

test('asks once when nothing runs', async () => {
  answers(DONE);
  const { result } = await open();
  expect(result.current.status).toBe('ready');
  await pass(POLL_MS * 5);
  expect(api.get).toHaveBeenCalledTimes(1);
});

test('asks again while a search runs, and stops when it is done', async () => {
  answers({ search: search('reading', { people_read: 25 }) });
  const { result } = await open();
  await pass(POLL_MS);
  await pass(POLL_MS);
  expect(api.get).toHaveBeenCalledTimes(3);
  answers(DONE);
  await pass(POLL_MS);
  expect(result.current.data.search.state).toBe('done');
  await pass(POLL_MS * 5);
  expect(api.get).toHaveBeenCalledTimes(4);
});

test('asks again while a message is drafted', async () => {
  answers({
    ...DONE, introductions: [archived(1, { message: { state: 'drafting', message: '', for_them: '', error: null } })],
  });
  await open();
  await pass(POLL_MS);
  expect(api.get).toHaveBeenCalledTimes(2);
});

test('is quiet in a hidden tab and asks at once when the person is back', async () => {
  answers({ search: search('reading') });
  await open();
  await look('hidden');
  await pass(POLL_MS * 10);
  expect(api.get).toHaveBeenCalledTimes(1);
  await look('visible');
  expect(api.get).toHaveBeenCalledTimes(2);
  await pass(POLL_MS);
  expect(api.get).toHaveBeenCalledTimes(3);
});

test('says when the server does not answer, keeps asking, and recovers', async () => {
  answers({ search: search('reading') });
  const { result } = await open();
  api.get.mockRejectedValue(new Error('offline'));
  await pass(POLL_MS);
  await pass(POLL_MS);
  expect(result.current.lost).toBe(false);
  await pass(POLL_MS);
  expect(result.current.lost).toBe(true);
  expect(result.current.data.search.state).toBe('reading');
  answers({ search: search('writing') });
  await pass(POLL_MS);
  expect(result.current.lost).toBe(false);
  expect(result.current.data.search.state).toBe('writing');
});

test('an answer asked for before a change does not undo it', async () => {
  const running = { ...DONE, search: search('reading') };
  answers(running);
  const { result } = await open();
  let late;
  api.get.mockReturnValue(new Promise((ok) => { late = ok; }));
  await pass(POLL_MS);
  api.patch.mockResolvedValue({ data: {} });
  await act(async () => { await result.current.mark(1, 'set_aside', 'too_general', 'x'); });
  expect(api.patch).toHaveBeenCalledWith('/introductions/1', { state: 'set_aside', reason: 'too_general', note: 'x' });
  await act(async () => { late({ data: overview(running) }); });
  expect(result.current.data.introductions[0].state).toBe('set_aside');
});

test.each([
  ['the window has the focus again', () => act(async () => { window.dispatchEvent(new Event('focus')); })],
  ['the tab is shown again', async () => { await look('hidden'); await look('visible'); }],
])('with nothing running, asks again once %s: an answer is there', async (_, comeBack) => {
  answers(DONE);
  const { result } = await open();
  const answer = { kind: 'yes', note: 'Send it.', at: 'x' };
  answers({ ...DONE, introductions: [archived(1, { answer })] });
  await comeBack();
  expect(api.get).toHaveBeenCalledTimes(2);
  expect(result.current.data.introductions[0].answer).toEqual(answer);
  // No answer from the server leaves the page as it is.
  api.get.mockRejectedValue(new Error('offline'));
  await comeBack();
  expect(result.current.status).toBe('ready');
  expect(result.current.data.introductions[0].answer).toEqual(answer);
});

test('a page that could not be loaded is there once the person comes back', async () => {
  api.get.mockRejectedValue(new Error('offline'));
  const { result } = await open();
  expect(result.current.status).toBe('failed');
  answers(DONE);
  await act(async () => { window.dispatchEvent(new Event('focus')); });
  expect(result.current.status).toBe('ready');
});

test('a message is in the data as soon as it is sent', async () => {
  answers({ ...DONE, introductions: [archived(1)] });
  const { result } = await open();
  api.put.mockReturnValue(new Promise(() => {}));
  act(() => { result.current.saveMessage(1, 'Dear 1', 'You would listen.'); });
  expect(result.current.data.introductions[0].message).toEqual({
    state: 'ready', message: 'Dear 1', for_them: 'You would listen.', error: null,
  });
});

test('opened again while the save of the last visit is on its way: the state after it', async () => {
  answers(DONE);
  const first = await open();
  let saved;
  api.patch.mockReturnValue(new Promise((ok) => { saved = ok; }));
  act(() => { first.result.current.mark(1, 'written'); });
  first.unmount();
  let early;
  api.get.mockReturnValueOnce(new Promise((ok) => { early = ok; }));
  const { result } = await open();
  await act(async () => { saved({ data: {} }); });
  answers({ ...DONE, introductions: [introduction(1, { state: 'written' })] });
  await act(async () => { early({ data: overview(DONE) }); });
  expect(result.current.data.introductions[0].state).toBe('written');
});

test('starting a search starts the asking', async () => {
  answers({});
  const { result } = await open();
  api.post.mockResolvedValue({ data: search('queued') });
  await act(async () => { await result.current.search(); });
  expect(api.post).toHaveBeenCalledWith('/introductions/search');
  expect(result.current.data.search.state).toBe('queued');
  await pass(POLL_MS);
  expect(api.get).toHaveBeenCalledTimes(2);
});

test('a refused change rejects and leaves everything as it was', async () => {
  answers({});
  const { result } = await open();
  api.put.mockRejectedValue(refused(400, 'The contact is longer than 200 characters.'));
  await act(async () => {
    await expect(result.current.saveCard({ ...CARD, contact: 'x' })).rejects.toThrow('400');
  });
  expect(result.current.data.card).toEqual(CARD);
});

test('asking, taking it back, and a contact changed meanwhile', async () => {
  answers(DONE);
  const { result } = await open();
  api.post.mockResolvedValue({ data: introduction(1, { state: 'asked', asked: ASKED }) });
  await act(async () => { await result.current.ask(1); });
  expect(api.post).toHaveBeenCalledWith('/introductions/1/ask');
  expect(result.current.data.introductions.map((i) => i.state)).toEqual(['asked', 'new']);
  api.put.mockResolvedValue({ data: { ...CARD, contact: 'marek@example.org' } });
  await act(async () => { await result.current.saveCard({ contact: 'marek@example.org' }); });
  expect(result.current.data.introductions[0].asked.contact).toBe('marek@example.org');
  api.delete.mockResolvedValue({ data: introduction(1) });
  await act(async () => { await result.current.withdraw(1); });
  expect(api.delete).toHaveBeenCalledWith('/introductions/1/ask');
  expect(result.current.data.introductions[0].state).toBe('new');
  // Nothing was left of it on the server.
  api.delete.mockResolvedValue({ data: null });
  await act(async () => { await result.current.withdraw(1); });
  expect(result.current.data.introductions.map((i) => i.id)).toEqual([2]);
});

test('an emptied contact takes back what waits, and nothing else', async () => {
  answers({
    introductions: [introduction(1, { state: 'asked', asked: ASKED }), introduction(2, { state: 'met', asked: ASKED })],
  });
  const { result } = await open();
  api.put.mockResolvedValue({ data: { ...CARD, contact: '' } });
  await act(async () => { await result.current.saveCard({ ...CARD, contact: '' }); });
  const [taken, met] = result.current.data.introductions;
  expect(taken).toMatchObject({ state: 'new', asked: null, ask_until: ASKED.until });
  expect(met).toMatchObject({ state: 'met', asked: ASKED });
});

test('after an undo the page is read again: a request of theirs may stand there now', async () => {
  answers({ introductions: [introduction(1, { state: 'set_aside' })] });
  const { result } = await open();
  answers({ requests: [request(5)] });
  api.patch.mockResolvedValue({ data: introduction(1) });
  await act(async () => { await result.current.mark(1, 'new'); });
  expect(result.current.data.introductions).toEqual([]);
  expect(result.current.data.requests).toEqual([request(5)]);
});

test('one introduction at its own address, for either of the two; gone, it says so', async () => {
  api.get.mockResolvedValue({ data: { theirs: request(1), card: CARD, sender: SENDER } });
  const { result } = renderHook(() => useIntroductions(1));
  await act(async () => {});
  expect(api.get.mock.calls[0][0]).toBe('/introductions/1');
  expect(result.current.data).toEqual({ introductions: [], requests: [request(1)], card: CARD, sender: SENDER });
  api.post.mockResolvedValue({ data: { theirs: request(1, { state: 'no' }) } });
  await act(async () => { await result.current.answer(1, 'no'); });
  expect(api.post).toHaveBeenCalledWith('/introductions/1/answer', { kind: 'no' });
  expect(result.current.data.requests[0].state).toBe('no');
  api.get.mockRejectedValue(refused(404, 'x'));
  await act(async () => { window.dispatchEvent(new Event('focus')); });
  expect(result.current.status).toBe('unavailable');
});

test('an account without it, and a server that fails, are told apart', async () => {
  api.get.mockRejectedValueOnce(refused(404, 'Not found'));
  expect((await open()).result.current.status).toBe('unavailable');
  api.get.mockRejectedValueOnce(refused(500, 'x'));
  expect((await open()).result.current.status).toBe('failed');
});
