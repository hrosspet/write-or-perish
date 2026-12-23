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
  expect(screen.queryByText("That's not how it was")).toBeNull();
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
  api.put.mockResolvedValue({ data: { year_line: null } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: /for good/ })); });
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
