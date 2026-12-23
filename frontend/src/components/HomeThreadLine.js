import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import { lineOnHomeRequest, wroteToYou } from '../utils/circles';

// One line on Home when the other person wrote in a thread of two (one
// that Loore opened), until the thread has been opened. No count, and
// nothing for an ordinary shared entry. It is asked for again when the
// person comes back to a Home that stayed open.
export default function HomeThreadLine() {
  const { user } = useUser();
  const on = !!user?.circles_enabled;
  const [line, setLine] = useState(null);

  useEffect(() => {
    if (!on) return undefined;
    let gone = false;
    const load = () => {
      if (document.visibilityState === 'hidden') return;
      lineOnHomeRequest(api)
        .then((res) => { if (!gone) setLine(res.data?.line || null); })
        // Without an answer Home stays as it is; the entry is still
        // under "Shared with you".
        .catch(() => {});
    };
    load();
    document.addEventListener('visibilitychange', load);
    return () => {
      gone = true;
      document.removeEventListener('visibilitychange', load);
    };
  }, [on]);

  if (!on || !line) return null;
  return (
    <p role="status" data-testid="home-thread-line" style={{
      fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
      color: 'var(--text-secondary)', lineHeight: 1.6, textAlign: 'center',
      maxWidth: '520px', margin: '0 0 1.4rem', overflowWrap: 'anywhere',
    }}>
      {wroteToYou(line.username)}{' '}
      <Link to={`/node/${line.node_id}`} style={{
        display: 'inline-block', padding: '10px 8px', margin: '-10px 0',
        color: 'var(--accent)',
      }}>
        Open
      </Link>
    </p>
  );
}
