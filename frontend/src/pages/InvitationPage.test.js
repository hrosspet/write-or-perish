// /invitation/<code> (the first cohort; round 3): the letter in three
// parts, the private part covered for everyone but the invited account
// once it accepted, written out word by word the first time it is opened
// on a device; Sign in with X to read the rest coming back here; the two
// ways on; "Not for me"; one sentence for every other state; someone else
// at the link.
const mockGet = jest.fn();
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: (...a) => mockPost(...a),
  },
}));
let mockUser = null;
const mockSetUser = jest.fn();
jest.mock('../components/MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('../components/TermsModal', () => ({ onAccepted }) => (
  <div role="dialog" aria-label="Terms">
    <button type="button" onClick={onAccepted}>I agree</button>
  </div>
));
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, loading: false, setUser: mockSetUser }),
}));

import React from 'react';
import { render, screen, act, fireEvent } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import InvitationPage, { INVITATION_TEXT, coverLine } from './InvitationPage';
import {
  LETTER_MIN_MS, PRIVATE_MIN_MS, letterShown, markLetterShown, pendingCohortCode,
} from '../utils/cohort';

const CODE = 'Q2xvY2tfY29kZV9mb3JfdGVzdGluZzEy';
const PRIVATE = 'You keep coming back to boats.';

const OPEN = {
  cohort: { name: 'First Eight', about: 'I am Peter. Loore keeps what you say.' },
  founder: 'Peter',
  state: 'open',
  letter: 'Dear Mara,\n\nYou wrote about **doubt** in public.',
  has_private: true,
  for: 'mara',
  viewer: null,
};

const MINE = {
  id: 7, code: CODE, state: 'claimed', letter: OPEN.letter, letter_private: PRIVATE,
  has_question: true,
  cohort: { name: 'First Eight', founder: 'Peter', about: OPEN.cohort.about, offers_group: true },
  interview: { node_id: null }, reflection: { node_id: null }, report: {},
};

let assigned;
const realLocation = window.location;
const realMatchMedia = window.matchMedia;
let routes;

function answer(table, url, body) {
  const hit = table[url];
  if (hit === undefined) return Promise.reject(new Error(`unexpected ${url}`));
  const value = typeof hit === 'function' ? hit(body) : hit;
  return value && value.response ? Promise.reject(value) : Promise.resolve({ data: value });
}

beforeEach(() => {
  mockUser = null;
  mockSetUser.mockReset();
  window.localStorage.clear();
  window.sessionStorage.clear();
  // Most tests read the letter as on a second visit; the first-open tests
  // clear this.
  markLetterShown(CODE, 'public');
  markLetterShown(CODE, 'private');
  routes = { get: { [`/invitation/${CODE}`]: OPEN, '/dashboard': { user: {} } }, post: {} };
  mockGet.mockReset().mockImplementation((url) => answer(routes.get, url));
  mockPost.mockReset().mockImplementation((url, body) => answer(routes.post, url, body));
  assigned = null;
  delete window.location;
  window.location = {
    set href(v) { assigned = v; },
    get href() { return assigned || `http://localhost/invitation/${CODE}`; },
    search: '', pathname: `/invitation/${CODE}`, hash: '', origin: 'http://localhost',
  };
  window.matchMedia = undefined;
});
afterEach(() => { jest.useRealTimers(); });
afterAll(() => {
  window.location = realLocation;
  window.matchMedia = realMatchMedia;
});

function Where() {
  const loc = useLocation();
  return <div data-testid="where">{loc.pathname}{loc.search}</div>;
}

async function renderPage() {
  await act(async () => {
    render(
      <MemoryRouter initialEntries={[`/invitation/${CODE}`]}>
        <Routes>
          <Route path="/invitation/:code" element={<InvitationPage />} />
          <Route path="*" element={<Where />} />
        </Routes>
      </MemoryRouter>,
    );
  });
}

// ── The letter, signed out ──────────────────────────────────────────────

test('signed out: the part everyone reads, the part for her, and the private part covered', async () => {
  await renderPage();
  expect(mockGet).toHaveBeenCalledWith(`/invitation/${CODE}`);
  expect(screen.getByRole('heading', { name: 'A letter from Peter' })).toBeInTheDocument();
  expect(screen.getByText('I am Peter. Loore keeps what you say.')).toBeInTheDocument();
  expect(screen.getByText(/You wrote about \*\*doubt\*\* in public/)).toBeInTheDocument();
  // The cover: the same bars for every invitation, explained as privacy.
  expect(screen.getByTestId('letter-cover')).toBeInTheDocument();
  expect(screen.getByText(coverLine('mara'))).toBeInTheDocument();
  expect(coverLine('mara')).toBe(
    'The rest of this letter is for @mara alone. Sign in with X, so that only you can read it. No card is asked for.');
  expect(screen.getByRole('button', { name: 'Sign in with X to read the rest' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Not for me' })).toBeInTheDocument();
  expect(screen.getByText(/This invitation is for @mara\. Not you\?/)).toBeInTheDocument();
  // Nothing of the private part, and no request for it.
  expect(mockGet).not.toHaveBeenCalledWith('/cohort/me');
  expect(document.body.textContent).not.toContain(PRIVATE);
  expect(document.head.querySelector('meta[name="robots"]').getAttribute('content'))
    .toBe('noindex, nofollow');
});

test('the placeholder is the same whatever the private part (the page never has it)', async () => {
  await renderPage();
  const one = screen.getByTestId('letter-cover').outerHTML;
  expect(one).not.toContain('boats');
  expect(screen.getByTestId('letter-cover').getAttribute('aria-hidden')).toBe('true');
});

test('Sign in with X keeps the code and comes back to the letter', async () => {
  await renderPage();
  fireEvent.click(screen.getByRole('button', { name: 'Sign in with X to read the rest' }));
  expect(pendingCohortCode()).toBe(CODE);
  expect(assigned).toMatch(new RegExp(
    `/auth/login\\?next=%2Finvitation%2F${CODE}&cohort=${CODE}$`));
});

test('the waiting list for someone else, signed out', async () => {
  await renderPage();
  fireEvent.click(screen.getByRole('button', { name: 'Join the waiting list for the Beta' }));
  expect(assigned).toMatch(new RegExp(`/auth/login\\?next=%2Falpha-thank-you&cohort=${CODE}$`));
  expect(pendingCohortCode()).toBeNull();
});

test('without a private part: no cover, and Sign in with X to continue', async () => {
  routes.get[`/invitation/${CODE}`] = { ...OPEN, has_private: false };
  await renderPage();
  expect(screen.queryByTestId('letter-cover')).toBeNull();
  expect(screen.getByRole('button', { name: 'Sign in with X to continue' })).toBeInTheDocument();
});

// ── Written out the first time ──────────────────────────────────────────

test('the first open writes the letter out, then shows the cover and the buttons, and remembers it', async () => {
  window.localStorage.clear();
  jest.useFakeTimers();
  await renderPage();
  // The whole text is in the page from the start (screen readers), shown
  // word by word.
  expect(screen.getByText(/You wrote about \*\*doubt\*\* in public/)).toBeInTheDocument();
  expect(screen.getByTestId('letter-public')).toHaveAttribute('data-revealing', 'true');
  expect(screen.queryByRole('button', { name: 'Sign in with X to read the rest' })).toBeNull();
  expect(screen.queryByTestId('letter-cover')).toBeNull();
  expect(letterShown(CODE, 'public')).toBe(false);
  // No skip: a click and a key change nothing.
  fireEvent.click(screen.getByTestId('letter-public'));
  fireEvent.keyDown(document.body, { key: 'Enter' });
  await act(async () => { jest.advanceTimersByTime(LETTER_MIN_MS / 2); });
  expect(screen.queryByRole('button', { name: 'Sign in with X to read the rest' })).toBeNull();
  expect(letterShown(CODE, 'public')).toBe(false);
  await act(async () => { jest.advanceTimersByTime(LETTER_MIN_MS); });
  expect(screen.getByTestId('letter-public')).toHaveAttribute('data-revealing', 'false');
  expect(screen.getByRole('button', { name: 'Sign in with X to read the rest' })).toBeInTheDocument();
  expect(screen.getByTestId('letter-cover')).toBeInTheDocument();
  expect(letterShown(CODE, 'public')).toBe(true);
});

test('opened again on the same device, the letter is there in full at once', async () => {
  await renderPage();
  expect(screen.getByTestId('letter-public')).toHaveAttribute('data-revealing', 'false');
  expect(screen.getByRole('button', { name: 'Sign in with X to read the rest' })).toBeInTheDocument();
});

test('with reduced motion the letter is in full at once', async () => {
  window.localStorage.clear();
  window.matchMedia = (q) => ({ matches: q.includes('reduce'), addListener() {}, removeListener() {} });
  await renderPage();
  expect(screen.getByTestId('letter-public')).toHaveAttribute('data-revealing', 'false');
  expect(screen.getByRole('button', { name: 'Sign in with X to read the rest' })).toBeInTheDocument();
});

// ── The invited account ─────────────────────────────────────────────────

const invitedOpen = { ...OPEN, viewer: { invited: true, founder: false, let_in: true, on_waitlist: false } };

test('back from Sign in with X: the invitation is accepted and the private part is written out once', async () => {
  window.localStorage.clear();
  markLetterShown(CODE, 'public');
  window.localStorage.setItem('loore:cohortInvitation', JSON.stringify({ code: CODE, at: Date.now() }));
  mockUser = { id: 5, username: 'mara', approved: true, terms_up_to_date: true, voice_mode_enabled: true };
  routes.get[`/invitation/${CODE}`] = invitedOpen;
  routes.post['/cohort/claim'] = { invitation: MINE };
  jest.useFakeTimers();
  await renderPage();
  expect(mockPost).toHaveBeenCalledWith('/cohort/claim', { code: CODE });
  expect(pendingCohortCode()).toBeNull();
  // The private part in place, written out; the choice after it.
  expect(screen.getByText(PRIVATE)).toBeInTheDocument();
  expect(screen.getByTestId('letter-private')).toHaveAttribute('data-revealing', 'true');
  expect(screen.queryByRole('heading', { name: 'Reflect in private' })).toBeNull();
  await act(async () => { jest.advanceTimersByTime(PRIVATE_MIN_MS + 200); });
  expect(letterShown(CODE, 'private')).toBe(true);
  expect(screen.getByRole('heading', { name: 'Reflect in private' })).toBeInTheDocument();
  expect(screen.getByText('Loore has a question prepared for you. Only you can read this conversation.'))
    .toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Interview for First Eight' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Not for me' })).toBeInTheDocument();
  expect(screen.queryByTestId('letter-cover')).toBeNull();
  // The user is read again: the server now names the cohort.
  expect(mockSetUser).toHaveBeenCalled();
});

test('the terms first: nothing is accepted until they are', async () => {
  window.localStorage.setItem('loore:cohortInvitation', JSON.stringify({ code: CODE, at: Date.now() }));
  mockUser = { id: 5, username: 'mara', approved: true, terms_up_to_date: false };
  routes.get[`/invitation/${CODE}`] = invitedOpen;
  routes.post['/cohort/claim'] = { invitation: MINE };
  await renderPage();
  expect(screen.getByRole('dialog', { name: 'Terms' })).toBeInTheDocument();
  expect(mockPost).not.toHaveBeenCalledWith('/cohort/claim', expect.anything());
});

test('signed in already, without the kept code: Read the rest accepts it', async () => {
  mockUser = { id: 5, username: 'mara', approved: true, terms_up_to_date: true };
  routes.get[`/invitation/${CODE}`] = invitedOpen;
  routes.post['/cohort/claim'] = { invitation: MINE };
  await renderPage();
  expect(mockPost).not.toHaveBeenCalled();
  expect(screen.getByText('The rest of this letter is for you alone.')).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Read the rest' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/claim', { code: CODE });
  expect(screen.getByText(PRIVATE)).toBeInTheDocument();
});

test('accepted already: the whole letter and the two ways on; Reflect in text opens the reflection', async () => {
  mockUser = { id: 5, username: 'mara', approved: true, terms_up_to_date: true };
  routes.get[`/invitation/${CODE}`] = {
    cohort: OPEN.cohort, founder: 'Peter', state: 'claimed',
    viewer: { invited: true, founder: false, let_in: true, on_waitlist: false },
  };
  routes.get['/cohort/me'] = { invitation: MINE, owner_of: [] };
  routes.post['/cohort/reflection/start'] = {
    created: true, reflection_node_id: 223, opening_node_id: 224,
    open: { text: '/node/224?awaitLlm=224', voice: '/voice?resume=224' },
  };
  await renderPage();
  expect(screen.getByText(/You wrote about \*\*doubt\*\* in public/)).toBeInTheDocument();
  expect(screen.getByText(PRIVATE)).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Reflect in text' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/reflection/start', { mode: 'text' });
  expect(screen.getByTestId('where')).toHaveTextContent('/node/224?awaitLlm=224');
});

test('a cohort without a group offers the reflection only', async () => {
  mockUser = { id: 5, username: 'mara', approved: true, terms_up_to_date: true };
  routes.get[`/invitation/${CODE}`] = {
    cohort: OPEN.cohort, founder: 'Peter', state: 'claimed',
    viewer: { invited: true, founder: false, let_in: true, on_waitlist: false },
  };
  routes.get['/cohort/me'] = {
    invitation: { ...MINE, cohort: { ...MINE.cohort, offers_group: false } }, owner_of: [],
  };
  await renderPage();
  expect(screen.getByRole('heading', { name: 'Reflect in private' })).toBeInTheDocument();
  expect(screen.queryByText(/Interview for/)).toBeNull();
});

// ── Not for me, and the other states ────────────────────────────────────

test('Not for me declines, asks nothing more, and forgets a kept code', async () => {
  window.localStorage.setItem('loore:cohortInvitation', JSON.stringify({ code: CODE, at: Date.now() }));
  routes.post[`/invitation/${CODE}/decline`] = { state: 'declined' };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Not for me' }));
  });
  expect(mockPost).toHaveBeenCalledWith(`/invitation/${CODE}/decline`);
  expect(screen.getByText(INVITATION_TEXT.justDeclined)).toBeInTheDocument();
  expect(pendingCohortCode()).toBeNull();
});

test('a refused decline shows the server\'s sentence', async () => {
  routes.post[`/invitation/${CODE}/decline`] = {
    response: { status: 409, data: { error: 'This invitation is no longer open.', code: 'cohort_not_open' } },
  };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Not for me' }));
  });
  expect(screen.getByRole('alert')).toHaveTextContent('This invitation is no longer open.');
});

test.each([
  ['claimed', INVITATION_TEXT.claimed],
  ['declined', INVITATION_TEXT.declined],
  ['closed', INVITATION_TEXT.closed],
])('%s: one sentence instead of the letter', async (state, sentence) => {
  routes.get[`/invitation/${CODE}`] = { cohort: OPEN.cohort, founder: 'Peter', state, viewer: null };
  await renderPage();
  expect(screen.getByText(sentence)).toBeInTheDocument();
  expect(screen.queryByText(/A letter from/)).toBeNull();
});

test('an unknown code says the link leads nowhere', async () => {
  routes.get[`/invitation/${CODE}`] = { response: { status: 404, data: { error: 'Not found' } } };
  await renderPage();
  expect(screen.getByText(INVITATION_TEXT.notFound)).toBeInTheDocument();
});

// ── Someone else at the link (Peter, 2026-11-30) ────────────────────────

test('signed in as someone else: on the waiting list once, with nothing to press; the private part stays covered', async () => {
  mockUser = { id: 9, username: 'zed', approved: false, terms_up_to_date: true };
  const viewer = { invited: false, founder: false, let_in: false, on_waitlist: false };
  routes.get[`/invitation/${CODE}`] = { ...OPEN, viewer };
  routes.post[`/invitation/${CODE}/waitlist`] = { viewer: { ...viewer, on_waitlist: true } };
  await renderPage();
  expect(mockPost).toHaveBeenCalledTimes(1);
  expect(mockPost).toHaveBeenCalledWith(`/invitation/${CODE}/waitlist`, {});
  expect(mockGet).not.toHaveBeenCalledWith('/cohort/me');
  expect(screen.getByTestId('letter-cover')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Not for me' })).toBeNull();
  expect(screen.queryByRole('button', { name: /Sign in with X/ })).toBeNull();
  expect(screen.getByText(
    'This invitation is for one person. You are on the waiting list for the Loore Beta; Peter has been told.',
  )).toBeInTheDocument();
  expect(screen.getByText(/If you are @mara, sign out and open this link again\./)).toBeInTheDocument();
});

test('the founder sees his letter covered, as everyone does, without the buttons', async () => {
  mockUser = { id: 1, username: 'peter', approved: true, terms_up_to_date: true };
  routes.get[`/invitation/${CODE}`] = {
    ...OPEN, viewer: { invited: false, founder: true, let_in: true, on_waitlist: false },
  };
  await renderPage();
  expect(screen.getByTestId('letter-cover')).toBeInTheDocument();
  expect(screen.getByText(/You sent this invitation\. @mara reads/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Not for me' })).toBeNull();
});

test('signed in as someone else at an invitation accepted already: they read that they are on the waiting list', async () => {
  mockUser = { id: 9, username: 'zed', approved: false, terms_up_to_date: true };
  const viewer = { invited: false, founder: false, let_in: false, on_waitlist: false };
  routes.get[`/invitation/${CODE}`] = { cohort: OPEN.cohort, founder: 'Peter', state: 'claimed', viewer };
  routes.post[`/invitation/${CODE}/waitlist`] = { viewer: { ...viewer, on_waitlist: true } };
  await renderPage();
  expect(screen.getByText(
    'This invitation has been accepted. You are on the waiting list for the Loore Beta; Peter has been told.',
  )).toBeInTheDocument();
});
