import { useEffect, useRef } from 'react';
import React from 'react';
import { Link, useLocation } from 'react-router-dom';
import api from '../../api';
import { useUser } from '../../contexts/UserContext';
import { isConversationPage } from '../../utils/cohort';

// Peter, 2026-12-01: after an invited person's first reflection,
// a banner asks whether they have seen the private profile
// Loore prepared for them from their public tweets, with a link to it. It
// goes for good once they open their profile page or dismiss it. The
// server says when (user.cohort.profile_banner, profile_seen); never over
// the Text or Voice pages, where they are in a conversation.

export const PROFILE_BANNER_TEXT = {
  question: 'Have you seen the private profile Loore prepared for you from your public tweets?',
  open: 'Open your profile',
  dismiss: 'Dismiss',
};

export default function CohortProfileBanner() {
  const { user, setUser } = useUser();
  const { pathname } = useLocation();
  const cohort = user && user.cohort;
  const sent = useRef(false);

  const done = React.useCallback(() => {
    if (sent.current) return;
    sent.current = true;
    if (setUser) {
      setUser((prev) => (prev && prev.cohort
        ? { ...prev, cohort: { ...prev.cohort, profile_seen: true, profile_banner: false } }
        : prev));
    }
    api.post('/cohort/profile-seen').catch(() => {});
  }, [setUser]);

  // Opening the profile page counts as having seen it.
  useEffect(() => {
    if (pathname === '/profile' && cohort && cohort.profile_seen === false) done();
  }, [pathname, cohort, done]);

  if (!cohort || !cohort.profile_banner) return null;
  // Before the free period starts (#849) the profile is not open yet: the
  // question waits until it is.
  if (user.free_period && user.free_period.state === 'not_started') return null;
  if (pathname === '/profile' || isConversationPage(pathname)) return null;
  return (
    <div role="region" aria-label="Your profile" style={{
      display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '10px 18px',
      padding: '10px clamp(12px, 4vw, 24px)', borderBottom: '1px solid var(--border)',
      background: 'var(--bg-card)', fontFamily: 'var(--sans)', fontWeight: 300,
      fontSize: '0.92rem', color: 'var(--text-primary)',
    }}>
      <span style={{ flex: '1 1 260px' }}>{PROFILE_BANNER_TEXT.question}</span>
      <Link to="/profile" style={{ color: 'var(--accent)', textDecoration: 'none' }}>
        {PROFILE_BANNER_TEXT.open}
      </Link>
      <button type="button" onClick={done} style={{
        background: 'transparent', border: '1px solid var(--border-hover)', borderRadius: '6px',
        minHeight: '32px', padding: '0 12px', color: 'var(--text-secondary)',
        fontFamily: 'var(--sans)', fontSize: '0.85rem', cursor: 'pointer',
      }}>
        {PROFILE_BANNER_TEXT.dismiss}
      </button>
    </div>
  );
}
