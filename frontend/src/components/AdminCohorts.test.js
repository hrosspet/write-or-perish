// Admin → Cohorts (first letters): the row offers only the actions its
// state allows, Close asks in a dialog (never the browser's confirm()),
// every part of a letter is the founder's to write and edit, and the
// opening starts from the cohort's template with the handle as typed.
const mockGet = jest.fn();
const mockPost = jest.fn();
const mockPut = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: (...a) => mockPost(...a),
    put: (...a) => mockPut(...a),
  },
}));
jest.mock('./MarkdownBody', () => ({ children }) => <div>{children}</div>);

import React from 'react';
import { render, screen, act, fireEvent, within } from '@testing-library/react';
import AdminCohorts, {
  STATE_LABELS, cameThroughState, cohortBody, formFromCohort, freePeriodLine,
  funnelLine, invitationActions, openingFromTemplate,
} from './AdminCohorts';

const COHORT = {
  id: 1, name: 'December letters',
  about: 'Dear @[handle], I am Peter. Loore keeps what you say.',
  founder_name: 'Peter', founder: 'Peter',
  free_until: '2027-01-08', free_days: 21, created_at: '2026-11-27T09:00:00Z',
  state_counts: { claimed: 1, invited: 1 },
};

const row = (overrides) => ({
  id: 7, x_handle: 'mara', username: null, state: 'invited', link: '/invitation/Q2x',
  opening: 'Dear @mara, I am Peter.', letter: 'You wrote about boats.',
  letter_private: 'PRIVATE-PART', first_question: 'What would you build?',
  first_message: 'Welcome. What would you build?', first_message_audio: 'ready',
  created_at: '2026-11-27T09:00:00Z', first_opened_at: null,
  claimed_at: null, reflection_started_at: null, declined_at: null, closed_at: null,
  ...overrides,
});

function serve({ cohorts = [COHORT], invitations = [], cameThrough = [], freeDays = 14 } = {}) {
  mockGet.mockImplementation((url) => {
    if (url === '/admin/cohorts') return Promise.resolve({ data: { cohorts, free_days: freeDays } });
    if (url === '/admin/cohorts/1/invitations') {
      const list = typeof invitations === 'function' ? invitations() : invitations;
      const came = typeof cameThrough === 'function' ? cameThrough() : cameThrough;
      return Promise.resolve({ data: { invitations: list, came_through: came } });
    }
    return Promise.reject(new Error(url));
  });
}

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockPut.mockReset();
});

const DEFAULT_FIRST = "Welcome to Loore, Mara. Upon reading your public tweets I noticed a question you've been circling that I think you'd benefit from asking yourself. Are you ready for the question now?";

test('the cohort form: name, your name, the letter template, the free days', () => {
  const form = formFromCohort(COHORT);
  expect(form).toEqual({
    name: 'December letters', founder_name: 'Peter',
    about: COHORT.about, free_days: '21',
  });
  // #849: a length; the old date is not sent (it stays for invitations
  // accepted before), and an empty length is the server's default.
  expect(cohortBody(form)).toEqual({
    name: 'December letters', founder_name: 'Peter', about: COHORT.about, free_days: 21,
  });
  expect(cohortBody({ ...form, free_days: '' }).free_days).toBeNull();
  expect(STATE_LABELS.reflection_started).toBe('Reflection begun');
  expect(Object.keys(STATE_LABELS)).toEqual(
    ['invited', 'opened', 'claimed', 'reflection_started', 'declined', 'closed']);
});

test('the opening from the template: every [handle] is the handle as typed', () => {
  expect(openingFromTemplate('Dear @[handle], hello [handle].', '@SomeOne'))
    .toBe('Dear @SomeOne, hello SomeOne.');
  expect(openingFromTemplate('Dear @[handle],', '')).toBe('Dear @[handle],');
  expect(openingFromTemplate(null, 'x')).toBe('');
});

test('each state offers its own actions', () => {
  expect(invitationActions(row())).toEqual({ close: true, editLetter: true, reopen: false });
  const claimed = row({ username: 'mara', claimed_at: '2026-11-27T10:00:00Z', state: 'claimed' });
  expect(invitationActions(claimed)).toEqual({ close: true, editLetter: false, reopen: false });
  expect(invitationActions({ ...claimed, closed_at: 'x' }))
    .toEqual({ close: false, editLetter: false, reopen: false });
  // Declined, before or after it was accepted: only Reopen; not when the
  // account that accepted it is gone or being deleted.
  expect(invitationActions(row({ declined_at: 'x', state: 'declined' })))
    .toEqual({ close: false, editLetter: false, reopen: true });
  expect(invitationActions({ ...claimed, declined_at: 'x', state: 'declined' }))
    .toEqual({ close: false, editLetter: false, reopen: true });
  expect(invitationActions({
    ...claimed, declined_at: 'x', state: 'declined', account_deleted: true,
  }).reopen).toBe(false);
  expect(invitationActions({
    ...claimed, username: null, declined_at: 'x', state: 'declined',
  }).reopen).toBe(false);
});

test('Close asks in a dialog, then closes', async () => {
  const confirmSpy = jest.spyOn(window, 'confirm').mockImplementation(() => true);
  const claimed = row({ username: 'mara', claimed_at: '2026-11-27T10:00:00Z', state: 'claimed' });
  serve({ invitations: [claimed] });
  mockPost.mockResolvedValue({ data: { invitation: { ...claimed, closed_at: 'x', state: 'closed' } } });
  await act(async () => { render(<AdminCohorts />); });
  expect(screen.getByRole('heading', { name: 'December letters' })).toBeInTheDocument();
  expect(screen.getByText('Signed in', { selector: 'td' })).toBeInTheDocument();
  // Nothing of the group: no Call done, no Admit.
  expect(screen.queryByRole('button', { name: 'Call done' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Admit' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(confirmSpy).not.toHaveBeenCalled();
  const dialog = screen.getByRole('dialog');
  expect(within(dialog).getByText(/Close the invitation for @mara/)).toBeInTheDocument();
  expect(within(dialog).getByText(/the free period ends/)).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close invitation' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/admin/cohorts/1/invitations/7/close');
  confirmSpy.mockRestore();
});

test('Reopen undoes a "Not for me" given before anyone accepted', async () => {
  const declined = row({ declined_at: '2026-11-27T11:00:00Z', state: 'declined' });
  let invitations = [declined];
  serve({ invitations: () => invitations });
  mockPost.mockImplementation(() => {
    invitations = [{ ...declined, declined_at: null, state: 'opened' }];
    return Promise.resolve({ data: { invitation: invitations[0] } });
  });
  await act(async () => { render(<AdminCohorts />); });
  expect(screen.queryByRole('button', { name: 'Close' })).not.toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Reopen' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/admin/cohorts/1/invitations/7/reopen');
  expect(screen.queryByRole('button', { name: 'Reopen' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument();
});

test('a new invitation sends every part, and the preview shows the page signed out and signed in', async () => {
  serve();
  mockPost.mockResolvedValue({ data: { invitation: {}, link: '/invitation/abc' } });
  await act(async () => { render(<AdminCohorts />); });
  expect(screen.getByLabelText('Letter template (the opening)')).toHaveValue(COHORT.about);
  fireEvent.change(screen.getByLabelText('X handle'), { target: { value: '@Mara' } });
  fireEvent.change(screen.getByLabelText('The part written for this person'), { target: { value: 'You wrote about boats.' } });
  fireEvent.change(screen.getByLabelText('The private part, with the closing'), { target: { value: 'PRIVATE-PART' } });
  fireEvent.change(screen.getByLabelText('The question for their private reflection'),
    { target: { value: 'What would you build?' } });
  expect(screen.getAllByText(/once they are, the model asks it word for word and nothing else/).length)
    .toBeGreaterThan(0);
  fireEvent.click(screen.getByRole('button', { name: 'Preview the letter page' }));
  const preview = screen.getByTestId('letter-preview');
  // The opening left empty: the template with the handle as typed.
  expect(within(preview).getByText('Dear @Mara, I am Peter. Loore keeps what you say.')).toBeInTheDocument();
  expect(within(preview).getByText('You wrote about boats.')).toBeInTheDocument();
  expect(within(preview).getByTestId('letter-cover')).toBeInTheDocument();
  expect(within(preview).queryByText('PRIVATE-PART')).toBeNull();
  fireEvent.click(within(preview).getByRole('button', { name: 'Signed in as @Mara' }));
  expect(within(preview).getByText('PRIVATE-PART')).toBeInTheDocument();
  expect(within(preview).queryByTestId('letter-cover')).toBeNull();
  // The first message starts as the default with the handle as typed;
  // emptied, nothing is added.
  const first = screen.getByLabelText('The first message of their reflection');
  expect(first).toHaveValue(DEFAULT_FIRST);
  fireEvent.change(first, { target: { value: '' } });
  expect(screen.getByRole('button', { name: 'Add invitation' })).toBeDisabled();
  fireEvent.change(first, { target: { value: 'Welcome, Mara. What would you build?' } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Add invitation' }));
  });
  // The opening goes empty: the server fills it from the template.
  expect(mockPost).toHaveBeenCalledWith('/admin/cohorts/1/invitations', {
    x_handle: 'Mara', opening: '', letter: 'You wrote about boats.',
    letter_private: 'PRIVATE-PART', first_question: 'What would you build?',
    first_message: 'Welcome, Mara. What would you build?',
    x_lookup: false,
  });
  expect(screen.getByText(/Edit its letter below before you send it/)).toBeInTheDocument();
});

test('Edit letter shows every part of one letter and saves them', async () => {
  serve({ invitations: [row()] });
  mockPut.mockResolvedValue({ data: { invitation: row() } });
  await act(async () => { render(<AdminCohorts />); });
  fireEvent.click(screen.getByRole('button', { name: 'Edit letter' }));
  const opening = screen.getByLabelText('The opening', { selector: '#invitation-7-opening' });
  expect(opening).toHaveValue('Dear @mara, I am Peter.');
  expect(screen.getByLabelText('The part written for this person', { selector: '#invitation-7-letter' }))
    .toHaveValue('You wrote about boats.');
  expect(screen.getByLabelText('The private part, with the closing', { selector: '#invitation-7-private' }))
    .toHaveValue('PRIVATE-PART');
  expect(screen.getByLabelText('The question for their private reflection', { selector: '#invitation-7-question' }))
    .toHaveValue('What would you build?');
  fireEvent.change(opening, { target: { value: 'Dear Mara Example, I am Peter.' } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Save letter' }));
  });
  expect(mockPut).toHaveBeenCalledWith('/admin/cohorts/1/invitations/7', {
    opening: 'Dear Mara Example, I am Peter.', letter: 'You wrote about boats.',
    letter_private: 'PRIVATE-PART', first_question: 'What would you build?',
    first_message: 'Welcome. What would you build?',
  });
});

test('the copy-link button holds the full link', async () => {
  serve({ invitations: [row()] });
  const writeText = jest.fn(() => Promise.resolve());
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
  await act(async () => { render(<AdminCohorts />); });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Copy link' }));
  });
  expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/invitation/Q2x`);
});

test('the invitations table is read again when the founder comes back to the window', async () => {
  let invitations = [row()];
  serve({ invitations: () => invitations });
  await act(async () => { render(<AdminCohorts />); });
  expect(screen.getByText('Invited', { selector: 'td' })).toBeInTheDocument();
  invitations = [row({ declined_at: '2026-11-27T12:00:00Z', state: 'declined' })];
  await act(async () => { window.dispatchEvent(new Event('focus')); });
  expect(screen.getByText('Declined', { selector: 'td' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Reopen' })).toBeInTheDocument();
});

test('a row without a handle is told apart by the start of its letter', async () => {
  serve({ invitations: [row({ x_handle: null, letter: '**Dear Mara,**\n\nI read your thread.' })] });
  await act(async () => { render(<AdminCohorts />); });
  expect(screen.getByText('No handle: "Dear Mara,…"')).toBeInTheDocument();
});

test('on a narrow screen each invitation is a card with its actions in view', async () => {
  const realMatchMedia = window.matchMedia;
  window.matchMedia = (query) => ({
    matches: /max-width/.test(query), media: query,
    addEventListener: () => {}, removeEventListener: () => {},
    addListener: () => {}, removeListener: () => {},
  });
  try {
    serve({ invitations: [row({ x_handle: 'ben', state: 'reflection_started', reflection_started_at: '2026-11-28T10:00:00Z' })] });
    await act(async () => { render(<AdminCohorts />); });
    expect(screen.queryByRole('table')).toBeNull();
    const card = within(screen.getByRole('list', { name: 'Invitations' })).getByRole('listitem');
    expect(within(card).getByText('@ben')).toBeInTheDocument();
    expect(within(card).getByText('Reflection begun')).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'Close' })).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'Copy link' })).toBeInTheDocument();
  } finally {
    window.matchMedia = realMatchMedia;
  }
});

test('a new cohort has the trial\'s length by default', () => {
  expect(formFromCohort(null, 14).free_days).toBe('14');
  expect(formFromCohort({ ...COHORT, free_days: null }, 14).free_days).toBe('14');
});

test('the new-cohort form starts with the trial\'s length, in days', async () => {
  serve({ cohorts: [] });
  await act(async () => { render(<AdminCohorts />); });
  expect(screen.getByLabelText('Free period, in days')).toHaveValue(14);
});

test('each person\'s free period and the funnel, times and counts only', () => {
  const fmt = (iso) => iso.slice(0, 10);
  expect(freePeriodLine(null, fmt)).toBeNull();
  expect(freePeriodLine({ state: 'not_started', days: 14 }, fmt))
    .toBe('Free period not started (14 days)');
  expect(freePeriodLine({ state: 'running', days: 14, started_at: '2026-12-10T10:00:00Z',
    ends_at: '2026-12-24T10:00:00Z' }, fmt))
    .toBe('Free period started 2026-12-10, ends 2026-12-24');
  expect(freePeriodLine({ state: 'ended', days: 14, started_at: '2026-11-10T10:00:00Z',
    ends_at: '2026-11-24T10:00:00Z' }, fmt))
    .toBe('Free period started 2026-11-10, ended 2026-11-24');
  expect(freePeriodLine({ state: 'by_date', until: '2027-01-08' }, fmt))
    .toBe('Free until 2027-01-08 (accepted before per-person free periods)');
  expect(funnelLine({ invitations: 0 })).toBeNull();
  expect(funnelLine({ invitations: 3, opened: 3, signed_in: 2, reflection_started: 2,
    reflection_finished: 1, free_period_started: 1 })).toBe(
    '3 of 3 opened the letter · 2 signed in · 2 began the first reflection'
    + ' · 1 reached its limit · 1 started the free period');
});

const came = (overrides) => ({
  user_id: 40, username: 'zed', x_handle: 'zed', came_at: '2026-11-30T09:00:00Z',
  invitation_for: 'mara', status: 'waiting', in_archive: true, has_profile: false,
  invited: false, ...overrides,
});

test('who came through a link: a letter of their own fills the form, Activate approves (never a toggle)', async () => {
  let rows = [came(), came({ user_id: 41, username: 'yan', x_handle: 'yan', in_archive: null })];
  serve({ cameThrough: () => rows });
  mockPost.mockImplementation(() => {
    rows = [came({ status: 'let_in' }), rows[1]];
    return Promise.resolve({ data: { status: 'let_in' } });
  });
  await act(async () => { render(<AdminCohorts />); });
  const list = screen.getByRole('list', { name: 'Came through an invitation link' });
  const [zed, yan] = within(list).getAllByRole('listitem');
  expect(within(zed).getByText(/@zed · Waiting/)).toBeInTheDocument();
  expect(within(zed).getByText(/through the link for @mara\. In the Community Archive: yes\. Profile prepared: no\./))
    .toBeInTheDocument();
  expect(within(yan).getByText(/In the Community Archive: unknown/)).toBeInTheDocument();
  fireEvent.click(within(yan).getByRole('button', { name: 'Write them a letter' }));
  expect(screen.getByLabelText('X handle')).toHaveValue('yan');
  await act(async () => {
    fireEvent.click(within(zed).getByRole('button', { name: 'Activate' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/admin/cohorts/1/came_through/40/activate');
  const after = within(screen.getByRole('list', { name: 'Came through an invitation link' }))
    .getAllByRole('listitem')[0];
  expect(within(after).getByText(/@zed · Let in/)).toBeInTheDocument();
  expect(within(after).queryByRole('button', { name: 'Activate' })).toBeNull();
  expect(cameThroughState(came({ invited: true }))).toBe('Invited');
});

test('a blocked account in the list offers no action', async () => {
  serve({ cameThrough: [came({ status: 'blocked' })] });
  await act(async () => { render(<AdminCohorts />); });
  const item = within(screen.getByRole('list', { name: 'Came through an invitation link' })).getByRole('listitem');
  expect(within(item).getByText(/@zed · Blocked/)).toBeInTheDocument();
  expect(within(item).queryByRole('button')).toBeNull();
});

test('an invitation whose account is scheduled for deletion says so', async () => {
  serve({ invitations: [row({ username: 'ben', x_handle: 'ben', claimed_at: '2026-11-27T10:00:00Z', state: 'claimed', account_deleted: true })] });
  await act(async () => { render(<AdminCohorts />); });
  expect(screen.getByText(/account deleted/, { selector: 'td' })).toBeInTheDocument();
});

test('Edit letter: Draft it asks for the first message and puts it in the field', async () => {
  jest.useFakeTimers();
  try {
    serve({ invitations: [row({ first_message: null, first_message_audio: null })] });
    const drafted = 'Welcome, Mara. Only you read this. What would you build?';
    mockPost.mockResolvedValueOnce({ data: { job: { id: 4, state: 'drafting' } } });
    const get = mockGet.getMockImplementation();
    mockGet.mockImplementation((url) => (url === '/admin/cohorts/1/first-message/4'
      ? Promise.resolve({ data: { job: { id: 4, state: 'done', text: drafted } } })
      : get(url)));
    await act(async () => { render(<AdminCohorts />); });
    expect(screen.getByText(/No first message yet: edit the invitation and add one/))
      .toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Edit letter' }));
    const sel = { selector: '#invitation-7-first-message' };
    // A row without one (from before it was required) starts as the default.
    expect(screen.getByLabelText('The first message of their reflection', sel))
      .toHaveValue(DEFAULT_FIRST.replace('Mara', 'mara'));
    // The last "Draft it" on the page is the letter's being edited (the
    // first is the new-invitation form's).
    const drafts = screen.getAllByRole('button', { name: 'Draft it' });
    await act(async () => {
      fireEvent.click(drafts[drafts.length - 1]);
    });
    expect(mockPost).toHaveBeenCalledWith('/admin/cohorts/1/first-message', {
      invitation_id: 7, letter: 'You wrote about boats.', letter_private: 'PRIVATE-PART',
      first_question: 'What would you build?',
    });
    expect(screen.getByRole('button', { name: 'Drafting…' })).toBeDisabled();
    await act(async () => { jest.advanceTimersByTime(2000); });
    await act(async () => {});
    expect(screen.getByLabelText('The first message of their reflection', sel)).toHaveValue(drafted);
    // The drafted message here holds the question itself: pointed out,
    // and not for a question it does not hold.
    expect(screen.getByText('The first message contains the question. The model then does not ask it again.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('The question for their private reflection',
      { selector: '#invitation-7-question' }), { target: { value: 'Another question?' } });
    expect(screen.queryByText('The first message contains the question. The model then does not ask it again.')).toBeNull();
  } finally {
    jest.useRealTimers();
  }
});

test('the line says when the first message\'s audio is missing, and makes it again', async () => {
  let invitations = [row({ first_message_audio: 'missing' })];
  serve({ invitations: () => invitations });
  mockPost.mockResolvedValue({ data: {} });
  await act(async () => { render(<AdminCohorts />); });
  expect(screen.getByText('First message ready in their account; its audio is missing.'))
    .toBeInTheDocument();
  invitations = [row({ first_message_audio: 'making' })];
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Make the audio again' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/admin/cohorts/1/invitations/7/first-message/audio');
  expect(screen.getByText('First message ready in their account; its audio is being made.'))
    .toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Make the audio again' })).toBeNull();
});

test('after acceptance the line says nothing of the first message', async () => {
  serve({ invitations: [row({ username: 'mara', claimed_at: '2026-11-28T09:00:00Z', state: 'claimed',
    first_message: null, first_message_audio: null })] });
  await act(async () => { render(<AdminCohorts />); });
  expect(screen.queryByText(/^(First message ready|No first message)/)).toBeNull();
});

test('audio stuck on its way is offered again, as missing audio is', async () => {
  serve({ invitations: [row({ first_message_audio: 'stalled' })] });
  mockPost.mockResolvedValue({ data: {} });
  await act(async () => { render(<AdminCohorts />); });
  expect(screen.getByText('First message ready in their account; its audio has been on its way too long.'))
    .toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Make the audio again' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/admin/cohorts/1/invitations/7/first-message/audio');
});
