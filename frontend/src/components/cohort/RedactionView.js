import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { offsetMaps } from '../../utils/cohort';

// The report draft, read-only, to cover parts of (round 3; Peter,
// 2026-12-01: "highlight part of a text and ... press delete ... It
// wouldn't be delete but blank"). Shown as plain text with its line breaks
// (headings a little larger), not rendered markdown, so that a selection
// maps to exact offsets in the draft. A selection gets a "Redact" button
// above it (below when there is no room; in a bar at the bottom on a
// phone), and Delete or Backspace redacts it too. A bar, clicked or chosen with
// the keyboard, offers "Restore".
//
// `text`: the draft; `ranges`: [[start, end]] in code points, as the
// server keeps them; `onRedact(start, end)` and `onRestore(index)` in code
// points; `disabled` while a change is on its way.

export const REDACTION_TEXT = {
  redact: 'Redact',
  restore: 'Restore',
  bar: (text) => `Covered: ${text}. Press to restore.`,
};

const HEADING = /^(#{1,6})([ \t]+)/;

// The draft cut into spans: at line breaks (for the heading style), at a
// heading's markers (shown dimmed), and at each redaction. Offsets are
// UTF-16 (the browser's).
export function segmentsOf(text, ranges16) {
  const cuts = new Set([0, text.length]);
  const headings = [];
  let at = 0;
  text.split('\n').forEach((line) => {
    const m = HEADING.exec(line);
    const end = at + line.length;
    if (m) {
      headings.push({ start: at, end, level: m[1].length, marker: at + m[0].length });
      cuts.add(at + m[0].length);
    }
    cuts.add(at);
    cuts.add(end);
    at = end + 1;
  });
  ranges16.forEach(([s, e]) => { cuts.add(s); cuts.add(e); });
  const points = [...cuts].filter((p) => p >= 0 && p <= text.length).sort((a, b) => a - b);
  const out = [];
  for (let i = 0; i < points.length - 1; i += 1) {
    const s = points[i];
    const e = points[i + 1];
    if (s === e) continue;
    const range = ranges16.findIndex(([a, b]) => s >= a && e <= b);
    const heading = headings.find((h) => s >= h.start && e <= h.end + 1);
    out.push({
      start: s, end: e, range,
      level: heading ? heading.level : 0,
      marker: !!heading && e <= heading.marker,
    });
  }
  return out;
}

// A point of a DOM selection as a UTF-16 offset of the draft, or null.
function pointOffset(container, node, offset) {
  if (!container.contains(node)) return null;
  if (node.nodeType === 3) {
    const span = node.parentElement && node.parentElement.closest('[data-s]');
    return span ? Number(span.dataset.s) + offset : null;
  }
  const spans = node.matches && node.matches('[data-s]') ? [node]
    : Array.from(node.querySelectorAll('[data-s]'));
  if (!spans.length) return null;
  const child = node.childNodes[offset];
  if (child) {
    const span = child.nodeType === 1
      ? (child.matches('[data-s]') ? child : child.querySelector('[data-s]'))
      : child.parentElement.closest('[data-s]');
    if (span) return Number(span.dataset.s);
  }
  return Number(spans[spans.length - 1].dataset.e);
}

/** The current selection within `container`, as UTF-16 offsets, or null. */
export function selectionOffsets(container, textLength) {
  const sel = window.getSelection && window.getSelection();
  if (!container || !sel || sel.rangeCount === 0 || sel.isCollapsed) return null;
  const range = sel.getRangeAt(0);
  if (range.intersectsNode && !range.intersectsNode(container)) return null;
  let start = pointOffset(container, range.startContainer, range.startOffset);
  let end = pointOffset(container, range.endContainer, range.endOffset);
  if (start === null) start = container.contains(range.startContainer) ? null : 0;
  if (end === null) end = container.contains(range.endContainer) ? null : textLength;
  if (start === null || end === null || end <= start) return null;
  const rects = range.getClientRects ? range.getClientRects() : [];
  return {
    start, end,
    rect: range.getBoundingClientRect ? range.getBoundingClientRect() : null,
    first: rects && rects.length ? rects[0] : null,
  };
}

function typingIn(target) {
  if (!target) return false;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || !!target.isContentEditable;
}

// On a narrow screen the buttons sit in a bar at the bottom of the
// viewport: the system's own selection menu is above the selection there.
const NARROW_PX = 640;
// Room needed above a line for the button, under the fixed bars at the top.
const ROOM_ABOVE_PX = 110;
const fixedBar = {
  position: 'fixed', zIndex: 20, left: '50%', transform: 'translateX(-50%)',
  bottom: 'max(14px, env(safe-area-inset-bottom))', minWidth: '140px',
};

const floating = {
  position: 'absolute', zIndex: 3, minHeight: '36px', padding: '0 14px',
  borderRadius: '6px', border: '1px solid var(--accent)',
  background: 'var(--accent)', color: 'var(--bg-deep)',
  fontFamily: 'var(--sans)', fontSize: '0.88rem', fontWeight: 400,
  cursor: 'pointer', boxShadow: '0 2px 10px rgba(0,0,0,0.25)',
};

export default function RedactionView({ text, ranges, onRedact, onRestore, disabled = false }) {
  const ref = useRef(null);
  const maps = useMemo(() => offsetMaps(text || ''), [text]);
  const ranges16 = useMemo(() => (ranges || []).map(([s, e]) => [
    maps.toU16[Math.min(s, maps.toU16.length - 1)],
    maps.toU16[Math.min(e, maps.toU16.length - 1)],
  ]), [ranges, maps]);
  const segments = useMemo(() => segmentsOf(text || '', ranges16), [text, ranges16]);
  // The selection waiting for "Redact": {start, end, top, left} (UTF-16).
  const [pending, setPending] = useState(null);
  // The bar whose "Restore" is open: {index, top, left}.
  const [active, setActive] = useState(null);

  // Above the first line of the selection, so that the button covers no
  // text being read; below it only when there is no room above. `rect`:
  // the whole selection (or bar), `first`: its first line.
  const place = (rect, first) => {
    if (window.innerWidth < NARROW_PX) return { fixed: true };
    const box = ref.current.getBoundingClientRect();
    if (!rect) return { top: 0, left: 0 };
    const line = first || rect;
    return {
      top: line.top >= ROOM_ABOVE_PX ? line.top - box.top - 42 : rect.bottom - box.top + 6,
      left: Math.max(0, Math.min(line.left - box.left, box.width - 120)),
    };
  };

  const readSelection = useCallback(() => {
    if (!ref.current) return;
    const sel = selectionOffsets(ref.current, (text || '').length);
    if (!sel) {
      setPending(null);
      return;
    }
    setActive(null);
    setPending({ start: sel.start, end: sel.end, ...place(sel.rect, sel.first) });
  }, [text]);

  useEffect(() => {
    document.addEventListener('selectionchange', readSelection);
    return () => document.removeEventListener('selectionchange', readSelection);
  }, [readSelection]);

  const redact = useCallback(() => {
    if (!pending || disabled) return;
    const start = maps.toCp[pending.start];
    const end = maps.toCp[pending.end];
    setPending(null);
    try {
      window.getSelection().removeAllRanges();
    } catch (e) {
      // Ignore — nothing selected any more.
    }
    if (end > start) onRedact(start, end);
  }, [pending, disabled, maps, onRedact]);

  useEffect(() => {
    const onKey = (e) => {
      if ((e.key === 'Delete' || e.key === 'Backspace') && pending && !typingIn(e.target)) {
        e.preventDefault();
        redact();
      }
      if (e.key === 'Escape') setActive(null);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [pending, redact]);

  const openBar = (index, target) => {
    setPending(null);
    const rects = target.getClientRects ? target.getClientRects() : [];
    setActive({ index, ...place(target.getBoundingClientRect(), rects && rects[0]) });
  };

  return (
    <div style={{ position: 'relative' }}>
      <div ref={ref} data-testid="redaction-text" style={{
        whiteSpace: 'pre-wrap', overflowWrap: 'break-word',
        fontFamily: 'var(--reading-serif)', fontSize: '1.05rem', lineHeight: 1.7,
        color: 'var(--text-primary)', padding: '16px 18px',
        border: '1px solid var(--border)', borderRadius: '8px',
        background: 'var(--bg-surface)',
      }}>
        {segments.map((seg) => {
          const piece = text.slice(seg.start, seg.end);
          const style = seg.level ? {
            fontFamily: 'var(--serif)', fontWeight: 500,
            fontSize: seg.level <= 1 ? '1.45em' : seg.level === 2 ? '1.2em' : '1.05em',
          } : {};
          if (seg.marker) style.color = 'var(--text-muted)';
          if (seg.range >= 0) {
            return (
              <span key={seg.start} data-s={seg.start} data-e={seg.end}
                role="button" tabIndex={0} aria-label={REDACTION_TEXT.bar(piece)}
                data-redacted="true"
                onClick={(e) => openBar(seg.range, e.currentTarget)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    openBar(seg.range, e.currentTarget);
                  }
                }}
                style={{
                  ...style, background: 'var(--text-primary)', color: 'transparent',
                  borderRadius: '2px', cursor: 'pointer',
                  boxDecorationBreak: 'clone', WebkitBoxDecorationBreak: 'clone',
                }}>
                {piece}
              </span>
            );
          }
          return <span key={seg.start} data-s={seg.start} data-e={seg.end} style={style}>{piece}</span>;
        })}
      </div>
      {pending && !disabled && (
        <button type="button" style={{ ...floating, ...(pending.fixed ? fixedBar : { top: pending.top, left: pending.left }) }}
          onMouseDown={(e) => e.preventDefault()} onClick={redact}>
          {REDACTION_TEXT.redact}
        </button>
      )}
      {active && !disabled && (
        // eslint-disable-next-line jsx-a11y/no-autofocus
        <button type="button" autoFocus style={{ ...floating, ...(active.fixed ? fixedBar : { top: active.top, left: active.left }) }}
          onClick={() => {
            const { index } = active;
            setActive(null);
            onRestore(index);
          }}>
          {REDACTION_TEXT.restore}
        </button>
      )}
    </div>
  );
}
