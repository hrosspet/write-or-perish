import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ENDED_REFLECTION_BUTTON, ENDED_REFLECTION_LINE, FREE_PERIOD_EVENT,
  LIMIT_BUTTON, LIMIT_LINE, LIMIT_REASON, askToStart, fetchFreePeriod,
  freePeriodNotStarted,
} from '../utils/freePeriod';

// The first reflection's limit before the free period starts (first
// letters, #849, D4): once it is reached, Loore's reply has closed the
// reflection; the thread stays readable and the reply form (Text) or the
// record button (Voice) gives way to a button that opens the dialog.
//
// useFirstReflectionLimit: true while the person's free period has not
// started, *inReflection* holds (the page is their first reflection), and
// the server says the limit is reached (GET /free-period, asked again when
// *key* changes, e.g. after each reply), or a write was refused for it.
export function useFirstReflectionLimit(user, inReflection, key) {
  const notStarted = freePeriodNotStarted(user);
  const active = notStarted && !!inReflection;
  const [reached, setReached] = useState(false);

  useEffect(() => {
    if (!active) {
      setReached(false);
      return undefined;
    }
    let cancelled = false;
    fetchFreePeriod()
      .then((res) => {
        const refl = res && res.data && res.data.reflection;
        if (!cancelled) setReached(!!(refl && refl.usage && refl.usage.limit_reached));
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [active, key]);

  useEffect(() => {
    if (!active) return undefined;
    const onRefused = (e) => {
      if (e && e.detail && e.detail.reason === LIMIT_REASON) setReached(true);
    };
    window.addEventListener(FREE_PERIOD_EVENT, onRefused);
    return () => window.removeEventListener(FREE_PERIOD_EVENT, onRefused);
  }, [active]);

  return active && reached;
}

const boxStyle = {
  border: '1px solid var(--border)', borderRadius: '10px',
  background: 'var(--bg-card)', padding: '18px 20px',
  fontFamily: 'var(--sans)', color: 'var(--text-secondary)',
  maxWidth: '560px', boxSizing: 'border-box',
};

const lineStyle = {
  fontWeight: 300, fontSize: '0.95rem', lineHeight: 1.6, margin: '0 0 14px',
};

const buttonStyle = {
  background: 'var(--accent)', color: 'var(--bg-deep)',
  border: '1px solid var(--accent)', borderRadius: '6px',
  padding: '10px 18px', minHeight: '44px', cursor: 'pointer',
  fontFamily: 'var(--sans)', fontWeight: 500, fontSize: '0.92rem',
};

// After the free period ended without a subscription (#849): the thread
// stays readable, and in the reply form's place the subscribe page's
// words with the way to it ("/" shows only the subscribe page to such an
// account). The server refuses any new turn (`no_subscription`).
export function FirstReflectionEnded({ style }) {
  return (
    <div role="status" data-testid="first-reflection-ended" style={{ ...boxStyle, ...style }}>
      <p style={lineStyle}>{ENDED_REFLECTION_LINE}</p>
      <Link to="/" style={{ ...buttonStyle, display: 'inline-flex', alignItems: 'center', textDecoration: 'none', boxSizing: 'border-box' }}>
        {ENDED_REFLECTION_BUTTON}
      </Link>
    </div>
  );
}

// *readPath*: where the conversation is read (Voice links to its thread).
export default function FirstReflectionClosed({ readPath = null, style }) {
  return (
    <div role="status" data-testid="first-reflection-closed" style={{ ...boxStyle, ...style }}>
      <p style={lineStyle}>{LIMIT_LINE}</p>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '10px 18px' }}>
        <button type="button" style={buttonStyle} onClick={() => askToStart(LIMIT_REASON)}>
          {LIMIT_BUTTON}
        </button>
        {readPath && (
          <Link to={readPath} style={{ color: 'var(--accent)', textDecoration: 'none', fontSize: '0.9rem' }}>
            Read the conversation
          </Link>
        )}
      </div>
    </div>
  );
}
