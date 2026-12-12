import React, { useEffect } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';
import TermsText from '../components/TermsText';

// /terms and /privacy: the terms and privacy text as a public page, for
// anyone, signed in or not, with no navigation bar and no acceptance
// dialog. The text is components/TermsText, the same the sign-in dialog
// shows. /privacy opens the same page at the privacy section (#privacy).
export default function TermsPage() {
  const { pathname } = useLocation();
  const { user } = useUser();
  const privacy = pathname === '/privacy';

  useEffect(() => {
    const before = document.title;
    document.title = privacy ? 'Privacy — Loore' : 'Terms & Conditions — Loore';
    return () => { document.title = before; };
  }, [privacy]);

  useEffect(() => {
    const target = privacy ? document.getElementById('privacy') : null;
    if (target && target.scrollIntoView) target.scrollIntoView();
    else window.scrollTo(0, 0);
  }, [privacy]);

  return (
    <div style={{
      minHeight: '100vh', background: 'var(--bg-deep)', color: 'var(--text-primary)',
      padding: '2rem 1.25rem 4rem', fontFamily: 'var(--sans)', fontWeight: 300,
    }}>
      <div style={{ maxWidth: 720, margin: '0 auto' }}>
        <Link to={user ? '/' : '/landing'} style={{
          fontFamily: 'var(--serif)', fontSize: '1.4rem', fontWeight: 300,
          color: 'var(--accent)', textDecoration: 'none',
        }}>Loore</Link>
        {/* /privacy has a heading of its own (the Beta walk of 2026-12-12:
            it was headed "Terms & Conditions"); the text below is the
            same, opened at its privacy section. */}
        <h1 style={{
          fontFamily: 'var(--serif)', fontWeight: 300, fontSize: '1.9rem',
          marginTop: '1.5rem',
        }}>
          {privacy ? 'Privacy' : 'Terms & Conditions'}
        </h1>
        <TermsText agreeSentence={false} />
      </div>
    </div>
  );
}
