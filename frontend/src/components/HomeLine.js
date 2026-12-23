import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

/**
 * One quiet line on Home about somebody who waits for the person: what
 * `load` brings, said by `say` as {text, to, open}. It is asked for again
 * when the person comes back to a Home that stayed open. `on`: whether the
 * account has the feature at all.
 */
export default function HomeLine({ on, load, say, testId }) {
  const [line, setLine] = useState(null);

  useEffect(() => {
    if (!on) return undefined;
    let gone = false;
    const ask = () => {
      if (document.visibilityState === 'hidden') return;
      load()
        .then((res) => { if (!gone) setLine(res.data?.line || null); })
        // Without an answer Home stays as it is; what waits is still on
        // its own page.
        .catch(() => {});
    };
    ask();
    document.addEventListener('visibilitychange', ask);
    return () => {
      gone = true;
      document.removeEventListener('visibilitychange', ask);
    };
  }, [on, load]);

  if (!on || !line) return null;
  const { text, to, open } = say(line);
  return (
    <p role="status" data-testid={testId} style={{
      fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
      color: 'var(--text-secondary)', lineHeight: 1.6, textAlign: 'center',
      maxWidth: '520px', margin: '0 0 1.4rem', overflowWrap: 'anywhere',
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
