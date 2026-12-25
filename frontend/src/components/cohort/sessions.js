import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import api from '../../api';
import legalTerms from '../../legal/terms.json';
import { errorStyle } from './cohortUi';
import { errorSentence } from '../../utils/cohort';
import { freePeriodEnded } from '../../utils/freePeriod';
import { notLetIn } from '../../utils/subscription';
import { ChoiceCard, ChoiceRow } from './ChoiceCards';

// The private reflection an invited person starts from their letter: it
// opens in the existing Text and Voice pages.

export const SESSION_TEXT = {
  openFailed: 'Loore could not start the conversation. Try again in a moment.',
  // After the reason: the cards above are the way to try again.
  tryAgain: 'You can try again with the buttons above.',
  // The thread ends in an AI reply that will not come (tip_status).
  openingFailed: 'Loore could not write its first message.',
  replyFailed: 'Loore\'s last reply did not come through.',
  // The terms could not be agreed to on a card's press (the acceptance
  // dialog's own words, TermsModal).
  termsFailed: 'Error accepting terms. Please try again.',
};

// The account's terms are not up to date (App's condition for the
// acceptance dialog): on the letter's cards, starting the reflection
// agrees to them.
export function termsDue(user) {
  return !!(user && !user.terms_up_to_date && !user.account_blocked);
}

// The free days ended without a subscription (#849): the first reflection
// stays the person's to read, and its thread page shows "Your free days
// have ended" where the reply form was. The same condition as the thread
// page's (NodeDetail's reflectionEnded): the account is not let in and
// its free period ended. One that subscribed since, or whose
// subscription then ended ("lapsed"), writes as before.
export function reflectionReadOnly(user) {
  return notLetIn(user) && freePeriodEnded(user);
}

// The thread's last AI reply failed (the opening, or a later one): the
// page says so and asks for it again, so nobody has to find a retry
// inside the thread page.
export function replyFailed(thread) {
  return !!thread && !!thread.tip_is_ai
    && ['failed', 'cancelled'].includes(thread.tip_status);
}

/**
 * Start (or continue) the reflection in the existing Voice or Text page.
 * `knownPath` (the server's `open` path of a thread already going) opens
 * it without a request. With `terms.due` (the account's terms are not up
 * to date), the press first agrees to them (POST /terms/accept with the
 * version of terms.json, as the acceptance dialog sends it) and calls
 * `terms.onAccepted`, so that the
 * app's user says so before the thread or Voice page shows (no dialog
 * there); when that fails, `termsError` says so and nothing starts.
 */
export function useOpenReflection(onChanged, terms = {}) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState('');
  const [termsError, setTermsError] = useState('');
  const open = async (mode, knownPath) => {
    setError('');
    setTermsError('');
    if (terms.due) {
      setBusy(mode);
      try {
        await api.post('/terms/accept', { version: legalTerms.version });
      } catch (err) {
        // The server has newer Terms than this page loaded (#440): it
        // records nothing; load the page again, as the dialog does.
        if (err?.response?.status === 409
            && err.response.data?.error === 'terms_version_mismatch') {
          window.location.reload();
          return;
        }
        setTermsError(SESSION_TEXT.termsFailed);
        setBusy(null);
        return;
      }
      if (terms.onAccepted) terms.onAccepted();
    }
    if (knownPath) {
      navigate(knownPath);
      return;
    }
    setBusy(mode);
    try {
      const res = await api.post('/cohort/reflection/start', { mode });
      const paths = res.data && res.data.open;
      if (paths && paths[mode]) {
        navigate(paths[mode]);
        return;
      }
      setError((res.data && res.data.llm_error) || SESSION_TEXT.openFailed);
      if (onChanged) await onChanged();
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy(null);
  };
  return { open, busy, error, termsError };
}

export function OpenError({ text }) {
  if (!text) return null;
  return <p role="alert" style={errorStyle}>{text} {SESSION_TEXT.tryAgain}</p>;
}

/**
 * Voice and Text for the reflection, as the small cards at the end of the
 * letter (ChoiceCards), with `trailing` (the letter's Not for me) as the
 * last card of the row. `fit`: the row has as many columns as cards (a
 * page without a third card keeps them centred).
 */
export function ModeCards({ verb, voice, busy, onOpen, trailing = null, fit = false }) {
  return (
    <ChoiceRow fit={fit}>
      {voice && (
        <ChoiceCard kind="voice" disabled={!!busy} onClick={() => onOpen('voice')}
          label={busy === 'voice' ? 'Opening…' : `${verb} by voice`} />
      )}
      <ChoiceCard kind="text" disabled={!!busy} onClick={() => onOpen('text')}
        label={busy === 'text' ? 'Opening…' : `${verb} in text`} />
      {trailing}
    </ChoiceRow>
  );
}
