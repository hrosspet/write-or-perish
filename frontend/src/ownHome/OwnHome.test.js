// A person's own Home page (OWN_HOME_V1, A.234): asking for it, looking at
// it, keeping it, and Loore's own Home coming back when it does not run.
let mockUserCtx;
let mockFrames = [];
jest.mock('../contexts/AudioContext', () => ({ useAudio: () => ({}) }));
const mockToast = jest.fn();
jest.mock('../contexts/ToastContext', () => ({ useToast: () => ({ addToast: mockToast }) }));
const mockPlay = jest.fn();
jest.mock('./play', () => ({ playRecording: (...args) => mockPlay(...args) }));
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
import { markStarting } from './marks';

const WRITER = { model: 'Opus 5.5', ai_off: false };
const page = (id, more = {}) => ({
  id, code: 'c', css: '', js: `page ${id}`, reads: ['intentions'], created_at: '2027-01-02T20:00:00Z',
  wish: 'Ask me what I heard', ...more,
});
const proposal = (more = {}) => ({
  id: 5, status: 'ready', wish: 'Ask me what I heard', says: 'The river level is not on it.', code: 'c', css: '',
  js: 'new page', reads: ['intentions'], failure: null, repair: false, before: null, ...more,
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
  mockToast.mockReset();
  mockPlay.mockReset();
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

test('leaving in the middle of a recording discards it, so that it does not turn up in Voice', async () => {
  await show('/?home=change');
  await act(async () => {
    mockMic.mock.calls.at(-1)[0].onRecordingStart();
    mockMic.mock.calls.at(-1)[0].onSession('s2');
  });
  await press('Back to Home');
  expect(api.delete).toHaveBeenCalledWith('/drafts/streaming/s2/discard');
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
  expect(api.delete).toHaveBeenCalledWith('/own-home/proposals');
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
  expect(api.post).toHaveBeenLastCalledWith('/own-home/proposals', {
    from: 'proposal', id: 5, repair: 'error:12', stood: false,
  });
  expect(screen.getByTestId('frame')).toHaveTextContent('repaired');
  const last = mockFrames[mockFrames.length - 1];
  await act(async () => { last.onStopped('hang', 0); });
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('heading', { name: 'The page stopped answering.' })).toBeInTheDocument();
  expect(screen.getByText('Your Home is as it was.')).toBeInTheDocument();
});

// They like a page they have not kept (4), ask for one more thing, and get no page for it.
const LIKED = proposal({ id: 4, js: 'the liked page', says: 'The river level is not on it.' });
const DECLINES = [
  [{ code: null, js: null, says: "A page can't reach a website." }, "A page can't reach a website."],
  [{ status: 'failed', failure: 'provider', code: null, js: null }, "Opus 5.5 didn't answer."],
];
test.each(DECLINES)('an answer without a page changes nothing on the page they looked at', async (answer, line) => {
  home = { ...HOME, agreed_reads: ['intentions'], proposal: proposal({ wish: "Add the river's level", ...answer, before: LIKED }) };
  await show('/?home=new');
  expect(screen.getByTestId('frame')).toHaveTextContent('the liked page');
  expect(screen.getByText(line)).toBeInTheDocument();
  expect(screen.getByText('This is the page as it was before.')).toBeInTheDocument();
  // What they asked for stands in the field again, for a change of the page they see.
  await press('Change something');
  expect(screen.getByRole('textbox')).toHaveValue("Add the river's level");
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Larger' } });
  api.post.mockResolvedValueOnce({ data: { proposal: proposal({ id: 6, status: 'writing', code: null, before: LIKED }) } });
  await press('Write the page');
  expect(api.post).toHaveBeenLastCalledWith('/own-home/proposals', { wish: 'Larger', from: 'proposal', id: 4 });
  // "Stop" takes them back to it.
  await press('Stop');
  expect(api.delete).toHaveBeenCalledWith('/own-home/proposals/6');
  expect(screen.getByTestId('frame')).toHaveTextContent('the liked page');
  api.post.mockResolvedValueOnce({ data: { ...home, active: true, proposal: null, page: page(7) } });
  await press('Keep it');
  expect(api.post.mock.calls.at(-1)[0]).toBe('/own-home/proposals/4/keep');
});

test('a first page that does not run: what they asked for stands in the field again', async () => {
  home = { ...HOME, agreed_reads: ['intentions'], proposal: proposal({ repair: true }) };
  await show('/?home=new');
  await act(async () => { mockFrames.at(-1).onStopped('hang', 0); });
  await press('Change what I asked for');
  expect(screen.getByRole('textbox')).toHaveValue('Ask me what I heard');
  api.post.mockResolvedValueOnce({ data: { proposal: proposal({ id: 6, status: 'writing', code: null }) } });
  await press('Write the page');
  expect(api.post.mock.calls.at(-1)[1]).toEqual({ wish: 'Ask me what I heard', from: 'nothing' });
});

test('a changed page that does not run, repaired or not, leaves the page before it', async () => {
  home = { ...HOME, agreed_reads: ['intentions'], proposal: proposal({ repair: true, before: LIKED }) };
  await show('/?home=new');
  await act(async () => { mockFrames.at(-1).onStopped('hang', 0); });
  expect(api.post).not.toHaveBeenCalled();
  expect(screen.getByTestId('frame')).toHaveTextContent('the liked page');
  expect(screen.getByText('The page stopped answering.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Ask Opus 5.5 to repair it' })).toBeInTheDocument();
});

test('a repair says whether the page had been on the screen for a while', async () => {
  home = { ...HOME, proposal: proposal(), agreed_reads: ['intentions'] };
  const now = Date.now();
  const clock = jest.spyOn(Date, 'now').mockReturnValue(now);
  await show('/?home=new');
  await act(async () => { mockFrames.at(-1).onSeen(); });
  clock.mockReturnValue(now + 20000);
  api.post.mockResolvedValueOnce({ data: { proposal: proposal({ id: 6, repair: true }) } });
  await act(async () => { mockFrames.at(-1).onStopped('error', 2); });
  expect(api.post.mock.calls.at(-1)[1]).toMatchObject({ id: 5, stood: true });
  clock.mockRestore();
});

test('a page with everything on it comes without a note, a repaired one with four words', async () => {
  home = { ...HOME, proposal: proposal({ says: '' }), agreed_reads: ['intentions'] };
  await show('/?home=new');
  expect(document.querySelectorAll('.own-home-says p')).toHaveLength(0);
  await act(async () => {
    api.post.mockResolvedValueOnce({ data: { proposal: proposal({ id: 6, repair: true, says: '' }) } });
    mockFrames.at(-1).onStopped('error', 2);
  });
  expect(screen.getByText('The page is repaired.')).toBeInTheDocument();
});

test("a request that fails is told, and neither ends nor blames the page", async () => {
  home = { ...HOME, active: true, page: page(7, { reads: ['entries'] }), agreed_reads: ['entries'] };
  const ok = api.get.getMockImplementation();
  api.get.mockImplementation(async (url) => (url === '/log' ? { data: { nodes: [
    { id: 3, thread_root_id: 3, node_type: 'user', username: 'ana', created_at: '2027-01-03T10:00:00Z', preview: 'x' },
  ] } } : ok(url)));
  await show();
  const { answer } = mockFrames[0];
  await act(async () => { await answer('entries', {}); });
  mockPlay.mockRejectedValue(new Error('offline'));
  await act(async () => { await answer('play', { id: 3 }); });
  expect(mockToast.mock.calls.at(-1)[0]).toBe("Loore couldn't play this recording just now.");
  api.put.mockRejectedValue(new Error('offline'));
  await act(async () => { await answer('remember', { value: '{"a":1}' }); });
  expect(mockToast.mock.calls.at(-1)[0]).toBe("Loore couldn't keep what you set just now.");
  api.get.mockImplementation(async (url) => { if (url === '/log') throw new Error('offline'); return ok(url); });
  await act(async () => { await answer('entries', {}); });
  expect(screen.getByText("Loore couldn't read everything your page shows just now.")).toBeInTheDocument();
  expect(screen.getByTestId('frame')).toBeInTheDocument();
  await press('Try it again');
  expect(screen.queryByText(/couldn't read everything/)).toBeNull();
  expect(screen.getByTestId('frame')).toBeInTheDocument();
});

test('a new page that has nothing to show because Loore could not read is not sent for repair', async () => {
  home = { ...HOME, proposal: proposal(), agreed_reads: ['intentions'] };
  await show('/?home=new');
  await act(async () => { await mockFrames.at(-1).answer('intentions', {}); }); // not expected by api.get: it fails
  await act(async () => { mockFrames.at(-1).onStopped('empty', 0); });
  expect(api.post).not.toHaveBeenCalled();
  expect(screen.getByRole('heading', { name: "Loore couldn't read what the page needs just now." })).toBeInTheDocument();
  await press('Try it again');
  expect(screen.getByTestId('frame')).toHaveTextContent('new page');
});

test("why something was not kept stays readable", async () => {
  const line = 'The weir hums at night when the gate is down and nobody writes that';
  home = { ...HOME, active: true, page: page(7), agreed_reads: ['intentions'] };
  api.get.mockImplementation(async (url) => (url === '/own-home/' ? { data: home }
    : { status: 200, data: { artifact: { content: `## Open\n${line}.\n` } } }));
  await show();
  await act(async () => { await mockFrames[0].answer('intentions', {}); });
  let said;
  await act(async () => { said = await mockFrames[0].answer('remember', { value: JSON.stringify({ line }) }); });
  expect(said.told).toBe(true); // so the frame reports no error of the page's (frame.test.js)
  expect(screen.getByText(/wanted to keep words from one of your entries/)).toBeInTheDocument();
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

test('a page is marked as opening while it opens in front, not in a tab behind', async () => {
  home = { ...HOME, active: true, page: page(7), agreed_reads: ['intentions'] };
  await show();
  const mark = () => localStorage.getItem('loore.ownHome.starting');
  expect(mark()).toBeNull();
  await act(async () => { mockFrames[0].onOpen(); });
  expect(mark()).not.toBeNull();
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  expect(mark()).toBeNull();
  delete document.hidden;
});

test("a page that took the browser tab with it is not opened again by itself", async () => {
  home = { ...HOME, active: true, page: page(7), agreed_reads: ['intentions'] };
  markStarting(7);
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
