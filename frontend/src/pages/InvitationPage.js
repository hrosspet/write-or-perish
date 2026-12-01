import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import TermsModal from '../components/TermsModal';
import { LetterCover, RevealMarkdown } from '../components/cohort/LetterView';
import { CohortChoice } from '../components/cohort/CohortChoice';
import { signInPath } from '../utils/destination';
import { rememberSubscription } from '../utils/subscription';
import {
  errorSentence, forgetCohortCode, forgetCohortOnSignOut, letterPath, letterShown,
  markLetterShown, pendingCohortCode, prefersReducedMotion, rememberCohortCode,
} from '../utils/cohort';

// /invitation/<code>: the founder's letter to one invited person (the
// first cohort; round 3, docs/experiments/FIRST-COHORT-ROUND3.md). Public,
// no navigation bar, readable signed out; the server records the first
// opening as a time and nothing else.
//
// The letter has three parts: the part everyone invited reads, the part
// written for this person, and a private part. Signed out (and for anyone
// but the invited account once it accepted), the private part is a fixed
// placeholder and one sentence that explains it as privacy: only the
// person it was written for can read it, once they sign in with X. The
// private text never reaches this page for anyone else (the server sends
// it only to the account that accepted the invitation, from GET
// /api/cohort/me). Signing in with X from here comes back here: the page
// accepts the invitation (after the terms), and the private part appears
// in place, followed by the two ways on (CohortChoice).
//
// The first time a part is opened on a device it is written out word by
// word, as a model's reply is; opened again, it is there in full
// (utils/cohort.letterShown). Nothing skips it. With reduced motion, or
// without storage, it is in full at once.
//
// Someone else at the link (Peter, 2026-11-30): signed out, nobody can be
// told apart, so everyone sees the same page, plus one quiet line that
// names whom the invitation is for and offers the waiting list for the
// Beta. Signed in with an account that is not the invited one, the account
// is on the waiting list at once (the page tells the server when it
// loads), and one sentence says so in place of the buttons.

const backendUrl = process.env.REACT_APP_BACKEND_URL || '';

export const INVITATION_TEXT = {
  notFound: 'This link does not lead to an invitation. Check that you copied all of it.',
  loadFailed: 'This page could not be loaded. Reload it to try again.',
  claimed: 'This invitation has been accepted.',
  claimedSignedOut: 'If you accepted it, sign in to continue.',
  declined: 'This invitation was declined.',
  closed: 'This invitation is closed.',
  justDeclined: 'You declined the invitation. Nothing more is needed from you.',
  othersJoin: 'Join the waiting list for the Beta',
  forOnePerson: 'This invitation is for one person.',
  continueLink: 'Continue',
  signIn: 'Sign in with X to read the rest',
  signInNoPrivate: 'Sign in with X to continue',
  readRest: 'Read the rest',
  continueSignedIn: 'Continue',
  opening: 'Opening the rest of your letter…',
  notForMe: 'Not for me',
};

// The cover, explained as privacy (Peter, 2026-12-01), never as a payment.
export function coverLine(handle) {
  const who = handle ? `@${handle}` : 'the person it was written for';
  return `The rest of this letter is for ${who} alone. Sign in with X, so that only you can read it. No card is asked for.`;
}

export function coverLineSignedIn() {
  return 'The rest of this letter is for you alone.';
}

export function noPrivateLine() {
  return 'Sign in with X to answer. No card is asked for.';
}

// For an account on the waiting list after coming through this link.
export function onWaitlistLine(founder) {
  return `You are on the waiting list for the Loore Beta; ${founder || 'the founder'} has been told.`;
}

// The quiet line for a visitor who is not signed in.
export function notYouLine(handle) {
  return handle ? `This invitation is for @${handle}. Not you?` : 'This invitation is for one person. Not you?';
}

// For a signed-in account that is not the invited one.
export function signOutHint(handle) {
  return handle ? `If you are @${handle}, sign out and open this link again.` : null;
}

// Sign in with X from this page: the code rides along, so that an account
// that is not the invited one waits for the founder from its first step.
export function xSignInUrl(next, code) {
  return `${backendUrl}/auth/login?next=${encodeURIComponent(next)}&cohort=${encodeURIComponent(code)}`;
}

const styles = `
  .loore-invitation {
    min-height: 100vh;
    background: var(--bg-deep);
    color: var(--text-primary);
    padding: clamp(2.5rem, 8vw, 5.5rem) clamp(1.25rem, 5vw, 2rem) 4rem;
    box-sizing: border-box;
  }
  .loore-invitation-inner {
    max-width: 36rem;
    margin: 0 auto;
  }
  .loore-invitation-mark {
    display: flex;
    align-items: center;
    gap: 10px;
    font-family: var(--serif);
    font-weight: 300;
    font-size: 1rem;
    letter-spacing: 0.3em;
    text-transform: uppercase;
    color: var(--text-muted);
    margin: 0 0 clamp(2.5rem, 7vw, 4rem);
  }
  .loore-invitation h1 {
    font-family: var(--serif);
    font-weight: 400;
    font-size: clamp(2rem, 6vw, 2.6rem);
    line-height: 1.15;
    margin: 0 0 1.75rem;
    color: var(--text-primary);
  }
  .loore-invitation h2 {
    font-family: var(--serif);
    font-weight: 400;
    font-size: 1.6rem;
    line-height: 1.2;
    margin: 0 0 0.75rem;
    color: var(--text-primary);
  }
  .loore-invitation-letter {
    font-family: var(--reading-serif);
    font-size: 1.14rem;
    line-height: 1.7;
    color: var(--text-primary);
  }
  .loore-invitation-part + .loore-invitation-part {
    margin-top: 1.6rem;
  }
  .loore-invitation-after {
    animation: looreInvitationIn 0.6s ease both;
  }
  @keyframes looreInvitationIn {
    from { opacity: 0; }
    to { opacity: 1; }
  }
  @media (prefers-reduced-motion: reduce) {
    .loore-invitation-after { animation: none; }
  }
  .loore-invitation-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    margin-top: 2rem;
  }
  .loore-invitation-btn {
    min-height: 48px;
    padding: 0 24px;
    border-radius: 6px;
    font-family: var(--sans);
    font-size: 0.98rem;
    cursor: pointer;
    transition: background 0.2s ease, border-color 0.2s ease, color 0.2s ease;
  }
  .loore-invitation-btn:disabled {
    opacity: 0.55;
    cursor: default;
  }
  .loore-invitation-btn:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 3px;
  }
  .loore-invitation-start {
    background: var(--accent);
    border: 1px solid var(--accent);
    color: var(--bg-deep);
    font-weight: 400;
  }
  .loore-invitation-start:hover:not(:disabled) {
    background: var(--accent-hover);
    border-color: var(--accent-hover);
  }
  .loore-invitation-decline {
    background: transparent;
    border: 1px solid var(--border-hover);
    color: var(--text-secondary);
    font-weight: 300;
  }
  .loore-invitation-decline:hover:not(:disabled) {
    color: var(--text-primary);
  }
  .loore-invitation-note {
    font-family: var(--sans);
    font-weight: 300;
    font-size: 0.85rem;
    line-height: 1.55;
    color: var(--text-muted);
    margin: 0.9rem 0 0;
  }
  .loore-invitation-explain {
    font-family: var(--sans);
    font-weight: 300;
    font-size: 0.98rem;
    line-height: 1.6;
    color: var(--text-secondary);
    margin: 1.6rem 0 0;
  }
  .loore-invitation-sentence {
    font-family: var(--reading-serif);
    font-size: 1.2rem;
    line-height: 1.6;
    color: var(--text-primary);
    margin: 0 0 1rem;
  }
  .loore-invitation-link {
    font-family: var(--sans);
    font-size: 0.95rem;
    color: var(--accent);
    text-decoration: none;
  }
  .loore-invitation-link:hover { text-decoration: underline; }
  .loore-invitation-quiet {
    border: 0;
    padding: 0;
    background: transparent;
    font: inherit;
    color: var(--accent);
    cursor: pointer;
    text-decoration: underline;
    text-underline-offset: 2px;
  }
  .loore-invitation-quiet:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .loore-invitation-error {
    font-family: var(--sans);
    font-weight: 300;
    font-size: 0.9rem;
    color: var(--error);
    margin: 1rem 0 0;
  }
  .loore-invitation-choice {
    margin-top: 2.75rem;
    padding-top: 2rem;
    border-top: 1px solid var(--border);
    font-family: var(--sans);
  }
`;

// <meta name="robots" content="noindex, nofollow"> while the page is open:
// the letter is about a person (the server also sends X-Robots-Tag).
function useNoIndex() {
  useEffect(() => {
    const meta = document.createElement('meta');
    meta.setAttribute('name', 'robots');
    meta.setAttribute('content', 'noindex, nofollow');
    document.head.appendChild(meta);
    return () => { meta.remove(); };
  }, []);
}

function Frame({ children }) {
  return (
    <>
      <style>{styles}</style>
      <main className="loore-invitation">
        <div className="loore-invitation-inner">
          <div className="loore-invitation-mark">
            <img src="/loore-logo-transparent.svg" alt="" style={{ height: '20px', width: 'auto', opacity: 0.7 }} />
            Loore
          </div>
          {children}
        </div>
      </main>
    </>
  );
}

// Whether a part is written out word by word now: the first time on this
// device, and not with reduced motion. Decided once per page and code.
function useFirstTime(code, part) {
  return useMemo(() => !prefersReducedMotion() && !letterShown(code, part), [code, part]);
}

export default function InvitationPage() {
  const { code } = useParams();
  const { user, loading, setUser } = useUser();
  // { state, cohort, founder, letter, has_private, for, viewer } |
  // { missing: true } | { failed: true }
  const [invitation, setInvitation] = useState(null);
  // The invited account's own invitation (GET /api/cohort/me), once it
  // accepted: the private part comes from here, and the two ways on.
  const [mine, setMine] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [declined, setDeclined] = useState(false);
  const [claiming, setClaiming] = useState(false);
  const claimTried = useRef(false);

  const animatePublic = useFirstTime(code, 'public');
  const animatePrivate = useFirstTime(code, 'private');
  const [publicDone, setPublicDone] = useState(!animatePublic);
  const [privateDone, setPrivateDone] = useState(!animatePrivate);

  useNoIndex();

  const loadMine = useCallback(() => api.get('/cohort/me')
    .then((res) => {
      const inv = res.data && res.data.invitation;
      setMine(inv && inv.code === code ? inv : null);
    })
    .catch(() => {}), [code]);

  useEffect(() => {
    let alive = true;
    setInvitation(null);
    api.get(`/invitation/${encodeURIComponent(code)}`)
      .then((res) => { if (alive) setInvitation(res.data); })
      .catch((err) => {
        if (!alive) return;
        setInvitation(err.response && err.response.status === 404
          ? { missing: true } : { failed: true });
      });
    return () => { alive = false; };
  }, [code]);

  const viewer = invitation && invitation.viewer;
  const acceptedByMe = !!(invitation && invitation.state === 'claimed' && viewer && viewer.invited);

  const haveMine = !!mine;
  useEffect(() => {
    if (acceptedByMe && user && !haveMine) loadMine();
  }, [acceptedByMe, user, haveMine, loadMine]);

  // Signed in with an account that is not the invited one and not let in:
  // the page tells the server once, and the account is on the waiting list
  // at once (Peter, 2026-11-30). A POST of the page's own, never the GET
  // (which another site could make a browser send).
  const shouldJoin = !!(viewer && !viewer.invited && !viewer.founder
    && !viewer.let_in && !viewer.on_waitlist);
  useEffect(() => {
    if (!shouldJoin) return undefined;
    let alive = true;
    api.post(`/invitation/${encodeURIComponent(code)}/waitlist`, {})
      .then((res) => {
        if (alive && res.data && res.data.viewer) {
          setInvitation((inv) => ({ ...inv, viewer: res.data.viewer }));
        }
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [shouldJoin, code]);

  useEffect(() => {
    document.title = invitation && invitation.cohort
      ? `${invitation.cohort.name} · Loore` : 'An invitation · Loore';
  }, [invitation]);

  const refreshUser = useCallback(() => api.get('/dashboard', { params: { profile: 0 } })
    .then((res) => {
      if (res.data && res.data.user && setUser) {
        rememberSubscription(res.data.user);
        setUser(res.data.user);
      }
    })
    .catch(() => {}), [setUser]);

  // Accepting the invitation: the invited account, signed in, after the
  // terms. The private part then comes from /api/cohort/me.
  const claim = useCallback(async () => {
    setClaiming(true);
    setError('');
    try {
      const res = await api.post('/cohort/claim', { code });
      forgetCohortCode();
      setMine(res.data.invitation);
      setInvitation((inv) => ({ ...inv, state: 'claimed' }));
      await refreshUser();
    } catch (err) {
      const status = err.response && err.response.status;
      if (status && status >= 400 && status < 500) forgetCohortCode();
      setError(errorSentence(err));
    }
    setClaiming(false);
  }, [code, refreshUser]);

  const termsDue = !!(user && !user.terms_up_to_date && !user.account_blocked);
  const invitedOpen = !!(invitation && invitation.state === 'open' && viewer && viewer.invited);
  // Back from Sign in with X (the code was kept when it started): accept
  // at once, once the terms are accepted.
  useEffect(() => {
    if (!invitedOpen || termsDue || claimTried.current) return;
    if (pendingCohortCode() !== code) return;
    claimTried.current = true;
    claim();
  }, [invitedOpen, termsDue, code, claim]);

  const signIn = () => {
    setError('');
    rememberCohortCode(code);
    window.location.href = xSignInUrl(letterPath(code), code);
  };

  const joinSignedOut = () => {
    window.location.href = xSignInUrl('/alpha-thank-you', code);
  };

  const decline = async () => {
    setBusy(true);
    setError('');
    try {
      await api.post(`/invitation/${encodeURIComponent(code)}/decline`);
      // A code kept by an earlier sign-in has nothing left to do.
      forgetCohortCode();
      setDeclined(true);
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy(false);
  };

  const onPublicDone = useCallback(() => {
    markLetterShown(code, 'public');
    setPublicDone(true);
  }, [code]);
  const onPrivateDone = useCallback(() => {
    markLetterShown(code, 'private');
    setPrivateDone(true);
  }, [code]);

  const terms = termsDue && (
    <TermsModal onAccepted={() => { if (setUser) setUser({ ...user, terms_up_to_date: true }); }} />
  );

  if (!invitation) return <Frame />;

  if (invitation.missing || invitation.failed) {
    return (
      <Frame>
        <p className="loore-invitation-sentence">
          {invitation.missing ? INVITATION_TEXT.notFound : INVITATION_TEXT.loadFailed}
        </p>
      </Frame>
    );
  }

  if (declined) {
    return (
      <Frame>
        <p className="loore-invitation-sentence">{INVITATION_TEXT.justDeclined}</p>
      </Frame>
    );
  }

  // Someone else, signed in, at an invitation accepted already: they are
  // on the waiting list as on an open one, and the page says so (no way
  // into the group).
  const otherViewer = viewer && !viewer.invited && !viewer.founder;
  if (invitation.state === 'claimed' && otherViewer) {
    return (
      <Frame>
        <p className="loore-invitation-sentence">
          {INVITATION_TEXT.claimed}
          {viewer.on_waitlist ? ` ${onWaitlistLine(invitation.founder)}` : ''}
        </p>
        {viewer.on_waitlist && (
          <Link className="loore-invitation-link" to="/">{INVITATION_TEXT.continueLink}</Link>
        )}
      </Frame>
    );
  }

  if (invitation.state === 'claimed' && !acceptedByMe) {
    return (
      <Frame>
        <p className="loore-invitation-sentence">{INVITATION_TEXT.claimed}</p>
        {!loading && (user ? (
          <Link className="loore-invitation-link" to="/cohort">
            Open {invitation.cohort ? invitation.cohort.name : 'the group'}
          </Link>
        ) : (
          <Link className="loore-invitation-link" to={signInPath('/cohort')}>
            {INVITATION_TEXT.claimedSignedOut}
          </Link>
        ))}
      </Frame>
    );
  }

  if (invitation.state === 'declined' || invitation.state === 'closed') {
    return (
      <Frame>
        <p className="loore-invitation-sentence">
          {invitation.state === 'declined' ? INVITATION_TEXT.declined : INVITATION_TEXT.closed}
        </p>
      </Frame>
    );
  }

  const { cohort, founder } = invitation;
  const handle = invitation.for || null;
  const shared = cohort ? cohort.about : null;
  // The invited account that accepted: the letter as it reads now.
  const letter = mine ? mine.letter : invitation.letter;
  const privateText = mine ? mine.letter_private : null;
  const hasPrivate = mine ? !!mine.letter_private : !!invitation.has_private;

  const publicParts = [
    { key: 'shared', text: shared, className: 'loore-invitation-part' },
    { key: 'personal', text: letter, className: 'loore-invitation-part' },
  ];

  let after = null;
  if (acceptedByMe && !mine) {
    after = <p className="loore-invitation-note">{INVITATION_TEXT.opening}</p>;
  } else if (mine) {
    after = (
      <>
        {privateText && (
          <div className="loore-invitation-letter loore-invitation-part" style={{ marginTop: '1.6rem' }}>
            <RevealMarkdown testId="letter-private" part="private" animate={animatePrivate}
              onDone={onPrivateDone}
              parts={[{ key: 'private', text: privateText, className: 'loore-invitation-part' }]} />
          </div>
        )}
        {(privateDone || !privateText) && (
          <div className="loore-invitation-choice loore-invitation-after">
            <CohortChoice inv={mine} user={user} onChanged={loadMine} />
            <div className="loore-invitation-actions">
              <button type="button" className="loore-invitation-btn loore-invitation-decline"
                onClick={decline} disabled={busy}>
                {INVITATION_TEXT.notForMe}
              </button>
            </div>
          </div>
        )}
      </>
    );
  } else if (viewer && viewer.founder) {
    after = (
      <div className="loore-invitation-after">
        {hasPrivate && <LetterCover />}
        <p className="loore-invitation-note">
          You sent this invitation. {handle ? `@${handle}` : 'The person it is for'} reads
          the rest after signing in with X, and then chooses between a private
          reflection and the interview, or Not for me.
        </p>
      </div>
    );
  } else if (viewer && !viewer.invited) {
    const hint = signOutHint(handle);
    after = (
      <div className="loore-invitation-after">
        {hasPrivate && <LetterCover />}
        <div style={{ marginTop: '2rem' }}>
          <p className="loore-invitation-sentence">
            {INVITATION_TEXT.forOnePerson}
            {viewer.on_waitlist ? ` ${onWaitlistLine(founder)}` : ''}
          </p>
          {viewer.on_waitlist && (
            <Link className="loore-invitation-link" to="/">{INVITATION_TEXT.continueLink}</Link>
          )}
          {hint && (
            <p className="loore-invitation-note">
              {hint}{' '}
              <a className="loore-invitation-link" href={`${backendUrl}/auth/logout`}
                onClick={forgetCohortOnSignOut}>Sign out</a>
            </p>
          )}
        </div>
      </div>
    );
  } else {
    // Signed out, or the invited account before it accepted.
    const signedIn = !!(viewer && viewer.invited);
    after = (
      <div className="loore-invitation-after">
        {hasPrivate && <LetterCover />}
        {(hasPrivate || !signedIn) && (
          <p className="loore-invitation-explain">
            {!hasPrivate ? noPrivateLine()
              : signedIn ? coverLineSignedIn() : coverLine(handle)}
          </p>
        )}
        <div className="loore-invitation-actions">
          {signedIn ? (
            <button type="button" className="loore-invitation-btn loore-invitation-start"
              onClick={claim} disabled={claiming || termsDue}>
              {claiming ? INVITATION_TEXT.opening
                : hasPrivate ? INVITATION_TEXT.readRest : INVITATION_TEXT.continueSignedIn}
            </button>
          ) : (
            // Not while the session loads: a signed-in person needs no
            // second sign-in.
            <button type="button" className="loore-invitation-btn loore-invitation-start"
              onClick={signIn} disabled={busy || loading}>
              {hasPrivate ? INVITATION_TEXT.signIn : INVITATION_TEXT.signInNoPrivate}
            </button>
          )}
          <button type="button" className="loore-invitation-btn loore-invitation-decline"
            onClick={decline} disabled={busy}>
            {INVITATION_TEXT.notForMe}
          </button>
        </div>
        {!viewer && !user && !loading && (
          <p className="loore-invitation-note">
            {notYouLine(handle)}{' '}
            <button type="button" className="loore-invitation-quiet" onClick={joinSignedOut}>
              {INVITATION_TEXT.othersJoin}
            </button>.
          </p>
        )}
      </div>
    );
  }

  return (
    <Frame>
      {terms}
      <h1>A letter from {founder}</h1>
      <div className="loore-invitation-letter">
        <RevealMarkdown testId="letter-public" parts={publicParts}
          animate={animatePublic} onDone={onPublicDone} />
      </div>
      {publicDone && after}
      {error && <p role="alert" className="loore-invitation-error">{error}</p>}
    </Frame>
  );
}
