import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import api from '../../api';
import { errorStyle } from './cohortUi';
import { errorSentence } from '../../utils/cohort';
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
};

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
 * it without a request.
 */
export function useOpenReflection(onChanged) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState('');
  const open = async (mode, knownPath) => {
    setError('');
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
  return { open, busy, error };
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
