import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

/**
 * One quiet line on Home about somebody who waits for the person: what
 * `load` brings, said by `say` as {text, to, open}. It is asked for again
 * when the person comes back to a Home that stayed open. `on`: whether the
 * account has the feature at all. `onLine` hears each answer (the line, or
 * null), because Home shows one line at a time (utils/homeLine).
 */
export default function HomeLine({ on, load, say, testId, onLine, style }) {
  const [line, setLine] = useState(null);
  const shown = useRef(null);

  useEffect(() => {
    if (!on) return undefined;
    let gone = false;
    const ask = () => {
      if (document.visibilityState === 'hidden') return;
      load()
        .then((res) => {
          if (gone) return;
          shown.current = res.data?.line || null;
          setLine(shown.current);
          onLine?.(shown.current);
        })
        // Without an answer Home stays as it is; what waits is still on
        // its own page.
        .catch(() => { if (!gone) onLine?.(shown.current); });
    };
    ask();
    document.addEventListener('visibilitychange', ask);
    return () => {
      gone = true;
      document.removeEventListener('visibilitychange', ask);
    };
  }, [on, load, onLine]);

  if (!on || !line) return null;
  const { text, to, open } = say(line);
  return (
    <p role="status" data-testid={testId} style={{
      fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
      color: 'var(--text-secondary)', lineHeight: 1.6, textAlign: 'center',
      maxWidth: '520px', margin: '0 0 1.4rem', overflowWrap: 'anywhere',
      ...style,
    }}>
      {text}{' '}
      <Link to={to} style={{
        display: 'inline-block', padding: '10px 8px', margin: '-10px 0',
        color: 'var(--accent)',
      }}>
        {open}
      </Link>
    </p>
  );
}
