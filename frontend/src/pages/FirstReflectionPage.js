import React, { useEffect } from 'react';
import { Navigate } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';
import api from '../api';
import PrefillConsentCard from '../components/PrefillConsentCard';
import { AFTER_START, stepBeforeHome } from '../utils/freePeriod';
import { PREFILL_LOOKING, prefillChecking } from '../utils/tweetSeed';

// The step between "Start" and Home for a person who signed up uninvited
// (A.202; Peter, 2026-12-14: "opting in to prefill shouldn't let the users
// in until the prefill is done"): when Loore knows it has the person's
// public tweets (a bundle, or the Community Archive; the server's
// `prefill_offer`), this page asks whether to fill the account with them
// (PrefillConsentCard). While Loore is still looking it waits on a small
// progress state ("Looking for your public tweets…", a few seconds at
// most: the server stops saying "checking" after them). After a Yes the
// person stays on "Preparing your starting point…" until the material is
// in (or the server's wait limit passed), so the thread they open from
// Home reads the loaded profile and intentions. Then, after "Not now", or
// when there is nothing to ask, Home: the usual page, whose heading is the
// first sentence of the question Loore asks them first (Peter, 2026-12-22;
// hooks/useFirstQuestion).

// How often the small progress state reads the user again.
export const LOOKING_POLL_MS = 2000;

const progressPageStyle = {
  maxWidth: 520, margin: '0 auto', padding: 'clamp(2.5rem, 9vh, 5.5rem) 1.5rem 3rem',
  boxSizing: 'border-box',
};

function LookingForTweets() {
  const { setUser } = useUser();
  useEffect(() => {
    let cancelled = false;
    const timer = setInterval(async () => {
      try {
        const res = await api.get('/dashboard', { params: { profile: 0 } });
        if (!cancelled && res && res.data && res.data.user) setUser(res.data.user);
      } catch (e) {
        // A missed read is retried on the next tick.
      }
    }, LOOKING_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [setUser]);
  return (
    <p role="status" aria-live="polite" style={{
      fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
      color: 'var(--text-secondary)', textAlign: 'center', margin: 0,
    }} data-testid="prefill-looking">
      {PREFILL_LOOKING}
    </p>
  );
}

export default function FirstReflectionPage() {
  const { user } = useUser();
  if (!stepBeforeHome(user)) return <Navigate to="/" replace state={AFTER_START} />;
  return (
    <div style={progressPageStyle}>
      {prefillChecking(user) ? <LookingForTweets /> : (
        <PrefillConsentCard style={{ maxWidth: 'none' }}
          onAnswered={() => {}} onDone={() => {}} />
      )}
    </div>
  );
}
