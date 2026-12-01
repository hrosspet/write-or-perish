// The first cohort, round 3 (Peter's notes of 1 December): the founder's
// form for the letter's three parts and its preview, the profile banner,
// redactions drawn as bars wherever a report is read, the letter written
// out word by word, and the step and offset rules.
const mockGet = jest.fn();
const mockPost = jest.fn();
const mockPut = jest.fn();
jest.mock('../../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: (...a) => mockPost(...a),
    put: (...a) => mockPut(...a),
  },
}));
// react-markdown is ESM (not transformed by CRA jest): its stand-in shows
// the text as it is; the plugins are tested on hand-built trees.
jest.mock('react-markdown', () => ({ children }) => <div>{children}</div>);
jest.mock('remark-gfm', () => () => {});
let mockUser = null;
const mockSetUser = jest.fn();
jest.mock('../../contexts/UserContext', () => ({
  useUser: () => ({ user: mockUser, setUser: mockSetUser, loading: false }),
}));

import React from 'react';
import { render, screen, act, fireEvent, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AdminCohorts, { STATE_LABELS, cohortBody, formFromCohort } from '../AdminCohorts';
import { remarkRedactedBars } from '../MarkdownBody';
import CohortProfileBanner, { PROFILE_BANNER_TEXT } from './CohortProfileBanner';
import { RevealMarkdown, rehypeWordSpans } from './LetterView';
import { segmentsOf } from './RedactionView';
import {
  LETTER_MAX_MS, LETTER_MIN_MS, PRIVATE_MIN_MS, STEP, cohortStep, offsetMaps,
  revealDuration,
} from '../../utils/cohort';

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset().mockResolvedValue({ data: {} });
  mockPut.mockReset();
  mockSetUser.mockReset();
  mockUser = null;
});
afterEach(() => { jest.useRealTimers(); });

// ── Admin: the three parts, the question, the preview ──────────────────

const COHORT = {
  id: 1, slug: 'first-eight', name: 'First Eight', about: 'I am Peter. Loore keeps what you say.',
  founder_name: 'Peter', founder: 'Peter', booking_url: null, call_url: null,
  next_call_at: null, question: null, question_set_at: null, free_until: '2027-01-08',
  created_at: '2026-11-27T09:00:00Z', state_counts: {}, offers_group: true, group_about: null,
};

test('the cohort form: the part of the letter everyone reads, the group or not, what the group is', () => {
  const form = formFromCohort({ ...COHORT, offers_group: false, group_about: 'Two calls.' });
  expect(form.offers_group).toBe(false);
  expect(cohortBody(form)).toMatchObject({ offers_group: false, group_about: 'Two calls.' });
  expect(formFromCohort(null, 14).offers_group).toBe(true);
  expect(STATE_LABELS.reflection_started).toBe('Reflection begun');
});

test('a new invitation sends the three parts, and the preview shows the page signed out and signed in', async () => {
  mockGet.mockImplementation((url) => {
    if (url === '/admin/cohorts') return Promise.resolve({ data: { cohorts: [COHORT], free_days: 14 } });
    if (url === '/admin/cohorts/1/invitations') return Promise.resolve({ data: { invitations: [], came_through: [] } });
    return Promise.reject(new Error(url));
  });
  mockPost.mockResolvedValue({ data: { invitation: {}, link: '/invitation/abc' } });
  await act(async () => { render(<MemoryRouter><AdminCohorts /></MemoryRouter>); });
  expect(screen.getByLabelText('The part of the letter everyone reads')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('X handle'), { target: { value: '@mara' } });
  fireEvent.change(screen.getByLabelText('The part written for this person'), { target: { value: 'Dear Mara.' } });
  fireEvent.change(screen.getByLabelText('The private part'), { target: { value: 'PRIVATE-PART' } });
  fireEvent.change(screen.getByLabelText('A question for their private reflection (optional)'),
    { target: { value: 'What would you build?' } });
  expect(screen.getByText(/Empty: Loore asks them to reflect on what brought them into this moment in time/))
    .toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Preview the letter page' }));
  const preview = screen.getByTestId('letter-preview');
  // Signed out: the cover, never the private part.
  expect(within(preview).getByText('Dear Mara.')).toBeInTheDocument();
  expect(within(preview).getByText('I am Peter. Loore keeps what you say.')).toBeInTheDocument();
  expect(within(preview).getByTestId('letter-cover')).toBeInTheDocument();
  expect(within(preview).queryByText('PRIVATE-PART')).toBeNull();
  // Signed in: the private part in place.
  fireEvent.click(within(preview).getByRole('button', { name: 'Signed in as @mara' }));
  expect(within(preview).getByText('PRIVATE-PART')).toBeInTheDocument();
  expect(within(preview).queryByTestId('letter-cover')).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Add invitation' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/admin/cohorts/1/invitations', {
    x_handle: 'mara', letter: 'Dear Mara.', letter_private: 'PRIVATE-PART',
    first_question: 'What would you build?', x_lookup: false,
  });
});

// ── The profile banner ──────────────────────────────────────────────────

function renderBanner(path) {
  return render(<MemoryRouter initialEntries={[path]}><CohortProfileBanner /></MemoryRouter>);
}

test('the profile banner shows when the server says so, and Dismiss ends it for good', async () => {
  mockUser = { cohort: { name: 'First Eight', profile_seen: false, profile_banner: true } };
  renderBanner('/log');
  expect(screen.getByText(PROFILE_BANNER_TEXT.question)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Open your profile' })).toHaveAttribute('href', '/profile');
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/profile-seen');
  expect(mockSetUser).toHaveBeenCalled();
});

test('opening the profile page counts as seen; the banner never shows over a conversation', async () => {
  mockUser = { cohort: { name: 'First Eight', profile_seen: false, profile_banner: true } };
  await act(async () => { renderBanner('/profile'); });
  expect(mockPost).toHaveBeenCalledWith('/cohort/profile-seen');
  expect(screen.queryByText(PROFILE_BANNER_TEXT.question)).toBeNull();
});

test('no banner over the Voice or thread page, nor before a first session', () => {
  mockUser = { cohort: { name: 'First Eight', profile_seen: false, profile_banner: true } };
  const { unmount } = renderBanner('/voice');
  expect(screen.queryByText(PROFILE_BANNER_TEXT.question)).toBeNull();
  unmount();
  mockUser = { cohort: { name: 'First Eight', profile_seen: false, profile_banner: false } };
  renderBanner('/log');
  expect(screen.queryByText(PROFILE_BANNER_TEXT.question)).toBeNull();
  expect(mockPost).not.toHaveBeenCalled();
});

// ── Bars, wherever a report is read ─────────────────────────────────────

test('a run of bars becomes one bar span, in a heading too; other text is untouched', () => {
  const tree = {
    type: 'root',
    children: [
      { type: 'heading', depth: 2, children: [{ type: 'text', value: '\u2588\u2588\u2588\u2588' }] },
      { type: 'paragraph', children: [{ type: 'text', value: 'I sleep \u2588\u2588\u2588 at work.' }] },
      { type: 'paragraph', children: [{ type: 'text', value: 'Nothing here.' }] },
    ],
  };
  remarkRedactedBars()(tree);
  const [heading, para, plain] = tree.children;
  expect(heading.children).toHaveLength(1);
  expect(heading.children[0].data.hName).toBe('span');
  expect(heading.children[0].data.hProperties.className).toEqual(['loore-redacted']);
  expect(heading.children[0].children[0].value).toBe('\u2588\u2588\u2588\u2588');
  expect(para.children.map((c) => (c.type === 'text' ? c.value : `[${c.children[0].value}]`)))
    .toEqual(['I sleep ', '[\u2588\u2588\u2588]', ' at work.']);
  expect(plain.children).toEqual([{ type: 'text', value: 'Nothing here.' }]);
});

// ── The letter, written out ─────────────────────────────────────────────

test('every word of the letter is wrapped, to be shown in turn; code stays one unit', () => {
  const tree = {
    type: 'root',
    children: [
      { type: 'element', tagName: 'p', properties: {}, children: [
        { type: 'text', value: 'One two ' },
        { type: 'element', tagName: 'strong', properties: {}, children: [{ type: 'text', value: 'three' }] },
        { type: 'element', tagName: 'code', properties: {}, children: [{ type: 'text', value: 'a b' }] },
      ] },
    ],
  };
  rehypeWordSpans()(tree);
  const p = tree.children[0];
  const words = [];
  const walk = (n) => {
    if (n.properties && (n.properties.className || []).includes('loore-w')) {
      words.push(n.children.map((c) => c.value).join(''));
      return;
    }
    (n.children || []).forEach(walk);
  };
  walk(p);
  expect(words).toEqual(['One', 'two', 'three', 'a b']);
  // The spaces between words stay text: the text reads the same.
  expect(p.children[1]).toEqual({ type: 'text', value: ' ' });
});

test('the letter is in the page from the start and done only when its time is up', async () => {
  jest.useFakeTimers();
  const done = jest.fn();
  const { container } = render(
    <RevealMarkdown testId="r" animate parts={[{ key: 'a', text: 'One two three four.' }]} onDone={done} />,
  );
  // Every word is in the page (screen readers read it all) from the start.
  expect(container.textContent).toContain('One two three four.');
  expect(screen.getByTestId('r')).toHaveClass('loore-reveal');
  fireEvent.click(screen.getByTestId('r'));   // no skip
  await act(async () => { jest.advanceTimersByTime(LETTER_MIN_MS / 2); });
  expect(done).not.toHaveBeenCalled();
  await act(async () => { jest.advanceTimersByTime(LETTER_MIN_MS); });
  expect(done).toHaveBeenCalledTimes(1);
  expect(screen.getByTestId('r')).not.toHaveClass('loore-reveal');
});

test('the pace: the public letter in 10 to 20 seconds whatever its length; the private part at least 3', () => {
  expect(revealDuration(10)).toBe(LETTER_MIN_MS);
  expect(revealDuration(250)).toBe(15000);
  expect(revealDuration(5000)).toBe(LETTER_MAX_MS);
  expect(revealDuration(10, 'private')).toBe(PRIVATE_MIN_MS);
  expect(revealDuration(100, 'private')).toBe(6000);
});

// ── Steps and offsets ───────────────────────────────────────────────────

const inv = (o = {}) => ({
  state: 'claimed', cohort: { offers_group: true }, interview: {}, report: {}, ...o,
});

test('cohortStep: no group, sent (one-off), call done', () => {
  const me = (i) => ({ invitation: i, owner_of: [] });
  expect(cohortStep(me(inv({ cohort: { offers_group: false } })))).toBe(STEP.REFLECT);
  expect(cohortStep(me(inv({ report: { node_id: 1, sent_at: 'x', shared_with_founder: true } })))).toBe(STEP.CALL);
  // Sent and later set to Only me from the entry menu: still sent, once.
  expect(cohortStep(me(inv({ report: { node_id: 1, sent_at: 'x', shared_with_founder: false } })))).toBe(STEP.CALL);
  expect(cohortStep(me(inv({ report: { node_id: 1, task_status: 'done' } })))).toBe(STEP.REPORT);
  expect(cohortStep(me(inv({ call_done_at: 'x', report: { node_id: 1, sent_at: 'x' } })))).toBe(STEP.CALL);
  expect(cohortStep(me(inv({ report: { skipped_at: 'x' } })))).toBe(STEP.CALL);
  expect(cohortStep(me(inv()))).toBe(STEP.START);
});

test('offsets: UTF-16 in the browser, code points on the server', () => {
  const text = 'a\u{1F600}b';
  const { toCp, toU16 } = offsetMaps(text);
  expect(toU16).toEqual([0, 1, 3, 4]);
  expect(toCp[0]).toBe(0);
  expect(toCp[1]).toBe(1);
  expect(toCp[3]).toBe(2);
  expect(toCp[4]).toBe(3);
});

test('the redaction view cuts the draft at lines, heading markers and redactions', () => {
  const text = '## Head\nI fear X.';
  const segs = segmentsOf(text, [[10, 14]]);
  const pieces = segs.map((s) => [text.slice(s.start, s.end), s.range, s.level, s.marker]);
  expect(pieces).toEqual([
    ['## ', -1, 2, true],
    ['Head', -1, 2, false],
    ['\n', -1, 2, false],
    ['I ', -1, 0, false],
    ['fear', 0, 0, false],
    [' X.', -1, 0, false],
  ]);
});
