import React, { useCallback, useEffect, useRef, useState } from 'react';
import MarkdownBody from '../MarkdownBody';
import { prefersReducedMotion } from '../../utils/cohort';

// What people say about Loore, in the letter's shared part (Peter,
// 2026-12-04): "the testimonials need to be shown as cards, side by side,
// potentially scrollable, so only a couple are shown at a time and more is
// shown only if the reader wants". The founder writes them as a bulleted
// list after a line that ends with a colon, one quote per item:
//
//   What people have to say about Loore:
//
//   - "quote" (attribution)
//   - "quote" ([name](link))
//
// The page shows such a list as one row of cards that scrolls sideways;
// any other text is left as it is.

const ITEM = /^\s*[-*+]\s+(["“].*["”])\s*\((.+)\)\s*$/;
const BULLET = /^\s*[-*+]\s+/;

/**
 * Splits *text* at its list of quotes: `{ before, quotes, after }`, where
 * `before` ends with the line introducing the list, or null when the text
 * has no such list (two items at least, every item a quote with its
 * attribution in brackets, right after a line ending with a colon).
 */
export function splitQuotes(text) {
  if (!text) return null;
  const lines = text.split('\n');
  for (let i = 0; i < lines.length; i += 1) {
    if (!BULLET.test(lines[i])) continue;
    // The line the list follows (blank lines between are fine).
    let lead = i - 1;
    while (lead >= 0 && !lines[lead].trim()) lead -= 1;
    let end = i;
    while (end < lines.length && BULLET.test(lines[end])) end += 1;
    const items = lines.slice(i, end).map((line) => line.match(ITEM));
    if (lead >= 0 && /:\s*$/.test(lines[lead]) && !BULLET.test(lines[lead])
        && items.length >= 2 && items.every(Boolean)) {
      return {
        before: lines.slice(0, lead + 1).join('\n').trim(),
        quotes: items.map((m) => ({ quote: m[1], by: m[2].trim() })),
        after: lines.slice(end).join('\n').trim(),
      };
    }
    i = end;
  }
  return null;
}

/** The row of cards. Arrow buttons (not on touch screens) and the arrow
 * keys move it by one card; it is also scrolled as any row is. */
export function LetterQuotes({ quotes, label = 'What people say about Loore' }) {
  const row = useRef(null);
  const [ends, setEnds] = useState({ start: true, end: false });

  const measure = useCallback(() => {
    const el = row.current;
    if (!el) return;
    setEnds({
      start: el.scrollLeft <= 1,
      end: el.scrollLeft + el.clientWidth >= el.scrollWidth - 1,
    });
  }, []);

  useEffect(() => {
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [measure]);

  const move = (direction) => {
    const el = row.current;
    if (!el) return;
    const card = el.querySelector('.loore-quote');
    const gap = parseFloat(getComputedStyle(el).columnGap) || 0;
    const step = card ? card.getBoundingClientRect().width + gap : el.clientWidth;
    el.scrollBy({ left: direction * step, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
  };

  const onKeyDown = (e) => {
    if (e.target !== row.current) return;
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      move(e.key === 'ArrowRight' ? 1 : -1);
    }
  };

  return (
    <div className="loore-quotes">
      <div ref={row} className="loore-quotes-row" role="list" aria-label={label}
        tabIndex={0} onScroll={measure} onKeyDown={onKeyDown}>
        {quotes.map((q, i) => (
          <div key={`${i}:${q.quote}`} className="loore-quote" role="listitem">
            <div className="loore-quote-text">
              <MarkdownBody inline>{q.quote}</MarkdownBody>
            </div>
            <div className="loore-quote-by">
              <MarkdownBody inline>{q.by}</MarkdownBody>
            </div>
          </div>
        ))}
      </div>
      <div className="loore-quotes-nav">
        <button type="button" className="loore-quotes-arrow" aria-label="Previous"
          disabled={ends.start} onClick={() => move(-1)}>
          <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
            <path d="M8.5 2.5 4 7l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
        <button type="button" className="loore-quotes-arrow" aria-label="Next"
          disabled={ends.end} onClick={() => move(1)}>
          <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
            <path d="M5.5 2.5 10 7l-4.5 4.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
      </div>
    </div>
  );
}
