import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import YearPage, { around, dayOf, momentOf } from './YearPage';
import api from '../api';
import { ThemeProvider } from '../contexts/ThemeContext';

jest.mock('../api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), put: jest.fn(), delete: jest.fn() },
}));

const DAY = { node_id: 90, words: 'It was already running.' };
const section = (over) => ({
  id: 's2', kind: 'topic', heading: 'The café', own: null, out: false, whole: true,
  paragraphs: [[['Six people came in June.'], ['You were late: ', DAY, ', and wrote no more.']], [['It runs without you now.']]],
  ...over,
});
const OPENING = section({ id: 's1', kind: 'opening', heading: null, paragraphs: [[['A café took up your free time.']]] });
const review = (over) => ({
  id: 7, made_at: '2027-01-02T09:20:00Z', model: 'Claude Opus 5.5', latest: true, session: null, sections: [OPENING, section()],
  question: 'What shall it be?', something_gone: false, left_out: false, in_part: false, ...over,
});
const page = (over) => ({
  year: 2026, kind: 'year', since: '2026-01-01', ai_off: false, model: 'Claude Opus 5.5',
  can_voice: true, run: null, review: null, versions: [], added: 0, ...over,
});

function Where() {
  const { pathname, search } = useLocation();
  return <p data-testid="where">{pathname + search}</p>;
}

const at = (path) => (
  <ThemeProvider>
    <MemoryRouter initialEntries={[path]}>
      <Where />
      <Routes>
        <Route path="/year/:year" element={<YearPage />} />
        <Route path="*" element={<p>elsewhere</p>} />
      </Routes>
    </MemoryRouter>
  </ThemeProvider>
);

async function open(data, path = '/year/2026') {
  api.get.mockResolvedValue({ data });
  await act(async () => { render(at(path)); });
}

beforeEach(() => {
  jest.clearAllMocks();
  window.scrollTo = jest.fn();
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

const notThere = "That's not how it was";

test('it is one text, with the person\'s own words in quotation marks', async () => {
  await open(page({ review: review() }));
  const text = document.querySelector('.year-text');
  expect([...text.querySelectorAll('p')].map((p) => p.textContent)).toEqual([
    'A café took up your free time.',
    'Six people came in June. You were late: “It was already running.”, and wrote no more.',
    'It runs without you now.',
  ]);
  expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('The café');
  expect(screen.getAllByText(notThere)).toHaveLength(2);
});

test('a quote opens its entry below it, and closes it', async () => {
  await open(page({ review: review() }));
  const quote = screen.getByRole('button', { name: DAY.words });
  expect(quote).toHaveAttribute('href', '/node/90');
  api.get.mockResolvedValue({ data: { node_id: 90, at: '2026-10-10T21:35', text: 'Late today.\nIt was  already\nrunning. (Good.)' } });
  await act(async () => { fireEvent.click(quote); });
  expect(api.get).toHaveBeenLastCalledWith('/year/reviews/7/entries/90');
  expect(quote).toHaveAttribute('aria-expanded', 'true');
  const box = document.getElementById(quote.getAttribute('aria-controls'));
  expect(box).toHaveTextContent('Saturday, 10 October 2026, 21:35');
  expect(box).toHaveTextContent('Late today. It was already running. (Good.)');
  expect(box.querySelector('mark').textContent).toBe('It was  already\nrunning.');
  // After the quotation mark and its comma, before the rest of the sentence.
  expect(box.previousSibling.textContent).toBe(',');
  expect(box.nextSibling.textContent).toBe(' and wrote no more.');
  expect(screen.getByText('Open the entry')).toHaveAttribute('href', '/node/90');
  fireEvent.click(screen.getByText('Close'));
  expect(quote).toHaveAttribute('aria-expanded', 'false');
  expect(quote).toHaveFocus();
});

test('an opened entry is asked for again with the page', async () => {
  await open(page({ review: review() }));
  const entry = (text) => ({ data: { node_id: 90, at: '2026-10-10T21:35', text } });
  const answers = { page: () => page({ review: review() }), entry: entry(`${DAY.words} Before.`) };
  api.get.mockImplementation((url) => (url.includes('/entries/') ? (
    answers.entry ? Promise.resolve(answers.entry) : Promise.reject(new Error('gone'))) : Promise.resolve({ data: answers.page() })));
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: DAY.words })); });
  expect(document.querySelector('.year-entry')).toHaveTextContent('Before.');
  // Something was taken out of it in another tab.
  answers.entry = entry(`${DAY.words} After.`);
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  expect(document.querySelector('.year-entry')).toHaveTextContent('After.');
  answers.entry = null;
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  await waitFor(() => expect(document.querySelector('.year-entry')).not.toHaveTextContent('After.'));
  expect(document.querySelector('.year-entry [role="alert"]')).toBeInTheDocument();
  // Another quote stands there now: it is not the opened one.
  answers.page = () => page({ review: review({ sections: [section({
    paragraphs: [[['Six people came in June.'], ['You were late: ', { node_id: 91, words: 'It rained all day.' }, '.']]],
  })] }) });
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  expect(document.querySelector('.year-entry')).toBeNull();
});

test('of a long entry what stands around the quote is shown first', async () => {
  await open(page({ review: review() }));
  const before = 'Rain. '.repeat(400); const after = ' The tram was late.'.repeat(300);
  api.get.mockResolvedValue({ data: { node_id: 90, at: '2026-10-10T21:35', text: `${before}${DAY.words}${after}` } });
  const quote = screen.getByRole('button', { name: DAY.words });
  await act(async () => { fireEvent.click(quote); });
  const text = document.querySelector('.year-entry-text');
  expect(text.textContent).toMatch(/^… Rain\. .*Rain\. It was already running\. The tram .* …$/);
  expect(text.textContent.length).toBeLessThan(900);
  fireEvent.click(screen.getByText('Show the whole entry'));
  expect(text.textContent).toBe(before + DAY.words + after);
  expect(screen.queryByText('Show the whole entry')).toBeNull();
});

test('an entry that is closed by then is not shown, and it is said', async () => {
  await open(page({ review: review() }));
  api.get.mockRejectedValue({ response: { status: 404, data: { error: 'This entry is no longer there.' } } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: DAY.words })); });
  expect(screen.getByRole('alert')).toHaveTextContent('This entry is no longer there.');
});

test('where something is gone a mark stands, and the page says why', async () => {
  await open(page({ review: review({
    something_gone: true, sections: [OPENING, section({ heading: null, whole: false, paragraphs: [[['Six people came in June.'], null]] })],
  }) }));
  // Its heading can say what is gone; the opening never had one.
  expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual(['[…]']);
  expect(document.querySelectorAll('.year-text p')[1]).toHaveTextContent('Six people came in June. […]');
  expect(screen.getByRole('note')).toHaveTextContent(/deleted, changed or set to AI usage None/);
});

test('a finished look back opens at once, and its end says what was read and by which model', async () => {
  await open(page({ review: review(), files_left_out: 40 }));
  expect(screen.getByText('The café')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Look back on 2026' })).toBeNull();
  const end = screen.getByText(/Claude Opus 5.5 wrote this on/);
  expect(end).toHaveTextContent(/your imported posts, notes and documents among it/);
  expect(end).toHaveTextContent(/did not read entries whose AI usage is None, or what others wrote/);
  expect(end).toHaveTextContent(/does not read 40 of your imported files/);
  expect(screen.getByText(/No other user can read it/)).toBeInTheDocument();
  expect(end).not.toHaveTextContent(/in advance/);
  expect(screen.queryByText('Look back again')).toBeNull();
  expect(screen.getByRole('button', { name: 'Delete', hidden: true })).toBeInTheDocument();
});

test('one that Loore made in advance says so, and that it counts', async () => {
  await open(page({ review: review({ in_advance: true }) }));
  expect(screen.getByText(/It was made in advance and counts toward your usage\./)).toBeInTheDocument();
});

test('another look is offered with the number of entries that are new', async () => {
  await open(page({ added: 1200, review: review() }));
  const line = screen.getByText(/1,200 entries from 2026 were added, or opened to AI, after this was made/);
  expect(line).toHaveTextContent(/This counts toward your usage/);
  api.post.mockResolvedValue({ data: page({ run: { state: 'waiting', step: null }, review: review() }) });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Look back again' })); });
  expect(api.post).toHaveBeenCalledWith('/year/2026/start');
  expect(screen.queryByText('Look back again')).toBeNull();
});

test('an older version offers nothing', async () => {
  await open(page({ added: 12, review: review({ latest: false }) }));
  expect(screen.queryByText('Look back again')).toBeNull();
});

test('what is being written stays under its section when a new version arrives', async () => {
  jest.useFakeTimers();
  try {
    const other = section({ heading: 'Your mother' });
    await open(page({ run: { state: 'running', step: 'checking' }, review: review({ sections: [section()] }) }));
    fireEvent.click(screen.getByText(notThere));
    fireEvent.change(screen.getByLabelText('How was it?'), { target: { value: 'I have it since May.' } });
    // The next version: its s2 is about something else.
    const newest = review({ id: 8, sections: [other, section({ id: 's3' })] });
    api.get.mockResolvedValue({ data: page({ review: newest }) });
    await act(async () => { jest.advanceTimersByTime(4100); });
    expect(screen.getByLabelText('How was it?')).toHaveValue('I have it since May.');
    expect(screen.getByText('The café')).toBeInTheDocument();
    expect(screen.queryByText('Your mother')).toBeNull();
    expect(screen.getByText(/A new version of your year is there/)).toBeInTheDocument();
    // Saved where it was written; then the new version is shown.
    api.put.mockResolvedValue({ data: { review: review({ latest: false, sections: [section({ own: 'I have it since May.' })] }) } });
    api.get.mockResolvedValue({ data: page({ review: { ...newest, sections: [other, section({ id: 's3', own: 'I have it since May.' })] } }) });
    await act(async () => { fireEvent.click(screen.getByText('Save')); });
    expect(api.put).toHaveBeenCalledWith('/year/reviews/7/sections/s2', { own: 'I have it since May.' });
    expect(screen.getByText('Your mother')).toBeInTheDocument();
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
  await open(page({ review: review({ sections: [section()] }) }));
  fireEvent.click(screen.getByText(notThere));
  expect(screen.getByText('Save')).toBeDisabled();
  fireEvent.change(screen.getByLabelText('How was it?'), { target: { value: 'Wenzel opened.' } });
  api.put.mockResolvedValue({ data: { review: review({ sections: [section({ own: 'Wenzel opened.' })] }) } });
  await act(async () => { fireEvent.click(screen.getByText('Save')); });
  expect(api.put).toHaveBeenCalledWith('/year/reviews/7/sections/s2', { own: 'Wenzel opened.' });
  expect(screen.getByText('Wenzel opened.')).toBeInTheDocument();
  expect(screen.getByText('The café')).toBeInTheDocument();
  expect(screen.queryByText('It runs without you now.')).toBeNull();
  expect(screen.getByText("Show Loore's words again")).toBeInTheDocument();
});

test('a section is taken out and can be put back', async () => {
  await open(page({ review: review({ sections: [section()] }) }));
  fireEvent.click(screen.getByText(notThere));
  api.put.mockResolvedValue({ data: { review: review({ sections: [OUT] }) } });
  await act(async () => { fireEvent.click(screen.getByText('Take this out')); });
  expect(api.put).toHaveBeenCalledWith('/year/reviews/7/sections/s2', { out: true });
  expect(screen.queryByText('It runs without you now.')).toBeNull();
  expect(screen.getByRole('listitem')).toHaveTextContent('The café Put it back');
  api.put.mockResolvedValue({ data: { review: review({ sections: [section()] }) } });
  await act(async () => { fireEvent.click(screen.getByText('Put it back')); });
  expect(api.put).toHaveBeenLastCalledWith('/year/reviews/7/sections/s2', { out: false });
  expect(screen.getByText('It runs without you now.')).toBeInTheDocument();
});

/** An answer that comes when the test says so. */
function later() {
  const wait = {};
  wait.promise = new Promise((resolve, reject) => { Object.assign(wait, { resolve, reject }); });
  return wait;
}

const OUT = section({ out: true });
test.each([
  ['Put it back', page({ review: review({ sections: [OUT] }) }), 'put',
    { review: review({ sections: [section()] }) }],
  ["Show Loore's words again", page({ review: review({ sections: [section({ own: 'Wenzel opened.' })] }) }), 'put',
    { review: review({ sections: [section()] }) }],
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
  await open(page({ review: review({ sections: [OUT] }) }));
  api.put.mockRejectedValueOnce(new Error('timeout'));
  await act(async () => { fireEvent.click(screen.getByText('Put it back')); });
  expect(screen.getByRole('alert')).toHaveTextContent('Loore did not answer. Try again in a moment.');
  expect(screen.getByText('Put it back')).toBeEnabled();
  api.put.mockRejectedValueOnce({ response: { status: 503, data: { error: 'Your year is busy.' } } });
  await act(async () => { fireEvent.click(screen.getByText('Put it back')); });
  expect(screen.getByRole('alert')).toHaveTextContent('Your year is busy.');
  api.put.mockResolvedValueOnce({ data: { review: review({ sections: [section()] }) } });
  await act(async () => { fireEvent.click(screen.getByText('Put it back')); });
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByText('It runs without you now.')).toBeInTheDocument();
});

// Each answer knows only of its own change; the page's own load of both.
test.each([['first', 0, 1], ['second', 1, 0]])(
  'two sections put back at once are both back when the %s answer comes first', async (_name, a, b) => {
    const out = { ...OPENING, out: true };
    await open(page({ review: review({ sections: [out, OUT] }) }));
    const puts = [later(), later()];
    const answers = [review({ sections: [OPENING, OUT] }), review({ sections: [out, section()] })];
    api.put.mockReturnValueOnce(puts[0].promise).mockReturnValueOnce(puts[1].promise);
    const [one, two] = screen.getAllByText('Put it back');
    await act(async () => { one.click(); two.click(); });
    const load = later();
    api.get.mockReturnValue(load.promise);
    await act(async () => { puts[a].resolve({ data: { review: answers[a] } }); });
    await act(async () => { puts[b].resolve({ data: { review: answers[b] } }); });
    await act(async () => { load.resolve({ data: page({ review: review() }) }); });
    expect(api.get).toHaveBeenLastCalledWith('/year/2026', { params: { version: 7 } });
    expect(screen.queryByText('Put it back')).toBeNull();
    expect(screen.getByText('It runs without you now.')).toBeInTheDocument();
  });

test.each(['Put it back', 'Look back again'])(
  '%s: another version opened before the answer comes is the one on the screen', async (name) => {
    const versions = [{ id: 7, made_at: '2026-12-29T09:20:00Z' }, { id: 1, made_at: '2026-12-28T09:20:00Z' }];
    await open(page({ added: 12, review: review({ sections: [OUT] }), versions }));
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
  expect(screen.queryByText(/gave no answer about a part/)).toBeNull();
});

test('a part of a long year the model said nothing about is told', async () => {
  await open(page({ review: review({ in_part: true, unread: true }) }));
  expect(screen.getByText(/gave no answer about a part of the year/)).toBeInTheDocument();
});

test('before a long year is begun the page says that it takes longer and costs more', async () => {
  await open(page({ long: true }));
  expect(screen.getByText(/up to half an hour, and counts more toward your usage/)).toBeInTheDocument();
});

test.each([
  [{ state: 'running', step: 'reading' }, false, /This takes a few minutes\. You can leave/],
  [{ state: 'running', step: 'reading' }, true, /it can take half an hour\. You can leave/],
  [{ state: 'batched', step: 'reading', in_advance: true, long: true }, true, /can take until tomorrow\. You can leave/],
])('a making says how long it takes (%#)', async (run, long, text) => {
  await open(page({ long, run }));
  expect(screen.getByRole('status')).toHaveTextContent(text);
});

test('an earlier version is only read', async () => {
  await open(page({
    review: review({ latest: false }),
    versions: [{ id: 8, made_at: '2026-12-29T10:00:00Z' }, { id: 7, made_at: '2026-12-29T09:20:00Z' }],
  }), '/year/2026?version=7');
  expect(api.get).toHaveBeenCalledWith('/year/2026', { params: { version: '7' } });
  expect(screen.getByText('Open the newest one')).toBeInTheDocument();
  expect(screen.queryByText(notThere)).toBeNull();
  expect(screen.queryByText('What shall it be?')).toBeNull();
});

test('the answer opens the session', async () => {
  await open(page({ review: review() }));
  api.post.mockResolvedValue({ data: { mode: 'text', open: { text: '/node/12', voice: '/voice?parent=12' } } });
  await act(async () => { fireEvent.click(screen.getByText('Answer in text')); });
  expect(api.post).toHaveBeenCalledWith('/year/reviews/7/session', { mode: 'text' });
  expect(screen.getByTestId('where')).toHaveTextContent('/node/12');
});

test('somebody who asked for no questions gets none, and can still go on', async () => {
  await open(page({ review: review({ question: null }) }));
  expect(screen.queryByText('What shall it be?')).toBeNull();
  expect(screen.getByText(/You can talk with Loore about what you want in 2027/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Begin in text' })).toBeInTheDocument();
  expect(screen.queryByText('Answer in text')).toBeNull();
});

test('a run that stopped says why; the page is read again when it comes to the front', async () => {
  await open(page({ run: { state: 'failed', message: 'The model did not answer.' } }));
  expect(screen.getByRole('alert')).toHaveTextContent('The model did not answer.');
  const before = api.get.mock.calls.length;
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  await waitFor(() => expect(api.get.mock.calls.length).toBe(before + 1));
});

test('switched off, the page goes Home', async () => {
  api.get.mockRejectedValue({ response: { status: 404 } });
  await act(async () => { render(at('/year/2026')); });
  expect(screen.getByText('elsewhere')).toBeInTheDocument();
});

test('what is shown of a long entry begins and ends at whole words', () => {
  const text = 'wood '.repeat(1000);
  const [first, last] = around(text, 2500, 2505);
  expect(first % 5).toBe(0);
  expect(last % 5).toBe(4);
  expect([first, last]).toEqual([2100, 2909]);
  expect(around(text, 0, 5)).toEqual([0, 409]);
  expect(around(text, 4990, 4999)).toEqual([4590, 5000]);
  expect(around('short', 0, 5)).toEqual([0, 5]);
});

test('days and moments as they are shown', () => {
  expect(dayOf('2026-10-10')).toBe('10 October');
  expect(momentOf('2026-03-01T08:05')).toBe('Sunday, 1 March 2026, 08:05');
});
