// Link previews in the founder's letter (Peter, 2026-12-04): a card on
// hover or keyboard focus for a link in the server's table, nothing for
// any other link, on touch, in the covered part, or for a mouse only
// passing. Notes: words with a card that lead nowhere. The entries here
// are made up.
import React from 'react';
import { render, screen, act, fireEvent } from '@testing-library/react';
import { LinkPreviews, PREVIEW_HOVER_DELAY_MS } from './LinkPreviews';
import { previewFor, previewKey, previewSiteLine } from './letterLinks';

const KNOWN = 'https://x.com/someone/status/1';
const UNKNOWN = 'https://example.com/somewhere';

const TABLE = {
  'x.com/someone/status/1': {
    site: 'X', kind: 'post', handle: 'someone', name: 'Some One',
    text: 'A post of some kind.', date: 'Jan 1, 2026',
    avatar: '/api/invitation/CODE1234/assets/avatar-someone.png',
  },
  'x.com/someone': { site: 'X', kind: 'profile', handle: 'someone', name: 'Some One' },
};
const NOTES = {
  feeds: {
    kind: 'note', text: 'like:',
    items: [{ text: 'an archive', href: 'https://archive.example' }, { text: 'news' }],
  },
};

// jsdom has no PointerEvent: one that carries pointerType.
beforeAll(() => {
  if (!window.PointerEvent) {
    window.PointerEvent = class PointerEvent extends MouseEvent {
      constructor(type, init = {}) {
        super(type, init);
        this.pointerType = init.pointerType || '';
      }
    };
  }
});
beforeEach(() => { jest.useFakeTimers(); });
afterEach(() => { jest.useRealTimers(); });

function renderLetter(table = TABLE, notes = NOTES) {
  render(
    <LinkPreviews table={table} notes={notes}>
      <div className="loore-invitation-letter">
        <p>
          Your <a href={KNOWN}>surface</a> grows; see <a href={UNKNOWN}>this</a>.
        </p>
      </div>
      <div className="loore-invitation-letter">
        <div className="loore-cover"><a href="https://twitter.com/someone">covered</a></div>
      </div>
      <p><a href="https://twitter.com/someone">outside the letter</a></p>
    </LinkPreviews>,
  );
}

const hover = (el, pointerType = 'mouse') => {
  fireEvent.pointerOver(el, { pointerType, clientX: 10, clientY: 10 });
};
const wait = async (ms = PREVIEW_HOVER_DELAY_MS + 10) => {
  await act(async () => { jest.advanceTimersByTime(ms); });
};

test('a mouse resting on a known link shows where it goes, and leaving hides it', async () => {
  renderLetter();
  const link = screen.getByRole('link', { name: 'surface' });
  hover(link);
  // Not at once: a mouse only passing over shows nothing.
  expect(screen.queryByRole('tooltip')).toBeNull();
  await wait();
  const card = screen.getByRole('tooltip');
  expect(card).toHaveTextContent('@someone');
  expect(card).toHaveTextContent('Post on X, Jan 1, 2026');
  expect(card.querySelector('img').getAttribute('src'))
    .toBe('/api/invitation/CODE1234/assets/avatar-someone.png');
  expect(link).toHaveAttribute('aria-describedby', card.id);
  // The link stays an ordinary link.
  expect(link).toHaveAttribute('href', KNOWN);
  fireEvent.pointerOut(link, { pointerType: 'mouse', relatedTarget: document.body });
  expect(screen.queryByRole('tooltip')).toBeNull();
  expect(link).not.toHaveAttribute('aria-describedby');
});

test('passing over a link without stopping shows nothing', async () => {
  renderLetter();
  const link = screen.getByRole('link', { name: 'surface' });
  hover(link);
  fireEvent.pointerOut(link, { pointerType: 'mouse', relatedTarget: document.body });
  await wait();
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('a link that is not in the table shows nothing, and no table shows nothing', async () => {
  renderLetter();
  hover(screen.getByRole('link', { name: 'this' }));
  await wait();
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('without the server\'s table (a missing file) no link has a card', async () => {
  renderLetter(null, null);
  hover(screen.getByRole('link', { name: 'surface' }));
  await wait();
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('nothing on touch, in the covered part, or outside the letter', async () => {
  renderLetter();
  hover(screen.getByRole('link', { name: 'surface' }), 'touch');
  hover(screen.getByRole('link', { name: 'covered' }));
  await wait();
  hover(screen.getByRole('link', { name: 'outside the letter' }));
  await wait();
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('keyboard focus shows the card at once; focus by a click does not', async () => {
  renderLetter();
  const link = screen.getByRole('link', { name: 'surface' });
  fireEvent.mouseDown(link);
  act(() => { link.focus(); });
  expect(screen.queryByRole('tooltip')).toBeNull();
  act(() => { link.blur(); });
  fireEvent.keyDown(document.body, { key: 'Tab' });
  act(() => { link.focus(); });
  expect(screen.getByRole('tooltip')).toHaveTextContent('@someone');
  // Escape hides it.
  fireEvent.keyDown(link, { key: 'Escape' });
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('a note is words that lead nowhere, with a card from the table\'s notes', async () => {
  // As LetterView.rehypeNotes renders a link to "#note-feeds".
  render(
    <LinkPreviews table={TABLE} notes={NOTES}>
      <div className="loore-invitation-letter">
        <p>Read <span className="loore-note" data-note="feeds" tabIndex={0}>your feeds</span> here.</p>
      </div>
    </LinkPreviews>,
  );
  const note = screen.getByText('your feeds');
  fireEvent.click(note, { clientX: 5, clientY: 5 });
  const card = screen.getByRole('tooltip');
  expect(card).toHaveTextContent('like:');
  expect(screen.getByRole('link', { name: 'an archive' }))
    .toHaveAttribute('href', 'https://archive.example');
});

test('the table: twitter.com and x.com, case and trailing slash are the same link', () => {
  expect(previewKey('https://twitter.com/SomeOne')).toBe('x.com/someone');
  expect(previewFor('https://www.twitter.com/SomeOne/', TABLE)).toBe(TABLE['x.com/someone']);
  expect(previewFor('https://x.com/SomeOne/status/1?s=20', TABLE))
    .toEqual(expect.objectContaining({ handle: 'someone', kind: 'post' }));
  expect(previewFor(KNOWN, undefined)).toBeNull();
  expect(previewFor('javascript:alert(1)', TABLE)).toBeNull();
  expect(previewFor('/node/5', TABLE)).toBeNull();
  expect(previewSiteLine(TABLE['x.com/someone'])).toBe('Profile on X');
  expect(previewSiteLine(NOTES.feeds)).toBeNull();
});
