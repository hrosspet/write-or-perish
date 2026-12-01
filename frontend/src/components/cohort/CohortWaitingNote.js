import React, { useEffect, useState } from 'react';
import api from '../../api';
import { useUser } from '../../contexts/UserContext';
import { pendingCohortCode } from '../../utils/cohort';

// On the waiting page (an account not approved yet, payments off): this
// browser keeps an invitation code from "Start the interview", but the
// account can't accept it (only approved accounts reach /cohort). The
// invitation approves the X account it was made for, so this is another
// account. One sentence says so, from the public invitation route.
export function waitingSentence(invitation) {
  if (!invitation || invitation.state !== 'open' || !invitation.cohort) return null;
  const { founder } = invitation;
  return `You opened an invitation to ${invitation.cohort.name} from ${founder}. `
    + 'This account is waiting for approval, so it can\'t accept it. The invitation is for '
    + `the X account ${founder} sent the link to: sign out, open the link again, and sign in with that X account.`;
}

// An account that came through an invitation's link without being the
// person invited (Peter, 2026-11-30): it waits on the waiting list for the
// Beta, and the founder was told (user.cohort_waitlist).
export function waitlistSentence(waitlist) {
  if (!waitlist || !waitlist.cohort) return null;
  const { cohort, founder } = waitlist;
  return `You opened ${founder}'s invitation to ${cohort}. It is for one person, so this account is on `
    + `the waiting list for the Loore Beta, and ${founder} has been told that you came through the link. `
    + `If the invitation is for you, sign out, open the link again, and sign in with the X account ${founder} sent it to.`;
}

export default function CohortWaitingNote() {
  const { user } = useUser();
  const waitlist = user && user.cohort_waitlist;
  const [sentence, setSentence] = useState(null);
  useEffect(() => {
    const code = pendingCohortCode();
    if (!code || waitlist) return undefined;
    let alive = true;
    api.get(`/invitation/${encodeURIComponent(code)}`)
      .then((res) => { if (alive) setSentence(waitingSentence(res.data)); })
      .catch(() => {});
    return () => { alive = false; };
  }, [waitlist]);
  const shown = waitlistSentence(waitlist) || sentence;
  if (!shown) return null;
  return (
    <p role="status" style={{
      fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.98rem',
      lineHeight: 1.7, color: 'var(--text-primary)', maxWidth: 480,
      margin: '0 auto 2rem', background: 'var(--bg-card)',
      border: '1px solid var(--border)', borderRadius: 12, padding: '1.2rem 1.5rem',
      textAlign: 'left',
    }}>
      {shown}
    </p>
  );
}
