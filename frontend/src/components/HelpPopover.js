import React, { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';

// Room kept between the popover and the window's edges, and under the
// button (the current title's accent rule hangs 0.8rem below it).
const EDGE_PX = 16;
const BELOW_PX = 30;

// LooreTooltip's look (card colour, border, shadow, sans), with the size
// and line height of the page's own text, since this one is read.
const popoverStyle = {
  position: 'absolute',
  zIndex: 900,
  width: `min(340px, calc(100vw - ${2 * EDGE_PX}px))`,
  boxSizing: 'border-box',
  padding: '14px 16px',
  background: 'var(--bg-card)',
  border: '1px solid var(--border-hover)',
  borderRadius: '8px',
  boxShadow: '0 6px 18px rgba(0, 0, 0, 0.25)',
  color: 'var(--text-secondary)',
  fontFamily: 'var(--sans)',
  fontSize: '0.9rem',
  fontWeight: 300,
  lineHeight: 1.6,
  letterSpacing: 'normal',
  textAlign: 'left',
  whiteSpace: 'normal',
};

// A 16px circle with a question mark, in a 26px target that does not
// move the layout (padding inside, the same margin taken back).
const buttonStyle = {
  background: 'none',
  border: 'none',
  cursor: 'pointer',
  padding: '5px',
  margin: '-5px',
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  flexShrink: 0,
  borderRadius: '50%',
  transition: 'color 0.15s ease',
};

/**
 * A "?" button that opens a short explanation under it (the References
 * title's "What is a reference?", Peter, 2026-12-16: "Do it as it's done
 * usually"). It opens on a click or a tap, not on hover: the text holds
 * a link, and touch screens have no hover. A second click, Escape (the
 * focus goes back to the button), a click outside it, or the focus moving
 * elsewhere closes it. The popover follows the button in the page, so
 * Tab goes from the button into the text's link; it is placed under the
 * button and kept inside the window.
 *
 * `label` names the button; `children` is the text. LooreTooltip shows
 * on hover and lets clicks pass through, so it cannot hold a link; this
 * borrows its look.
 */
export default function HelpPopover({ label, children }) {
  const [open, setOpen] = useState(false);
  const [place, setPlace] = useState(null);
  const id = useId();
  const buttonRef = useRef(null);
  const popRef = useRef(null);

  // Under the button's centre, moved left or right as far as the window
  // needs; measured against the popover's positioned parent, so it
  // scrolls with the page.
  const measure = useCallback(() => {
    const button = buttonRef.current;
    const pop = popRef.current;
    if (!button || !pop) return;
    const b = button.getBoundingClientRect();
    const parent = (pop.offsetParent || document.body).getBoundingClientRect();
    const width = pop.offsetWidth;
    const room = document.documentElement.clientWidth || window.innerWidth;
    const wanted = b.left + b.width / 2 - width / 2;
    const left = Math.max(EDGE_PX, Math.min(wanted, room - EDGE_PX - width));
    setPlace({ left: left - parent.left, top: b.bottom - parent.top + BELOW_PX });
  }, []);

  useLayoutEffect(() => {
    if (!open) {
      setPlace(null);
      return undefined;
    }
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [open, measure]);

  useEffect(() => {
    if (!open) return undefined;
    const inside = (target) => (popRef.current && popRef.current.contains(target))
      || (buttonRef.current && buttonRef.current.contains(target));
    const onKey = (e) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return;
      e.preventDefault();
      setOpen(false);
      if (buttonRef.current) buttonRef.current.focus();
    };
    const onPress = (e) => { if (!inside(e.target)) setOpen(false); };
    const onFocus = (e) => { if (!inside(e.target)) setOpen(false); };
    document.addEventListener('keydown', onKey);
    document.addEventListener('mousedown', onPress);
    document.addEventListener('touchstart', onPress);
    document.addEventListener('focusin', onFocus);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('mousedown', onPress);
      document.removeEventListener('touchstart', onPress);
      document.removeEventListener('focusin', onFocus);
    };
  }, [open]);

  return (
    <span style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
      <button
        ref={buttonRef}
        type="button"
        aria-label={label}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((was) => !was)}
        className="help-popover-button"
        data-testid="help-popover-button"
        style={{ ...buttonStyle, color: open ? 'var(--accent)' : 'var(--text-muted)' }}
      >
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <circle cx="8" cy="8" r="7.1" stroke="currentColor" strokeWidth="1.2" />
          <path d="M6.1 6.2a1.95 1.95 0 1 1 2.75 1.78c-.5.23-.85.62-.85 1.17v.45"
            stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
          <circle cx="8" cy="11.6" r="0.8" fill="currentColor" />
        </svg>
      </button>
      {open && (
        <div
          ref={popRef}
          id={id}
          className="help-popover"
          data-testid="help-popover"
          style={{
            ...popoverStyle,
            left: place ? `${place.left}px` : 0,
            top: place ? `${place.top}px` : '100%',
            // Measured first, then shown where it belongs.
            visibility: place ? 'visible' : 'hidden',
          }}
        >
          {children}
        </div>
      )}
    </span>
  );
}
