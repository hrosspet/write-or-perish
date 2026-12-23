import React from 'react';
import { Link } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';

// The frame of a public text page that App shows without anything of its
// own around it (no navigation bar, no dialog): the terms and privacy text
// (pages/LegalPage) and the Loore Clipper's privacy page
// (pages/ClipperPrivacyPage). "Loore" at the top leads home, or to the
// landing page for someone signed out; then the heading and the text.
// The section title's and the body text's styles of the text pages that
// have no legal JSON behind them (pages/ClipperPrivacyPage).
export const termsSectionTitleStyle = {
  color: 'var(--text-secondary)', fontWeight: 400,
  marginTop: '1.5rem', marginBottom: '0.5rem',
};
export const termsTextStyle = { color: 'var(--text-secondary)', lineHeight: 1.6 };

export default function PublicTextPage({ heading, children }) {
  const { user } = useUser();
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
        <h1 style={{
          fontFamily: 'var(--serif)', fontWeight: 300, fontSize: '1.9rem',
          marginTop: '1.5rem',
        }}>
          {heading}
        </h1>
        {children}
      </div>
    </div>
  );
}
