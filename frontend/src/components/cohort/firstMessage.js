import React, { useCallback, useEffect, useRef, useState } from 'react';
import api from '../../api';
import { errorSentence } from '../../utils/cohort';

// The first message of an invited person's private reflection (first
// letters; the server's utils/first_reflection.py). The founder writes it,
// or has the person's own model draft it ("Draft it"), and edits it until
// the invitation is accepted. It is made into the thread in their account
// ahead of the press, with its audio, so nothing waits when they open it.

// How often a "Draft it" request is asked for while it runs.
export const DRAFT_POLL_MS = 2000;

export const FIRST_MESSAGE_TEXT = {
  label: 'The first message of their reflection',
  hint: 'What the reflection opens with, read aloud in Voice: a short welcome, that the conversation is private, '
    + 'and whether they are ready for the question prepared for them. The question is not in it: the model asks '
    + 'it, alone and word for word, once they say they are ready. "Draft it" has their own model write it from '
    + 'their profile, intentions and this letter, at their account\'s cost. Every invitation needs one: it and its audio are '
    + 'made ahead, so the person does not wait.',
  required: 'Write the first message of their reflection, or have it drafted.',
  questionRequired: 'Write the question for their reflection.',
  draft: 'Draft it',
  drafting: 'Drafting…',
  questionInside: 'The first message contains the question. The model then does not ask it again.',
};

// The first message a form starts with (Peter, 2026-12-08), with the X
// handle as typed, without the @ (it is read aloud); the same text as the server's
// first_reflection.DEFAULT_FIRST_MESSAGE.
export function defaultFirstMessage(handle) {
  const h = (handle || '').trim().replace(/^@/, '').trim();
  return `Welcome to Loore${h ? `, ${h}` : ''}. Upon reading your public tweets I noticed a question `
    + "you've been circling that I think you'd benefit from asking yourself. Are you ready for the question now?";
}

/**
 * Whether *message* holds *question* word for word. The first message
 * only asks whether the person is ready; the founder is told when it
 * asks the question itself.
 */
export function asksQuestion(message, question) {
  const q = (question || '').trim();
  return !!q && (message || '').includes(q);
}

/**
 * The line Admin -> Cohorts shows under an invitation about its first
 * message, until it is accepted (the server answers nothing of the thread
 * afterwards). Null after acceptance.
 */
export function firstMessageLine(inv) {
  if (!inv || inv.claimed_at || inv.username) return null;
  if (!inv.first_message) {
    return 'No first message yet: edit the invitation and add one.';
  }
  switch (inv.first_message_audio) {
    case 'ready': return 'First message ready in their account, with its audio.';
    case 'making': return 'First message ready in their account; its audio is being made.';
    case 'missing': return 'First message ready in their account; its audio is missing.';
    case 'stalled': return 'First message ready in their account; its audio has been on its way too long.';
    default: return 'First message ready; it is made in their account when they accept the invitation.';
  }
}

/** Whether the row offers "Make the audio again": missing, or stalled
 * (pending or being made with no change for a while: its run was lost). */
export function audioCanBeMadeAgain(inv) {
  return !!inv && ['missing', 'stalled'].includes(inv.first_message_audio);
}

/**
 * "Draft it": asks the server for a first message (POST
 * /admin/cohorts/<id>/first-message with *body*), then asks for the
 * request until it has ended. *onText* gets the text when it is done.
 */
export function useFirstMessageDraft(cohortId, onText) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const timer = useRef(null);
  const alive = useRef(true);
  const textRef = useRef(onText);
  textRef.current = onText;
  useEffect(() => () => {
    alive.current = false;
    if (timer.current) clearTimeout(timer.current);
  }, []);

  const follow = useCallback((jobId) => {
    timer.current = setTimeout(async () => {
      if (!alive.current) return;
      try {
        const res = await api.get(`/admin/cohorts/${cohortId}/first-message/${jobId}`);
        const job = res.data.job;
        if (!alive.current) return;
        if (job.state === 'drafting') {
          follow(jobId);
          return;
        }
        if (job.state === 'done') textRef.current(job.text || '', job);
        else setError(job.error || 'The first message could not be drafted.');
      } catch (err) {
        if (alive.current) setError(errorSentence(err));
      }
      if (alive.current) setBusy(false);
    }, DRAFT_POLL_MS);
  }, [cohortId]);

  const start = useCallback(async (body) => {
    setBusy(true);
    setError('');
    try {
      const res = await api.post(`/admin/cohorts/${cohortId}/first-message`, body);
      follow(res.data.job.id);
    } catch (err) {
      setError(errorSentence(err));
      setBusy(false);
    }
  }, [cohortId, follow]);

  return { start, busy, error };
}

const labelStyle = {
  display: 'block', fontFamily: 'var(--sans)', fontWeight: 400,
  fontSize: '0.85rem', color: 'var(--text-primary)', marginBottom: '6px',
};
const hintStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.8rem',
  lineHeight: 1.5, color: 'var(--text-secondary)', margin: '6px 0 0',
};
const textareaStyle = {
  width: '100%', boxSizing: 'border-box', minHeight: '110px', padding: '10px 12px',
  borderRadius: '6px', border: '1px solid var(--border)', backgroundColor: 'var(--bg-input)',
  color: 'var(--text-primary)', fontFamily: 'var(--sans)', fontWeight: 300,
  fontSize: '0.92rem', lineHeight: 1.5, resize: 'vertical',
};
const smallButton = {
  minHeight: '34px', padding: '0 12px', borderRadius: '6px',
  border: '1px solid var(--border-hover)', background: 'transparent',
  color: 'var(--text-primary)', fontFamily: 'var(--sans)', fontWeight: 300,
  fontSize: '0.82rem', cursor: 'pointer',
};

/**
 * The field: the first message, editable, with "Draft it" beside it.
 * *drafting* disables both while a request runs; *note* is a line under
 * the field (the last request's model and cost, say).
 */
export function FirstMessageField({
  id, value, onChange, question, onDraft, drafting = false, error = '',
  note = null, disabled = false, maxLength = 4000,
}) {
  const inside = asksQuestion(value, question);
  return (
    <div>
      <label htmlFor={id} style={labelStyle}>{FIRST_MESSAGE_TEXT.label}</label>
      <textarea id={id} value={value} maxLength={maxLength}
        disabled={disabled || drafting}
        onChange={(e) => onChange(e.target.value)} style={textareaStyle} />
      <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap', marginTop: '6px' }}>
        {onDraft && (
          <button type="button" style={smallButton} disabled={disabled || drafting}
            onClick={onDraft}>
            {drafting ? FIRST_MESSAGE_TEXT.drafting : FIRST_MESSAGE_TEXT.draft}
          </button>
        )}
        {note && <span style={{ ...hintStyle, margin: 0 }}>{note}</span>}
      </div>
      {inside && <p role="status" style={{ ...hintStyle, color: 'var(--text-primary)' }}>{FIRST_MESSAGE_TEXT.questionInside}</p>}
      {error && <p role="alert" style={{ ...hintStyle, color: 'var(--error)' }}>{error}</p>}
      <p style={hintStyle}>{FIRST_MESSAGE_TEXT.hint}</p>
    </div>
  );
}
