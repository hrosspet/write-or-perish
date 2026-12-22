import { useCallback, useLayoutEffect, useRef } from 'react';

// The one movement of the page: when the person's own words are kept, the
// book leaves the middle for the margin, and theirs take the space. One
// slow movement for everything in the pair, never two after each other.
export const MOVEMENT_MS = 1500;
const EASING = 'cubic-bezier(0.5, 0, 0.15, 1)';

const prefersStillness = () => (typeof window.matchMedia === 'function'
  && !!(window.matchMedia('(prefers-reduced-motion: reduce)') || {}).matches);

const rectOf = (el) => (el ? el.getBoundingClientRect() : null);
// The outline: three of its edges go once the words are kept, and its
// corners with them.
const edgesOf = (el) => {
  if (!el) return {};
  const {
    borderTopColor, borderRightColor, borderBottomColor, borderLeftColor, borderTopLeftRadius,
  } = window.getComputedStyle(el);
  return {
    borderTopColor, borderRightColor, borderBottomColor, borderLeftColor,
    borderRadius: borderTopLeftRadius,
  };
};
const fontSizeOf = (el) => parseFloat(window.getComputedStyle(el).fontSize) || 16;

/**
 * Moves a pair (*ref*: its element) from how it stood to how it stands now.
 * The layout changes at once, so nothing reflows on the way; the movement
 * is drawn over it. `remember()` is called just before the change, only
 * when it happens in front of the person: a pair that arrives already
 * changed does not move. Without the Web Animations API, or with reduced
 * motion, the pair simply changes.
 *
 * Read from the element by data attributes: `own` (the person's side),
 * `own-words` (their words, in the field or as text), `book-words` (the
 * book's large words), `book-line` (the small line in the margin),
 * `section` (where it is from) and `later` (what has no place until the
 * movement is nearly over).
 */
export default function usePairMovement(ref, hasOwnWords) {
  const before = useRef(null);

  const remember = useCallback(() => {
    const pair = ref.current;
    if (!pair || typeof pair.animate !== 'function' || prefersStillness()) return;
    const part = (name) => pair.querySelector(`[data-part="${name}"]`);
    const words = part('own-words');
    const book = part('book-words');
    before.current = {
      pair: rectOf(pair),
      own: rectOf(part('own')),
      edges: edgesOf(part('own-edge')),
      words: rectOf(words),
      wordsSize: words ? fontSizeOf(words) : null,
      book: rectOf(book),
      section: rectOf(part('section')),
      // The large words leave the page with the change: a copy fades.
      bookCopy: book ? book.cloneNode(true) : null,
    };
  }, [ref]);

  useLayoutEffect(() => {
    const was = before.current;
    before.current = null;
    const pair = ref.current;
    if (!was || !pair) return;
    const part = (name) => pair.querySelector(`[data-part="${name}"]`);
    const now = rectOf(pair);
    const move = (el, frames, options) => (
      el && el.animate(frames, { duration: MOVEMENT_MS, easing: EASING, ...options }));

    // What is under the pair follows its height.
    move(pair, [{ height: `${was.pair.height}px` }, { height: `${now.height}px` }]);

    // The person's side: its edge goes to where it now stands...
    const own = part('own');
    const ownNow = rectOf(own);
    if (own && was.own) {
      const edge = part('own-edge');
      move(edge, [
        {
          left: `${was.own.left - ownNow.left}px`,
          top: `${was.own.top - ownNow.top}px`,
          ...was.edges,
        },
        { left: '0px', top: '0px', ...edgesOf(edge) },
      ]);
    }
    // ...and their words with it, growing from the size they were written in.
    const words = part('own-words');
    if (words && was.words) {
      const at = rectOf(words);
      const scale = was.wordsSize / fontSizeOf(words);
      move(words, [
        {
          transform: `translate(${was.words.left - at.left}px, ${was.words.top - at.top}px) scale(${scale})`,
        },
        { transform: 'none' },
      ]);
    }

    const section = part('section');
    if (section && was.section) {
      const at = rectOf(section);
      move(section, [
        { transform: `translate(${was.section.left - at.left}px, ${was.section.top - at.top}px)` },
        { transform: 'none' },
      ]);
    }
    pair.querySelectorAll('[data-part="later"]').forEach((el) => {
      move(el, [{ opacity: 0 }, { opacity: 0, offset: 0.8 }, { opacity: 1 }]);
    });

    // The book: its large words go into the line in the margin.
    const line = part('book-line');
    if (line && was.bookCopy) {
      const at = rectOf(line);
      const copy = was.bookCopy;
      copy.removeAttribute('data-part');
      copy.setAttribute('aria-hidden', 'true');
      Object.assign(copy.style, {
        position: 'absolute',
        left: `${was.book.left - now.left}px`,
        top: `${was.book.top - now.top}px`,
        width: `${was.book.width}px`,
        margin: '0',
        transformOrigin: '0 0',
        pointerEvents: 'none',
      });
      pair.appendChild(copy);
      const leaving = move(copy, [
        { transform: 'none', opacity: 1 },
        { opacity: 0, offset: 0.6 },
        {
          transform: `translate(${at.left - was.book.left}px, ${at.top - was.book.top}px) scale(0.5)`,
          opacity: 0,
        },
      ]);
      const gone = () => copy.remove();
      if (leaving && leaving.finished) leaving.finished.then(gone, gone);
      else gone();
      move(line, [{ opacity: 0 }, { opacity: 0, offset: 0.45 }, { opacity: 1 }]);
    } else {
      // Back again: the book's words open where the line was.
      move(part('book-words'), [{ opacity: 0 }, { opacity: 1 }]);
    }
    // The change is the only occasion for the movement.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasOwnWords]);

  return remember;
}
