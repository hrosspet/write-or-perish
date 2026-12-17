// First letters: the letter written out word by word the first time, the
// notes turned into spans, and the profile banner after the first
// reflection.
const mockPost = jest.fn();
jest.mock('../../api', () => ({
  __esModule: true,
  default: { post: (...a) => mockPost(...a) },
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
import { render, screen, act, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import CohortProfileBanner, { PROFILE_BANNER_TEXT } from './CohortProfileBanner';
import {
  RevealMarkdown, rehypeNotes, rehypePhraseNote, rehypeWordSpans,
} from './LetterView';
import {
  LETTER_MAX_MS, LETTER_MIN_MS, PRIVATE_MIN_MS, revealDuration,
} from '../../utils/cohort';

beforeEach(() => {
  mockPost.mockReset().mockResolvedValue({ data: {} });
  mockSetUser.mockReset();
  mockUser = null;
});
afterEach(() => { jest.useRealTimers(); });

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
  expect(p.children[1]).toEqual({ type: 'text', value: ' ' });
});

test('a link to #note-<name> becomes a span the keyboard can reach; other links stay links', () => {
  const tree = {
    type: 'root',
    children: [{ type: 'element', tagName: 'p', properties: {}, children: [
      { type: 'element', tagName: 'a', properties: { href: '#note-feeds' }, children: [{ type: 'text', value: 'feeds' }] },
      { type: 'element', tagName: 'a', properties: { href: 'https://x.com/someone' }, children: [{ type: 'text', value: 'x' }] },
    ] }],
  };
  rehypeNotes()(tree);
  const [note, link] = tree.children[0].children;
  expect(note.tagName).toBe('span');
  expect(note.properties).toEqual({ className: ['loore-note'], 'data-note': 'feeds', tabIndex: 0 });
  expect(link.tagName).toBe('a');
  expect(link.properties.href).toBe('https://x.com/someone');
});

// ── A note on words the text does not mark (A.218) ──────────────────────

function para(...children) {
  return { type: 'root', children: [{ type: 'element', tagName: 'p', properties: {}, children }] };
}
const text = (value) => ({ type: 'text', value });
const PHRASE = { phrase: 'read the old maps', note: 'maps' };

test('the first place of the phrase becomes a note, as a link to #note-<name> would', () => {
  const tree = para(text('The keeper read the old maps to find the coast. She read the old maps twice.'));
  rehypePhraseNote(PHRASE)(tree);
  rehypeNotes()(tree);
  const [before, note, after] = tree.children[0].children;
  expect(before).toEqual(text('The keeper '));
  expect(note.tagName).toBe('span');
  expect(note.properties).toEqual({ className: ['loore-note'], 'data-note': 'maps', tabIndex: 0 });
  expect(note.children).toEqual([text('read the old maps')]);
  // Only the first place: the second stays text.
  expect(after).toEqual(text(' to find the coast. She read the old maps twice.'));
  expect(tree.children[0].children).toHaveLength(3);
});

test('without the phrase, or with it only in a link or code, nothing changes', () => {
  const plain = para(text('The keeper read the new maps.'));
  const copy = JSON.parse(JSON.stringify(plain));
  rehypePhraseNote(PHRASE)(plain);
  expect(plain).toEqual(copy);
  const inLink = para(
    { type: 'element', tagName: 'a', properties: { href: 'https://example.org' }, children: [text('read the old maps')] },
    { type: 'element', tagName: 'code', properties: {}, children: [text('read the old maps')] },
    text(' and then they read the old maps.'),
  );
  rehypePhraseNote(PHRASE)(inLink);
  const kids = inLink.children[0].children;
  expect(kids[0].properties.href).toBe('https://example.org');
  expect(kids[1].children).toEqual([text('read the old maps')]);
  // The first place outside them is the note.
  expect(kids[3].properties.href).toBe('#note-maps');
  rehypePhraseNote({})(copy);
  expect(copy).toEqual(JSON.parse(JSON.stringify(para(text('The keeper read the new maps.')))));
});

test('while the letter is written out, the note\'s words are written out with the rest', () => {
  const tree = para(text('They read the old maps today.'));
  rehypePhraseNote(PHRASE)(tree);
  rehypeNotes()(tree);
  rehypeWordSpans()(tree);
  const note = tree.children[0].children.find((c) => c.tagName === 'span' && c.properties['data-note']);
  expect(note.children.filter((c) => c.tagName === 'span').map((c) => c.children[0].value))
    .toEqual(['read', 'the', 'old', 'maps']);
});

test('the letter is in the page from the start and done only when its time is up', async () => {
  jest.useFakeTimers();
  const done = jest.fn();
  const { container } = render(
    <RevealMarkdown testId="r" animate parts={[{ key: 'a', text: 'One two three four.' }]} onDone={done} />,
  );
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

// ── The profile banner ──────────────────────────────────────────────────

function renderBanner(path) {
  return render(<MemoryRouter initialEntries={[path]}><CohortProfileBanner /></MemoryRouter>);
}

test('the profile banner shows when the server says so, and Dismiss ends it for good', async () => {
  mockUser = { cohort: { role: 'invited', profile_seen: false, profile_banner: true } };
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
  mockUser = { cohort: { role: 'invited', profile_seen: false, profile_banner: true } };
  await act(async () => { renderBanner('/profile'); });
  expect(mockPost).toHaveBeenCalledWith('/cohort/profile-seen');
  expect(screen.queryByText(PROFILE_BANNER_TEXT.question)).toBeNull();
});

test('no banner over the Voice or thread page, nor before a first reflection', () => {
  mockUser = { cohort: { role: 'invited', profile_seen: false, profile_banner: true } };
  const { unmount } = renderBanner('/voice');
  expect(screen.queryByText(PROFILE_BANNER_TEXT.question)).toBeNull();
  unmount();
  const second = renderBanner('/node/12');
  expect(screen.queryByText(PROFILE_BANNER_TEXT.question)).toBeNull();
  second.unmount();
  mockUser = { cohort: { role: 'invited', profile_seen: false, profile_banner: false } };
  renderBanner('/log');
  expect(screen.queryByText(PROFILE_BANNER_TEXT.question)).toBeNull();
  expect(mockPost).not.toHaveBeenCalled();
});
