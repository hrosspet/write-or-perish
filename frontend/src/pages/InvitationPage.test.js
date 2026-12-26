// /invitation/<code> (first letters): the letter in three parts, the
// private part covered for everyone but the invited account once it
// accepted, written out word by word the first time it is opened on a
// device; Sign in with X to read the rest coming back here; the private
// reflection; "Not for me"; one sentence for every other state; someone
// else at the link.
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
import { render, screen, act, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import legalTerms from '../legal/terms.json';
import InvitationPage, {
  INVITATION_TEXT, coverLine, deleteBody, deleteNotAtOnce,
} from './InvitationPage';
import { setLetterTransport } from '../components/cohort/letterTracking';
import {
  LETTER_MIN_MS, PRIVATE_MIN_MS, letterShown, markLetterShown, pendingCohortCode,
  readingPlace, rememberReadingPlace,
} from '../utils/cohort';

const CODE = 'Q2xvY2tfY29kZV9mb3JfdGVzdGluZzEy';
const PRIVATE = 'You keep coming back to boats.';

const OPEN = {
  cohort: { name: 'December letters' },
  founder: 'Peter',
  state: 'open',
  opening: 'Dear Mara, I am Peter. Loore keeps what you say.',
  letter: 'You wrote about **doubt** in public.',
  has_private: true,
  for: 'mara',
  viewer: null,
};

const MINE = {
  id: 7, code: CODE, state: 'claimed', opening: OPEN.opening, letter: OPEN.letter,
  letter_private: PRIVATE, has_question: true,
  cohort: { name: 'December letters', founder: 'Peter' },
  reflection: { node_id: null },
};

function invitedOpenView() {
  return { ...OPEN, viewer: { invited: true, founder: false, let_in: true, on_waitlist: false } };
}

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
  routes = {
    get: {
      [`/invitation/${CODE}`]: OPEN,
      '/dashboard': { user: {} },
      [`/invitation/${CODE}/previews`]: { links: {}, notes: {} },
    },
    post: {},
  };
  mockGet.mockReset().mockImplementation((url) => answer(routes.get, url));
  mockPost.mockReset().mockImplementation((url, body) => answer(routes.post, url, body));
  assigned = null;
  delete window.location;
  window.location = {
    set href(v) { assigned = v; },
    get href() { return assigned || `http://localhost/invitation/${CODE}`; },
    assign(v) { assigned = v; },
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
  return (
    <div data-testid="where" data-state={JSON.stringify(loc.state || null)}>
      {loc.pathname}{loc.search}
    </div>
  );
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

test('signed out: the opening, the part for her, and the private part covered', async () => {
  await renderPage();
  expect(mockGet).toHaveBeenCalledWith(`/invitation/${CODE}`);
  // The preview cards come from the server, for this letter only.
  expect(mockGet).toHaveBeenCalledWith(`/invitation/${CODE}/previews`);
  expect(screen.getByRole('heading', { name: 'A letter from Peter' })).toBeInTheDocument();
  expect(document.title).toBe('A letter from Peter · Loore');
  expect(screen.getByText('Dear Mara, I am Peter. Loore keeps what you say.')).toBeInTheDocument();
  expect(screen.getByText(/You wrote about \*\*doubt\*\* in public/)).toBeInTheDocument();
  // The cover: the same blurred stand-in for every invitation, under a
  // panel that explains it as privacy (Peter, 2026-12-04).
  expect(screen.getByTestId('letter-cover')).toBeInTheDocument();
  expect(screen.getByText(coverLine('mara'))).toBeInTheDocument();
  expect(coverLine('mara')).toBe(
    'The rest of this letter is private for @mara.');
  expect(screen.getByRole('button', { name: 'Sign in with X to read the rest' })).toBeInTheDocument();
  // Peter, 2026-12-04: no Not for me before the sign-in (anyone at the
  // link could decline the invitation for the person it is for).
  expect(screen.queryByRole('button', { name: 'Not for me' })).toBeNull();
  // Whom it is for, and the waiting list, are said only to someone else
  // signed in (below), never to everyone at the link.
  expect(document.body.textContent).not.toMatch(/Not you\?|No card|waiting list/);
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
  expect(one).not.toContain('mara');
  expect(screen.getByTestId('letter-cover').getAttribute('aria-hidden')).toBe('true');
  // Its words are drawn by CSS: none in the page's text.
  expect(screen.getByTestId('letter-cover').textContent).toBe('');
});

test('Sign in with X keeps the code and comes back to the letter', async () => {
  await renderPage();
  fireEvent.click(screen.getByRole('button', { name: 'Sign in with X to read the rest' }));
  expect(pendingCohortCode()).toBe(CODE);
  expect(assigned).toMatch(new RegExp(
    `/auth/login\\?next=%2Finvitation%2F${CODE}&cohort=${CODE}$`));
});

test('the quotes after a line ending with a colon are a row of cards', async () => {
  routes.get[`/invitation/${CODE}`] = {
    ...OPEN,
    opening: 'I am Peter.\n\nWhat people say:\n\n- "It knows me." (Ana, coach)\n- "Seen." ([Someone](https://x.com/someone/status/1))',
  };
  await renderPage();
  const row = screen.getByRole('list', { name: 'What people say about Loore' });
  const cards = within(row).getAllByRole('listitem');
  expect(cards).toHaveLength(2);
  expect(within(cards[0]).getByText('"It knows me."')).toBeInTheDocument();
  expect(within(cards[0]).getByText('Ana, coach')).toBeInTheDocument();
  // The name goes to the markdown renderer as written (a link there; the
  // renderer is a stand-in in these tests).
  expect(within(cards[1]).getByText('[Someone](https://x.com/someone/status/1)')).toBeInTheDocument();
  expect(screen.getByText(/I am Peter\. What people say:$/)).toBeInTheDocument();
  expect(row).toHaveAttribute('tabindex', '0');
});

test('without a private part: no cover, and Sign in with X to continue', async () => {
  routes.get[`/invitation/${CODE}`] = { ...OPEN, has_private: false };
  await renderPage();
  expect(screen.queryByTestId('letter-cover')).toBeNull();
  expect(screen.getByRole('button', { name: 'Sign in with X to continue' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Not for me' })).toBeNull();
});

// ── The reading place, kept through Sign in with X (Peter, 2026-12-04) ──

// jsdom lays nothing out: the end of the part anyone reads (the wrapper of
// letter-public) and the panel get the boxes given here, in px from the
// top of the window, the page scrolled by `scrolled`.
function layOut({ end, panel, scrolled = 0 }) {
  const box = (top, bottom) => ({
    top, bottom, left: 0, right: 600, width: 600, height: bottom - top, x: 0, y: top,
  });
  window.pageYOffset = scrolled;
  return jest.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function rect() {
    if (this.querySelector && this.querySelector(':scope > [data-testid="letter-public"]')) {
      return box(end - 900, end);
    }
    if (this.classList && this.classList.contains('loore-cover-panel')) return box(panel, panel + 180);
    return box(0, 0);
  });
}

test('Sign in with X keeps where the reader is, from the end of the part read', async () => {
  await renderPage();
  const spy = layOut({ end: 240, panel: 420 });
  fireEvent.click(screen.getByRole('button', { name: 'Sign in with X to read the rest' }));
  spy.mockRestore();
  expect(readingPlace(CODE)).toEqual({ boundary: 240, panel: 420 });
  // Kept for this invitation only.
  expect(readingPlace('another-code')).toBeNull();
});

describe('back from Sign in with X', () => {
  let scrolls;
  const realScrollTo = window.scrollTo;
  beforeEach(() => {
    scrolls = [];
    window.scrollTo = jest.fn((x, y) => { scrolls.push(y); });
    window.localStorage.setItem('loore:cohortInvitation', JSON.stringify({ code: CODE, at: Date.now() }));
    mockUser = { id: 5, username: 'mara', approved: true, terms_up_to_date: true };
    routes.get[`/invitation/${CODE}`] = invitedOpenView();
    routes.post['/cohort/claim'] = { invitation: MINE };
  });
  afterEach(() => {
    window.scrollTo = realScrollTo;
    window.pageYOffset = 0;
    jest.restoreAllMocks();
  });

  test('the end of the part read is where it was on the screen, and the place is forgotten', async () => {
    rememberReadingPlace(CODE, { boundary: 240, panel: 420 });
    // The end of the part read lies 1400 px down the page.
    layOut({ end: 1400 });
    await renderPage();
    // Scrolled so that it is 240 px from the top of the window again; the
    // rest of the letter starts right under it, where the cover was.
    expect(scrolls.length).toBeGreaterThan(0);
    expect(scrolls.every((y) => y === 1400 - 240)).toBe(true);
    expect(screen.getByText(PRIVATE)).toBeInTheDocument();
    expect(readingPlace(CODE)).toBeNull();
    expect(document.querySelector('main').style.visibility).toBe('');
  });

  test('scrolled past that end, the rest starts where the panel was', async () => {
    rememberReadingPlace(CODE, { boundary: -150, panel: 90 });
    layOut({ end: 1400 });
    await renderPage();
    expect(scrolls[scrolls.length - 1]).toBe(1400 - 90);
  });

  test('a place kept for another invitation is not used', async () => {
    rememberReadingPlace('another-code', { boundary: 240, panel: 420 });
    layOut({ end: 1400 });
    await renderPage();
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(readingPlace('another-code')).toEqual({ boundary: 240, panel: 420 });
  });

  test('a place kept too long ago is not used', async () => {
    rememberReadingPlace(CODE, { boundary: 240, panel: 420 }, Date.now() - 31 * 60 * 1000);
    layOut({ end: 1400 });
    await renderPage();
    expect(window.scrollTo).not.toHaveBeenCalled();
  });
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

const invitedOpen = invitedOpenView();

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
  // No heading over the reflection's cards; its line is under them.
  expect(screen.queryByRole('heading', { name: 'Reflect in private' })).toBeNull();
  const reflectLine = screen.getByText(
    'Loore has a question prepared for you. No other user can read this conversation.');
  expect(document.querySelector('.loore-choice-row')
    .compareDocumentPosition(reflectLine) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // One row of three cards (Peter, 2026-12-04): Not for me beside the
  // reflection, not on a row of its own. No interview, no group.
  const rows = document.querySelectorAll('.loore-choice-row');
  expect(rows).toHaveLength(1);
  expect(within(rows[0]).getAllByRole('button').map((b) => b.textContent)).toEqual([
    'Reflect by voice', 'Reflect in text', 'Not for me',
  ]);
  expect(screen.getByRole('button', { name: 'Not for me' })).toHaveClass('loore-choice-quiet');
  expect(document.body.textContent).not.toMatch(/Interview|interview/);
  expect(screen.queryByTestId('letter-cover')).toBeNull();
  // The user is read again: the server now names the cohort.
  expect(mockSetUser).toHaveBeenCalled();
});

// ── The terms (the first-visit stories, 2026-12-14) ─────────────────────

test('signed out: under Sign in with X, Loore\'s Terms and Privacy, in a new tab', async () => {
  await renderPage();
  const line = screen.getByTestId('letter-terms-links');
  expect(line).toHaveTextContent(/^Loore's Terms and Privacy$/);
  const terms = within(line).getByRole('link', { name: /^Terms/ });
  const privacy = within(line).getByRole('link', { name: /^Privacy/ });
  expect(terms).toHaveAttribute('href', '/terms');
  expect(privacy).toHaveAttribute('href', '/privacy');
  for (const link of [terms, privacy]) {
    expect(link).toHaveAttribute('target', '_blank');
    expect(link.getAttribute('rel')).toContain('noopener');
  }
  // Under the button, in the panel over the covered part.
  const button = screen.getByRole('button', { name: 'Sign in with X to read the rest' });
  expect(button.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByTestId('letter-cover').parentElement).toContainElement(line);
});

test('terms not accepted yet: no dialog on the letter; back from X the rest opens at once', async () => {
  window.localStorage.setItem('loore:cohortInvitation', JSON.stringify({ code: CODE, at: Date.now() }));
  mockUser = { id: 5, username: 'mara', approved: true, terms_up_to_date: false };
  routes.get[`/invitation/${CODE}`] = invitedOpen;
  routes.post['/cohort/claim'] = { invitation: MINE };
  await renderPage();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(mockPost).toHaveBeenCalledWith('/cohort/claim', { code: CODE });
  expect(mockPost.mock.calls.map(([url]) => url)).not.toContain('/terms/accept');
  expect(screen.getByText(PRIVATE)).toBeInTheDocument();
});

test('terms not accepted yet, signed in without the kept code: Read the rest is not held back', async () => {
  mockUser = { id: 5, username: 'mara', approved: true, terms_up_to_date: false };
  routes.get[`/invitation/${CODE}`] = invitedOpen;
  routes.post['/cohort/claim'] = { invitation: MINE };
  await renderPage();
  const read = screen.getByRole('button', { name: 'Read the rest' });
  expect(read).not.toBeDisabled();
  await act(async () => { fireEvent.click(read); });
  expect(mockPost).toHaveBeenCalledWith('/cohort/claim', { code: CODE });
  expect(screen.queryByRole('dialog')).toBeNull();
});

const AGREE_LINE = "By starting your reflection you agree to Loore's Terms and Privacy.";

function acceptedWithTermsDue() {
  mockUser = {
    id: 5, username: 'mara', approved: true, terms_up_to_date: false, voice_mode_enabled: true,
  };
  routes.get[`/invitation/${CODE}`] = {
    cohort: OPEN.cohort, founder: 'Peter', state: 'claimed',
    viewer: { invited: true, founder: false, let_in: true, on_waitlist: false },
  };
  routes.get['/cohort/me'] = { invitation: MINE, owner_of: [] };
  routes.post['/cohort/reflection/start'] = {
    created: true, reflection_node_id: 223, opening_node_id: 224,
    open: { text: '/node/224?awaitLlm=224', voice: '/voice?resume=224' },
  };
}

test('terms due: the line under the cards links them; terms up to date: no line', async () => {
  acceptedWithTermsDue();
  let view;
  await act(async () => {
    view = render(
      <MemoryRouter initialEntries={[`/invitation/${CODE}`]}>
        <Routes>
          <Route path="/invitation/:code" element={<InvitationPage />} />
          <Route path="*" element={<Where />} />
        </Routes>
      </MemoryRouter>,
    );
  });
  const line = screen.getByTestId('reflection-terms-line');
  expect(line).toHaveTextContent(AGREE_LINE);
  expect(within(line).getByRole('link', { name: /^Terms/ })).toHaveAttribute('href', '/terms');
  expect(within(line).getByRole('link', { name: /^Privacy/ })).toHaveAttribute('href', '/privacy');
  // Under the cards.
  expect(document.querySelector('.loore-choice-row')
    .compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  view.unmount();
  accepted();
  await renderPage();
  expect(screen.getByRole('button', { name: 'Reflect in text' })).toBeInTheDocument();
  expect(screen.queryByTestId('reflection-terms-line')).toBeNull();
  expect(screen.queryByText(AGREE_LINE)).toBeNull();
});

test('terms due: a card agrees to the terms first, then starts the reflection', async () => {
  acceptedWithTermsDue();
  routes.post['/terms/accept'] = { message: 'Terms accepted' };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Reflect in text' }));
  });
  const urls = mockPost.mock.calls.map(([url]) => url);
  expect(urls).toEqual(['/terms/accept', '/cohort/reflection/start']);
  // As the acceptance dialog sends it: the version of the Terms (#440).
  expect(mockPost.mock.calls[0]).toEqual(['/terms/accept', { version: legalTerms.version }]);
  // The app's user says the terms are accepted before the page opens.
  const update = mockSetUser.mock.calls.map(([arg]) => arg).find((a) => typeof a === 'function');
  expect(update({ id: 5, terms_up_to_date: false })).toEqual({ id: 5, terms_up_to_date: true });
  expect(screen.getByTestId('where')).toHaveTextContent('/node/224?awaitLlm=224');
});

test('terms due: Continue agrees to the terms, then opens the thread where it is', async () => {
  acceptedWithTermsDue();
  routes.get['/cohort/me'].invitation = {
    ...MINE,
    reflection: {
      node_id: 40, tip_node_id: 44, tip_is_ai: true, tip_status: 'completed',
      open: { text: '/node/44', voice: '/voice?parent=44' },
    },
  };
  routes.post['/terms/accept'] = { message: 'Terms accepted' };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Continue by voice' }));
  });
  expect(mockPost.mock.calls.map(([url]) => url)).toEqual(['/terms/accept']);
  expect(mockSetUser).toHaveBeenCalled();
  expect(screen.getByTestId('where')).toHaveTextContent('/voice?parent=44');
});

test('terms due: when agreeing fails, the dialog\'s sentence shows and nothing starts', async () => {
  acceptedWithTermsDue();
  routes.post['/terms/accept'] = { response: { status: 500, data: {} } };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Reflect by voice' }));
  });
  expect(screen.getByRole('alert')).toHaveTextContent('Error accepting terms. Please try again.');
  expect(mockPost).not.toHaveBeenCalledWith('/cohort/reflection/start', expect.anything());
  expect(mockSetUser).not.toHaveBeenCalledWith(expect.any(Function));
  expect(screen.queryByTestId('where')).toBeNull();
  // The cards can be pressed again.
  expect(screen.getByRole('button', { name: 'Reflect in text' })).not.toBeDisabled();
});

test('terms due: Not for me agrees to nothing', async () => {
  acceptedWithTermsDue();
  routes.post[`/invitation/${CODE}/decline`] = { state: 'declined', delete_at_once: false };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Not for me' }));
  });
  expect(mockPost).toHaveBeenCalledWith(`/invitation/${CODE}/decline`);
  expect(mockPost).not.toHaveBeenCalledWith('/terms/accept');
  expect(mockPost.mock.calls.map(([url]) => url)).not.toContain('/terms/accept');
});

test('terms up to date: a card starts the reflection without agreeing again', async () => {
  accepted();
  routes.post['/cohort/reflection/start'] = {
    created: true, reflection_node_id: 223, opening_node_id: 224,
    open: { text: '/node/224?awaitLlm=224', voice: '/voice?resume=224' },
  };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Reflect in text' }));
  });
  expect(mockPost.mock.calls.map(([url]) => url)).toEqual(['/cohort/reflection/start']);
});

test('signed in already, without the kept code: Read the rest accepts it', async () => {
  mockUser = { id: 5, username: 'mara', approved: true, terms_up_to_date: true };
  routes.get[`/invitation/${CODE}`] = invitedOpen;
  routes.post['/cohort/claim'] = { invitation: MINE };
  await renderPage();
  expect(mockPost).not.toHaveBeenCalled();
  expect(screen.getByText('The rest of this letter is private for you.')).toBeInTheDocument();
  // Only "Read the rest" in the panel (Peter, 2026-12-07): Not for me
  // comes with the choices under the whole letter.
  expect(screen.queryByRole('button', { name: 'Not for me' })).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Read the rest' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/claim', { code: CODE });
  expect(screen.getByText(PRIVATE)).toBeInTheDocument();
});

test('accepted already: the whole letter and the reflection; Reflect in text opens it', async () => {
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
  // The letter's cards are read again with the private part: its cards
  // come only to the account that accepted it.
  expect(mockGet.mock.calls.filter(([url]) => url === `/invitation/${CODE}/previews`))
    .toHaveLength(2);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Reflect in text' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/reflection/start', { mode: 'text' });
  expect(screen.getByTestId('where')).toHaveTextContent('/node/224?awaitLlm=224');
});

const accepted = (cohort = MINE.cohort) => {
  mockUser = { id: 5, username: 'mara', approved: true, terms_up_to_date: true, voice_mode_enabled: true };
  routes.get[`/invitation/${CODE}`] = {
    cohort: OPEN.cohort, founder: 'Peter', state: 'claimed',
    viewer: { invited: true, founder: false, let_in: true, on_waitlist: false },
  };
  routes.get['/cohort/me'] = { invitation: { ...MINE, cohort }, owner_of: [] };
};

test('the reflection begun: Continue opens it where it is, without a new request', async () => {
  accepted();
  routes.get['/cohort/me'].invitation.reflection = {
    node_id: 40, tip_node_id: 44, tip_is_ai: true, tip_status: 'completed',
    open: { text: '/node/44', voice: '/voice?parent=44' },
  };
  await renderPage();
  expect(screen.getByText('Your private reflection. No other user can read it.')).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Continue by voice' }));
  });
  expect(mockPost).not.toHaveBeenCalledWith('/cohort/reflection/start', expect.anything());
  expect(screen.getByTestId('where')).toHaveTextContent('/voice?parent=44');
});

// After the free days ended without a subscription: the thread is open
// for reading only (the thread page says "Your free days have ended"
// where the reply form was), and the card says so.
const endedUser = (extra = {}) => ({
  id: 5, username: 'mara', approved: true, terms_up_to_date: true, voice_mode_enabled: true,
  payments_enabled: true, subscription: { state: 'none', ai_replies: false },
  free_period: { state: 'ended', days: 14, started_at: '2026-11-20T10:00:00Z', ends_at: '2026-12-04T10:00:00Z' },
  ...extra,
});

test('free days ended: Read your reflection opens the thread; no Continue, no Voice', async () => {
  accepted();
  mockUser = endedUser();
  routes.get['/cohort/me'].invitation.reflection = {
    node_id: 40, tip_node_id: 44, tip_is_ai: true, tip_status: 'completed',
    open: { text: '/node/44', voice: '/voice?parent=44' },
  };
  await renderPage();
  const row = document.querySelector('.loore-choice-row');
  expect(within(row).getAllByRole('button').map((b) => b.textContent)).toEqual([
    'Read your reflection', 'Not for me',
  ]);
  expect(screen.queryByRole('button', { name: /Continue/ })).toBeNull();
  expect(screen.getByText(
    'Your private reflection, open for reading. No other user can read it.')).toBeInTheDocument();
  expect(screen.queryByText('Your private reflection. No other user can read it.')).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Read your reflection' }));
  });
  expect(mockPost).not.toHaveBeenCalled();
  expect(screen.getByTestId('where')).toHaveTextContent('/node/44');
});

test('free days ended, terms out of date: reading agrees to nothing and shows no terms line', async () => {
  accepted();
  mockUser = endedUser({ terms_up_to_date: false });
  routes.get['/cohort/me'].invitation.reflection = {
    node_id: 40, tip_node_id: 44, tip_is_ai: true, tip_status: 'completed',
    open: { text: '/node/44', voice: '/voice?parent=44' },
  };
  await renderPage();
  expect(screen.queryByTestId('reflection-terms-line')).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Read your reflection' }));
  });
  expect(mockPost).not.toHaveBeenCalled();
});

test('free days ended, the reflection never begun: no cards, the ended notice with Subscribe, and Not for me', async () => {
  accepted();
  mockUser = endedUser({ terms_up_to_date: false });
  routes.post[`/invitation/${CODE}/decline`] = { state: 'declined', delete_at_once: true };
  await renderPage();
  // No way to start a reflection the server would refuse.
  expect(screen.queryByRole('button', { name: /^Reflect/ })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Read your reflection' })).toBeNull();
  expect(screen.queryByText(/Loore has a question/)).toBeNull();
  expect(screen.queryByTestId('reflection-terms-line')).toBeNull();
  // The thread page's own notice and its way to subscribe.
  const notice = screen.getByTestId('first-reflection-ended');
  expect(notice).toHaveTextContent(
    'Your free days have ended. Loore opens again as soon as a subscription starts.');
  const subscribe = within(notice).getByRole('link', { name: 'Subscribe' });
  expect(subscribe).toHaveAttribute('href', '/');
  // Not for me still declines, and then offers to delete what was prepared.
  const row = document.querySelector('.loore-choice-row');
  expect(within(row).getAllByRole('button').map((b) => b.textContent)).toEqual(['Not for me']);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Not for me' }));
  });
  expect(mockPost.mock.calls.map(([url]) => url)).toEqual([`/invitation/${CODE}/decline`]);
  expect(screen.getByText(INVITATION_TEXT.declined)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: INVITATION_TEXT.deleteButton })).toBeInTheDocument();
});

test('free days ended, the reflection never begun: Subscribe leads to the subscribe page\'s address', async () => {
  accepted();
  mockUser = endedUser();
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('link', { name: 'Subscribe' }));
  });
  expect(screen.getByTestId('where')).toHaveTextContent(/^\/$/);
});

test('subscribed since the free days ended: Continue as before', async () => {
  accepted();
  mockUser = endedUser({ subscription: { state: 'active', ai_replies: true } });
  routes.get['/cohort/me'].invitation.reflection = {
    node_id: 40, tip_node_id: 44, tip_is_ai: true, tip_status: 'completed',
    open: { text: '/node/44', voice: '/voice?parent=44' },
  };
  await renderPage();
  expect(screen.getByRole('button', { name: 'Continue in text' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Read your reflection' })).toBeNull();
});

test('a failed opening says so and asks for it again', async () => {
  accepted();
  routes.get['/cohort/me'].invitation.reflection = {
    node_id: 40, tip_node_id: 41, tip_is_ai: true, tip_status: 'failed',
    tip_is_opening: true, tip_error: 'The provider did not answer.',
    open: { text: '/node/41', voice: '/voice?parent=41' },
  };
  routes.post['/cohort/reflection/start'] = {
    created: false, reflection_node_id: 40, opening_node_id: 45,
    open: { text: '/node/45?awaitLlm=45', voice: '/voice?resume=45' },
  };
  await renderPage();
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Loore could not write its first message. The provider did not answer.');
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Try again in text' }));
  });
  expect(mockPost).toHaveBeenCalledWith('/cohort/reflection/start', { mode: 'text' });
  expect(screen.getByTestId('where')).toHaveTextContent('/node/45?awaitLlm=45');
});

test('a refused start shows the server\'s sentence under the cards', async () => {
  accepted();
  routes.post['/cohort/reflection/start'] = {
    response: { status: 403, data: { error: "Your account is set to No AI, so Loore can't hold this conversation.", code: 'ai_usage_none' } },
  };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Reflect in text' }));
  });
  expect(screen.getByRole('alert')).toHaveTextContent("Your account is set to No AI, so Loore can't hold this conversation.");
});

// ── Not for me, and the other states ────────────────────────────────────

test('Not for me declines, asks nothing more, and forgets a kept code', async () => {
  accepted();
  window.localStorage.setItem('loore:cohortInvitation', JSON.stringify({ code: CODE, at: Date.now() }));
  // An account with something of her own: the account's own deletion.
  routes.post[`/invitation/${CODE}/decline`] = { state: 'declined', delete_at_once: false };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Not for me' }));
  });
  expect(mockPost).toHaveBeenCalledWith(`/invitation/${CODE}/decline`);
  expect(screen.getByText(INVITATION_TEXT.declined)).toBeInTheDocument();
  expect(pendingCohortCode()).toBeNull();
  // Under it: the way to delete the account Loore prepared, through the
  // account's own deletion, asked once before it goes.
  expect(screen.getByText(INVITATION_TEXT.deleteLine)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: INVITATION_TEXT.deleteButton }));
  expect(screen.getByText(deleteBody(30))).toBeInTheDocument();
  expect(mockPost).not.toHaveBeenCalledWith('/account/delete', expect.anything());
  // An account with an email address confirms from a mailed link.
  routes.post['/account/delete'] = { status: 'confirm_email' };
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: INVITATION_TEXT.deleteConfirm }));
  });
  expect(mockPost).toHaveBeenCalledWith('/account/delete', { confirm: 'mara' });
  expect(mockPost).not.toHaveBeenCalledWith(`/invitation/${CODE}/delete-account`, expect.anything());
  expect(screen.getByText(INVITATION_TEXT.deleteLinkSent)).toBeInTheDocument();
});

// ── Deleting at once (Peter, 2026-12-08) ────────────────────────────────

const AT_ONCE_URL = `/invitation/${CODE}/delete-account`;

async function pressDelete() {
  fireEvent.click(screen.getByRole('button', { name: INVITATION_TEXT.deleteButton }));
}

test('right after Not for me, an account holding nothing of her own is deleted at once, after the warning', async () => {
  accepted();
  routes.post[`/invitation/${CODE}/decline`] = { state: 'declined', delete_at_once: true };
  routes.post[AT_ONCE_URL] = { status: 'deleting' };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Not for me' }));
  });
  await pressDelete();
  // The second press's warning: now, for good, cannot be undone.
  const dialog = screen.getByRole('dialog');
  expect(within(dialog).getByText(INVITATION_TEXT.deleteAtOnceBody)).toBeInTheDocument();
  expect(INVITATION_TEXT.deleteAtOnceBody).toMatch(/This cannot be undone\./);
  expect(within(dialog).queryByText(deleteBody(30))).toBeNull();
  expect(mockPost).not.toHaveBeenCalledWith(AT_ONCE_URL, expect.anything());
  await act(async () => {
    fireEvent.click(within(dialog).getByRole('button', { name: INVITATION_TEXT.deleteAtOnceConfirm }));
  });
  expect(mockPost).toHaveBeenCalledWith(AT_ONCE_URL, { confirm: 'mara' });
  expect(mockPost).not.toHaveBeenCalledWith('/account/delete', expect.anything());
  expect(assigned).toBe('/account-deleted?now=1');
});

test('a declined invitation opened again: the viewer says whether the button deletes at once', async () => {
  accepted();
  routes.get[`/invitation/${CODE}`] = {
    cohort: OPEN.cohort, founder: 'Peter', state: 'declined',
    viewer: { invited: true, founder: false, let_in: true, on_waitlist: false, delete_at_once: true },
  };
  routes.post[AT_ONCE_URL] = { status: 'deleting' };
  await renderPage();
  expect(screen.getByText(INVITATION_TEXT.declined)).toBeInTheDocument();
  await pressDelete();
  expect(screen.getByText(INVITATION_TEXT.deleteAtOnceBody)).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: INVITATION_TEXT.deleteAtOnceConfirm }));
  });
  expect(mockPost).toHaveBeenCalledWith(AT_ONCE_URL, { confirm: 'mara' });
  expect(assigned).toBe('/account-deleted?now=1');
});

test('a declined invitation of an account with something of her own: the deletion with its days', async () => {
  accepted();
  routes.get[`/invitation/${CODE}`] = {
    cohort: OPEN.cohort, founder: 'Peter', state: 'declined',
    viewer: { invited: true, founder: false, let_in: true, on_waitlist: false, delete_at_once: false },
  };
  routes.post['/account/delete'] = { status: 'scheduled', delete_on: '2027-01-07T12:00:00Z' };
  await renderPage();
  await pressDelete();
  expect(screen.getByText(deleteBody(30))).toBeInTheDocument();
  expect(screen.queryByText(INVITATION_TEXT.deleteAtOnceBody)).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: INVITATION_TEXT.deleteConfirm }));
  });
  expect(mockPost).toHaveBeenCalledWith('/account/delete', { confirm: 'mara' });
  expect(mockPost).not.toHaveBeenCalledWith(AT_ONCE_URL, expect.anything());
  expect(assigned).toBe(`/account-deleted?on=${encodeURIComponent('2027-01-07T12:00:00Z')}`);
});

test('when the server no longer deletes at once, nothing is deleted and the next press is the deletion with its days', async () => {
  accepted();
  routes.post[`/invitation/${CODE}/decline`] = { state: 'declined', delete_at_once: true };
  routes.post[AT_ONCE_URL] = {
    response: { status: 409, data: { error: 'This account holds something of your own, so it is deleted with days to undo it.', code: 'cohort_delete_not_at_once' } },
  };
  routes.post['/account/delete'] = { status: 'confirm_email' };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Not for me' }));
  });
  await pressDelete();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: INVITATION_TEXT.deleteAtOnceConfirm }));
  });
  expect(mockPost).toHaveBeenCalledWith(AT_ONCE_URL, { confirm: 'mara' });
  expect(assigned).toBeNull();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByRole('status')).toHaveTextContent(deleteNotAtOnce(30));
  expect(screen.queryByRole('alert')).toBeNull();
  expect(mockPost).not.toHaveBeenCalledWith('/account/delete', expect.anything());
  // The next press: the dialog with the days, then the account's own
  // deletion.
  await pressDelete();
  expect(screen.getByText(deleteBody(30))).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: INVITATION_TEXT.deleteConfirm }));
  });
  expect(mockPost).toHaveBeenCalledWith('/account/delete', { confirm: 'mara' });
  expect(screen.getByText(INVITATION_TEXT.deleteLinkSent)).toBeInTheDocument();
});

test('a refused deletion at once says why and deletes nothing', async () => {
  accepted();
  routes.post[`/invitation/${CODE}/decline`] = { state: 'declined', delete_at_once: true };
  routes.post[AT_ONCE_URL] = {
    response: { status: 409, data: { error: 'This is the last admin account. Make another account an admin first.', code: 'last_admin' } },
  };
  await renderPage();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Not for me' }));
  });
  await pressDelete();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: INVITATION_TEXT.deleteAtOnceConfirm }));
  });
  expect(screen.getByRole('alert')).toHaveTextContent('This is the last admin account.');
  expect(assigned).toBeNull();
  expect(mockPost).not.toHaveBeenCalledWith('/account/delete', expect.anything());
});

test('a refused decline shows the server\'s sentence', async () => {
  accepted();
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

// The Terms: "If the invitation is closed or declined, ... you can still
// read your letter". Only the letter: none of the open letter's buttons.
test.each([
  ['declined', INVITATION_TEXT.declined],
  ['closed', INVITATION_TEXT.closed],
])('%s after they accepted it: their letter stays under the sentence, to read', async (state, sentence) => {
  accepted();
  routes.get['/cohort/me'] = { invitation: { ...MINE, state }, owner_of: [] };
  routes.get[`/invitation/${CODE}`] = {
    cohort: OPEN.cohort, founder: 'Peter', state,
    viewer: { invited: true, founder: false, let_in: true, on_waitlist: false, delete_at_once: false },
  };
  await renderPage();
  const line = screen.getByText(sentence);
  const letter = screen.getByTestId('letter-to-read');
  expect(line.compareDocumentPosition(letter) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(letter).getByRole('heading', { name: 'A letter from Peter' })).toBeInTheDocument();
  expect(within(letter).getByText(OPEN.opening)).toBeInTheDocument();
  expect(within(letter).getByText(OPEN.letter)).toBeInTheDocument();
  expect(within(letter).getByText(PRIVATE)).toBeInTheDocument();
  expect(within(letter).queryByRole('button', { name: /reflect|continue|not for me|voice|text/i })).toBeNull();
  expect(screen.queryByText(INVITATION_TEXT.notForMe)).toBeNull();
  // The deletion of a declined one stays where it was, above the letter.
  const removal = screen.queryByRole('button', { name: INVITATION_TEXT.deleteButton });
  if (state === 'closed') expect(removal).toBeNull();
  else expect(removal.compareDocumentPosition(letter) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test('Not for me on a letter they accepted: the letter stays under the sentence at once', async () => {
  accepted();
  routes.post[`/invitation/${CODE}/decline`] = { state: 'declined', delete_at_once: false };
  await renderPage();
  const scrollTo = jest.spyOn(window, 'scrollTo').mockImplementation(() => {});
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: INVITATION_TEXT.notForMe })); });
  expect(screen.getByText(INVITATION_TEXT.declined)).toBeInTheDocument();
  expect(within(screen.getByTestId('letter-to-read')).getByText(PRIVATE)).toBeInTheDocument();
  // The button stood at the letter's end; the sentence is above the letter.
  expect(scrollTo).toHaveBeenCalledWith(0, 0);
  scrollTo.mockRestore();
});

test.each(['declined', 'closed'])('%s: nobody else is shown the letter, nor asked about one of their own', async (state) => {
  // Someone else, let in, at the link; the server would answer them their
  // own invitation, with another code.
  mockUser = { id: 9, username: 'zed', approved: true, terms_up_to_date: true };
  routes.get['/cohort/me'] = { invitation: { ...MINE, code: 'another' }, owner_of: [] };
  routes.get[`/invitation/${CODE}`] = {
    cohort: OPEN.cohort, founder: 'Peter', state,
    viewer: { invited: false, founder: false, let_in: true, on_waitlist: false },
  };
  await renderPage();
  expect(screen.queryByTestId('letter-to-read')).toBeNull();
  expect(mockGet).not.toHaveBeenCalledWith('/cohort/me');
});

test('accepted, signed out: the way back is Sign in with X, straight back to this letter', async () => {
  routes.get[`/invitation/${CODE}`] = { cohort: OPEN.cohort, founder: 'Peter', state: 'claimed', viewer: null };
  await renderPage();
  expect(screen.getByText('This invitation has been accepted.')).toBeInTheDocument();
  const link = screen.getByRole('link', { name: 'If it is yours, sign in with X to open it.' });
  // To X itself, as the letter's own button goes, not to the sign-in card
  // (whose email way would make a second account).
  expect(link.getAttribute('href')).toMatch(new RegExp(
    `/auth/login\\?next=%2Finvitation%2F${CODE}&cohort=${CODE}$`));
  expect(link.getAttribute('href')).not.toMatch(/^\/login/);
  expect(document.body.textContent).not.toMatch(/cohort/i);
});

test('accepted, the founder: its state is in Admin', async () => {
  mockUser = { id: 1, username: 'peter', approved: true, terms_up_to_date: true };
  routes.get[`/invitation/${CODE}`] = {
    cohort: OPEN.cohort, founder: 'Peter', state: 'claimed',
    viewer: { invited: false, founder: true, let_in: true, on_waitlist: false },
  };
  await renderPage();
  expect(screen.getByRole('link', { name: INVITATION_TEXT.founderAdmin })).toHaveAttribute('href', '/admin/cohorts');
});

test('an unknown code says the link leads nowhere', async () => {
  routes.get[`/invitation/${CODE}`] = { response: { status: 404, data: { error: 'Not found' } } };
  await renderPage();
  expect(screen.getByText(INVITATION_TEXT.notFound)).toBeInTheDocument();
});

// ── Someone else at the link (Peter, 2026-11-30) ────────────────────────

test('signed in as someone else: on the waiting list once, and to the waiting page at once, which says whom the invitation is for', async () => {
  mockUser = { id: 9, username: 'zed', approved: false, terms_up_to_date: true };
  const viewer = { invited: false, founder: false, let_in: false, on_waitlist: false };
  routes.get[`/invitation/${CODE}`] = { ...OPEN, viewer };
  routes.post[`/invitation/${CODE}/waitlist`] = { viewer: { ...viewer, on_waitlist: true } };
  await renderPage();
  expect(mockPost).toHaveBeenCalledTimes(1);
  expect(mockPost).toHaveBeenCalledWith(`/invitation/${CODE}/waitlist`, {});
  expect(mockGet).not.toHaveBeenCalledWith('/cohort/me');
  // Peter, 2026-12-07: they do not stay on the letter; the waiting page
  // shows, over itself, whom the invitation is for.
  const where = screen.getByTestId('where');
  expect(where).toHaveTextContent('/beta-thank-you');
  expect(JSON.parse(where.getAttribute('data-state'))).toEqual({ invitationFor: 'mara' });
  expect(document.body.textContent).not.toContain(PRIVATE);
});

test('signed in as someone else who is not put on the waiting list: whom it is for and signing out, in the panel', async () => {
  mockUser = { id: 9, username: 'zed', approved: true, terms_up_to_date: true };
  const viewer = { invited: false, founder: false, let_in: true, on_waitlist: false };
  routes.get[`/invitation/${CODE}`] = { ...OPEN, viewer };
  routes.post[`/invitation/${CODE}/waitlist`] = { viewer };
  await renderPage();
  expect(screen.getByTestId('letter-cover')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Sign in with X/ })).toBeNull();
  expect(screen.getByText('This invitation is for @mara.')).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Open the waiting list' })).toBeNull();
  expect(screen.getByText(/If you are @mara, sign out and open this link again\./)).toBeInTheDocument();
  expect(document.body.textContent).not.toContain(PRIVATE);
});

test('the founder sees his letter covered, as everyone does, without the buttons', async () => {
  mockUser = { id: 1, username: 'peter', approved: true, terms_up_to_date: true };
  routes.get[`/invitation/${CODE}`] = {
    ...OPEN, viewer: { invited: false, founder: true, let_in: true, on_waitlist: false },
  };
  await renderPage();
  expect(screen.getByTestId('letter-cover')).toBeInTheDocument();
  expect(screen.getByText(/You sent this invitation\. @mara reads/)).toBeInTheDocument();
  expect(screen.getByText(/chooses a private reflection, or Not for me/)).toBeInTheDocument();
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

// ── The reading record (letterTracking.js) ──────────────────────────────

describe('the reading record', () => {
  let sent;
  beforeEach(() => {
    sent = [];
    setLetterTransport((url, body, final) => sent.push({ url, final, events: JSON.parse(body).events }));
  });
  afterEach(() => setLetterTransport(null));
  const events = () => sent.flatMap((s) => s.events);

  test('a visit and the card pressed at the end go out as the page is left', async () => {
    accepted();
    routes.get['/cohort/me'].invitation.reflection = {
      node_id: 40, tip_node_id: 44, tip_is_ai: true, tip_status: 'completed',
      open: { text: '/node/44', voice: '/voice?parent=44' },
    };
    await renderPage();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Continue by voice' }));
    });
    expect(screen.getByTestId('where')).toHaveTextContent('/voice?parent=44');
    expect(sent[0].url).toBe(`/api/invitation/${CODE}/events`);
    expect(sent.every((s) => s.final)).toBe(true);
    // One word for the device, no site (none in the test), nothing else.
    expect(events().find((e) => e.kind === 'visit').detail).toEqual({ device: 'computer', from: null });
    expect(events().find((e) => e.kind === 'choice').detail).toEqual({ button: 'voice', verb: 'continue' });
    expect(JSON.stringify(sent)).not.toContain(PRIVATE);
    expect(JSON.stringify(sent)).not.toContain('doubt');
  });

  test('the founder\'s own reading sends nothing', async () => {
    mockUser = { id: 1, username: 'peter', approved: true, terms_up_to_date: true };
    routes.get[`/invitation/${CODE}`] = {
      ...OPEN, viewer: { invited: false, founder: true, let_in: true, on_waitlist: false },
    };
    await renderPage();
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(sent).toEqual([]);
  });

  test('a failing transport leaves the letter as it is', async () => {
    setLetterTransport(() => { throw new Error('offline'); });
    accepted();
    routes.post['/cohort/reflection/start'] = {
      created: true, reflection_node_id: 223, opening_node_id: 224,
      open: { text: '/node/224?awaitLlm=224', voice: '/voice?resume=224' },
    };
    await renderPage();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Reflect in text' }));
    });
    expect(screen.getByTestId('where')).toHaveTextContent('/node/224?awaitLlm=224');
  });
});
