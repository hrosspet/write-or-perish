import React, { useEffect, useRef } from 'react';
import { useTheme } from '../contexts/ThemeContext';
import {
  NOT_NOW_LABEL, NOT_NOW_NOTE, NOT_NOW_NOTE_ACCOUNT, NOT_NOW_NOTE_LETTER,
  NO_PRICE_TEXT, PRICE_AFTER, PRICE_BEFORE, PRICING_LINK_LABEL,
  PRICING_LINK_NEW_TAB, dialogIntro, dialogIntroStrong, dialogTitle,
  endDayText, isUninvited, priceWords, startLabel,
} from '../utils/freePeriod';
import { PRICING_PATH } from '../utils/pricing';

// The dialog that starts the free period (first letters, #849; Peter's
// design of 2026-12-10). It appears the first time a person whose period
// has not started opens anything other than their letter or their first
// reflection (App, useFreePeriodGate), and when the server refuses a call
// with `free_period_not_started` (api.js). "Start the N days" starts it;
// "Not now", Escape and a click beside the card take the person back to
// the first reflection (or the letter, before it was opened), or, opened by
// the first reflection's own page, leave them there; *notNowNote* (the
// gate's) says which.
//
// Inline styles and the theme's variables, as the app's other dialogs
// (cohortUi.ConfirmDialog, CraftModeDialog); the fade is index.css's
// .loore-free-period-* (none with reduced motion). Home's empty-account
// dialog (EmptyAccountNotice) takes its look from the styles exported here.

export const overlayStyle = (light) => ({
  position: 'fixed', inset: 0, zIndex: 1100,
  background: light ? 'rgba(0,0,0,0.45)' : 'rgba(0,0,0,0.7)',
  backdropFilter: 'blur(8px)', WebkitBackdropFilter: 'blur(8px)',
  display: 'flex', alignItems: 'center', justifyContent: 'center',
  padding: '16px', boxSizing: 'border-box', overflowY: 'auto',
});

export const cardStyle = {
  position: 'relative', boxSizing: 'border-box',
  background: 'var(--bg-card)', border: '1px solid var(--border)',
  borderRadius: '12px', padding: 'clamp(1.5rem, 5vw, 2rem)',
  width: '480px', maxWidth: '100%', maxHeight: 'calc(100vh - 32px)',
  overflowY: 'auto', color: 'var(--text-primary)',
};

export const titleStyle = {
  fontFamily: 'var(--serif)', fontWeight: 400, fontSize: '1.55rem',
  lineHeight: 1.25, margin: '0 0 0.9rem', color: 'var(--text-primary)',
};

export const textStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
  lineHeight: 1.65, color: 'var(--text-secondary)', margin: '0 0 0.85rem',
};

const strongStyle = { fontWeight: 400, color: 'var(--text-primary)' };

const marksStyle = (days) => ({
  display: 'grid', gridTemplateColumns: `repeat(${days}, 1fr)`, gap: '5px',
  margin: '1.3rem 0 0.45rem',
});

const markStyle = (first) => ({
  height: '6px', borderRadius: '3px',
  background: first ? 'var(--accent)' : 'var(--border-hover)',
});

const daysNoteStyle = {
  display: 'flex', justifyContent: 'space-between', gap: '12px',
  fontFamily: 'var(--sans)', fontSize: '0.78rem', color: 'var(--text-muted)',
  marginBottom: '1.3rem',
};

export const buttonsStyle = {
  display: 'flex', gap: '0.7rem', flexWrap: 'wrap', marginTop: '1.4rem',
};

const buttonBase = {
  fontFamily: 'var(--sans)', fontSize: '0.95rem', borderRadius: '6px',
  padding: '12px 20px', minHeight: '46px', cursor: 'pointer',
  flex: '1 1 180px',
};

export const startStyle = {
  ...buttonBase, background: 'var(--accent)', color: 'var(--bg-deep)',
  border: '1px solid var(--accent)', fontWeight: 500,
};

export const notNowStyle = {
  ...buttonBase, background: 'transparent', color: 'var(--text-secondary)',
  border: '1px solid var(--border-hover)', fontWeight: 400,
};

const smallStyle = {
  fontFamily: 'var(--sans)', fontSize: '0.8rem', color: 'var(--text-muted)',
  marginTop: '1rem', lineHeight: 1.55,
};

const errorStyle = {
  fontFamily: 'var(--sans)', fontSize: '0.88rem', color: 'var(--error)',
  margin: '0.9rem 0 0',
};

export const FOCUSABLE = 'button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])';

// The prices (pages/PricingPage), in a new tab so the dialog stays where
// it is; after the price sentence in both of its forms. The web only: the
// iPhone and Android apps name no price and link to none. Styled by
// index.css's .loore-free-period-link (quiet, underlined, a visible focus).
function PricingLink() {
  return (
    <a
      className="loore-free-period-link"
      href={PRICING_PATH}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={PRICING_LINK_NEW_TAB}
    >
      {PRICING_LINK_LABEL}
    </a>
  );
}

export default function FreePeriodDialog({
  freePeriod, onStart, onNotNow, busy = false, error = null,
  reflectionOpened = true, notNowNote = null, now,
}) {
  const { theme } = useTheme();
  const cardRef = useRef(null);
  const startRef = useRef(null);
  const days = (freePeriod && freePeriod.days) || 14;
  const price = priceWords(freePeriod && freePeriod.price);

  // Focus: the primary button when the dialog opens; back where it was
  // when it closes. Escape is "Not now"; Tab stays inside the card.
  useEffect(() => {
    const before = document.activeElement;
    if (startRef.current) startRef.current.focus();
    return () => {
      if (before && typeof before.focus === 'function' && document.contains(before)) {
        try { before.focus(); } catch (e) { /* gone */ }
      }
    };
  }, []);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        if (!busy) onNotNow();
        return;
      }
      if (e.key !== 'Tab' || !cardRef.current) return;
      const items = Array.from(cardRef.current.querySelectorAll(FOCUSABLE));
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      } else if (!cardRef.current.contains(document.activeElement)) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy, onNotNow]);

  return (
    <div
      className="loore-free-period-veil"
      style={overlayStyle(theme === 'light')}
      onClick={() => { if (!busy) onNotNow(); }}
      data-testid="free-period-veil"
    >
      <div
        ref={cardRef}
        className="loore-free-period-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="free-period-title"
        aria-describedby="free-period-intro"
        style={cardStyle}
        onClick={(e) => e.stopPropagation()}
      >
        <h2 id="free-period-title" style={titleStyle}>{dialogTitle(days)}</h2>
        <p id="free-period-intro" style={textStyle}>
          {dialogIntro(freePeriod)}
          <strong style={strongStyle}>{dialogIntroStrong(days)}</strong>
        </p>
        <div style={marksStyle(days)} aria-hidden="true">
          {Array.from({ length: days }, (_, i) => (
            <i key={i} style={markStyle(i === 0)} />
          ))}
        </div>
        <div style={daysNoteStyle}>
          <span>Today</span>
          <span>{`Ends ${endDayText(days, now || new Date())}`}</span>
        </div>
        {price ? (
          <p style={textStyle}>
            {PRICE_BEFORE}
            <strong style={strongStyle}>{`${price} a month`}</strong>
            {PRICE_AFTER}
            {' '}
            <PricingLink />
          </p>
        ) : (
          <p style={textStyle}>
            {NO_PRICE_TEXT}
            {' '}
            <PricingLink />
          </p>
        )}
        <div style={buttonsStyle}>
          <button
            ref={startRef}
            type="button"
            style={{ ...startStyle, opacity: busy ? 0.7 : 1 }}
            onClick={onStart}
            disabled={busy}
          >
            {busy ? 'Starting…' : startLabel(days)}
          </button>
          <button
            type="button"
            style={notNowStyle}
            onClick={onNotNow}
            disabled={busy}
          >
            {NOT_NOW_LABEL}
          </button>
        </div>
        {error && <p role="alert" style={errorStyle}>{error}</p>}
        <div style={smallStyle}>
          {notNowNote || (isUninvited(freePeriod) ? NOT_NOW_NOTE_ACCOUNT
            : (reflectionOpened ? NOT_NOW_NOTE : NOT_NOW_NOTE_LETTER))}
        </div>
      </div>
    </div>
  );
}
