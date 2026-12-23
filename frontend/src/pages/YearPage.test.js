import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import YearPage, { dayOf } from './YearPage';
import YearLine from '../components/YearLine';
import YearPicture, { linesOf } from '../components/YearPicture';
import api from '../api';
import { ThemeProvider } from '../contexts/ThemeContext';
import { ToastProvider } from '../contexts/ToastContext';
import { useUser } from '../contexts/UserContext';

jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), put: jest.fn(), delete: jest.fn() },
}));
jest.mock('../contexts/UserContext', () => ({ useUser: jest.fn() }));

const WISH = { node_id: 3, words: 'Somebody else has a key.', date: '2026-01-03' };
const DAY = { node_id: 90, words: 'It was already running.', date: '2026-10-10' };
const passage = (over) => ({
  id: 'w1', part: 'wanted', lead: WISH, shown: [], name: null, said: 'No later entry mentions it.',
  became: 'open', own: null, out: false, whole: true, ...over,
});
const FIND = passage({ id: 'n1', part: 'unnoticed', shown: [DAY], said: 'On 10 October it ran.', became: null });
const review = (over) => ({
  id: 7, made_at: '2026-12-29T09:20:00Z', latest: true, session: null, passages: [passage(), FIND],
  question: 'What shall it be?', something_gone: false, left_out: false, in_part: false, ...over,
});
const page = (over) => ({
  year: 2026, kind: 'year', since: '2026-01-01', ai_off: false, model: 'Claude Opus 5.5',
  can_voice: true, run: null, review: null, versions: [], ...over,
});

function Where() {
  const { pathname, search } = useLocation();
  return <p data-testid="where">{pathname + search}</p>;
}

async function open(data, at = '/year/2026') {
  api.get.mockResolvedValue({ data });
  await act(async () => {
    render(
      <ThemeProvider>
        <MemoryRouter initialEntries={[at]}>
          <Where />
          <Routes>
            <Route path="/year/:year" element={<YearPage />} />
            <Route path="*" element={<p>elsewhere</p>} />
          </Routes>
        </MemoryRouter>
      </ThemeProvider>);
  });
}

beforeEach(() => {
  jest.clearAllMocks();
  window.scrollTo = jest.fn();
  useUser.mockReturnValue({ user: { id: 1, year_v1_enabled: true }, setUser: jest.fn() });
});

test('says what is read and starts only at the press', async () => {
  await open(page());
  expect(screen.getByText(/does not read entries whose AI usage is None/)).toBeInTheDocument();
  expect(api.post).not.toHaveBeenCalled();
  api.post.mockResolvedValue({ data: page({ run: { state: 'waiting', step: null } }) });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Look back on 2026' })); });
  expect(api.post).toHaveBeenCalledWith('/year/2026/start');
  expect(screen.getByText(/You can leave this page and come back/)).toBeInTheDocument();
});

test('somebody without a year is told so and offered what there is', async () => {
  await open(page({ kind: 'part', since: '2026-11-03' }));
  expect(screen.getByText(/begins on 3 November/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Look back on 2026' })).toBeInTheDocument();
});

test('with too little writing nothing is offered', async () => {
  await open(page({ kind: 'nothing', since: null }));
  expect(screen.getByText(/not enough of your writing/)).toBeInTheDocument();
  expect(screen.queryByRole('button')).toBeNull();
});

test('with AI usage None nothing is offered', async () => {
  await open(page({ ai_off: true }));
  expect(screen.queryByRole('button', { name: /Look back/ })).toBeNull();
});

test('every quote has its day and leads to its entry', async () => {
  await open(page({ review: review() }));
  expect(screen.getByRole('link', { name: '10 October' })).toHaveAttribute('href', '/node/90');
  expect(screen.getAllByRole('link', { name: '3 January' })).toHaveLength(2);
  expect(screen.getByText('It was already running.')).toBeInTheDocument();
  expect(screen.getByText('Still open')).toBeInTheDocument();
});

test('a part with nothing in it is not there', async () => {
  await open(page({ review: review({ passages: [passage()] }) }));
  expect(screen.queryByText('What you may not have noticed')).toBeNull();
  expect(screen.queryByText('What kept coming back')).toBeNull();
});

test('says that something is gone, and why', async () => {
  await open(page({
    review: review({ something_gone: true, passages: [passage({ said: null, became: null, whole: false })] }),
  }));
  expect(screen.getByText(/deleted, changed or set to AI usage None/)).toBeInTheDocument();
});

test('a wish that stands alone can be corrected and taken out too', async () => {
  await open(page({ review: review({ passages: [passage({ said: null, became: null })] }) }));
  fireEvent.click(screen.getByText("That's not how it was"));
  expect(screen.getByText('Take this out')).toBeEnabled();
});

test('what is being written stays under its passage when a new version arrives', async () => {
  jest.useFakeTimers();
  try {
    const other = passage({ lead: { ...WISH, words: 'I call my mother on Sundays.' } });
    await open(page({ run: { state: 'running', step: 'checking' }, review: review({ passages: [passage()] }) }));
    fireEvent.click(screen.getByText("That's not how it was"));
    fireEvent.change(screen.getByLabelText('How was it?'), { target: { value: 'I have it since May.' } });
    // The next version: its w1 is about something else.
    const newest = review({ id: 8, passages: [other, passage({ id: 'w2' })] });
    api.get.mockResolvedValue({ data: page({ review: newest }) });
    await act(async () => { jest.advanceTimersByTime(4100); });
    expect(screen.getByLabelText('How was it?')).toHaveValue('I have it since May.');
    expect(screen.getByText(WISH.words)).toBeInTheDocument();
    expect(screen.queryByText('I call my mother on Sundays.')).toBeNull();
    expect(screen.getByText(/A new version of your year is there/)).toBeInTheDocument();
    // Saved where it was written; then the new version is shown.
    api.put.mockResolvedValue({ data: { review: review({ latest: false, passages: [passage({ own: 'I have it since May.' })] }) } });
    api.get.mockResolvedValue({ data: page({ review: { ...newest, passages: [other, passage({ id: 'w2', own: 'I have it since May.' })] } }) });
    await act(async () => { fireEvent.click(screen.getByText('Save')); });
    expect(api.put).toHaveBeenCalledWith('/year/reviews/7/passages/w1', { own: 'I have it since May.' });
    expect(screen.getByText('I call my mother on Sundays.')).toBeInTheDocument();
    expect(screen.getByText('I have it since May.')).toBeInTheDocument();
    expect(screen.queryByText(/This is an earlier version/)).toBeNull();
  } finally {
    jest.useRealTimers();
  }
});

test('says how many imported files are left out, before the start and when it is not enough', async () => {
  await open(page({ files_left_out: 12 }));
  expect(screen.getByText(/does not read 12 of your imported files: too many carry the same day/)).toBeInTheDocument();
});

test('with nothing but an export the page says why it is not enough', async () => {
  await open(page({ kind: 'nothing', since: null, files_left_out: 12 }));
  expect(screen.getByText(/not enough of your writing.*does not read 12 of your imported files.*Once there is more/)).toBeInTheDocument();
});

test('only a model the person chose is called chosen', async () => {
  await open(page({ model_chosen: true }));
  expect(screen.getByText(/Claude Opus 5.5, the model you chose, does it/)).toBeInTheDocument();
});

test('a model they never chose is not', async () => {
  await open(page({ model_chosen: false }));
  expect(screen.getByText(/Claude Opus 5.5, the model Loore answers you with, does it/)).toBeInTheDocument();
});

test('the message of a failed making goes when it is closed', async () => {
  await open(page({ run: { state: 'failed', message: 'The model did not answer.' }, review: review() }));
  api.delete.mockResolvedValue({ data: page({ review: review() }) });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Close' })); });
  expect(api.delete).toHaveBeenCalledWith('/year/2026/failed');
  expect(screen.queryByRole('alert')).toBeNull();
});

test('the person writes how it was, and their words stand there', async () => {
  await open(page({ review: review({ passages: [FIND] }) }));
  fireEvent.click(screen.getByText("That's not how it was"));
  expect(screen.getByText('Save')).toBeDisabled();
  fireEvent.change(screen.getByLabelText('How was it?'), { target: { value: 'Wenzel opened.' } });
  api.put.mockResolvedValue({ data: { review: review({ passages: [{ ...FIND, own: 'Wenzel opened.' }] }) } });
  await act(async () => { fireEvent.click(screen.getByText('Save')); });
  expect(api.put).toHaveBeenCalledWith('/year/reviews/7/passages/n1', { own: 'Wenzel opened.' });
  expect(screen.getByText('Wenzel opened.')).toBeInTheDocument();
  expect(screen.queryByText('On 10 October it ran.')).toBeNull();
  expect(screen.getByText("Show Loore's words again")).toBeInTheDocument();
});

test('a passage is taken out and can be put back', async () => {
  await open(page({ review: review({ passages: [FIND] }) }));
  fireEvent.click(screen.getByText("That's not how it was"));
  api.put.mockResolvedValue({ data: { review: review({ passages: [{ ...FIND, out: true }] }) } });
  await act(async () => { fireEvent.click(screen.getByText('Take this out')); });
  expect(api.put).toHaveBeenCalledWith('/year/reviews/7/passages/n1', { out: true });
  expect(screen.queryByText('It was already running.')).toBeNull();
  api.put.mockResolvedValue({ data: { review: review({ passages: [FIND] }) } });
  await act(async () => { fireEvent.click(screen.getByText('Put it back')); });
  expect(api.put).toHaveBeenLastCalledWith('/year/reviews/7/passages/n1', { out: false });
  expect(screen.getByText('It was already running.')).toBeInTheDocument();
});

/** An answer that comes when the test says so. */
function later() {
  const wait = {};
  wait.promise = new Promise((resolve, reject) => { Object.assign(wait, { resolve, reject }); });
  return wait;
}

const OUT = { ...FIND, out: true };
test.each([
  ['Put it back', page({ review: review({ passages: [OUT] }) }), 'put',
    { review: review({ passages: [FIND] }) }],
  ["Show Loore's words again", page({ review: review({ passages: [{ ...FIND, own: 'Wenzel opened.' }] }) }), 'put',
    { review: review({ passages: [FIND] }) }],
  ['Look back on 2026', page(), 'post', page({ run: { state: 'waiting', step: null } })],
  ['Answer in text', page({ review: review() }), 'post', { open: { text: '/node/12' } }],
])('%s: a second press waits for the first one\'s answer', async (name, data, verb, answer) => {
  await open(data);
  const button = screen.getByText(name);
  const wait = later();
  api[verb].mockReturnValue(wait.promise);
  // Both before the page is drawn again, and once more after it.
  await act(async () => { button.click(); button.click(); });
  expect(button).toBeDisabled();
  fireEvent.click(button);
  expect(api[verb]).toHaveBeenCalledTimes(1);
  await act(async () => { wait.resolve({ data: answer }); });
  expect(screen.queryByText(name)).toBeNull();
});

test('when no answer comes it is said, and the button can be pressed again', async () => {
  await open(page({ review: review({ passages: [OUT] }) }));
  api.put.mockRejectedValueOnce(new Error('timeout'));
  await act(async () => { fireEvent.click(screen.getByText('Put it back')); });
  expect(screen.getByRole('alert')).toHaveTextContent('Loore did not answer. Try again in a moment.');
  expect(screen.getByText('Put it back')).toBeEnabled();
  api.put.mockRejectedValueOnce({ response: { status: 503, data: { error: 'Your year is busy.' } } });
  await act(async () => { fireEvent.click(screen.getByText('Put it back')); });
  expect(screen.getByRole('alert')).toHaveTextContent('Your year is busy.');
  api.put.mockResolvedValueOnce({ data: { review: review({ passages: [FIND] }) } });
  await act(async () => { fireEvent.click(screen.getByText('Put it back')); });
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByText('It was already running.')).toBeInTheDocument();
});

// Each answer knows only of its own change; the page's own load of both.
test.each([['first', 0, 1], ['second', 1, 0]])(
  'two passages put back at once are both back when the %s answer comes first', async (_name, a, b) => {
    const wish = passage({ out: true });
    await open(page({ review: review({ passages: [wish, OUT] }) }));
    const puts = [later(), later()];
    const answers = [review({ passages: [passage(), OUT] }), review({ passages: [wish, FIND] })];
    api.put.mockReturnValueOnce(puts[0].promise).mockReturnValueOnce(puts[1].promise);
    const [one, two] = screen.getAllByText('Put it back');
    await act(async () => { one.click(); two.click(); });
    const load = later();
    api.get.mockReturnValue(load.promise);
    await act(async () => { puts[a].resolve({ data: { review: answers[a] } }); });
    await act(async () => { puts[b].resolve({ data: { review: answers[b] } }); });
    await act(async () => { load.resolve({ data: page({ review: review({ passages: [passage(), FIND] }) }) }); });
    expect(api.get).toHaveBeenLastCalledWith('/year/2026', { params: { version: 7 } });
    expect(screen.queryByText('Put it back')).toBeNull();
    expect(screen.getByText('On 10 October it ran.')).toBeInTheDocument();
  });

test.each(['Put it back', 'Look back again'])(
  '%s: another version opened before the answer comes is the one on the screen', async (name) => {
    const versions = [{ id: 7, made_at: '2026-12-29T09:20:00Z' }, { id: 1, made_at: '2026-12-28T09:20:00Z' }];
    await open(page({ review: review({ passages: [OUT] }), versions }));
    const [press, load] = [later(), later()];
    api.put.mockReturnValue(press.promise);
    api.post.mockReturnValue(press.promise);
    api.get.mockReturnValue(load.promise);
    await act(async () => { screen.getAllByText(name).pop().click(); });
    await act(async () => { fireEvent.click(document.querySelector('a[href="/year/2026?version=1"]')); });
    await act(async () => { press.resolve({ data: { ...page({ review: review() }) } }); });
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Your 2026');
    await act(async () => { load.resolve({ data: page({ versions, review: review({ id: 1, latest: false }) }) }); });
    expect(screen.getByText(/This is an earlier version/)).toBeInTheDocument();
    expect(api.get).toHaveBeenLastCalledWith('/year/2026', { params: { version: '1' } });
  });

test('of a long year it says that something can be missing', async () => {
  await open(page({ review: review({ in_part: true }) }));
  expect(screen.getByText(/something can be missing here/)).toBeInTheDocument();
});

test('an earlier version is only read', async () => {
  await open(page({
    review: review({ latest: false }),
    versions: [{ id: 8, made_at: '2026-12-29T10:00:00Z' }, { id: 7, made_at: '2026-12-29T09:20:00Z' }],
  }), '/year/2026?version=7');
  expect(api.get).toHaveBeenCalledWith('/year/2026', { params: { version: '7' } });
  expect(screen.getByText('Open the newest one')).toBeInTheDocument();
  expect(screen.queryByText("That's not how it was")).toBeNull();
  expect(screen.queryByText('What shall it be?')).toBeNull();
});

test('the answer opens the session', async () => {
  await open(page({ review: review() }));
  api.post.mockResolvedValue({ data: { mode: 'text', open: { text: '/node/12', voice: '/voice?parent=12' } } });
  await act(async () => { fireEvent.click(screen.getByText('Answer in text')); });
  expect(api.post).toHaveBeenCalledWith('/year/reviews/7/session', { mode: 'text' });
  expect(screen.getByTestId('where')).toHaveTextContent('/node/12');
});

test('a run that stopped says why; the page is read again when it comes to the front', async () => {
  await open(page({ run: { state: 'failed', message: 'The model did not answer.' } }));
  expect(screen.getByRole('alert')).toHaveTextContent('The model did not answer.');
  const before = api.get.mock.calls.length;
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  await waitFor(() => expect(api.get.mock.calls.length).toBe(before + 1));
});

test('switched off, the page goes Home', async () => {
  useUser.mockReturnValue({ user: { id: 1 }, setUser: jest.fn() });
  await open(page());
  expect(screen.getByText('elsewhere')).toBeInTheDocument();
});

test("Home's line closes for good, with an Undo", async () => {
  const user = { id: 1, year_v1_enabled: true, year_line: { year: 2026, made: false } };
  const setUser = jest.fn((change) => { user.year_line = change(user).year_line; });
  useUser.mockImplementation(() => ({ user, setUser }));
  render(<ToastProvider><MemoryRouter><YearLine /></MemoryRouter></ToastProvider>);
  expect(screen.getByRole('link', { name: 'Look back on 2026' })).toHaveAttribute('href', '/year/2026');
  const wait = later();
  api.put.mockReturnValue(wait.promise);
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: /for good/ })); });
  expect(screen.getByRole('button', { name: /for good/ })).toBeDisabled();
  await act(async () => { wait.resolve({ data: { year_line: null } }); });
  expect(api.put).toHaveBeenCalledWith('/year/line', { closed: true });
  expect(screen.queryByRole('link')).toBeNull();
  api.put.mockResolvedValue({ data: { year_line: { year: 2026, made: false } } });
  await act(async () => { fireEvent.click(screen.getByText('Undo')); });
  expect(screen.getByRole('link', { name: 'Look back on 2026' })).toBeInTheDocument();
});

test('a sentence is set in lines that fit', () => {
  const measure = (s) => s.length;
  expect(linesOf('one two three four', 9, measure)).toEqual(['one two', 'three', 'four']);
  expect(linesOf('one\ntwo', 9, measure)).toEqual(['one', 'two']);
  expect(dayOf('2026-10-10')).toBe('10 October');
});

test('a sentence without spaces is set in lines too', () => {
  const measure = (s) => Array.from(s).length;
  const words = '今年は毎週日曜日に母に電話して、庭の仕事も手伝いたいと思っている。';
  const lines = linesOf(words, 9, measure);
  expect(lines.join('')).toBe(words);
  expect(Math.max(...lines.map(measure))).toBeLessThanOrEqual(9);
  expect(lines.some((line) => /^[、。]/.test(line))).toBe(false);
  expect(linesOf('2026年 is 今年', 6, measure)).toEqual(['2026年', 'is 今年']);
  expect(linesOf('a veryverylong word', 6, measure)).toEqual(['a', 'veryverylong', 'word']);
  expect(linesOf('a veryverylong word', 6, measure, true)).toEqual(['a very', 'verylo', 'ng', 'word']);
});

test('a sentence is chosen, changed, and another one chosen', () => {
  render(<ThemeProvider><YearPicture year={2026} sentences={['It was already running.', 'Two of us.']} /></ThemeProvider>);
  expect(screen.queryByText('Save the picture')).toBeNull();
  fireEvent.click(screen.getByText('It was already running.'));
  expect(screen.getByLabelText('Your sentence')).toHaveValue('It was already running.');
  expect(screen.getByRole('img')).toHaveAccessibleName('Picture: It was already running. 2026');
  fireEvent.change(screen.getByLabelText('Your sentence'), { target: { value: ' ' } });
  expect(screen.getByText('Save the picture')).toBeDisabled();
  fireEvent.click(screen.getByText('Choose another sentence'));
  expect(screen.getByText('Two of us.')).toBeInTheDocument();
  expect(api.post).not.toHaveBeenCalled();
});
