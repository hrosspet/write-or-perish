import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import api from '../../api';
import { accentButton, plainButton, rowStyle, errorStyle } from './cohortUi';
import { errorSentence, markInterviewOpen } from '../../utils/cohort';

// The two threads an invited person starts from the letter or /cohort
// (round 3): the interview ("interview", only where the cohort offers a
// group) and the private reflection ("reflection"). Both open in the
// existing Text and Voice pages.

export const INTERVIEW_TEXT = {
  openFailed: 'Loore could not start the conversation. Try again in a moment.',
  // After the reason: the buttons above are the way to try again.
  tryAgain: 'You can try again with the buttons above.',
  comeBack: (name) => `When you are done, come back to this page with the "${name}" link at the top of the page, and press "I'm done: write the report".`,
  // The thread ends in an AI reply that will not come (tip_status).
  openingFailed: 'Loore could not write its first message.',
  replyFailed: 'Loore\'s last reply did not come through.',
};

// The thread's last AI reply failed (the opening, or a later one): the
// page says so and asks for it again, so nobody has to find a retry
// inside the thread page.
export function interviewReplyFailed(thread) {
  return !!thread && !!thread.tip_is_ai
    && ['failed', 'cancelled'].includes(thread.tip_status);
}

/**
 * Start (or continue) a thread of `kind` in the existing Voice or Text
 * page, which then shows a link back to /cohort (InterviewBackLink). Why
 * an opening failed is handed to the page (`onFailed`), because the step
 * changes once the thread exists, and it must stay on screen.
 */
export function useOpenSession(onChanged, cohortName, onFailed, kind = 'interview') {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState('');
  const [noAi, setNoAi] = useState(false);
  const go = (path) => {
    markInterviewOpen(cohortName);
    navigate(path);
  };
  const open = async (mode, knownPath) => {
    setError('');
    if (onFailed) onFailed('');
    if (knownPath) {
      go(knownPath);
      return;
    }
    setBusy(mode);
    try {
      const res = await api.post(`/cohort/${kind}/start`, { mode });
      const paths = res.data && res.data.open;
      if (paths && paths[mode]) {
        go(paths[mode]);
        return;
      }
      const reason = (res.data && res.data.llm_error) || INTERVIEW_TEXT.openFailed;
      setError(reason);
      if (onFailed) onFailed(reason);
      if (onChanged) await onChanged();
    } catch (err) {
      const data = err.response && err.response.data;
      if (data && data.code === 'ai_usage_none') setNoAi(true);
      setError(errorSentence(err));
    }
    setBusy(null);
  };
  return { open, busy, error, noAi };
}

export function OpenError({ text }) {
  if (!text) return null;
  return <p role="alert" style={errorStyle}>{text} {INTERVIEW_TEXT.tryAgain}</p>;
}

export function ModeButtons({ verb, voice, busy, onOpen, primary }) {
  return (
    <div style={rowStyle}>
      {voice && (
        <button type="button" style={primary ? accentButton : plainButton}
          disabled={!!busy} onClick={() => onOpen('voice')}>
          {busy === 'voice' ? 'Opening…' : `${verb} by voice`}
        </button>
      )}
      <button type="button" style={primary && !voice ? accentButton : plainButton}
        disabled={!!busy} onClick={() => onOpen('text')}>
        {busy === 'text' ? 'Opening…' : `${verb} in text`}
      </button>
    </div>
  );
}
