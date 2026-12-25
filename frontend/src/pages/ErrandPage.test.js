// One errand's page (A.240): what goes out is what stands on the sheet,
// only "Send it" sends, and every end says what happened.
jest.mock('../api', () => ({
  get: jest.fn(), post: jest.fn(), put: jest.fn(), delete: jest.fn(),
}));

import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import api from '../api';
import ErrandPage from './ErrandPage';

const NOTE = 'What is the person liable for who signs for the hall?';
const base = {
  id: 7, state: 'note', step: null, node_id: 30, again_of: null, next_id: null,
  intention: 'Let the repair café live without me', questions: [], text: NOTE,
  hers: 'Whether you sign.', left_out: ['the name of the town'], sent: '',
  provider: 'Anthropic', waiting: false, trail: [], result: null,
  result_node_id: null, error: null, message: '', fine: false,
  sent_at: null, finished_at: null,
};
const away = {
  ...base, state: 'away', step: 'searching', sent: NOTE, sent_at: '2027-01-04T21:10:00Z',
  trail: [
    { kind: 'search', line: 'Looking for what the lender of a hall may ask', words: 'liability hall Germany', url: '', host: '' },
    { kind: 'page', line: '', words: '', url: 'https://www.gesetze-im-internet.de/bgb/__823.html', host: 'www.gesetze-im-internet.de' },
  ],
};
const back = {
  ...away, state: 'back', step: null, result_node_id: 41,
  meaning: 'On 10 October it ran without you\\.',
  result: { answer: 'You would be liable for what you cause.', sure: '', findings: [], not_found: [], draft: 'Dear Ms [name],', next: '', why: '' },
};

let served;
const open = async (errand) => {
  served = errand;
  api.get.mockImplementation(() => Promise.resolve({ data: served }));
  render(
    <MemoryRouter initialEntries={['/errands/7']}>
      <Routes>
        <Route path="/errands/:id" element={<ErrandPage />} />
        <Route path="/node/:id" element={<div>the session</div>} />
      </Routes>
    </MemoryRouter>,
  );
  await waitFor(() => expect(document.querySelector('h1')).not.toBeNull());
};
const button = (name) => screen.getByRole('button', { name });

beforeEach(() => {
  jest.resetAllMocks();
  window.matchMedia = () => ({ matches: true });
});
afterEach(() => { jest.useRealTimers(); });

test('the note: its intention, the sheet, what stays, what was left out, where it goes', async () => {
  await open(base);
  expect(screen.getByText(/Let the repair café live without me/)).toBeInTheDocument();
  expect(screen.getByLabelText('The note')).toHaveValue(NOTE);
  expect(screen.getByText('Whether you sign.')).toBeInTheDocument();
  expect(screen.getByText('the name of the town')).toBeInTheDocument();
  expect(screen.getByText(/^No other user sees this list\./)).toBeInTheDocument();
  expect(screen.getByText(/is all that goes out\. It goes to Anthropic, the provider of your model, which searches the web/))
    .toBeInTheDocument();
  expect(api.post).not.toHaveBeenCalled();
});

test('"Send it" sends the text as it stands on the sheet', async () => {
  await open(base);
  api.post.mockResolvedValue({ data: away });
  fireEvent.change(screen.getByLabelText('The note'), { target: { value: 'My own words' } });
  fireEvent.click(button('Send it'));
  await screen.findByText('On its way');
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith('/errands/7/send', { text: 'My own words' });
  // The change that waited to be saved does not come after the sending.
  expect(api.put).not.toHaveBeenCalled();
});

test('an empty sheet cannot be sent, and a refusal is said', async () => {
  await open(base);
  fireEvent.change(screen.getByLabelText('The note'), { target: { value: '  ' } });
  expect(button('Send it')).toBeDisabled();
  fireEvent.change(screen.getByLabelText('The note'), { target: { value: 'x' } });
  api.post.mockRejectedValue({ response: { status: 409, data: { error: 'AI is off for this account.' } } });
  fireEvent.click(button('Send it'));
  expect(await screen.findByRole('alert')).toHaveTextContent('AI is off for this account.');
  expect(screen.getByLabelText('The note')).toHaveValue('x');
});

test('a change is saved by itself; one that failed says so', async () => {
  jest.useFakeTimers();
  await open(base);
  api.put.mockResolvedValue({ data: { ...base, text: 'Changed' } });
  fireEvent.change(screen.getByLabelText('The note'), { target: { value: 'Changed' } });
  await act(async () => { jest.advanceTimersByTime(1000); });
  expect(api.put).toHaveBeenCalledWith('/errands/7', { text: 'Changed' });
  expect(screen.getByText('Saved.')).toBeInTheDocument();
  api.put.mockRejectedValue(new Error('offline'));
  fireEvent.change(screen.getByLabelText('The note'), { target: { value: 'Changed again' } });
  await act(async () => { jest.advanceTimersByTime(1000); });
  expect(screen.getByText('Your changes are not saved yet.')).toBeInTheDocument();
});

test('what stays yours can be struck and put back', async () => {
  await open(base);
  api.put.mockImplementation((url, body) => Promise.resolve({ data: { ...base, ...body } }));
  fireEvent.click(button('Strike it'));
  expect(api.put).toHaveBeenCalledWith('/errands/7', { hers: '' });
  fireEvent.click(await screen.findByRole('button', { name: 'Put it back' }));
  expect(api.put).toHaveBeenLastCalledWith('/errands/7', { hers: 'Whether you sign.' });
  expect(await screen.findByRole('button', { name: 'Strike it' })).toBeInTheDocument();
});

test('questions first, and an empty answer is allowed', async () => {
  await open({ ...base, state: 'questions', text: '', questions: [{ q: 'Would you sign yourself?' }] });
  // The field stops where the server refuses.
  expect(screen.getByLabelText('Would you sign yourself?')).toHaveAttribute('maxlength', '1000');
  fireEvent.change(screen.getByLabelText('Would you sign yourself?'), { target: { value: 'Myself' } });
  api.post.mockResolvedValue({ data: { ...base, state: 'writing' } });
  fireEvent.click(button('Write the note'));
  await screen.findByText(/Loore is writing it/);
  expect(api.post).toHaveBeenCalledWith('/errands/7/answers', { answers: ['Myself'] });
});

test('on its way it says what it looks for, and can be stopped', async () => {
  await open(away);
  expect(screen.getByText('Looking for what the lender of a hall may ask')).toBeInTheDocument();
  expect(screen.getByText('searched for “liability hall Germany”')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'www.gesetze-im-internet.de' }))
    .toHaveAttribute('href', 'https://www.gesetze-im-internet.de/bgb/__823.html');
  api.post.mockResolvedValue({ data: { ...away, state: 'stopped', step: null } });
  fireEvent.click(button('Stop'));
  expect(await screen.findByRole('heading', { name: 'Stopped' })).toBeInTheDocument();
  // What it had looked at is kept.
  expect(screen.getByText('Looking for what the lender of a hall may ask')).toBeInTheDocument();
});

test('"Stop" stands above the trail, which grows below it', async () => {
  await open(away);
  const stop = button('Stop');
  expect(screen.getByText(/It takes some minutes/).nextElementSibling).toContainElement(stop);
  const trail = screen.getByText('Looking for what the lender of a hall may ask').closest('ol');
  expect(stop.compareDocumentPosition(trail)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
});

test.each(['checking', 'meaning'])('nothing left to stop (%s): no button, and its room stays', async (step) => {
  await open({ ...away, step });
  expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
  expect(screen.getByText('Stop')).toBeDisabled();
});

test('what has to be said beside the answer stands directly under it', async () => {
  const remarks = [
    'The time for this errand is used up. Loore stopped searching there; this is what it had by then.',
    'Loore did not find 1 of the quoted sentences on its page.',
  ];
  await open({ ...back, result: { ...back.result, remarks } });
  let at = await screen.findByText(back.result.answer);
  remarks.forEach((remark) => {
    at = at.nextElementSibling;
    expect(at).toHaveTextContent(remark);
  });
  expect(at.nextElementSibling).toHaveTextContent('it ran without you');
});

test('it is back: the answer, the way to the session, and "Send it again" asks what is missing', async () => {
  await open(back);
  expect(screen.getByText('You would be liable for what you cause.')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Read all of it in your session' })).toHaveAttribute('href', '/node/41');
  // Loore's own words stand apart from what the web said.
  expect(screen.getByText('On 10 October it ran without you.')).toBeInTheDocument();
  const writeText = jest.fn(() => Promise.resolve());
  Object.assign(navigator, { clipboard: { writeText } });
  fireEvent.click(button('Copy the draft'));
  expect(await screen.findByText('Copied.')).toBeInTheDocument();
  expect(writeText).toHaveBeenCalledWith('Dear Ms [name],');
  fireEvent.click(button('Send it again with what is missing'));
  fireEvent.change(screen.getByLabelText('What is missing?'), { target: { value: 'What an insurance costs' } });
  api.post.mockResolvedValue({ data: { ...base, id: 8 } });
  fireEvent.click(button('Add it to the note'));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/errands/7/again', { missing: 'What an insurance costs' }));
  await waitFor(() => expect(api.get).toHaveBeenLastCalledWith('/errands/8'));
});

test('a new note changed in another tab is not written over: the page leads to it', async () => {
  await open(back);
  const error = 'You have changed the new note already, so Loore left it as it is.';
  api.post.mockRejectedValue({ response: { status: 409, data: { error, code: 'newer', errand_id: 9 } } });
  fireEvent.click(button('Send it again with what is missing'));
  fireEvent.click(button('Add it to the note'));
  expect(await screen.findByRole('alert')).toHaveTextContent(error);
  expect(screen.getByRole('link', { name: 'Open the new note' })).toHaveAttribute('href', '/errands/9');
});

test('what it did at once stands under the one line it said before', async () => {
  const page = (host) => ({ kind: 'page', line: '', words: '', url: `https://${host}/a`, host });
  await open({ ...back, trail: [
    page('zero.example'), ...away.trail, page('two.example'), { kind: 'search', line: '', words: 'hall fee', url: '', host: '' },
    { kind: 'reread', line: 'Read its answer again against the pages', words: '', url: '', host: '' },
  ] });
  const lines = [...document.querySelectorAll('.errand-trail li')].map((li) => [...li.children].map((el) => el.textContent));
  expect(lines).toEqual([
    ['zero.example'],
    ['Looking for what the lender of a hall may ask', 'searched for “liability hall Germany”',
      'www.gesetze-im-internet.de', 'two.example', 'searched for “hall fee”'],
    ['Read its answer again against the pages'],
  ]);
});

test("\"That's what I needed\" is kept", async () => {
  await open(back);
  api.post.mockResolvedValue({ data: { ...back, fine: true } });
  fireEvent.click(button("That's what I needed"));
  expect(await screen.findByText('This is what you needed.')).toBeInTheDocument();
  expect(api.post).toHaveBeenCalledWith('/errands/7/fine');
});

test('a failure says why, shows what was sent and can be sent again', async () => {
  await open({ ...away, state: 'failed', step: null, error: 'provider', message: 'Anthropic did not answer.' });
  expect(screen.getByText('It came back without a result')).toBeInTheDocument();
  expect(screen.getByText('Anthropic did not answer.')).toBeInTheDocument();
  expect(screen.getByText(NOTE)).toBeInTheDocument();
  expect(button('Send it again')).toBeInTheDocument();
});

test('a note that could not be written is tried again, not sent', async () => {
  await open({ ...base, state: 'failed', text: '', message: 'Loore could not write the note.' });
  expect(screen.getByText('The note was not written')).toBeInTheDocument();
  expect(button('Try again')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Send it again' })).toBeNull();
});

test('deleting asks first', async () => {
  await open(base);
  fireEvent.click(button('Delete the note'));
  expect(api.delete).not.toHaveBeenCalled();
  api.delete.mockResolvedValue({ data: {} });
  fireEvent.click(button('Delete'));
  expect(await screen.findByText('the session')).toBeInTheDocument();
  expect(api.delete).toHaveBeenCalledWith('/errands/7');
});

test('an errand that is not there says so', async () => {
  api.get.mockRejectedValue({ response: { status: 404 } });
  render(
    <MemoryRouter initialEntries={['/errands/9']}>
      <Routes><Route path="/errands/:id" element={<ErrandPage />} /></Routes>
    </MemoryRouter>,
  );
  expect(await screen.findByText('This errand is not there')).toBeInTheDocument();
});
