// The letter page's own line before the part written for the person,
// "This is what Loore wrote to you based on your public tweets:", and the
// note on "public tweets" (A.218). Rendered through the real markdown
// (react-markdown and the letter's plugins), so the note is the same
// element as the notes the letter's text writes itself (the "Reflection"
// note here). The texts are invented.
const mockGet = jest.fn();
const mockPost = jest.fn();
jest.mock('../api', () => ({
  __esModule: true,
  default: {
    get: (...a) => mockGet(...a),
    post: (...a) => mockPost(...a),
  },
}));
jest.mock('../contexts/UserContext', () => ({
  useUser: () => ({ user: null, loading: false, setUser: () => {} }),
}));

import React from 'react';
import { render, screen, act, fireEvent } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import InvitationPage from './InvitationPage';
import { setLetterTransport } from '../components/cohort/letterTracking';
import { PREPARED_NOTE, PREPARED_NOTE_CARD } from '../components/cohort/letterLinks';
import { LETTER_MAX_MS, markLetterShown } from '../utils/cohort';

const CODE = 'Tm90ZV90ZXN0X2NvZGVfZm9yX3Rlc3Rz';
const LINE = 'This is what Loore wrote to you based on your public tweets:';
const REFLECTION_CARD = { kind: 'note', text: 'Thinking aloud, with an AI that remembers.' };
const OPENING = 'Dear @mara,\n\n[Reflection](#note-reflection) helps you think.\n\n'
  + 'What people say:\n\n- "Useful." (Ana)\n- "Calm." (Ben)';
const PERSONAL = 'You wrote about gardens in public.';

let letterText;
let sent;

function invitation() {
  return {
    cohort: { name: 'Winter letters' },
    founder: 'Peter',
    state: 'open',
    opening: OPENING,
    letter: letterText,
    has_private: true,
    for: 'mara',
    viewer: null,
  };
}

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.matchMedia = undefined;
  // A second visit: the letter is there in full at once (the first-visit
  // test clears this).
  markLetterShown(CODE, 'public');
  letterText = PERSONAL;
  mockGet.mockReset().mockImplementation((url) => {
    if (url === `/invitation/${CODE}`) return Promise.resolve({ data: invitation() });
    if (url === `/invitation/${CODE}/previews`) {
      return Promise.resolve({ data: { links: {}, notes: { reflection: REFLECTION_CARD } } });
    }
    return Promise.reject(new Error(`unexpected ${url}`));
  });
  mockPost.mockReset().mockResolvedValue({ data: {} });
  sent = [];
  setLetterTransport((url, body) => sent.push(...JSON.parse(body).events));
});
afterEach(() => {
  setLetterTransport(null);
  jest.useRealTimers();
});

async function renderPage() {
  await act(async () => {
    render(
      <MemoryRouter initialEntries={[`/invitation/${CODE}`]}>
        <Routes>
          <Route path="/invitation/:code" element={<InvitationPage />} />
        </Routes>
      </MemoryRouter>,
    );
  });
}

const noteOf = (name) => document.querySelector(`.loore-note[data-note="${name}"]`);
// The letter's public parts, top to bottom.
const parts = () => Array.from(screen.getByTestId('letter-public').children);

test('the line stands between the testimonials and the part written for the person', async () => {
  await renderPage();
  const all = parts();
  const at = all.findIndex((el) => el.textContent === LINE);
  expect(at).toBeGreaterThan(0);
  expect(all[at - 1]).toHaveAttribute('data-reveal-block');   // the row of testimonials
  expect(all[at + 1]).toHaveTextContent(PERSONAL);
  // It is a part of the letter like the others, in the letter's type.
  expect(all[at].className).toBe(all[at + 1].className);
});

test('"public tweets" in the line carry the note, as "Reflection" does', async () => {
  await renderPage();
  const note = noteOf(PREPARED_NOTE);
  const reflection = noteOf('reflection');
  expect(note).toHaveTextContent(/^public tweets$/);
  expect(note.tagName).toBe(reflection.tagName);
  expect(note.className).toBe(reflection.className);
  expect(note).toHaveAttribute('tabindex', '0');
  expect(document.querySelectorAll('.loore-note')).toHaveLength(2);
});

test('a tap opens its card, which describes the words; Escape and a press elsewhere close it', async () => {
  await renderPage();
  const note = noteOf(PREPARED_NOTE);
  expect(screen.queryByRole('tooltip')).toBeNull();
  fireEvent.pointerDown(note);
  fireEvent.click(note, { clientX: 5, clientY: 5 });
  expect(screen.getByRole('tooltip')).toHaveTextContent(PREPARED_NOTE_CARD.text);
  expect(note).toHaveAccessibleDescription(PREPARED_NOTE_CARD.text);
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(screen.queryByRole('tooltip')).toBeNull();
  expect(note).not.toHaveAttribute('aria-describedby');
  fireEvent.click(note, { clientX: 5, clientY: 5 });
  expect(screen.getByRole('tooltip')).toBeInTheDocument();
  fireEvent.pointerDown(document.body);
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('two notes on the page: one card at a time', async () => {
  await renderPage();
  const reflection = noteOf('reflection');
  const note = noteOf(PREPARED_NOTE);
  fireEvent.pointerDown(reflection);
  fireEvent.click(reflection, { clientX: 5, clientY: 5 });
  expect(screen.getByRole('tooltip')).toHaveTextContent(REFLECTION_CARD.text);
  fireEvent.pointerDown(note);
  fireEvent.click(note, { clientX: 5, clientY: 5 });
  expect(screen.getAllByRole('tooltip')).toHaveLength(1);
  expect(screen.getByRole('tooltip')).toHaveTextContent(PREPARED_NOTE_CARD.text);
  expect(reflection).not.toHaveAttribute('aria-describedby');
});

test('the keyboard reaches it: focus from a key shows the card', async () => {
  await renderPage();
  const note = noteOf(PREPARED_NOTE);
  fireEvent.keyDown(document.body, { key: 'Tab' });
  act(() => { note.focus(); });
  expect(screen.getByRole('tooltip')).toHaveTextContent(PREPARED_NOTE_CARD.text);
  act(() => { note.blur(); });
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('its opening goes to the reading record by its name', async () => {
  await renderPage();
  fireEvent.click(noteOf(PREPARED_NOTE), { clientX: 5, clientY: 5 });
  // Sent as the page is left.
  act(() => { window.dispatchEvent(new Event('pagehide')); });
  expect(sent.filter((e) => e.kind === 'note_opened').map((e) => e.detail))
    .toEqual([{ note: PREPARED_NOTE }]);
});

test('a letter without a part for the person has neither the line nor its note', async () => {
  letterText = '  ';
  await renderPage();
  expect(screen.getByTestId('letter-public')).not.toHaveTextContent(/based on your public tweets/);
  expect(noteOf(PREPARED_NOTE)).toBeNull();
  expect(noteOf('reflection')).not.toBeNull();
});

test('written out the first time: the line comes in its place, after the testimonials and before her part', async () => {
  window.localStorage.clear();
  jest.useFakeTimers();
  await renderPage();
  const pub = screen.getByTestId('letter-public');
  expect(pub).toHaveAttribute('data-revealing', 'true');
  const shown = (el) => Array.from(el.querySelectorAll('.loore-w')).map((w) => w.style.opacity === '1');
  const all = parts();
  const at = all.findIndex((el) => el.textContent === LINE);
  const line = all[at];
  const quotes = all[at - 1];
  const personal = all[at + 1];
  // At the start nothing of the line is shown, and its note opens no card.
  expect(shown(line).some(Boolean)).toBe(false);
  fireEvent.click(noteOf(PREPARED_NOTE), { clientX: 5, clientY: 5 });
  expect(screen.queryByRole('tooltip')).toBeNull();
  // Step until the line's first word shows: the testimonials are in by
  // then, and her part has not begun.
  for (let i = 0; i < 400 && !shown(line)[0]; i += 1) {
    act(() => { jest.advanceTimersByTime(50); });
  }
  expect(shown(line)[0]).toBe(true);
  expect(quotes.style.opacity).toBe('1');
  expect(shown(personal).some(Boolean)).toBe(false);
  act(() => { jest.advanceTimersByTime(LETTER_MAX_MS); });
  expect(pub).toHaveAttribute('data-revealing', 'false');
  expect(noteOf(PREPARED_NOTE)).toHaveTextContent('public tweets');
});
