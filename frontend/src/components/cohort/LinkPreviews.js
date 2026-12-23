import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { previewFor, previewSiteLine } from './letterLinks';

// A small card about where a link in the letter goes, shown while a mouse
// rests on the link or the keyboard's focus is on it (Peter, 2026-12-04).
// The links stay ordinary links: nothing is added to them but, while the
// card shows, aria-describedby pointing at it. The card is never a target
// (pointer-events: none) and lies below the line the link is on, or above
// it near the bottom of the window, so the line itself stays readable.
// Nothing on a touch screen (a tap follows the link), nothing for a link
// not in the table (the server's cards for this letter, GET
// /api/invitation/<code>/previews; see letterLinks.js), nothing in the covered part, and nothing for words not
// written out yet.

// How long the pointer rests on a link before the card shows, so that
// passing over a link shows nothing.
export const PREVIEW_HOVER_DELAY_MS = 250;
const GAP = 8;
const EDGE = 8;
const CARD_ID = 'loore-link-preview';
// How long a card that can be entered waits after the mouse left its words.
const CARD_LEAVE_MS = 300;

// A link, or a note: words with a card that lead nowhere (LetterView's
// rehypeNotes).
const TARGET = 'a[href], .loore-note[data-note]';

function linkAt(target, scope) {
  const a = target && target.closest ? target.closest(TARGET) : null;
  if (!a || !a.closest(scope) || a.closest('.loore-cover')) return null;
  // Still being written out (LetterView.RevealMarkdown): not on screen yet.
  const word = a.querySelector('.loore-w');
  if (word && a.closest('.loore-reveal') && word.style.opacity !== '1') return null;
  return a;
}

// The line of the link under the pointer (a link can wrap), else its first.
function lineOf(a, point) {
  const rects = Array.from(a.getClientRects ? a.getClientRects() : []);
  if (!rects.length) return a.getBoundingClientRect();
  if (point) {
    const hit = rects.find((r) => point.y >= r.top - 2 && point.y <= r.bottom + 2);
    if (hit) return hit;
  }
  return rects[0];
}

function PreviewCard({ entry }) {
  return (
    <>
      {/* The author: the name, then the handle muted; without a name the
          handle stands in its place. */}
      {(entry.name || entry.handle) && (
        <span className={`loore-link-preview-by${entry.avatar ? ' loore-link-preview-by-avatar' : ''}`}>
          {entry.avatar && <img className="loore-link-preview-avatar" src={entry.avatar} alt="" />}
          <span className="loore-link-preview-who">
            <span className="loore-link-preview-name">{entry.name || `@${entry.handle}`}</span>
            {entry.name && entry.handle && (
              <span className="loore-link-preview-handle">@{entry.handle}</span>
            )}
          </span>
        </span>
      )}
      {/* A post's picture comes after its text, as on X; any other
          page's picture leads. */}
      {entry.image && entry.kind !== 'post' && (
        <img className="loore-link-preview-image" src={entry.image} alt="" />
      )}
      {entry.title && <span className="loore-link-preview-title">{entry.title}</span>}
      {entry.text && <span className="loore-link-preview-text">{entry.text}</span>}
      {entry.image && entry.kind === 'post' && (
        <img className="loore-link-preview-image" src={entry.image} alt="" />
      )}
      {entry.quoted && (
        <span className="loore-link-preview-quoted">
          <span className="loore-link-preview-by loore-link-preview-by-quoted">
            {entry.quoted.avatar && (
              <img className="loore-link-preview-avatar-small" src={entry.quoted.avatar} alt="" />
            )}
            <span className="loore-link-preview-name">{entry.quoted.name}</span>
            <span className="loore-link-preview-handle">
              @{entry.quoted.handle}{entry.quoted.date ? `, ${entry.quoted.date}` : ''}
            </span>
          </span>
          <span className="loore-link-preview-quoted-text">{entry.quoted.text}</span>
        </span>
      )}
      {entry.items && (
        <ul className="loore-link-preview-items">
          {entry.items.map((item) => (
            <li key={item.text}>
              {item.before}
              {item.href
                ? <a href={item.href} target="_blank" rel="noopener noreferrer">{item.text}</a>
                : item.text}
              {item.after}
            </li>
          ))}
        </ul>
      )}
      {entry.description && (
        <span className="loore-link-preview-description">{entry.description}</span>
      )}
      {previewSiteLine(entry) && (
        <span className="loore-link-preview-site">{previewSiteLine(entry)}</span>
      )}
    </>
  );
}

const NONE = {};

/**
 * Wraps the letter: links inside `scope` with an entry in `table` (the
 * server's `links`) get the card, and notes with an entry in `notes` (its
 * `notes`) get theirs. Without a table nothing shows a card. `onShow(el)`
 * is told each time a card shows, with the link or note it is for (the
 * reading record, letterTracking.js). The login card's "Trouble signing
 * in?" line is a note too (LoginPage, scope '.loore-login-help').
 */
export function LinkPreviews({
  children, scope = '.loore-invitation-letter', table = NONE, notes = NONE, onShow = null,
}) {
  // { a, entry, point, via: 'hover' | 'focus' }
  const [shown, setShown] = useState(null);
  const [pos, setPos] = useState(null);
  // Bumped to place the card again (a scroll while it shows by focus).
  const [moved, setMoved] = useState(0);
  const card = useRef(null);
  const pending = useRef(null);
  const keyboard = useRef(false);

  const cancel = () => {
    if (pending.current) clearTimeout(pending.current.timer);
    pending.current = null;
  };
  const hide = useCallback(() => {
    cancel();
    setShown(null);
  }, []);

  // Focus shows the card only when it came from the keyboard: a tap or a
  // click focuses a link too, and so does coming back to the window (the
  // focused link gets its focus again), which needs a key first.
  useEffect(() => {
    const onKey = (e) => { keyboard.current = e.key !== 'Escape'; };
    const onPointer = () => { keyboard.current = false; };
    const onLeave = (e) => { if (e.target === window) keyboard.current = false; };
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('pointerdown', onPointer, true);
    window.addEventListener('mousedown', onPointer, true);
    window.addEventListener('touchstart', onPointer, true);
    window.addEventListener('blur', onLeave);
    return () => {
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('pointerdown', onPointer, true);
      window.removeEventListener('mousedown', onPointer, true);
      window.removeEventListener('touchstart', onPointer, true);
      window.removeEventListener('blur', onLeave);
      cancel();
    };
  }, []);

  const hit = (target) => {
    const a = linkAt(target, scope);
    if (!a) return null;
    const entry = a.matches('.loore-note')
      ? (notes || NONE)[a.getAttribute('data-note')] || null
      : previewFor(a.getAttribute('href'), table || NONE);
    return entry ? { a, entry } : null;
  };
  // A card with a link in it can be entered: it stays while the mouse is
  // on it, and for a moment after the mouse leaves its words, so that the
  // mouse can cross the gap.
  const entered = (entry) => !!(entry.items && entry.items.some((item) => item.href));
  const leaving = useRef(null);
  const stay = () => {
    if (leaving.current) clearTimeout(leaving.current);
    leaving.current = null;
  };
  const leaveSoon = () => {
    stay();
    leaving.current = setTimeout(() => { leaving.current = null; setShown(null); }, CARD_LEAVE_MS);
  };
  useEffect(() => stay, []);

  const onPointerOver = (e) => {
    if (e.pointerType !== 'mouse' && e.pointerType !== 'pen') return;
    const found = hit(e.target);
    if (!found) return;
    if (shown && shown.a === found.a) { stay(); return; }
    if (pending.current && pending.current.a === found.a) return;
    cancel();
    stay();
    const point = { x: e.clientX, y: e.clientY };
    const timer = setTimeout(() => {
      pending.current = null;
      setShown({ ...found, point, via: 'hover' });
    }, PREVIEW_HOVER_DELAY_MS);
    pending.current = { a: found.a, timer };
  };

  const onPointerOut = (e) => {
    const a = e.target && e.target.closest ? e.target.closest(TARGET) : null;
    if (!a || (e.relatedTarget && a.contains(e.relatedTarget))) return;
    if (pending.current && pending.current.a === a) cancel();
    if (shown && shown.a === a && shown.via === 'hover') {
      if (entered(shown.entry)) leaveSoon();
      else hide();
    }
  };

  // A note leads nowhere, so a tap or a click on it shows its card (a tap
  // on a link follows the link and shows nothing). The press itself hid
  // any card that was showing.
  const onClick = (e) => {
    const found = hit(e.target);
    if (!found || !found.a.matches('.loore-note')) return;
    cancel();
    stay();
    setShown({ ...found, point: { x: e.clientX, y: e.clientY }, via: 'tap' });
  };

  const onFocus = (e) => {
    if (!keyboard.current) return;
    const found = hit(e.target);
    if (!found) return;
    cancel();
    stay();
    setShown({ ...found, point: null, via: 'focus' });
  };

  const onBlur = (e) => {
    // Focus going into the card (its link) keeps it.
    if (card.current && e.relatedTarget && card.current.contains(e.relatedTarget)) return;
    if (shown && shown.a === e.target) hide();
  };

  const told = useRef(onShow);
  told.current = onShow;
  useEffect(() => {
    if (shown && told.current) told.current(shown.a);
  }, [shown]);

  // Placed before it is painted: below the link's line, or above it when
  // there is no room below; inside the window from side to side.
  useLayoutEffect(() => {
    if (!shown || !card.current) {
      setPos(null);
      return;
    }
    const line = lineOf(shown.a, shown.point);
    const w = card.current.offsetWidth;
    const h = card.current.offsetHeight;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const left = Math.max(EDGE, Math.min(line.left, vw - w - EDGE));
    const roomBelow = vh - line.bottom - GAP - EDGE;
    const roomAbove = line.top - GAP - EDGE;
    const below = roomBelow >= h || roomBelow >= roomAbove;
    // A card taller than the room on both sides stays inside the window
    // (its top at least; the card's own max-height does the rest).
    const wanted = below ? line.bottom + GAP : line.top - GAP - h;
    const top = Math.max(EDGE, Math.min(wanted, vh - h - EDGE));
    setPos({ left, top, side: below ? 'below' : 'above' });
  }, [shown, moved]);

  // Named by the card while it shows; gone when it goes. A resize, Escape
  // or a press hides it. A scroll hides one shown by the mouse (the
  // pointer is no longer on the link) and moves one shown by focus along
  // with its link (focusing a link scrolls it into view).
  useEffect(() => {
    if (!shown) return undefined;
    const { a, via } = shown;
    const before = a.getAttribute('aria-describedby');
    a.setAttribute('aria-describedby', before ? `${before} ${CARD_ID}` : CARD_ID);
    const onKey = (e) => { if (e.key === 'Escape') hide(); };
    const onScroll = () => {
      if (via === 'hover') hide();
      else setMoved((n) => n + 1);
    };
    // A press on the card itself (its link) does not hide it.
    const onPress = (e) => {
      if (card.current && card.current.contains(e.target)) return;
      hide();
    };
    window.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', hide);
    window.addEventListener('keydown', onKey);
    window.addEventListener('pointerdown', onPress, true);
    return () => {
      if (before) a.setAttribute('aria-describedby', before);
      else a.removeAttribute('aria-describedby');
      window.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('resize', hide);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('pointerdown', onPress, true);
    };
  }, [shown, hide]);

  return (
    <div onPointerOver={onPointerOver} onPointerOut={onPointerOut} onFocus={onFocus} onBlur={onBlur}
      onClick={onClick}>
      {children}
      {shown && (
        <div ref={card} id={CARD_ID} role="tooltip" className="loore-link-preview"
          data-side={pos ? pos.side : undefined}
          data-kind={shown.entry.kind}
          data-entered={entered(shown.entry) ? 'true' : undefined}
          onPointerEnter={entered(shown.entry) ? stay : undefined}
          onPointerLeave={entered(shown.entry) && shown.via === 'hover' ? leaveSoon : undefined}
          style={pos ? { left: `${pos.left}px`, top: `${pos.top}px` } : { left: 0, top: 0, visibility: 'hidden' }}>
          <PreviewCard entry={shown.entry} />
        </div>
      )}
    </div>
  );
}
