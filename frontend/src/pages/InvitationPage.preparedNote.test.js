// The letter page's own note on "read public posts" (A.218): rendered
// through the real markdown (react-markdown and the letter's plugins), so
// the note is found where the opening's text has the words, with the
// same mechanism and look as the notes the text writes itself (the
// "Reflection" note here), and is absent where the words are not there.
// The texts are invented.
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
import { markLetterShown } from '../utils/cohort';

const CODE = 'Tm90ZV90ZXN0X2NvZGVfZm9yX3Rlc3Rz';
const REFLECTION_CARD = { kind: 'note', text: 'Thinking aloud, with an AI that remembers.' };
const WITH_WORDS = 'Dear @mara,\n\n[Reflection](#note-reflection) helps you think. '
  + 'Loore read public posts to find people who might be interested. That is how I found you.';
const WITHOUT_WORDS = 'Dear @mara,\n\n[Reflection](#note-reflection) helps you think. '
  + 'A friend told me about you.';

let opening;
let sent;

function letter() {
  return {
    cohort: { name: 'Winter letters' },
    founder: 'Peter',
    state: 'open',
    opening,
    letter: 'You wrote about gardens in public.',
    has_private: true,
    for: 'mara',
    viewer: null,
  };
}

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  // A second visit: the letter is there in full at once.
  markLetterShown(CODE, 'public');
  opening = WITH_WORDS;
  mockGet.mockReset().mockImplementation((url) => {
    if (url === `/invitation/${CODE}`) return Promise.resolve({ data: letter() });
    if (url === `/invitation/${CODE}/previews`) {
      return Promise.resolve({ data: { links: {}, notes: { reflection: REFLECTION_CARD } } });
    }
    return Promise.reject(new Error(`unexpected ${url}`));
  });
  mockPost.mockReset().mockResolvedValue({ data: {} });
  sent = [];
  setLetterTransport((url, body) => sent.push(...JSON.parse(body).events));
});
afterEach(() => setLetterTransport(null));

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

test('the words "read public posts" in the opening carry the note, as "Reflection" does', async () => {
  await renderPage();
  const note = noteOf(PREPARED_NOTE);
  const reflection = noteOf('reflection');
  expect(note).not.toBeNull();
  expect(note).toHaveTextContent(/^read public posts$/);
  // The same element and look as the text's own note.
  expect(note.tagName).toBe(reflection.tagName);
  expect(note.className).toBe(reflection.className);
  expect(note).toHaveAttribute('tabindex', '0');
  // The sentence around it is unchanged.
  expect(note.parentElement).toHaveTextContent(
    'Loore read public posts to find people who might be interested.');
  expect(document.querySelectorAll('.loore-note')).toHaveLength(2);
});

test('a tap opens its card, which describes the words; Escape and a press elsewhere close it', async () => {
  await renderPage();
  const note = noteOf(PREPARED_NOTE);
  expect(screen.queryByRole('tooltip')).toBeNull();
  fireEvent.pointerDown(note);
  fireEvent.click(note, { clientX: 5, clientY: 5 });
  const card = screen.getByRole('tooltip');
  expect(card).toHaveTextContent(PREPARED_NOTE_CARD.text);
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
  const note = noteOf(PREPARED_NOTE);
  fireEvent.click(note, { clientX: 5, clientY: 5 });
  // Sent as the page is left.
  act(() => { window.dispatchEvent(new Event('pagehide')); });
  expect(sent.filter((e) => e.kind === 'note_opened').map((e) => e.detail))
    .toEqual([{ note: PREPARED_NOTE }]);
});

test('an opening without the words has no such note; the text\'s own notes stay', async () => {
  opening = WITHOUT_WORDS;
  await renderPage();
  expect(noteOf(PREPARED_NOTE)).toBeNull();
  expect(noteOf('reflection')).not.toBeNull();
  expect(document.querySelectorAll('.loore-note')).toHaveLength(1);
});

test('the words elsewhere in the letter, or inside a link, carry no note', async () => {
  opening = 'Dear @mara,\n\nThey [read public posts](https://example.org/about) once.';
  await renderPage();
  expect(noteOf(PREPARED_NOTE)).toBeNull();
  expect(screen.getByRole('link', { name: 'read public posts' })).toBeInTheDocument();
});

const QUOTES = 'What people say:\n\n- "Useful." (Ana)\n- "Calm." (Ben)';

test('with the testimonials: the note is where the words first stand, before them', async () => {
  opening = `Dear @mara,\n\nLoore read public posts to find people.\n\n${QUOTES}\n\nThey read public posts too.`;
  await renderPage();
  const notes = document.querySelectorAll(`.loore-note[data-note="${PREPARED_NOTE}"]`);
  expect(notes).toHaveLength(1);
  expect(notes[0].parentElement).toHaveTextContent('Loore read public posts to find people.');
  // The testimonials are still their row of cards.
  expect(document.querySelectorAll('.loore-quote-by')).toHaveLength(2);
});

test('with the testimonials: words only after them carry the note there', async () => {
  opening = `Dear @mara,\n\n${QUOTES}\n\nLoore read public posts to find people.`;
  await renderPage();
  const notes = document.querySelectorAll(`.loore-note[data-note="${PREPARED_NOTE}"]`);
  expect(notes).toHaveLength(1);
  expect(notes[0].parentElement).toHaveTextContent('Loore read public posts to find people.');
});
