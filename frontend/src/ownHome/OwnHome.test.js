// A person's own Home page (OWN_HOME_V1, A.234): asking for it, looking at
// it, keeping it, and Loore's own Home coming back when it does not run.
let mockUserCtx;
let mockFrames = [];
jest.mock('../contexts/AudioContext', () => ({ useAudio: () => ({}) }));
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: jest.fn() }) }));
jest.mock('../contexts/UserContext', () => ({ useUser: () => mockUserCtx }));
const mockMic = jest.fn(() => null);
jest.mock('../components/StreamingMicButton', () => (props) => mockMic(props));
jest.mock('../api', () => ({
  __esModule: true, default: { get: jest.fn(), post: jest.fn(), put: jest.fn(), delete: jest.fn() },
}));
jest.mock('./OwnHomeFrame', () => (props) => {
  mockFrames.push(props);
  return <div data-testid="frame">{props.page.js}</div>;
});

import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../api';
import HomePage from '../pages/HomePage';

const WRITER = { model: 'Opus 5.5', ai_off: false };
const page = (id, more = {}) => ({
  id, code: 'c', css: '', js: `page ${id}`, reads: ['intentions'], created_at: '2027-01-02T20:00:00Z',
  wish: 'Ask me what I heard', ...more,
});
const proposal = (more = {}) => ({
  id: 5, status: 'ready', wish: 'Ask me what I heard', says: 'The river level is not on it.', code: 'c', css: '',
  js: 'new page', reads: ['intentions'], failure: null, repair: false, ...more,
});
const HOME = { active: false, page: null, agreed_reads: [], memory: null, proposal: null, writer: WRITER };
let home;

const show = async (at = '/', user = {}) => {
  mockUserCtx = {
    user: { username: 'ana', has_own_entries: true, own_home: { active: home.active }, ...user },
    setUser: jest.fn(),
  };
  render(<MemoryRouter initialEntries={[at]}><HomePage /></MemoryRouter>);
  await act(async () => {});
};
const press = async (name) => { await act(async () => { fireEvent.click(screen.getByRole('button', { name })); }); };

beforeAll(() => {
  window.IntersectionObserver = class { observe() {} unobserve() {} disconnect() {} };
  window.scrollTo = () => {};
});
beforeEach(() => {
  mockFrames = [];
  mockMic.mockReset();
  mockMic.mockReturnValue(null);
  home = { ...HOME };
  localStorage.clear();
  sessionStorage.clear();
  ['get', 'post', 'put', 'delete'].forEach((m) => api[m].mockReset());
  api.get.mockImplementation(async (url) => {
    if (url === '/own-home/') return { data: home };
    throw new Error(`not expected: ${url}`);
  });
  api.delete.mockResolvedValue({});
});

test('without the setting Home is as it was and nothing is asked', async () => {
  mockUserCtx = { user: { username: 'ana', has_own_entries: true } };
  render(<MemoryRouter><HomePage /></MemoryRouter>);
  expect(screen.getByText('Voice')).toBeInTheDocument();
  expect(screen.queryByText('Change this page')).toBeNull();
  expect(api.get).not.toHaveBeenCalled();
});

test('a spoken wish stands after what was typed, without the title a recording gets', async () => {
  await show('/?home=change');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Large letters. ' } });
  await act(async () => { mockMic.mock.calls.at(-1)[0].onRecordingStart(); });
  await act(async () => {
    mockMic.mock.calls.at(-1)[0].onComplete({
      sessionId: 's1', content: '# 2027-01-02 20:41:07 Voice note\n\nAsk me what I heard.',
    });
  });
  expect(screen.getByRole('textbox')).toHaveValue('Large letters.\n\nAsk me what I heard.');
});

test('a wish goes out as it stands, and its page waits for a yes to what it reads', async () => {
  await show();
  await press('Change this page');
  expect(screen.getByText(/gets none of your entries/)).toBeInTheDocument();
  // A recording set to None isn't turned into text (recording_ai_usage).
  expect(mockMic.mock.calls[0][0].aiUsage).toBe('chat');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: ' Ask me what I heard ' } });
  api.post.mockResolvedValueOnce({ data: { proposal: proposal() } });
  await press('Write the page');
  expect(api.post).toHaveBeenLastCalledWith('/own-home/proposals', { wish: 'Ask me what I heard', from: 'nothing' });
  expect(screen.getByRole('heading', { name: 'Your page reads your intentions.' })).toBeInTheDocument();
  expect(screen.queryByTestId('frame')).toBeNull();
  api.post.mockResolvedValueOnce({ data: { agreed_reads: ['intentions'] } });
  await press('Show me the page');
  expect(api.post).toHaveBeenLastCalledWith('/own-home/agree', { reads: ['intentions'] });
  expect(screen.getByText('The river level is not on it.')).toBeInTheDocument();
  expect(screen.getByTestId('frame')).toHaveTextContent('new page');
});

test('"Keep it" makes it Home; what was set on it while looking comes along', async () => {
  home = { ...HOME, proposal: proposal(), agreed_reads: ['intentions'] };
  await show('/?home=new');
  await act(async () => { await mockFrames[0].answer('remember', { value: '{"river":"2027-01-30"}' }); });
  api.post.mockResolvedValueOnce({ data: { ...home, active: true, proposal: null, page: page(7) } });
  await press('Keep it');
  expect(api.post).toHaveBeenLastCalledWith('/own-home/proposals/5/keep', { memory: { river: '2027-01-30' } });
  expect(screen.getByTestId('frame')).toHaveTextContent('page 7');
});

test('"Leave it as it was" drops the new page', async () => {
  home = { ...HOME, proposal: proposal(), agreed_reads: ['intentions'] };
  await show('/?home=new');
  await press('Leave it as it was');
  expect(api.delete).toHaveBeenCalledWith('/own-home/proposals/5');
  expect(screen.getByText('Change this page')).toBeInTheDocument();
});

test('on a page not kept yet a press says what it would do', async () => {
  home = { ...HOME, proposal: proposal(), agreed_reads: ['intentions'] };
  await show('/?home=new');
  await act(async () => { await mockFrames[0].answer('record', { question: 'What did you hear today?' }); });
  expect(screen.getByText(/What did you hear today\?.*starts recording/)).toBeInTheDocument();
});

test('a new page that does not run is repaired once by itself, then only when asked', async () => {
  home = { ...HOME, proposal: proposal(), agreed_reads: ['intentions'] };
  await show('/?home=new');
  api.post.mockResolvedValueOnce({ data: { proposal: proposal({ id: 6, repair: true, js: 'repaired' }) } });
  await act(async () => { mockFrames[0].onStopped('error', 12); });
  expect(api.post).toHaveBeenLastCalledWith('/own-home/proposals', { from: 'proposal', repair: 'error:12' });
  expect(screen.getByTestId('frame')).toHaveTextContent('repaired');
  const last = mockFrames[mockFrames.length - 1];
  await act(async () => { last.onStopped('hang', 0); });
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('heading', { name: 'The page stopped answering.' })).toBeInTheDocument();
  expect(screen.getByText('Your Home is as it was.')).toBeInTheDocument();
});

test("a kept page that stops: Loore's own Home, one line, and no second run of it in this visit", async () => {
  home = { ...HOME, active: true, page: page(7), agreed_reads: ['intentions'] };
  await show();
  expect(screen.queryByText('Voice')).toBeNull();
  await act(async () => { mockFrames[0].onStopped('error', 3); });
  expect(screen.getByText("Your page stopped with an error, so this is Loore's own Home.")).toBeInTheDocument();
  expect(screen.getByText('Voice')).toBeInTheDocument();
  expect(screen.queryByTestId('frame')).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
  await press('Try it again');
  expect(screen.getByTestId('frame')).toBeInTheDocument();
});

test('a button that ends in an error is said, and can be repaired from there', async () => {
  home = { ...HOME, active: true, page: page(7), agreed_reads: ['intentions'] };
  await show();
  await act(async () => { mockFrames[0].onSlip(4); });
  expect(screen.getByText(/ended in an error. The page itself still runs/)).toBeInTheDocument();
  expect(screen.getByTestId('frame')).toBeInTheDocument();
  api.post.mockResolvedValueOnce({ data: { proposal: proposal({ status: 'writing', repair: true, code: null }) } });
  await press('Ask Opus 5.5 to repair it');
  expect(api.post).toHaveBeenLastCalledWith('/own-home/proposals', { from: 'page', repair: 'error:4' });
  expect(screen.getByRole('heading', { name: 'Opus 5.5 is repairing the page.' })).toBeInTheDocument();
});

test("a page that took the browser tab with it is not opened again by itself", async () => {
  home = { ...HOME, active: true, page: page(7), agreed_reads: ['intentions'] };
  localStorage.setItem('loore.ownHome.starting', '7');
  await show();
  expect(screen.queryByTestId('frame')).toBeNull();
  expect(screen.getByText(/didn't finish opening the last time/)).toBeInTheDocument();
});

test("Loore's Home and the way back stand outside the page", async () => {
  home = { ...HOME, active: true, page: page(7), agreed_reads: ['intentions'] };
  await show();
  api.post.mockResolvedValue({});
  await press("Loore's Home");
  expect(api.post).toHaveBeenLastCalledWith('/own-home/show', { own: false });
  expect(screen.getByText('Voice')).toBeInTheDocument();
  await press('Your page');
  expect(api.post).toHaveBeenLastCalledWith('/own-home/show', { own: true });
  expect(screen.getByTestId('frame')).toBeInTheDocument();
});

test('a page reads only what was agreed, whatever its first line says', async () => {
  home = { ...HOME, active: true, page: page(7, { reads: ['intentions', 'entries'] }), agreed_reads: ['intentions'] };
  await show();
  expect((await mockFrames[0].answer('entries', {})).ok).toBe(false);
});

test("when Loore can't be asked, a person with a page gets Loore's Home and the reason", async () => {
  home = { ...HOME, active: true };
  api.get.mockRejectedValue(new Error('offline'));
  await show();
  await waitFor(() => expect(screen.getByText(/couldn't be opened just now/)).toBeInTheDocument());
  expect(screen.getByText('Voice')).toBeInTheDocument();
});

test('with AI usage None nothing is asked for and the reason is said', async () => {
  home = { ...HOME, writer: { ...WRITER, ai_off: true } };
  await show('/?home=change');
  expect(screen.getByText(/AI usage is None/)).toBeInTheDocument();
  expect(screen.queryByRole('textbox')).toBeNull();
});

test('an earlier page is looked at beside the present one and used with one press', async () => {
  home = { ...HOME, active: true, page: page(7), agreed_reads: ['intentions'] };
  api.get.mockImplementation(async (url) => {
    if (url === '/own-home/') return { data: home };
    if (url === '/own-home/versions') return { data: { versions: [page(7), page(6, { wish: 'The first one' })] } };
    if (url === '/own-home/versions/6') return { data: { version: page(6) } };
    throw new Error(url);
  });
  await show('/?home=earlier');
  await act(async () => { fireEvent.click(screen.getByText('The first one')); });
  expect(screen.getAllByTestId('frame').map((f) => f.textContent)).toEqual(['page 7', 'page 6']);
  api.post.mockResolvedValueOnce({ data: { ...home, page: page(8) } });
  await press('Use this page');
  expect(api.post).toHaveBeenLastCalledWith('/own-home/versions/6/use');
  expect(screen.getByTestId('frame')).toHaveTextContent('page 8');
});
