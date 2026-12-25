import React, {
  useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState,
} from 'react';
import { Link, Navigate, useParams } from 'react-router-dom';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import TermsLinks from '../components/TermsLinks';
import { LetterCover, RevealMarkdown } from '../components/cohort/LetterView';
import { LetterQuotes, splitQuotes } from '../components/cohort/LetterQuotes';
import { ReflectionChoice } from '../components/cohort/ReflectionChoice';
import { ChoiceCard } from '../components/cohort/ChoiceCards';
import { LinkPreviews } from '../components/cohort/LinkPreviews';
import { leadInPart, withPreparedNote } from '../components/cohort/letterLinks';
import { useLetterTracking } from '../components/cohort/letterTracking';
import { replyFailed } from '../components/cohort/sessions';
import { ConfirmDialog, plainButton } from '../components/cohort/cohortUi';
import { rememberSubscription } from '../utils/subscription';
import {
  errorSentence, forgetCohortCode, forgetCohortOnSignOut, forgetReadingPlace, letterPath,
  letterShown, markLetterShown, pendingCohortCode, prefersReducedMotion, readingPlace,
  readingPlaceTop, rememberCohortCode, rememberReadingPlace, xSignInUrl,
} from '../utils/cohort';

// /invitation/<code>: the founder's letter to one invited person (first
// letters, docs/experiments/FIRST-LETTERS.md). Public, no navigation bar,
// readable signed out. How the letter is read (each visit, how far and how
// long, the cards and links, the choice at the end) goes to the founder's
// reading record (letterTracking.js), never anything the reader writes.
//
// The letter has three parts: the opening (this invitation's own, made
// from the cohort's template and edited by the founder), the part written
// for this person, and a private part. Signed out (and for anyone
// but the invited account once it accepted), the private part is a fixed
// placeholder and one sentence that explains it as privacy: only the
// person it was written for can read it, once they sign in with X. The
// private text never reaches this page for anyone else (the server sends
// it only to the account that accepted the invitation, from GET
// /api/cohort/me). Signing in with X from here comes back here, to the
// place the reader left (utils/cohort.readingPlace): the page accepts the
// invitation, and the private part appears in place, followed by the
// private reflection (ReflectionChoice) with Not for me beside it. No terms
// dialog stands before the letter (the first-visit stories, 2026-12-14): a
// line under Sign in with X links them, and starting the reflection agrees
// to them (ReflectionChoice); every other page still shows the dialog
// (App).
// Not for me is offered only after the sign-in (Peter, 2026-12-04: anyone
// holding the link could otherwise decline someone else's invitation); the
// server refuses it signed out.
//
// A link in the letter shows a card on hover (LinkPreviews): the cards are
// the server's, for this letter only (GET /api/invitation/<code>/previews:
// the cards of the parts this reader may read), never part of the app;
// without them the page shows none.
//
// The first time a part is opened on a device it is written out word by
// word, as a model's reply is; opened again, it is there in full
// (utils/cohort.letterShown). Nothing skips it. With reduced motion, or
// without storage, it is in full at once.
//
// Someone else at the link (Peter, 2026-11-30): signed out, nobody can be
// told apart, so everyone sees the same page. Signed in with an account
// that is not the invited one (Peter, 2026-12-04: "this should be said
// when somebody else tries to log in with X"), the panel over the covered
// part says whom the invitation is for; the account is on the waiting list
// at once (the page tells the server when it loads), and the panel says
// so, with the way to the waiting list.

const backendUrl = process.env.REACT_APP_BACKEND_URL || '';

export const INVITATION_TEXT = {
  notFound: 'This link does not lead to an invitation. Check that you copied all of it.',
  loadFailed: 'This page could not be loaded. Reload it to try again.',
  claimed: 'This invitation has been accepted.',
  // Signed out at an accepted invitation: straight to X, back to the
  // letter (the first-visit stories, 2026-12-14).
  claimedSignedOut: 'If it is yours, sign in with X to open it.',
  declined: 'This invitation was declined.',
  closed: 'This invitation is closed.',
  // Under a declined invitation, for the invited account (Peter,
  // 2026-12-08): the way to delete what Loore prepared for them.
  deleteLine: 'Loore prepared an account for you from your public tweets: this letter, a profile and a list of intentions. You can delete all of it.',
  deleteButton: 'Delete my account and everything in it',
  deleteTitle: 'Delete your account?',
  deleteConfirm: 'Delete my account',
  // An account holding nothing of the person's own goes at once (Peter,
  // 2026-12-08), after this warning.
  deleteAtOnceBody: 'Your account is deleted now, with everything in it: the letter, the profile and the '
    + 'intentions prepared from your public tweets. This cannot be undone.',
  deleteAtOnceConfirm: 'Delete it for good',
  deleteLinkSent: 'A confirmation link is on its way to your email address. The account is deleted once you open it.',
  forOnePerson: 'This invitation is for one person.',
  continueLink: 'Continue',
  signIn: 'Sign in with X to read the rest',
  signInNoPrivate: 'Sign in with X to continue',
  readRest: 'Read the rest',
  continueSignedIn: 'Continue',
  opening: 'Opening the rest of your letter…',
  notForMe: 'Not for me',
  founderAdmin: 'Its state is in Admin → Cohorts',
};

// The cover, explained as privacy (Peter, 2026-12-01), never as a payment.
export function coverLine(handle) {
  const who = handle ? `@${handle}` : 'the person it was written for';
  return `The rest of this letter is private for ${who}.`;
}

export function coverLineSignedIn() {
  return 'The rest of this letter is private for you.';
}

export function noPrivateLine() {
  return 'Sign in with X to answer.';
}

// For an account on the waiting list after coming through this link.
export function onWaitlistLine(founder) {
  return `You are on the waiting list for the Loore Beta; ${founder || 'the founder'} has been told.`;
}

// For a signed-in account that is not the invited one, in the panel over
// the covered part.
export function forSomeoneElseLine(handle) {
  return handle ? `This invitation is for @${handle}.` : 'This invitation is for one person.';
}

// For a signed-in account that is not the invited one.
export function signOutHint(handle) {
  return handle ? `If you are @${handle}, sign out and open this link again.` : null;
}

// Sign in with X from this page (utils/cohort.xSignInUrl): the code rides
// along.
export { xSignInUrl };

const styles = `
  .loore-invitation {
    min-height: 100vh;
    background: var(--bg-deep);
    color: var(--text-primary);
    padding: clamp(2.5rem, 8vw, 5.5rem) clamp(1.25rem, 5vw, 2rem) 4rem;
    box-sizing: border-box;
  }
  .loore-invitation-inner {
    max-width: 44rem;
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
    margin-top: 0.9em;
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
  .loore-invitation-panel-line {
    font-family: var(--sans);
    font-weight: 300;
    font-size: 1rem;
    line-height: 1.6;
    color: var(--text-primary);
    margin: 0;
  }
  .loore-cover-panel .loore-invitation-actions {
    margin-top: 1.15rem;
  }
  .loore-cover-panel .loore-invitation-btn {
    flex: 1 1 auto;
  }
  .loore-cover-panel .loore-invitation-note {
    margin-top: 0.8rem;
  }
  .loore-cover-panel > .loore-invitation-link {
    display: inline-block;
    margin-top: 0.7rem;
  }
  .loore-invitation-choice {
    margin-top: 2.75rem;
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

// How long the page waits for its fonts before it shows itself at the
// reading place kept through the sign-in (it is laid out, hidden, until
// then, so that it does not show at its top first and then jump).
const READING_PLACE_WAIT_MS = 1500;

// `hidden`: laid out but not shown yet (the reading place is being
// restored).
/** What the delete dialog says: what goes, and the days it can be undone. */
export function deleteBody(days) {
  return `Your account is hidden at once and deleted after ${days} days: the letter, the profile and the intentions `
    + 'prepared from your public tweets, and anything you wrote or said in Loore. '
    + `Signing in again within those ${days} days brings it back.`;
}

/**
 * Said when the server no longer deletes the account at once (something of
 * the person's own arrived since the page loaded): the next press is the
 * account's own deletion, with its days.
 */
export function deleteNotAtOnce(days) {
  return `Your account now holds something of your own, so it is not deleted at once: it gets ${days} days `
    + 'to undo the deletion. Press the button again to go on.';
}

/**
 * Under "This invitation was declined.", for the invited account: delete
 * the account and everything prepared for it. `atOnce` (the server's
 * `delete_at_once`, from the letter's `viewer` or the decline's answer:
 * the account has no email address and holds nothing of the person's
 * own): deleted now, for good, after a warning that this cannot be
 * undone (POST /invitation/<code>/delete-account; the server checks the
 * rule again). Otherwise, or when the server answers that the rule no
 * longer holds, through the account's own deletion (the Account page's,
 * POST /account/delete), with its days to undo it.
 */
function DeleteAfterDecline({ user, code, atOnce: atOnceAtLoad }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [atOnce, setAtOnce] = useState(!!atOnceAtLoad);
  const [linkSent, setLinkSent] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  const days = (user.account_deletion && user.account_deletion.grace_days) || 30;
  const confirm = async () => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      if (atOnce) {
        await api.post(`/invitation/${encodeURIComponent(code)}/delete-account`, { confirm: user.username });
        // Signed out on the server: a full load drops the app's state.
        window.location.assign('/account-deleted?now=1');
        return;
      }
      const res = await api.post('/account/delete', { confirm: user.username });
      if (res.data && res.data.status === 'scheduled') {
        // Signed out on the server: a full load drops the app's state.
        window.location.assign(`/account-deleted?on=${encodeURIComponent(res.data.delete_on || '')}`);
        return;
      }
      setLinkSent(true);
    } catch (err) {
      const data = err && err.response && err.response.data;
      if (atOnce && data && data.code === 'cohort_delete_not_at_once') {
        // Nothing was deleted. The next press asks again, with the days.
        setAtOnce(false);
        setNotice(deleteNotAtOnce(days));
      } else {
        setError(errorSentence(err));
      }
    }
    setBusy(false);
    setOpen(false);
  };
  if (linkSent) return <p className="loore-invitation-sentence">{INVITATION_TEXT.deleteLinkSent}</p>;
  return (
    <div data-testid="delete-after-decline" style={{ marginTop: '1.6em' }}>
      <p className="loore-invitation-sentence" style={{ fontSize: '1rem' }}>{INVITATION_TEXT.deleteLine}</p>
      <button type="button" style={plainButton} onClick={() => setOpen(true)}>
        {INVITATION_TEXT.deleteButton}
      </button>
      {notice && <p role="status" className="loore-invitation-sentence" style={{ fontSize: '0.95rem' }}>{notice}</p>}
      {error && <p role="alert" className="loore-invitation-sentence" style={{ fontSize: '0.95rem', color: 'var(--error)' }}>{error}</p>}
      <ConfirmDialog open={open} title={INVITATION_TEXT.deleteTitle}
        body={atOnce ? INVITATION_TEXT.deleteAtOnceBody : deleteBody(days)}
        confirmLabel={atOnce ? INVITATION_TEXT.deleteAtOnceConfirm : INVITATION_TEXT.deleteConfirm}
        busy={busy} onClose={close} onConfirm={confirm} />
    </div>
  );
}

function Frame({ children, hidden = false }) {
  return (
    <>
      <style>{styles}</style>
      <main className="loore-invitation" style={hidden ? { visibility: 'hidden' } : undefined}>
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

// The parts of the letter anyone with the link reads while it is open. The
// quotes in the opening show as a row of cards (Peter, 2026-12-04); the
// text around them as it is.
function publicPartsOf(shared, letter) {
  const split = splitQuotes(shared);
  // Right before the part written for the person, the page's own line
  // with its note on "public tweets" (A.218, letterLinks.js); none
  // without that part.
  const leadIn = leadInPart(letter, 'loore-invitation-part');
  const personal = [
    ...(leadIn ? [leadIn] : []),
    { key: 'personal', text: letter, className: 'loore-invitation-part' },
  ];
  return split ? [
    { key: 'shared', text: split.before, className: 'loore-invitation-part' },
    { key: 'quotes', node: <LetterQuotes quotes={split.quotes} />, className: 'loore-invitation-part' },
    { key: 'shared-after', text: split.after, className: 'loore-invitation-part' },
    ...personal,
  ] : [
    { key: 'shared', text: shared, className: 'loore-invitation-part' },
    ...personal,
  ];
}

/**
 * Under "This invitation was declined." or "is closed.", for the person who
 * had accepted it: their letter, to read and nothing else (the Terms say
 * that they still can). `inv` is their own invitation (GET /api/cohort/me).
 */
function LetterToRead({ inv, previews }) {
  return (
    <section data-testid="letter-to-read" style={{ marginTop: '3rem' }}>
      <LinkPreviews table={previews && previews.links}
        notes={withPreparedNote(previews && previews.notes)}>
        <h1>A letter from {inv.cohort.founder}</h1>
        <div className="loore-invitation-letter">
          <RevealMarkdown testId="letter-public" animate={false}
            parts={publicPartsOf(inv.opening, inv.letter)} />
        </div>
        {inv.letter_private && (
          <div className="loore-invitation-letter loore-invitation-part" style={{ marginTop: '0.9em' }}>
            <RevealMarkdown testId="letter-private" part="private" animate={false}
              parts={[{ key: 'private', text: inv.letter_private, className: 'loore-invitation-part' }]} />
          </div>
        )}
      </LinkPreviews>
    </section>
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
  // { state, cohort, founder, opening, letter, has_private, for, viewer } |
  // { missing: true } | { failed: true }
  const [invitation, setInvitation] = useState(null);
  // The invited account's own invitation (GET /api/cohort/me), once it
  // accepted: the private part comes from here, and the two ways on.
  const [mine, setMine] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // Declined on this page: { atOnce } (the decline's `delete_at_once`).
  const [declined, setDeclined] = useState(null);
  const [claiming, setClaiming] = useState(false);
  const claimTried = useRef(false);
  // The preview cards ({ links, notes }), or null: none.
  const [previews, setPreviews] = useState(null);

  const animatePublic = useFirstTime(code, 'public');
  const animatePrivate = useFirstTime(code, 'private');
  const [publicDone, setPublicDone] = useState(!animatePublic);
  const [privateDone, setPrivateDone] = useState(!animatePrivate);
  // The part anyone with the link reads: where it ends is the reading
  // place kept through Sign in with X.
  const publicRef = useRef(null);
  const [place] = useState(() => readingPlace(code));
  const [restoring, setRestoring] = useState(() => !!place);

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

  // The reading record (letterTracking.js): for everyone but the founder,
  // once the letter loaded. `trackInfo` is filled in below as the page is
  // drawn.
  const trackInfo = useRef({ parts: [], verb: 'reflect' });
  const onPreview = useLetterTracking(code, !!(invitation && !invitation.missing
    && !invitation.failed && !(viewer && viewer.founder)), trackInfo);

  // Closed or declined after they had accepted it: the letter stays theirs
  // to read. The server answers it to nobody else.
  const endedForMe = !!(invitation && viewer && viewer.invited
    && (invitation.state === 'declined' || invitation.state === 'closed'));

  const haveMine = !!mine;
  useEffect(() => {
    if ((acceptedByMe || endedForMe) && user && !haveMine) loadMine();
  }, [acceptedByMe, endedForMe, user, haveMine, loadMine]);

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

  // Read again once the invitation is accepted here: the private part's
  // cards come only to the account that accepted it.
  useEffect(() => {
    let alive = true;
    api.get(`/invitation/${encodeURIComponent(code)}/previews`)
      .then((res) => { if (alive && res.data) setPreviews(res.data); })
      .catch(() => {});
    return () => { alive = false; };
  }, [code, haveMine]);

  useEffect(() => {
    document.title = invitation && invitation.founder
      ? `A letter from ${invitation.founder} · Loore` : 'A letter · Loore';
  }, [invitation]);

  const refreshUser = useCallback(() => api.get('/dashboard', { params: { profile: 0 } })
    .then((res) => {
      if (res.data && res.data.user && setUser) {
        rememberSubscription(res.data.user);
        setUser(res.data.user);
      }
    })
    .catch(() => {}), [setUser]);

  // Accepting the invitation: the invited account, signed in. No terms
  // step stands before it (the first-visit stories, 2026-12-14): the terms
  // are agreed to when the reflection starts (ReflectionChoice), and every
  // other page still asks for them (App). The private part then comes from
  // /api/cohort/me.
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

  const invitedOpen = !!(invitation && invitation.state === 'open' && viewer && viewer.invited);
  // Back from Sign in with X (the code was kept when it started): accept
  // at once.
  useEffect(() => {
    if (!invitedOpen || claimTried.current) return;
    if (pendingCohortCode() !== code) return;
    claimTried.current = true;
    claim();
  }, [invitedOpen, code, claim]);

  // Back from Sign in with X: the end of the part read goes back where it
  // was on the screen (utils/cohort.readingPlaceTop), once the letter is
  // laid out and its fonts are in; until then the page is laid out but
  // hidden, so it never shows at its top first. No animation. Anything
  // below that end (the cover, then the rest of the letter in its place)
  // may change height without moving it.
  useLayoutEffect(() => {
    if (!restoring || !invitation) return undefined;
    const done = () => {
      forgetReadingPlace();
      setRestoring(false);
    };
    // No letter on this page (declined, closed, someone else's accepted
    // one), or its first part is being written out again: from the top.
    if (!publicRef.current || !publicDone) {
      done();
      return undefined;
    }
    const top = readingPlaceTop(place);
    const apply = () => {
      const end = publicRef.current;
      if (!end) return;
      const y = end.getBoundingClientRect().bottom + window.pageYOffset - top;
      // Two numbers, not options: no smooth scrolling (the page sets
      // none), and no option an older browser might refuse.
      window.scrollTo(0, Math.max(0, Math.round(y)));
    };
    apply();
    let live = true;
    const finish = () => {
      if (!live) return;
      live = false;
      apply();
      done();
    };
    const timer = setTimeout(finish, READING_PLACE_WAIT_MS);
    const fonts = typeof document !== 'undefined' && document.fonts && document.fonts.ready;
    if (fonts) {
      fonts.then(() => window.requestAnimationFrame(finish), finish);
    } else {
      finish();
    }
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [restoring, invitation, publicDone, place]);

  // Back to this page from X by the browser's Back button, as it was left
  // (the page kept in memory): the place kept is not needed.
  useEffect(() => {
    const onShow = (e) => { if (e.persisted) forgetReadingPlace(); };
    window.addEventListener('pageshow', onShow);
    return () => window.removeEventListener('pageshow', onShow);
  }, []);

  const signIn = (e) => {
    setError('');
    rememberCohortCode(code);
    // Where the reader is, kept for the return: the end of the part they
    // read, and the panel (or the button) they pressed.
    const end = publicRef.current;
    if (end) {
      const pressed = e && e.currentTarget;
      const holder = pressed && pressed.closest
        ? (pressed.closest('.loore-cover-panel') || pressed) : null;
      const boundary = end.getBoundingClientRect().bottom;
      rememberReadingPlace(code, {
        boundary, panel: holder ? holder.getBoundingClientRect().top : boundary,
      });
    }
    window.location.href = xSignInUrl(letterPath(code), code);
  };

  const decline = async () => {
    setBusy(true);
    setError('');
    try {
      const res = await api.post(`/invitation/${encodeURIComponent(code)}/decline`);
      // A code kept by an earlier sign-in has nothing left to do.
      forgetCohortCode();
      // What the delete button under it does: the answer says, as the
      // letter's viewer does after a reload.
      setDeclined({ atOnce: !!(res && res.data && res.data.delete_at_once) });
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy(false);
  };

  // Not for me stands under the whole letter, and the letter stays on the
  // page: what the press did is said above it, so the page goes to its top.
  useLayoutEffect(() => { if (declined) window.scrollTo(0, 0); }, [declined]);

  const onPublicDone = useCallback(() => {
    markLetterShown(code, 'public');
    setPublicDone(true);
  }, [code]);
  // A reflection's card agreed to the terms (ReflectionChoice): the app's
  // user says so before the thread or Voice page opens, so App shows no
  // acceptance dialog there.
  const onTermsAccepted = useCallback(() => {
    if (setUser) setUser((prev) => (prev ? { ...prev, terms_up_to_date: true } : prev));
  }, [setUser]);
  const onPrivateDone = useCallback(() => {
    markLetterShown(code, 'private');
    setPrivateDone(true);
  }, [code]);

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
        <p className="loore-invitation-sentence">{INVITATION_TEXT.declined}</p>
        {user && <DeleteAfterDecline user={user} code={code} atOnce={declined.atOnce} />}
        {user && mine && <LetterToRead inv={mine} previews={previews} />}
      </Frame>
    );
  }

  // Someone else, signed in, at an invitation accepted already: they are
  // on the waiting list as on an open one, and the page says so.
  const otherViewer = viewer && !viewer.invited && !viewer.founder;
  // At an open invitation they do not stay on the letter (Peter,
  // 2026-12-07): the waiting page at once, which says whom the invitation
  // is for (InvitationForSomeoneElse).
  if (invitation.state !== 'claimed' && otherViewer && viewer.on_waitlist) {
    return <Navigate to="/beta-thank-you" replace state={{ invitationFor: invitation.for || '' }} />;
  }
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
        {!loading && (user ? (viewer && viewer.founder && (
          <Link className="loore-invitation-link" to="/admin/cohorts">
            {INVITATION_TEXT.founderAdmin}
          </Link>
        )) : (
          // As the letter's own button: X with the letter as `next` and
          // the code along, not the sign-in card (whose email way would
          // make a second account). Nothing is left to claim, so no code
          // is kept for a claim.
          <a className="loore-invitation-link" href={xSignInUrl(letterPath(code), code)}>
            {INVITATION_TEXT.claimedSignedOut}
          </a>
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
        {invitation.state === 'declined' && user && viewer && viewer.invited && (
          <DeleteAfterDecline user={user} code={code} atOnce={!!viewer.delete_at_once} />
        )}
        {endedForMe && user && mine && <LetterToRead inv={mine} previews={previews} />}
      </Frame>
    );
  }

  const { founder } = invitation;
  const handle = invitation.for || null;
  // The invited account that accepted: the letter as it reads now.
  const shared = mine ? mine.opening : invitation.opening;
  const letter = mine ? mine.letter : invitation.letter;
  const privateText = mine ? mine.letter_private : null;
  const hasPrivate = mine ? !!mine.letter_private : !!invitation.has_private;

  const publicParts = publicPartsOf(shared, letter);
  const thread = (mine && mine.reflection) || {};
  trackInfo.current = {
    // The parts as RevealMarkdown draws them (an empty one is left out).
    parts: publicParts.filter((p) => p.text || p.node).map((p) => p.key),
    verb: !thread.node_id ? 'reflect' : replyFailed(thread) ? 'try_again' : 'continue',
  };
  // The covered part (Peter, 2026-12-04): the letter goes on, blurred,
  // behind a panel with what to do.
  // A refused claim or decline says so in the panel, next to the button
  // pressed: under the cover it would be a screen away.
  let errorInPanel = false;
  const covered = (panel) => {
    errorInPanel = true;
    return (
      <div className="loore-invitation-letter">
        <LetterCover>
          {panel}
          {error && <p role="alert" className="loore-invitation-error">{error}</p>}
        </LetterCover>
      </div>
    );
  };

  let after = null;
  if (acceptedByMe && !mine) {
    after = <p className="loore-invitation-note">{INVITATION_TEXT.opening}</p>;
  } else if (mine) {
    after = (
      <>
        {privateText && (
          <div className="loore-invitation-letter loore-invitation-part" style={{ marginTop: '0.9em' }}>
            <RevealMarkdown testId="letter-private" part="private" animate={animatePrivate}
              onDone={onPrivateDone}
              parts={[{ key: 'private', text: privateText, className: 'loore-invitation-part' }]} />
          </div>
        )}
        {(privateDone || !privateText) && (
          <div className="loore-invitation-choice loore-invitation-after">
            <ReflectionChoice inv={mine} user={user} onChanged={loadMine}
              onTermsAccepted={onTermsAccepted}
              trailing={(
                <ChoiceCard kind="decline" label={INVITATION_TEXT.notForMe}
                  onClick={decline} disabled={busy} />
              )} />
          </div>
        )}
      </>
    );
  } else if (viewer && viewer.founder) {
    after = (
      <div className="loore-invitation-after">
        {(() => {
          const note = (
            <p className={hasPrivate ? 'loore-invitation-panel-line' : 'loore-invitation-note'}>
              You sent this invitation. {handle ? `@${handle}` : 'The person it is for'} reads
              the rest after signing in with X, and then chooses a private
              reflection, or Not for me.
            </p>
          );
          return hasPrivate ? covered(note) : note;
        })()}
      </div>
    );
  } else if (viewer && !viewer.invited) {
    const hint = signOutHint(handle);
    const message = (
      <>
        <p className={hasPrivate ? 'loore-invitation-panel-line' : 'loore-invitation-sentence'}>
          {forSomeoneElseLine(handle)}
        </p>
        {hint && (
          <p className="loore-invitation-note">
            {hint}{' '}
            <a className="loore-invitation-link" href={`${backendUrl}/auth/logout`}
              onClick={forgetCohortOnSignOut}>Sign out</a>
          </p>
        )}
      </>
    );
    after = (
      <div className="loore-invitation-after">
        {hasPrivate ? covered(message) : <div style={{ marginTop: '2rem' }}>{message}</div>}
      </div>
    );
  } else {
    // Signed out, or the invited account before it accepted. Signed out
    // there is only the sign-in (Peter, 2026-12-04: Not for me before the
    // sign-in would let anyone holding the link decline someone else's
    // invitation). The invited account, signed in, gets
    // only "read the rest" here too (Peter, 2026-12-07); Not for me comes
    // with the choices under the whole letter.
    const signedIn = !!(viewer && viewer.invited);
    const actions = (
      <div className="loore-invitation-actions">
        {signedIn ? (
          <button type="button" className="loore-invitation-btn loore-invitation-start"
            onClick={claim} disabled={claiming}>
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
      </div>
    );
    // Under Sign in with X: where the terms are, in a new tab. Nothing is
    // asked here; the reflection's cards say when they are agreed to.
    const termsLine = !signedIn && (
      <TermsLinks className="loore-invitation-note" testId="letter-terms-links" />
    );
    after = (
      <div className="loore-invitation-after">
        {hasPrivate ? covered(
          <>
            <p className="loore-invitation-panel-line">
              {signedIn ? coverLineSignedIn() : coverLine(handle)}
            </p>
            {actions}
            {termsLine}
          </>,
        ) : (
          <>
            {!signedIn && <p className="loore-invitation-explain">{noPrivateLine()}</p>}
            {actions}
            {termsLine}
          </>
        )}
      </div>
    );
  }

  // A link in the letter (its text, the quotes, the private part) shows
  // where it goes on hover or keyboard focus (LinkPreviews; Peter,
  // 2026-12-04).
  return (
    <Frame hidden={restoring}>
      <LinkPreviews table={previews && previews.links}
        notes={withPreparedNote(previews && previews.notes)} onShow={onPreview}>
        <h1>A letter from {founder}</h1>
        <div className="loore-invitation-letter" ref={publicRef}>
          <RevealMarkdown testId="letter-public" parts={publicParts}
            animate={animatePublic} onDone={onPublicDone} />
        </div>
        {publicDone && after}
      </LinkPreviews>
      {error && !(publicDone && errorInPanel)
        && <p role="alert" className="loore-invitation-error">{error}</p>}
    </Frame>
  );
}
