// /cohort (the first cohort): the page shows the person's current step,
// from GET /api/cohort/me, and only that step's action. A code kept by the
// invitation page is claimed first.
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
let mockUser;
const mockSetUser = jest.fn();
jest.mock('../components/MarkdownBody', () => ({ children }) => <div>{children}</div>);
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, loading: false, setUser: mockSetUser }),
}));
jest.mock('./SubscribePage', () => () => <div>SUBSCRIBE PAGE</div>);
// The new-entry form itself is tested in components/cohort/CohortSharing.test.js.
jest.mock('../components/NodeFormModal', () => (props) => (
  <div role="dialog" aria-label={props.title}>
    <span data-testid="form-props">{JSON.stringify({
      privacy: props.nodeFormProps.initialPrivacyLevel,
      circles: props.nodeFormProps.initialCircleIds,
      parent: props.nodeFormProps.parentId,
    })}</span>
    <button type="button" onClick={() => props.nodeFormProps.onSuccess({ id: 99 })}>MOCK SENT</button>
  </div>
));

import React from 'react';
import { render, screen, act, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import CohortPage, { COHORT_TEXT, notLetInSentence } from './CohortPage';
import { CALL_TEXT, INTERVIEW_TEXT, REPORT_TEXT } from '../components/cohort/CohortSteps';
import { CHOICE_TEXT } from '../components/cohort/CohortChoice';
import { pendingCohortCode, rememberCohortCode } from '../utils/cohort';

const CODE = 'Q2xvY2tfY29kZV9mb3JfdGVzdGluZzEy';
const COHORT = {
  name: 'First Eight', slug: 'first-eight', about: 'Eight people.',
  founder: 'Peter', founder_username: 'hrosspet', free_until: '2027-01-08',
  offers_group: true, group_about: null,
};

function invitation(overrides = {}) {
  return {
    id: 7, code: CODE, state: 'claimed', cohort: COHORT, letter: 'Dear Mara, a letter.',
    letter_private: 'Only for you.', has_question: true,
    reflection: { node_id: null, started_at: null, tip_node_id: null, tip_is_ai: null, tip_status: null, open: null },
    booking_url: null, claimed_at: '2026-11-27T10:00:00Z', call_done_at: null,
    admitted_at: null, declined_at: null, closed_at: null,
    interview: { node_id: null, started_at: null, tip_node_id: null, tip_is_ai: null, tip_status: null, open: null },
    report: { node_id: null, task_status: null, drafted_at: null, sent_at: null, skipped_at: null, shared_with_founder: false },
    intro: { node_id: null, task_status: null, shared_with_group: false },
    ...overrides,
  };
}

let routes;
function answer(table, url, body) {
  const hit = table[url];
  if (hit === undefined) return Promise.reject(new Error(`unexpected ${url}`));
  const value = typeof hit === 'function' ? hit(body) : hit;
  return value instanceof Error || (value && value.response)
    ? Promise.reject(value) : Promise.resolve({ data: value });
}

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  mockUser = { id: 5, username: 'mara', approved: true, voice_mode_enabled: true, cohort: null };
  mockSetUser.mockReset();
  routes = { get: { '/dashboard': { user: mockUser } }, post: {}, put: {} };
  mockGet.mockReset().mockImplementation((url) => answer(routes.get, url));
  mockPost.mockReset().mockImplementation((url, body) => answer(routes.post, url, body));
  mockPut.mockReset().mockImplementation((url, body) => answer(routes.put, url, body));
});

function Where() {
  const loc = useLocation();
  return <div data-testid="where">{loc.pathname}{loc.search}</div>;
}

async function renderPage(props = {}, path = '/cohort') {
  await act(async () => {
    render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/cohort" element={<CohortPage {...props} />} />
          <Route path="*" element={<Where />} />
        </Routes>
      </MemoryRouter>,
    );
  });
}

const setMe = (inv, ownerOf = []) => { routes.get['/cohort/me'] = { invitation: inv, owner_of: ownerOf }; };

test('interview begun: continue it where it is, or finish it', async () => {
  setMe(invitation({
    state: 'interview_started',
    interview: { node_id: 123, started_at: '2026-11-27T10:00:00Z', tip_node_id: 130, open: { text: '/node/130', voice: '/voice?parent=130' } },
  }));
  routes.post['/cohort/report/draft'] = { report: { node_id: null, task_status: 'pending' } };
  await renderPage();
  expect(screen.getByRole('button', { name: 'Continue by voice' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: "I'm done: write the report" })).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: "I'm done: write the report" }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/report/draft', {});
  // The page reads the invitation again.
  expect(mockGet.mock.calls.filter(([u]) => u === '/cohort/me')).toHaveLength(2);
});

test('continue in voice opens the Voice page under the thread\'s tip', async () => {
  setMe(invitation({
    state: 'interview_started',
    interview: { node_id: 123, tip_node_id: 130, open: { text: '/node/130', voice: '/voice?parent=130' } },
  }));
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Continue by voice' }));
  });
  expect(screen.getByTestId('where')).toHaveTextContent('/voice?parent=130');
  expect(mockPost).not.toHaveBeenCalled();
});

test('report being written: says so and nothing else', async () => {
  setMe(invitation({
    state: 'interview_started', interview: { node_id: 123, open: null },
    report: { node_id: null, task_status: 'processing' },
  }));
  await renderPage();
  expect(screen.getByText(REPORT_TEXT.drafting)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Send/ })).toBeNull();
});

test('admitted: the group page with members, the question, the call and the entries', async () => {
  mockUser = { ...mockUser, cohort: { name: 'First Eight', role: 'member', report_step_done: true } };
  setMe(invitation({ state: 'admitted', admitted_at: '2026-11-29T10:00:00Z', report: { node_id: 140, sent_at: '2026-11-27T11:00:00Z' } }));
  routes.get['/cohort/page'] = {
    cohort: { ...COHORT, id: 1, question: 'What changed for you this week?', question_set_at: '2026-11-29T10:00:00Z', next_call_at: '2026-12-03T18:00:00Z', call_url: 'https://call.example/eight' },
    is_founder: false, circle_id: 33,
    members: [
      { username: 'hrosspet', intro_node_id: null, is_founder: true },
      { username: 'ben', intro_node_id: 151, is_founder: false },
      { username: 'mara', intro_node_id: null, is_founder: false },
    ],
    entries: [{ node_id: 160, author_username: 'ben', shared_at: '2026-11-30T10:00:00Z', created_at: '2026-11-30T10:00:00Z', title: 'My week', preview: 'It was long.', last_reply_by: null }],
  };
  routes.get['/cohort/intro'] = { intro: { node_id: null, task_status: null, shared_with_group: false } };
  routes.post['/cohort/intro/draft'] = { intro: { node_id: null, task_status: 'pending', shared_with_group: false } };
  await renderPage();
  expect(screen.getByRole('heading', { name: 'First Eight' })).toBeInTheDocument();
  expect(screen.getByText('What changed for you this week?')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Open the call link' })).toHaveAttribute('href', 'https://call.example/eight');
  expect(screen.getByText(/at \d\d:\d\d \(your time/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Introduction' })).toHaveAttribute('href', '/node/151');
  expect(screen.getByRole('link', { name: /My week/ })).toHaveAttribute('href', '/node/160');
  // People who join later read what is shared with the group.
  expect(screen.getAllByText(/including people who join the group later/).length).toBeGreaterThan(0);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Draft my introduction from my report' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/intro/draft');
  expect(screen.getByText(/Loore is writing a draft of your introduction/)).toBeInTheDocument();
});

test('an introduction written by hand is saved as a private entry and shared with the group', async () => {
  mockUser = { ...mockUser, default_ai_usage: 'chat' };
  setMe(invitation({ state: 'admitted', admitted_at: '2026-11-29T10:00:00Z', report: { node_id: 140 } }));
  routes.get['/cohort/page'] = {
    cohort: { ...COHORT, id: 1, question: null, next_call_at: null, call_url: null },
    is_founder: false, circle_id: 33,
    members: [{ username: 'mara', intro_node_id: null, is_founder: false }],
    entries: [],
  };
  routes.get['/cohort/intro'] = { intro: { node_id: null, task_status: null, shared_with_group: false } };
  routes.post['/nodes/'] = { id: 170 };
  routes.post['/cohort/intro'] = { intro: { node_id: 170, task_status: null, shared_with_group: true } };
  await renderPage();
  fireEvent.click(screen.getByRole('button', { name: 'Write it myself' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Your introduction' }), { target: { value: 'I am Mara.' } });
  expect(screen.getByText('Everyone in First Eight can read it, including people who join the group later.'))
    .toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Share with the group' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/nodes/', { content: 'I am Mara.', privacy_level: 'private', ai_usage: 'chat' });
  expect(mockPost).toHaveBeenCalledWith('/cohort/intro', { node_id: 170, share: true });
});

test('the founder gets the group page, without the introduction step', async () => {
  mockUser = { ...mockUser, username: 'hrosspet' };
  setMe(null, [{ id: 1, name: 'First Eight', slug: 'first-eight' }]);
  routes.get['/cohort/page'] = {
    cohort: { ...COHORT, id: 1, question: null, next_call_at: null, call_url: null },
    is_founder: true, circle_id: 30,
    members: [{ username: 'hrosspet', intro_node_id: null, is_founder: true }],
    entries: [],
  };
  await renderPage();
  expect(screen.getByRole('heading', { name: 'First Eight' })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Your introduction' })).toBeNull();
  expect(mockGet).not.toHaveBeenCalledWith('/cohort/intro');
});

test('a claim with the wrong X account drops the code and says how to fix it', async () => {
  rememberCohortCode(CODE);
  setMe(null);
  routes.post['/cohort/claim'] = {
    response: { status: 403, data: { error: 'This invitation is for @mara. Sign in with that X account to accept it.', code: 'cohort_wrong_account' } },
  };
  await renderPage();
  expect(screen.getByRole('alert')).toHaveTextContent('This invitation is for @mara.');
  expect(screen.getByRole('link', { name: 'Sign out' })).toBeInTheDocument();
  // Another account signing in on this browser is not sent to /cohort for
  // it; opening the link again keeps it anew.
  expect(pendingCohortCode()).toBeNull();
});

test('a claim of a closed invitation drops the code', async () => {
  rememberCohortCode(CODE);
  setMe(null);
  routes.post['/cohort/claim'] = {
    response: { status: 409, data: { error: 'This invitation is no longer open.', code: 'cohort_not_open' } },
  };
  await renderPage();
  expect(screen.getByRole('alert')).toHaveTextContent('This invitation is no longer open.');
  expect(pendingCohortCode()).toBeNull();
});

test('no invitation, no code: one sentence', async () => {
  setMe(null);
  await renderPage();
  expect(screen.getByText(COHORT_TEXT.none)).toBeInTheDocument();
});

test('declined: one sentence', async () => {
  setMe(invitation({ state: 'declined', declined_at: '2026-11-27T10:00:00Z' }));
  await renderPage();
  expect(screen.getByText(COHORT_TEXT.declined)).toBeInTheDocument();
});

test('not let in yet (bare), no code: the subscribe page', async () => {
  setMe(null);
  await renderPage({ bare: true });
  expect(screen.getByText('SUBSCRIBE PAGE')).toBeInTheDocument();
  expect(mockPost).not.toHaveBeenCalled();
});

test('not let in yet (bare): a kept code is claimed, and the user read again before anything else shows', async () => {
  rememberCohortCode(CODE);
  setMe(null);
  routes.post['/cohort/claim'] = { invitation: invitation({ cohort: { ...COHORT, free_until: null } }) };
  await renderPage({ bare: true });
  expect(mockPost).toHaveBeenCalledWith('/cohort/claim', { code: CODE });
  expect(mockGet).toHaveBeenCalledWith('/dashboard', { params: { profile: 0 } });
  expect(mockSetUser).toHaveBeenCalled();
  expect(pendingCohortCode()).toBeNull();
  // Still not let in (no free period set): one sentence says why, over the
  // subscribe page.
  expect(screen.getByRole('status')).toHaveTextContent(
    "You accepted the invitation to First Eight, but its free period is not set yet");
  expect(screen.getByText('SUBSCRIBE PAGE')).toBeInTheDocument();
});

test('notLetInSentence says why an accepted invitation does not let the account in', () => {
  const today = new Date('2027-01-10T12:00:00Z');
  expect(notLetInSentence(invitation({ cohort: { ...COHORT, free_until: '2027-01-08' } }), today))
    .toBe('You accepted the invitation to First Eight. Its free period ended on 8 January 2027, so Loore now asks for a subscription.');
  expect(notLetInSentence(invitation({ state: 'closed' }), today)).toBeNull();
  expect(notLetInSentence(null, today)).toBeNull();
});

// ── From the frontend review ────────────────────────────────────────────

const drafted = (report = {}) => invitation({
  state: 'report_drafted',
  interview: { node_id: 123, open: { text: '/node/130', voice: '/voice?parent=130' } },
  report: { node_id: 140, task_status: 'done', sent_at: null, skipped_at: null, shared_with_founder: false, written_by_loore: true, ...report },
});

test('retrying "Write it myself" after a refused share makes no second entry', async () => {
  mockUser = { ...mockUser, default_ai_usage: 'chat' };
  setMe(invitation({ state: 'admitted', admitted_at: '2026-11-29T10:00:00Z', report: { node_id: 140 } }));
  routes.get['/cohort/page'] = {
    cohort: { ...COHORT, id: 1, question: null, next_call_at: null, call_url: null },
    is_founder: false, circle_id: 33,
    members: [{ username: 'mara', intro_node_id: null, is_founder: false }],
    entries: [],
  };
  routes.get['/cohort/intro'] = { intro: { node_id: null, task_status: null, shared_with_group: false } };
  routes.post['/nodes/'] = { id: 170 };
  routes.put['/nodes/170'] = { id: 170 };
  let tries = 0;
  routes.post['/cohort/intro'] = () => {
    tries += 1;
    return tries === 1
      ? { response: { status: 409, data: { error: 'The entry quotes something the group can\'t read.', code: 'quotes_not_shared' } } }
      : { intro: { node_id: 170, task_status: null, shared_with_group: true } };
  };
  await renderPage();
  fireEvent.click(screen.getByRole('button', { name: 'Write it myself' }));
  const box = screen.getByRole('textbox', { name: 'Your introduction' });
  fireEvent.change(box, { target: { value: 'I am Mara.' } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Share with the group' }));
  });
  expect(screen.getByRole('alert')).toHaveTextContent("can't read");
  fireEvent.change(screen.getByRole('textbox', { name: 'Your introduction' }), { target: { value: 'I am Mara, again.' } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Share with the group' }));
  });
  expect(mockPost.mock.calls.filter(([u]) => u === '/nodes/')).toHaveLength(1);
  expect(mockPut).toHaveBeenCalledWith('/nodes/170', { content: 'I am Mara, again.', base_content: 'I am Mara.' });
  expect(mockPost).toHaveBeenLastCalledWith('/cohort/intro', { node_id: 170, share: true });
});

// ── From the browser walk-through ───────────────────────────────────────

const groupPage = (extra = {}) => ({
  cohort: { ...COHORT, id: 1, question: null, next_call_at: null, call_url: null },
  is_founder: false, circle_id: 33,
  members: [
    { username: 'hrosspet', intro_node_id: null, is_founder: true },
    { username: 'mara', intro_node_id: null, is_founder: false },
  ],
  entries: [],
  ...extra,
});

test('a failed opening is shown as failed, with its reason and Try again', async () => {
  setMe(invitation({
    state: 'interview_started',
    interview: {
      node_id: 1, tip_node_id: 2, tip_is_ai: true, tip_status: 'failed', tip_is_opening: true,
      tip_error: 'Your monthly spending limit is reached.',
      open: { text: '/node/2', voice: '/voice?parent=2' },
    },
  }));
  routes.post['/cohort/interview/start'] = {
    created: false, interview_node_id: 1, opening_node_id: 3,
    open: { text: '/node/3?awaitLlm=3', voice: '/voice?resume=3' },
  };
  await renderPage();
  // One sentence, then the reason the server gives in words of its own.
  expect(screen.getByRole('alert').textContent).toBe(
    'Loore could not write its first message. Your monthly spending limit is reached.');
  expect(screen.queryByText(/Continue where you left off/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Continue in text' })).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Try again in text' }));
  });
  // Asked for again through the start route, never by opening the failed node.
  expect(mockPost).toHaveBeenCalledWith('/cohort/interview/start', { mode: 'text' });
  expect(screen.getByTestId('where')).toHaveTextContent('/node/3?awaitLlm=3');
});

test('without a reason of its own, the failure is one sentence', async () => {
  setMe(invitation({
    state: 'interview_started',
    interview: { node_id: 1, tip_node_id: 2, tip_is_ai: true, tip_status: 'failed', tip_is_opening: true, tip_error: null, open: null },
  }));
  await renderPage();
  expect(screen.getByRole('alert').textContent).toBe('Loore could not write its first message.');
  expect(screen.getByRole('button', { name: 'Try again in text' })).toBeInTheDocument();
});

test('a later reply that failed says so too', async () => {
  setMe(invitation({
    state: 'interview_started',
    interview: { node_id: 1, tip_node_id: 9, tip_is_ai: true, tip_status: 'failed', tip_is_opening: false, tip_error: null, open: { text: '/node/9', voice: '/voice?parent=9' } },
  }));
  await renderPage();
  expect(screen.getByRole('alert')).toHaveTextContent(INTERVIEW_TEXT.replyFailed);
  expect(screen.getByRole('button', { name: 'Try again in text' })).toBeInTheDocument();
});

test('the introduction can be drafted again, behind a dialog, after its edits are saved', async () => {
  setMe(invitation({ state: 'admitted', admitted_at: '2026-11-29T10:00:00Z', report: { node_id: 140 } }));
  routes.get['/cohort/page'] = groupPage();
  routes.get['/cohort/intro'] = { intro: { node_id: 150, task_status: 'done', shared_with_group: false } };
  routes.get['/nodes/150'] = { id: 150, content: 'I teach drawing.' };
  routes.put['/nodes/150'] = { id: 150 };
  routes.post['/cohort/intro/draft'] = { intro: { node_id: 150, task_status: 'pending', shared_with_group: false } };
  await renderPage();
  fireEvent.change(screen.getByRole('textbox', { name: 'Your introduction' }), { target: { value: 'I teach drawing in Malmö.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Ask Loore for a new draft' }));
  const dialog = screen.getByRole('dialog');
  expect(mockPost).not.toHaveBeenCalledWith('/cohort/intro/draft');
  await act(async () => {
    fireEvent.click(within(dialog).getByRole('button', { name: 'Write a new draft' }));
  });
  expect(mockPut).toHaveBeenCalledWith('/nodes/150', { content: 'I teach drawing in Malmö.', base_content: 'I teach drawing.' });
  expect(mockPost).toHaveBeenCalledWith('/cohort/intro/draft');
  expect(screen.getByText(/Loore is writing a draft of your introduction/)).toBeInTheDocument();
});

test('Write to the group opens the new-entry form shared with the group\'s circle', async () => {
  setMe(invitation({ state: 'admitted', admitted_at: '2026-11-29T10:00:00Z', report: { node_id: 140 } }));
  routes.get['/cohort/page'] = groupPage();
  routes.get['/cohort/intro'] = { intro: { node_id: null, task_status: null, shared_with_group: true } };
  await renderPage();
  expect(screen.getByText(/To share an entry you wrote elsewhere, open it, choose Edit/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Write to the group' }));
  expect(screen.getByRole('dialog', { name: 'Write to First Eight' })).toBeInTheDocument();
  expect(JSON.parse(screen.getByTestId('form-props').textContent)).toEqual(
    { privacy: 'circles', circles: [33], parent: null });
  const before = mockGet.mock.calls.filter(([u]) => u === '/cohort/page').length;
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'MOCK SENT' }));
  });
  // Closed, and the group page read again (the new entry shows).
  expect(screen.queryByRole('dialog', { name: 'Write to First Eight' })).toBeNull();
  expect(mockGet.mock.calls.filter(([u]) => u === '/cohort/page').length).toBe(before + 1);
});

test('the founder\'s row shows his name, and no "No introduction yet"', async () => {
  setMe(invitation({ state: 'admitted', admitted_at: '2026-11-29T10:00:00Z', report: { node_id: 140 } }));
  routes.get['/cohort/page'] = groupPage();
  routes.get['/cohort/intro'] = { intro: { node_id: null, task_status: null, shared_with_group: true } };
  await renderPage();
  expect(screen.getByText('Peter (@hrosspet)')).toBeInTheDocument();
  expect(screen.getAllByText('No introduction yet')).toHaveLength(1);   // Mara's only
});

test('with the experiment switched off, /cohort says the page is not available', async () => {
  routes.get['/cohort/me'] = { response: { status: 404, data: { error: 'Not found' } } };
  await renderPage();
  expect(screen.getByRole('alert')).toHaveTextContent(COHORT_TEXT.unavailable);
});

test('nothing to draft because her answers are set to No AI: that is said', async () => {
  setMe(invitation({
    state: 'interview_started', interview: { node_id: 123, open: { text: '/node/130', voice: '/voice?parent=130' } },
    report: { node_id: null, task_status: 'nothing_to_draft', nothing_reason: 'no_ai' },
  }));
  await renderPage();
  expect(screen.getByText(REPORT_TEXT.nothing)).toBeInTheDocument();
});

// ── Round 3 (Peter's notes of 1 December) ───────────────────────────────

const REDACTION = (overrides = {}) => ({
  text: '# My report for Peter\n\n## How it is landing on me\n\nI fear X. I hope Y.\n',
  ranges: [], free_text: '', version: '3.140:0.-', draft_node_id: 140,
  written_by_loore: true, shared_with_founder: false, cleared: false,
  ...overrides,
});

test('claimed: the two ways on, by voice or text, with the letter folded', async () => {
  setMe(invitation());
  await renderPage();
  expect(screen.getByRole('heading', { name: 'First Eight' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Reflect in private' })).toBeInTheDocument();
  expect(screen.getByText(`${CHOICE_TEXT.question} ${CHOICE_TEXT.onlyYou}`)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Reflect by voice' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Reflect in text' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Interview for First Eight' })).toBeInTheDocument();
  expect(screen.getByText(CHOICE_TEXT.interviewText('Peter'))).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Start the interview by voice' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Start the interview in text' })).toBeInTheDocument();
  expect(screen.getByText('Your letter from Peter')).toBeInTheDocument();
  expect(screen.getByText('Only for you.')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Open the whole letter' }))
    .toHaveAttribute('href', `/invitation/${CODE}`);
  const steps = screen.getByRole('list', { name: 'Steps' });
  expect(within(steps).getByText('The interview').closest('li')).toHaveAttribute('aria-current', 'step');
  expect(screen.queryByRole('button', { name: /I'm done/ })).toBeNull();
  expect(screen.queryByRole('button', { name: /Send to/ })).toBeNull();
});

test('without a stored question the reflection is offered with its own sentence', async () => {
  setMe(invitation({ has_question: false }));
  await renderPage();
  expect(screen.getByText(`${CHOICE_TEXT.noQuestion} ${CHOICE_TEXT.onlyYou}`)).toBeInTheDocument();
});

test('no voice mode: text only', async () => {
  mockUser = { ...mockUser, voice_mode_enabled: false };
  setMe(invitation());
  await renderPage();
  expect(screen.queryByRole('button', { name: /by voice/ })).toBeNull();
  expect(screen.getByRole('button', { name: 'Reflect in text' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Start the interview in text' })).toBeInTheDocument();
});

test('Start the interview in text starts it and opens the thread page', async () => {
  setMe(invitation());
  routes.post['/cohort/interview/start'] = {
    created: true, interview_node_id: 123, mode: 'text', opening_node_id: 124,
    open: { text: '/node/124?awaitLlm=124', voice: '/voice?resume=124' },
  };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Start the interview in text' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/interview/start', { mode: 'text' });
  expect(screen.getByTestId('where')).toHaveTextContent('/node/124?awaitLlm=124');
  expect(window.sessionStorage.getItem('loore:cohortInterview')).toBe('First Eight');
});

test('Reflect in text starts the private reflection and opens it', async () => {
  setMe(invitation());
  routes.post['/cohort/reflection/start'] = {
    created: true, reflection_node_id: 223, mode: 'text', opening_node_id: 224,
    open: { text: '/node/224?awaitLlm=224', voice: '/voice?resume=224' },
  };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Reflect in text' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/reflection/start', { mode: 'text' });
  expect(screen.getByTestId('where')).toHaveTextContent('/node/224?awaitLlm=224');
});

test('a reflection begun is continued where it is', async () => {
  setMe(invitation({
    state: 'reflection_started',
    reflection: { node_id: 223, tip_node_id: 230, tip_is_ai: false, open: { text: '/node/230', voice: '/voice?parent=230' } },
  }));
  await renderPage();
  expect(screen.getByText(CHOICE_TEXT.reflectionBegun)).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Continue in text' }));
  });
  expect(mockPost).not.toHaveBeenCalled();
  expect(screen.getByTestId('where')).toHaveTextContent('/node/230');
});

test('No AI: the interview is refused, and the person can write to Peter themselves', async () => {
  setMe(invitation());
  routes.post['/cohort/interview/start'] = {
    response: { status: 403, data: { error: "Your account is set to No AI, so Loore can't hold the interview.", code: 'ai_usage_none' } },
  };
  routes.post['/cohort/report/draft'] = { report: { node_id: null, task_status: 'done' } };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Start the interview in text' }));
  });
  expect(screen.getByRole('alert')).toHaveTextContent('set to No AI');
  expect(screen.queryByRole('button', { name: /Send nothing/ })).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Write to Peter yourself' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/report/draft', { blank: true });
});

test('a cohort without a group: the reflection and the letter, no steps', async () => {
  setMe(invitation({ cohort: { ...COHORT, offers_group: false } }));
  await renderPage();
  expect(screen.getByRole('button', { name: 'Reflect in text' })).toBeInTheDocument();
  expect(screen.queryByRole('list', { name: 'Steps' })).toBeNull();
  expect(screen.queryByText(/Interview for/)).toBeNull();
  expect(screen.getByText('Your letter from Peter')).toBeInTheDocument();
});

test('report drafted: the draft to black out, the one reader named, Send to Peter and Delete', async () => {
  setMe(drafted());
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION() };
  routes.put['/cohort/report/redaction'] = (body) => ({
    redaction: REDACTION({ free_text: body.free_text, version: '4.140:0.150:0' }),
  });
  routes.post['/cohort/report/send'] = { report: {}, booking_url: 'https://cal.example' };
  await renderPage();
  expect(screen.getByText(REPORT_TEXT.redact('Peter'))).toBeInTheDocument();
  expect(screen.getByTestId('redaction-text')).toHaveTextContent('I fear X. I hope Y.');
  // Read-only: no editor for the draft, no "Send nothing", no "Write it myself".
  expect(screen.queryByRole('textbox', { name: 'Report' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Send nothing' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Write it myself' })).toBeNull();
  // Sending is one-off (Peter, 2026-12-01): said beside the button.
  expect(screen.getByText("Only Peter will be able to read this. Once you send it, Peter can read it, and it can't be taken back."))
    .toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Delete my account and all my data' })).toBeInTheDocument();
  expect(screen.getByText(REPORT_TEXT.closeLine)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Anything else Peter should know?'),
    { target: { value: 'My own words.' } });
  // One confirmation that says it again.
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send to Peter' }));
  });
  expect(mockPost).not.toHaveBeenCalled();
  const dialog = screen.getByRole('dialog');
  expect(dialog).toHaveTextContent("Once sent, Peter can read it, and it can't be taken back.");
  await act(async () => {
    fireEvent.click(within(dialog).getByRole('button', { name: 'Send to Peter' }));
  });
  // The free section is saved first, then Send names the state it left.
  expect(mockPut).toHaveBeenCalledWith('/cohort/report/redaction',
    { version: '3.140:0.-', free_text: 'My own words.' });
  expect(mockPost).toHaveBeenCalledWith('/cohort/report/send', { version: '4.140:0.150:0' });
});

function selectIn(container, from, to) {
  // The text nodes of the spans, in order; `from`/`to` are UTF-16 offsets.
  const spans = Array.from(container.querySelectorAll('[data-s]'));
  const at = (offset) => {
    const span = spans.find((s) => offset >= Number(s.dataset.s) && offset <= Number(s.dataset.e));
    return [span.firstChild, offset - Number(span.dataset.s)];
  };
  const range = document.createRange();
  range.setStart(...at(from));
  range.setEnd(...at(to));
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
  document.dispatchEvent(new Event('selectionchange'));
}

test('selecting text and pressing Redact, or the Delete key, blacks it out (code points)', async () => {
  // An emoji before the selection: two UTF-16 units, one code point.
  const text = '\u{1F600} I fear X. I hope Y.';
  setMe(drafted());
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION({ text }) };
  routes.put['/cohort/report/redaction'] = (body) => ({
    redaction: REDACTION({ text, ranges: [body.add], version: '4.140:0.-' }),
  });
  await renderPage();
  const box = screen.getByTestId('redaction-text');
  const fear = text.indexOf('fear');
  await act(async () => { selectIn(box, fear, fear + 4); });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Redact' }));
  });
  expect(mockPut).toHaveBeenCalledWith('/cohort/report/redaction',
    { version: '3.140:0.-', add: [fear - 1, fear + 3] });
  // The blacked-out part is a bar now.
  expect(screen.getByRole('button', { name: 'Covered: fear. Press to restore.' })).toBeInTheDocument();
  // The Delete key does the same for a selection.
  const hope = text.indexOf('hope');
  await act(async () => { selectIn(box, hope, hope + 4); });
  await act(async () => {
    fireEvent.keyDown(document.body, { key: 'Delete' });
  });
  expect(mockPut).toHaveBeenLastCalledWith('/cohort/report/redaction',
    { version: '4.140:0.-', add: [hope - 1, hope + 3] });
});

test('a bar offers Restore', async () => {
  setMe(drafted());
  const text = REDACTION().text;
  const at = text.indexOf('fear');
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION({ ranges: [[at, at + 4]] }) };
  routes.put['/cohort/report/redaction'] = (body) => ({
    redaction: REDACTION({ ranges: body.ranges, version: '4.140:0.-' }),
  });
  await renderPage();
  fireEvent.click(screen.getByRole('button', { name: 'Covered: fear. Press to restore.' }));
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Restore' }));
  });
  expect(mockPut).toHaveBeenCalledWith('/cohort/report/redaction', { version: '3.140:0.-', ranges: [] });
});

test('Restore everything asks first', async () => {
  setMe(drafted());
  const text = REDACTION().text;
  const at = text.indexOf('fear');
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION({ ranges: [[at, at + 4]] }) };
  routes.put['/cohort/report/redaction'] = { redaction: REDACTION({ version: '4.140:0.-' }) };
  await renderPage();
  fireEvent.click(screen.getByRole('button', { name: 'Restore everything' }));
  expect(mockPut).not.toHaveBeenCalled();
  const dialog = screen.getByRole('dialog');
  await act(async () => {
    fireEvent.click(within(dialog).getByRole('button', { name: 'Restore everything' }));
  });
  expect(mockPut).toHaveBeenCalledWith('/cohort/report/redaction', { version: '3.140:0.-', ranges: [] });
});

test('Delete my account opens the Account page\'s deletion, which says it can be undone for 30 days', async () => {
  mockUser = { ...mockUser, email: null, account_deletion: { grace_days: 30, confirm_by_email: false } };
  setMe(drafted());
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION() };
  routes.post['/account/delete'] = { status: 'scheduled', delete_on: '2026-12-31T10:00:00Z', grace_days: 30 };
  const assign = jest.fn();
  const realLocation = window.location;
  delete window.location;
  window.location = { ...realLocation, assign };
  try {
    await renderPage();
    fireEvent.click(screen.getByRole('button', { name: 'Delete my account and all my data' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByRole('heading', { name: 'Delete your account?' })).toBeInTheDocument();
    expect(dialog).toHaveTextContent('(30 days)');
    fireEvent.change(within(dialog).getByLabelText(/To confirm, type your username/), { target: { value: 'mara' } });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: /Delete my account/ }));
    });
    expect(mockPost).toHaveBeenCalledWith('/account/delete', { confirm: 'mara' });
    expect(assign).toHaveBeenCalledWith(`/account-deleted?on=${encodeURIComponent('2026-12-31T10:00:00Z')}`);
    expect(mockPost).not.toHaveBeenCalledWith('/cohort/report/send', expect.anything());
  } finally {
    window.location = realLocation;
  }
});

test('Draft again asks first, and names the state on screen', async () => {
  setMe(drafted());
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION() };
  routes.post['/cohort/report/draft'] = { report: { node_id: 140, task_status: 'pending' } };
  await renderPage();
  fireEvent.click(screen.getByRole('button', { name: 'Draft again' }));
  expect(mockPost).not.toHaveBeenCalled();
  const dialog = screen.getByRole('dialog');
  expect(dialog).toHaveTextContent(REPORT_TEXT.draftAgainBody);
  await act(async () => {
    fireEvent.click(within(dialog).getByRole('button', { name: 'Draft again' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/report/draft',
    { regenerate: true, discard_redactions: true, version: '3.140:0.-' });
});

test('a send refused because the report changed elsewhere shows the state now', async () => {
  setMe(drafted());
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION() };
  routes.post['/cohort/report/send'] = {
    response: { status: 409, data: {
      error: 'Your report changed in another window. Check it again, then send.',
      code: 'cohort_report_changed', redaction: REDACTION({ ranges: [[2, 4]], version: '5.140:0.-' }),
    } },
  };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send to Peter' }));
  });
  await act(async () => {
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Send to Peter' }));
  });
  expect(screen.getByRole('alert')).toHaveTextContent('Your report changed in another window.');
  expect(screen.getByRole('button', { name: /^Covered: / })).toBeInTheDocument();
});

test('"Loore wrote this draft" only over a draft a model wrote', async () => {
  setMe(drafted());
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION({ written_by_loore: false }) };
  await renderPage();
  expect(screen.queryByText(REPORT_TEXT.redact('Peter'))).toBeNull();
  expect(screen.getByText(REPORT_TEXT.own('Peter'))).toBeInTheDocument();
});

test('no draft (No AI): the free section is the report', async () => {
  setMe(drafted({ node_id: null, written_by_loore: false }));
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION({ text: null, version: '1.-.-' }) };
  await renderPage();
  expect(screen.getByText(REPORT_TEXT.noDraft('Peter'))).toBeInTheDocument();
  expect(screen.getByLabelText('What should Peter know?')).toBeInTheDocument();
  expect(screen.queryByTestId('redaction-text')).toBeNull();
});

test('the report step offers continuing the interview', async () => {
  setMe(drafted());
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION() };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Continue the interview in text' }));
  });
  expect(screen.getByTestId('where')).toHaveTextContent('/node/130');
});

test('nothing to draft: continue the interview, or ask again', async () => {
  setMe(invitation({
    state: 'interview_started', interview: { node_id: 123, open: { text: '/node/130', voice: '/voice?parent=130' } },
    report: { node_id: null, task_status: 'nothing_to_draft', nothing_reason: 'empty' },
  }));
  await renderPage();
  expect(screen.getByText(REPORT_TEXT.nothingSaid)).toBeInTheDocument();
  expect(screen.queryByText(/No AI/)).toBeNull();
  expect(screen.getByRole('button', { name: 'Continue the interview in text' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Ask again' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Write it myself' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Send nothing' })).toBeNull();
});

test('a failed draft offers asking again', async () => {
  setMe(invitation({
    state: 'interview_started', interview: { node_id: 123, open: null },
    report: { node_id: null, task_status: 'failed' },
  }));
  await renderPage();
  expect(screen.getByText(REPORT_TEXT.failed)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Ask again' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Send nothing' })).toBeNull();
});

test('after Send: the calendar link and the report as sent, read-only; nothing to take back', async () => {
  setMe(invitation({
    state: 'report_sent', booking_url: 'https://cal.example/peter',
    interview: { node_id: 123, open: { text: '/node/130', voice: '/voice?parent=130' } },
    report: { node_id: 140, sent_node_id: 150, task_status: 'done', sent_at: '2026-11-27T11:00:00Z', shared_with_founder: true },
  }));
  routes.get['/nodes/150'] = { id: 150, content: '# My report for Peter\n\nI fear \u2588\u2588\u2588\u2588.' };
  await renderPage();
  expect(screen.getByRole('heading', { name: 'A call with Peter' })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Choose a time' })).toHaveAttribute('href', 'https://cal.example/peter');
  expect(screen.getByText(CALL_TEXT.canRead('Peter'))).toBeInTheDocument();
  expect(screen.getByTestId('sent-report')).toHaveTextContent('I fear \u2588\u2588\u2588\u2588.');
  // One-off: no take-back, no editor, no Send.
  expect(screen.queryByRole('button', { name: 'Take it back' })).toBeNull();
  expect(screen.queryByRole('button', { name: /Send to/ })).toBeNull();
  expect(screen.queryByTestId('redaction-text')).toBeNull();
  // The interview stays a private conversation.
  expect(screen.getByText(CALL_TEXT.interviewStays)).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Continue the interview in text' }));
  });
  expect(screen.getByTestId('where')).toHaveTextContent('/node/130');
  expect(mockPost).not.toHaveBeenCalled();
});

test('the reflection is offered after Send, with where its question comes from', async () => {
  setMe(invitation({
    state: 'report_sent',
    report: { node_id: 140, sent_node_id: 150, task_status: 'done', sent_at: '2026-11-27T11:00:00Z', shared_with_founder: true },
  }));
  routes.get['/nodes/150'] = { id: 150, content: 'Sent.' };
  await renderPage();
  expect(screen.getByText(`${CHOICE_TEXT.afterReport} ${CHOICE_TEXT.onlyYou}`)).toBeInTheDocument();
});

test('a sent report set to Only me from the entry menu: said so, nothing to send again', async () => {
  setMe(invitation({
    state: 'report_sent',
    report: { node_id: 140, sent_node_id: 150, task_status: 'done', sent_at: '2026-11-27T11:00:00Z', shared_with_founder: false },
  }));
  routes.get['/nodes/150'] = { id: 150, content: 'Sent.' };
  await renderPage();
  expect(screen.getByText(CALL_TEXT.setPrivate('Peter'))).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Send to|Read and send/ })).toBeNull();
});

test('the call step never sends: "Read and send the report" opens the report page, and Send there sends', async () => {
  // An earlier round's "Send nothing": the report exists and Peter can't read it.
  setMe(invitation({
    state: 'report_skipped', booking_url: 'https://cal.example/peter',
    interview: { node_id: 123, open: null },
    report: { node_id: 140, task_status: 'done', skipped_at: '2026-11-27T11:00:00Z', shared_with_founder: false, written_by_loore: true },
  }));
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION() };
  routes.post['/cohort/report/send'] = { report: {}, booking_url: null };
  await renderPage();
  expect(screen.getByText('You sent no report.')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Send to Peter' })).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Read and send the report' }));
  });
  expect(mockPost).not.toHaveBeenCalled();
  expect(screen.getByTestId('redaction-text')).toHaveTextContent('I fear X.');
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  expect(screen.getByRole('heading', { name: 'A call with Peter' })).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Read and send the report' }));
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send to Peter' }));
  });
  await act(async () => {
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Send to Peter' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/report/send', { version: '3.140:0.-' });
});

test('a kept code is claimed, forgotten, and the letter opens', async () => {
  rememberCohortCode(CODE);
  setMe(null);
  routes.post['/cohort/claim'] = { invitation: invitation() };
  await renderPage();
  expect(mockPost).toHaveBeenCalledWith('/cohort/claim', { code: CODE });
  expect(pendingCohortCode()).toBeNull();
  // After sign-in the person lands on the letter (round 3).
  expect(screen.getByTestId('where')).toHaveTextContent(`/invitation/${CODE}`);
  expect(mockGet).toHaveBeenCalledWith('/dashboard', { params: { profile: 0 } });
  expect(mockSetUser).toHaveBeenCalled();
});

test('the start step says what the interview is, not how to finish it', async () => {
  setMe(invitation());
  await renderPage();
  expect(screen.getByText(/^An interview with Loore about how the arrival of AI is landing on you/)).toBeInTheDocument();
  expect(screen.queryByText(/When you are done/)).toBeNull();
  expect(screen.queryByText(/I'm done/)).toBeNull();
});

test('why the opening failed stays on screen after the step changes, with the way to try again', async () => {
  let calls = 0;
  routes.get['/cohort/me'] = () => {
    calls += 1;
    return {
      invitation: calls === 1 ? invitation() : invitation({
        state: 'interview_started', interview: { node_id: 123, open: null },
      }),
      owner_of: [],
    };
  };
  routes.post['/cohort/interview/start'] = {
    created: true, interview_node_id: 123, opening_node_id: null, open: null,
    llm_error: 'This thread is too long for a reply.',
  };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Start the interview in text' }));
  });
  expect(screen.getByRole('button', { name: 'Continue in text' })).toBeInTheDocument();
  expect(screen.getByRole('alert')).toHaveTextContent(
    'This thread is too long for a reply. You can try again with the buttons above.');
});

test('a change refused while Send waits for its saves: no dialog, nothing sent, the state now on screen', async () => {
  setMe(drafted());
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION() };
  let refuse;
  routes.put['/cohort/report/redaction'] = () => new Promise((resolve, reject) => { refuse = reject; });
  mockPut.mockImplementation(() => routes.put['/cohort/report/redaction']());
  await renderPage();
  fireEvent.change(screen.getByLabelText('Anything else Peter should know?'), { target: { value: 'More.' } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send to Peter' }));
  });
  // The save is on its way: no dialog yet.
  expect(screen.queryByRole('dialog')).toBeNull();
  await act(async () => {
    refuse({ response: { status: 409, data: {
      error: 'Your report changed in another window. Check it again, then send.',
      code: 'cohort_report_changed',
      redaction: REDACTION({ text: '# A new draft\n\nNEW-DRAFT-TEXT\n', version: '9.160:0.-' }),
    } } });
  });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(mockPost).not.toHaveBeenCalledWith('/cohort/report/send', expect.anything());
  expect(screen.getByTestId('redaction-text')).toHaveTextContent('NEW-DRAFT-TEXT');
  expect(screen.getByRole('alert')).toHaveTextContent('Your report changed in another window.');
});

test('while Send asks, nothing can be changed, and it sends the state it showed', async () => {
  setMe(drafted());
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION() };
  routes.post['/cohort/report/send'] = { report: {} };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send to Peter' }));
  });
  const dialog = screen.getByRole('dialog');
  expect(screen.getByLabelText('Anything else Peter should know?')).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'Redact' })).toBeNull();
  await act(async () => {
    fireEvent.click(within(dialog).getByRole('button', { name: 'Send to Peter' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/report/send', { version: '3.140:0.-' });
});

test('typing while Send waits for its saves: the field is closed, and a text not saved is never confirmed', async () => {
  setMe(drafted());
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION() };
  let save;
  mockPut.mockImplementation(() => new Promise((resolve) => { save = resolve; }));
  await renderPage();
  const field = screen.getByLabelText('Anything else Peter should know?');
  fireEvent.change(field, { target: { value: 'First words.' } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send to Peter' }));
  });
  // While the save is on its way the field is closed.
  expect(field).toBeDisabled();
  fireEvent.change(field, { target: { value: 'Typed in the gap.' } });
  // The server answers with a text other than the one on screen.
  await act(async () => {
    save({ data: { redaction: REDACTION({ free_text: 'Something else.', version: '4.140:0.150:0' }) } });
  });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByRole('alert')).toHaveTextContent('The report changed. Look at it again before sending.');
  expect(mockPost).not.toHaveBeenCalledWith('/cohort/report/send', expect.anything());
});

test('bars dropped because the draft changed: said at once, and kept on screen until she redacts or dismisses', async () => {
  setMe(drafted());
  const text = REDACTION().text;
  const at = text.indexOf('fear');
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION({ ranges: [[at, at + 4]] }) };
  routes.post['/cohort/report/send'] = {
    response: { status: 409, data: {
      error: 'Your draft changed since you covered parts of it, so those parts are no longer marked. Check it again, then send.',
      code: 'cohort_report_changed',
      redaction: REDACTION({ ranges: [], cleared: true, version: '5.140:1.-' }),
    } },
  };
  routes.put['/cohort/report/redaction'] = (body) => ({
    redaction: REDACTION({ ranges: body.add ? [body.add] : [], free_text: body.free_text || '', version: '6.140:1.-' }),
  });
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send to Peter' }));
  });
  expect(within(screen.getByRole('dialog')).getByText(/^1 part is covered\./)).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Send to Peter' }));
  });
  const notice = REPORT_TEXT.cleared('Peter');
  expect(screen.getByText(notice)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^Covered: / })).toBeNull();
  // Another change (her free section) does not take the notice away.
  fireEvent.change(screen.getByLabelText('Anything else Peter should know?'), { target: { value: 'More.' } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send to Peter' }));
  });
  expect(screen.getByText(notice)).toBeInTheDocument();
  // The dialog says the facts of what would be sent now.
  expect(within(screen.getByRole('dialog')).getByText(/^Nothing is covered\./)).toBeInTheDocument();
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  expect(screen.queryByText(notice)).toBeNull();
});

test('the Send dialog counts the parts blacked out', async () => {
  setMe(drafted());
  routes.get['/cohort/report/redaction'] = { redaction: REDACTION({ ranges: [[2, 4], [10, 12]] }) };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send to Peter' }));
  });
  expect(screen.getByRole('dialog')).toHaveTextContent(
    "2 parts are covered. Once sent, Peter can read it, and it can't be taken back. Nothing of the report changes afterwards.");
});
