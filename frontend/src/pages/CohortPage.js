import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import SubscribePage from './SubscribePage';
import CohortGroup from '../components/cohort/CohortGroup';
import {
  StartStep, InterviewStep, ReportStep, CallStep, ReflectStep,
} from '../components/cohort/CohortSteps';
import {
  StepList, pageStyle, h1Style, textStyle, smallStyle, errorStyle, linkStyle,
} from '../components/cohort/cohortUi';
import {
  STEP, cohortStep, claimRefusalIsFinal, dayText, errorSentence,
  forgetCohortCode, forgetCohortOnSignOut, isLiveInvitation, letterPath,
  markCohortShown, pendingCohortCode, rememberCohortCode,
} from '../utils/cohort';
import { rememberSubscription } from '../utils/subscription';

// /cohort (the first cohort, docs/experiments/FIRST-COHORT.md): one page
// that shows the person's current step and only that step's action, from
// GET /api/cohort/me (utils/cohort.cohortStep). A code kept by the
// invitation page is claimed here first. `bare`: the account is not let
// in yet (payments on, no subscription), so the page only claims the
// invitation, which can let it in; anything else is the subscribe page.

const backendUrl = process.env.REACT_APP_BACKEND_URL || '';

export const COHORT_TEXT = {
  none: 'You have no invitation to a group.',
  declined: 'You declined this invitation.',
  closed: 'This invitation is closed.',
  claiming: 'Opening your invitation…',
  claimNotFound: 'This invitation link does not work. Open the link you were sent again.',
  loadFailed: 'This page could not be loaded. Reload it to try again.',
  // The routes answer 404 while the experiment is switched off.
  unavailable: 'This page is not available.',
};

// The claim refusals that a sign-in with another X account can answer.
const SIGN_IN_AGAIN = new Set(['cohort_sign_in_with_x', 'cohort_wrong_account']);

/**
 * Why an account that accepted its invitation is still not let in
 * (payments on): one sentence above the subscribe page, from the cohort's
 * free period. Null when there is nothing to explain.
 */
export function notLetInSentence(inv, today = new Date()) {
  if (!isLiveInvitation(inv) || !inv.cohort) return null;
  const { name, founder, free_until: freeUntil } = inv.cohort;
  if (!freeUntil) {
    return `You accepted the invitation to ${name}, but its free period is not set yet, so for now Loore asks for a subscription. Reply to ${founder}'s message on X to ask about it.`;
  }
  const todayDay = today.toISOString().slice(0, 10);
  if (freeUntil < todayDay) {
    return `You accepted the invitation to ${name}. Its free period ended on ${dayText(freeUntil)}, so Loore now asks for a subscription.`;
  }
  return `You accepted the invitation to ${name}, but this account is not let in yet. Reload the page; if this stays, reply to ${founder}'s message on X.`;
}

export default function CohortPage({ bare = false }) {
  const { user, setUser } = useUser();
  const location = useLocation();
  const navigate = useNavigate();
  // A code in the address: the invitation page could not keep it in this
  // browser (some private windows).
  const urlCode = new URLSearchParams(location.search).get('code');
  const [pendingCode, setPendingCode] = useState(() => {
    if (urlCode) {
      rememberCohortCode(urlCode);
      return urlCode;
    }
    return pendingCohortCode();
  });
  const [me, setMe] = useState(null);
  const [loadError, setLoadError] = useState('');
  const [claimError, setClaimError] = useState(null);
  const claimedCode = useRef(null);
  // The call step opened the report's editor to send it after all.
  const [reviewing, setReviewing] = useState(false);
  // Why opening the interview failed: kept here, because the step changes
  // once the thread exists (StartStep → InterviewStep).
  const [openError, setOpenError] = useState('');

  useEffect(() => { markCohortShown(); }, []);

  const load = useCallback(() => api.get('/cohort/me')
    .then((res) => { setMe(res.data); })
    .catch((err) => setLoadError(err && err.response && err.response.status === 404
      ? COHORT_TEXT.unavailable : COHORT_TEXT.loadFailed)), []);

  useEffect(() => { load(); }, [load]);

  // The user again, after a claim: the server now names the cohort, turns
  // Circles on and may let the account in for the free period.
  const refreshUser = useCallback(() => api.get('/dashboard', { params: { profile: 0 } })
    .then((res) => {
      if (res.data && res.data.user) {
        rememberSubscription(res.data.user);
        setUser(res.data.user);
      }
    })
    .catch(() => {}), [setUser]);

  const step = cohortStep(me, pendingCode);

  useEffect(() => {
    // A kept code next to a live invitation has done its work (or belongs
    // to another invitation, which this account can't accept as well).
    if (me && pendingCode && isLiveInvitation(me.invitation)) {
      forgetCohortCode();
      setPendingCode(null);
    }
  }, [me, pendingCode]);

  useEffect(() => {
    if (step !== STEP.CLAIM || claimedCode.current === pendingCode) return;
    claimedCode.current = pendingCode;
    const claiming = pendingCode;
    api.post('/cohort/claim', { code: claiming })
      .then(async (res) => {
        forgetCohortCode();
        // The user first ("Opening your invitation…" stays meanwhile): an
        // account let in by the claim leaves the subscribe page behind.
        await refreshUser();
        setPendingCode(null);
        // Round 3: after sign-in the person lands on their letter, where
        // the private part shows in place and the two ways on follow.
        if (!bare) {
          navigate(letterPath(claiming), { replace: true });
          return;
        }
        if (urlCode) navigate('/cohort', { replace: true });
        setMe((current) => ({
          owner_of: [], ...(current || {}), invitation: res.data.invitation,
        }));
      })
      .catch((err) => {
        const status = err.response && err.response.status;
        const code = err.response && err.response.data && err.response.data.code;
        if (claimRefusalIsFinal(status)) forgetCohortCode();
        setPendingCode(null);
        if (urlCode) navigate('/cohort', { replace: true });
        setClaimError({
          text: status === 404 ? COHORT_TEXT.claimNotFound : errorSentence(err),
          signInAgain: SIGN_IN_AGAIN.has(code),
        });
      });
  }, [step, pendingCode, urlCode, navigate, refreshUser, bare]);

  const inv = me && me.invitation;
  useEffect(() => {
    if (inv && inv.cohort && step !== STEP.GROUP) document.title = `${inv.cohort.name} · Loore`;
  }, [inv, step]);

  const onChanged = useCallback(async () => {
    await load();
    await refreshUser();
  }, [load, refreshUser]);

  if (bare && step !== STEP.CLAIM && step !== STEP.LOADING && !claimError && !loadError) {
    const why = notLetInSentence(inv);
    return (
      <>
        {why && (
          <div style={{ ...pageStyle, paddingBottom: 0 }}>
            <p role="status" style={{ ...textStyle, color: 'var(--text-primary)' }}>{why}</p>
          </div>
        )}
        <SubscribePage />
      </>
    );
  }

  const claimErrorBlock = claimError && (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
      <p role="alert" style={{ ...textStyle, color: 'var(--text-primary)' }}>{claimError.text}</p>
      {claimError.signInAgain && (
        <p style={smallStyle}>
          <a href={`${backendUrl}/auth/logout`} style={linkStyle}
            onClick={forgetCohortOnSignOut}>Sign out</a>, then open the
          invitation link again and sign in with the X account it names.
        </p>
      )}
      {bare && !claimError.signInAgain && (
        <Link to="/" style={linkStyle}>Continue to Loore</Link>
      )}
    </div>
  );

  let body;
  if (loadError) {
    body = <p role="alert" style={errorStyle}>{loadError}</p>;
  } else if (step === STEP.LOADING) {
    body = <p style={smallStyle}>Loading…</p>;
  } else if (step === STEP.CLAIM) {
    body = <p role="status" style={textStyle}>{COHORT_TEXT.claiming}</p>;
  } else if (step === STEP.GROUP) {
    body = <CohortGroup user={user} letterCode={inv && isLiveInvitation(inv) ? inv.code : null} />;
  } else if (step === STEP.NONE) {
    body = claimErrorBlock || <p style={textStyle}>{COHORT_TEXT.none}</p>;
  } else if (step === STEP.DECLINED || step === STEP.CLOSED) {
    body = (
      <>
        {claimErrorBlock}
        <p style={textStyle}>{step === STEP.DECLINED ? COHORT_TEXT.declined : COHORT_TEXT.closed}</p>
      </>
    );
  } else {
    const shown = reviewing && step === STEP.CALL ? STEP.REPORT : step;
    const Step = {
      [STEP.START]: StartStep,
      [STEP.REFLECT]: ReflectStep,
      [STEP.INTERVIEW]: InterviewStep,
      [STEP.REPORT]: ReportStep,
      [STEP.CALL]: CallStep,
    }[shown];
    body = (
      <>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
          <h1 style={h1Style}>{inv.cohort.name}</h1>
          <StepList step={shown} />
        </div>
        <Step inv={inv} user={user} onChanged={onChanged}
          openError={openError} onOpenFailed={setOpenError}
          onReview={() => setReviewing(true)}
          onSent={() => setReviewing(false)}
          onBack={reviewing ? () => setReviewing(false) : null} />
      </>
    );
  }

  return <div style={pageStyle} data-step={step}>{body}</div>;
}
