import React, { useCallback, useEffect, useRef, useState } from 'react';
import api from '../api';
import CopyButton from './CopyButton';
import XLookupConfirmDialog from './XLookupConfirmDialog';
import {
  ConfirmDialog, accentButton, plainButton, quietButton,
} from './cohort/cohortUi';
import MarkdownEditor from './cohort/MarkdownEditor';
import LetterDrafts from './cohort/LetterDrafts';
import { LetterCover, RevealMarkdown } from './cohort/LetterView';
import { PREPARED_PHRASE_NOTE } from './cohort/letterLinks';
import { coverLine } from '../pages/InvitationPage';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import { formatDateTime } from '../utils/date';
import { useIsMobile } from '../hooks/useIsMobile';
import { errorSentence } from '../utils/cohort';
import { LetterTimeline, TrackingLine, useLetterSummaries } from './cohort/LetterTimeline';
import {
  FIRST_MESSAGE_TEXT, FirstMessageField, audioCanBeMadeAgain, defaultFirstMessage, firstMessageLine, useFirstMessageDraft,
} from './cohort/firstMessage';

// Admin -> Cohorts (first letters, docs/experiments/FIRST-LETTERS.md): the
// founder makes a cohort (a batch of invitations with one letter template
// and one free period), adds an invitation (an X handle and the letter),
// edits every part of each letter until it is accepted, copies its link to
// send it himself, and follows each invitation by its state and times,
// with Close and Reopen, and how each letter was read (a line and a
// Timeline, cohort/LetterTimeline.js). The server answers states,
// timestamps, counts and the founder's own letters only: nothing anyone
// wrote in Loore is here.
// Below the invitations, the accounts that came through one of the
// cohort's links without being the person invited (Peter, 2026-11-30):
// they wait on the waiting list, and each row offers a letter of their own
// (the new-invitation form, filled with the handle) and Activate (an
// approval by hand, as the Users tab's; never a toggle, and not for a
// blocked account).

const inputStyle = {
  width: '100%', boxSizing: 'border-box', minHeight: '42px', padding: '0 12px',
  borderRadius: '6px', border: '1px solid var(--border)',
  backgroundColor: 'var(--bg-input)', color: 'var(--text-primary)',
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
};

const labelStyle = {
  display: 'block', fontFamily: 'var(--sans)', fontWeight: 400,
  fontSize: '0.85rem', color: 'var(--text-primary)', marginBottom: '6px',
};

const hintStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.8rem',
  lineHeight: 1.5, color: 'var(--text-secondary)', margin: '6px 0 0',
};

const boxStyle = {
  border: '1px solid var(--border)', borderRadius: '10px',
  padding: '20px', marginBottom: '24px', display: 'flex',
  flexDirection: 'column', gap: '16px', maxWidth: '760px',
};

const h2Style = {
  margin: 0, fontFamily: 'var(--serif)', fontWeight: 400,
  fontSize: '1.5rem', color: 'var(--text-primary)',
};

const errorStyle = { color: 'var(--error)', fontSize: '0.9rem', margin: 0 };
const noticeStyle = { color: 'var(--text-secondary)', fontSize: '0.9rem', margin: 0 };

const smallButton = {
  minHeight: '34px', padding: '0 12px', borderRadius: '6px',
  border: '1px solid var(--border-hover)', background: 'transparent',
  color: 'var(--text-primary)', fontFamily: 'var(--sans)', fontWeight: 300,
  fontSize: '0.82rem', cursor: 'pointer',
};

export const STATE_LABELS = {
  invited: 'Invited',
  opened: 'Opened',
  claimed: 'Signed in',
  reflection_started: 'Reflection begun',
  declined: 'Declined',
  closed: 'Closed',
};

const TIMES = [
  ['created_at', 'Invited'],
  ['first_opened_at', 'Opened'],
  ['claimed_at', 'Signed in'],
  ['reflection_started_at', 'Reflection begun'],
  ['reflection_limit_at', 'Reflection reached its limit'],
  ['declined_at', 'Declined'],
  ['closed_at', 'Closed'],
];

// The word in the template that becomes the handle (the server's
// utils/cohort.HANDLE_TOKEN).
export const HANDLE_TOKEN = '[handle]';

const EMPTY_FORM = { name: '', founder_name: '', about: '', free_days: '' };

// The free period's length in days (#849: each person's starts when they
// start it, in a dialog). By default the trial's (the server's
// SUBSCRIPTION_TRIAL_DAYS, sent with the cohorts).
export function formFromCohort(c, freeDays = 0) {
  if (!c) return { ...EMPTY_FORM, free_days: freeDays ? String(freeDays) : '' };
  return {
    name: c.name || '',
    founder_name: c.founder_name || '',
    about: c.about || '',
    free_days: String(c.free_days || freeDays || ''),
  };
}

// The body of POST / PUT /api/admin/cohorts; an empty length is the
// trial's (the server's default). The old Free until is not sent: it
// stays for the invitations accepted before #849.
export function cohortBody(form) {
  const days = String(form.free_days || '').trim();
  return {
    name: form.name.trim(),
    founder_name: form.founder_name.trim(),
    about: form.about,
    free_days: days ? Number(days) : null,
  };
}

// A person's free period on the founder's row (#849): times only.
export function freePeriodLine(fp, formatDate) {
  if (!fp) return null;
  if (fp.state === 'by_date') {
    return fp.until ? `Free until ${fp.until} (accepted before per-person free periods)` : null;
  }
  if (fp.state === 'not_started') return `Free period not started (${fp.days} days)`;
  const started = fp.started_at ? formatDate(fp.started_at) : '?';
  const ends = fp.ends_at ? formatDate(fp.ends_at) : '?';
  if (fp.state === 'running') return `Free period started ${started}, ends ${ends}`;
  return `Free period started ${started}, ended ${ends}`;
}

// The cohort's funnel (#849): counts only.
export function funnelLine(f) {
  if (!f || !f.invitations) return null;
  return [
    `${f.opened} of ${f.invitations} opened the letter`,
    `${f.signed_in} signed in`,
    `${f.reflection_started} began the first reflection`,
    `${f.reflection_finished} reached its limit`,
    `${f.free_period_started} started the free period`,
  ].join(' · ');
}

// The handle as the founder typed it, without a leading @.
function typedHandle(raw) {
  return (raw || '').trim().replace(/^@/, '').trim();
}

/**
 * The opening a new invitation gets when its own is left empty, as the
 * server fills it: the template with every [handle] replaced by the
 * handle as typed (kept as [handle] without one).
 */
export function openingFromTemplate(template, handle) {
  const text = template || '';
  const h = typedHandle(handle);
  return h ? text.split(HANDLE_TOKEN).join(h) : text;
}

// Which buttons an invitation's row offers.
export function invitationActions(inv) {
  const live = !inv.declined_at && !inv.closed_at;
  const claimed = !!inv.username || !!inv.claimed_at;
  return {
    close: live,
    editLetter: live && !claimed,
    // A "Not for me" can be undone: given before anyone accepted the
    // invitation, the link shows the letter again; given by the account
    // that had accepted it, that account has it again, as it was (not
    // when that account is gone or being deleted).
    reopen: !!inv.declined_at && !inv.closed_at
      && (!claimed || (!!inv.username && !inv.account_deleted)),
  };
}

// The state, and a plain note when the person has deleted their account
// (it is hidden for 30 days before the purge).
function stateOf(inv) {
  const state = STATE_LABELS[inv.state] || inv.state;
  return inv.account_deleted ? `${state} · account deleted` : state;
}

function personOf(inv) {
  if (inv.x_handle && inv.username && inv.username.toLowerCase() !== inv.x_handle) {
    return `@${inv.x_handle} (Loore: @${inv.username})`;
  }
  if (inv.x_handle) return `@${inv.x_handle}`;
  if (inv.username) return `@${inv.username}`;
  // No handle (a local test server): the start of the founder's own letter
  // tells the rows apart.
  const start = (inv.letter || inv.opening || '').replace(/[#*_>`]/g, '').trim()
    .split('\n')[0].slice(0, 32);
  return start ? `No handle: "${start}…"` : 'No handle';
}

const textareaStyle = {
  ...inputStyle, minHeight: '70px', padding: '10px 12px', lineHeight: 1.5,
  resize: 'vertical',
};

function CohortForm({ cohort, onSaved, freeDays }) {
  const [form, setForm] = useState(() => formFromCohort(cohort, freeDays));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const nameRef = useRef(null);

  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target ? e.target.value : e }));

  const save = useCallback(async (e) => {
    if (e && e.preventDefault) e.preventDefault();
    if (!form.name.trim()) {
      setError('name is required.');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = cohort
        ? await api.put(`/admin/cohorts/${cohort.id}`, cohortBody(form))
        : await api.post('/admin/cohorts', cohortBody(form));
      setNotice(cohort ? 'Saved.' : 'Cohort created.');
      onSaved(res.data.cohort);
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy(false);
  }, [cohort, form, onSaved]);

  useSubmitShortcut(nameRef, save, !busy);

  return (
    <form onSubmit={save} style={boxStyle}>
      <h2 style={h2Style}>{cohort ? cohort.name : 'New cohort'}</h2>
      {cohort && (
        <p style={hintStyle}>
          {Object.keys(cohort.state_counts || {}).length > 0
            ? Object.entries(cohort.state_counts)
              .map(([state, n]) => `${n} ${(STATE_LABELS[state] || state).toLowerCase()}`)
              .join(', ')
            : 'No invitations yet.'}
        </p>
      )}
      {cohort && funnelLine(cohort.funnel) && (
        // The funnel (#849): counts only, nothing anyone wrote.
        <p style={hintStyle} aria-label="Funnel">{funnelLine(cohort.funnel)}</p>
      )}
      <div>
        <label htmlFor="cohort-name" style={labelStyle}>Name</label>
        <input id="cohort-name" ref={nameRef} type="text" value={form.name}
          maxLength={60} onChange={set('name')} style={inputStyle} />
        <p style={hintStyle}>
          For you: a batch of letters with one template and one free period.
          The invited people don't see it.
        </p>
      </div>
      <div>
        <label htmlFor="cohort-founder-name" style={labelStyle}>Your name, as the invited people read it</label>
        <input id="cohort-founder-name" type="text" value={form.founder_name}
          maxLength={64} onChange={set('founder_name')} style={inputStyle} />
        <p style={hintStyle}>"A letter from …" and the reflection's first message. Empty: your username.</p>
      </div>
      <MarkdownEditor id="cohort-about" label="Letter template (the opening)"
        value={form.about} onChange={set('about')} minHeight="160px" />
      <p style={{ ...hintStyle, marginTop: '-8px' }}>
        Each new invitation starts its letter with a copy of this, with
        {` ${HANDLE_TOKEN} `}replaced by the X handle as you type it there.
        You then edit each letter on its own; changing the template later
        changes no letter made already.
      </p>
      <div>
        <label htmlFor="cohort-free-days" style={labelStyle}>Free period, in days</label>
        <input id="cohort-free-days" type="number" min={1} max={365} step={1}
          inputMode="numeric" value={form.free_days}
          onChange={set('free_days')} style={{ ...inputStyle, maxWidth: '120px' }} />
        <p style={hintStyle}>
          Each person's free period starts when they choose to start it, in a
          dialog after their letter and first reflection, and lasts this many
          days: full access without a card, within the trial's limit on model
          costs (counted from the start). A new length reaches the people who
          have not started theirs. Empty: the trial's length.
          {cohort && cohort.free_until
            ? ` Invitations accepted before this rule keep the old date, ${cohort.free_until}.`
            : ''}
        </p>
      </div>
      <div style={{ display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap' }}>
        <button type="submit" style={accentButton} disabled={busy}>
          {cohort ? 'Save' : 'Create cohort'}
        </button>
        {notice && <p role="status" style={noticeStyle}>{notice}</p>}
        {error && <p role="alert" style={errorStyle}>{error}</p>}
      </div>
    </form>
  );
}

// The line under the question field.
export const DEFAULT_QUESTION_HINT = 'The first message below asks whether they are ready for it; once they are, the model asks it word for word and nothing else.';

/**
 * The letter page as the invited person sees it: signed out, with the
 * private part covered by the same placeholder every invitation has; or
 * signed in, with the private part in place.
 */
export function LetterPreview({ cohort, handle, opening, letter, letterPrivate }) {
  const [signedIn, setSignedIn] = useState(false);
  const founder = cohort.founder || 'you';
  const parts = [
    // The page's own note on "read public posts" (A.218), as the letter
    // page shows it.
    { key: 'opening', text: opening, style: { marginBottom: '1.2em' }, phraseNote: PREPARED_PHRASE_NOTE },
    { key: 'personal', text: letter },
    ...(signedIn && letterPrivate ? [{ key: 'private', text: letterPrivate, style: { marginTop: '1.2em' } }] : []),
  ];
  const tab = (active) => ({
    ...smallButton, borderColor: active ? 'var(--accent)' : 'var(--border-hover)',
    color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
  });
  return (
    <div data-testid="letter-preview" style={{
      border: '1px solid var(--border)', borderRadius: '8px', padding: '16px 18px',
      background: 'var(--bg-surface)', display: 'flex', flexDirection: 'column', gap: '12px',
    }}>
      <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
        <button type="button" aria-pressed={!signedIn} style={tab(!signedIn)} onClick={() => setSignedIn(false)}>
          Signed out
        </button>
        <button type="button" aria-pressed={signedIn} style={tab(signedIn)} onClick={() => setSignedIn(true)}>
          Signed in as {handle ? `@${handle}` : 'them'}
        </button>
      </div>
      <div style={{ fontFamily: 'var(--reading-serif)', fontSize: '1.05rem', lineHeight: 1.65, color: 'var(--text-primary)' }}>
        <h3 style={{ ...h2Style, fontSize: '1.4rem', margin: '0 0 0.8em' }}>A letter from {founder}</h3>
        <RevealMarkdown key={`${signedIn}`} parts={parts} animate={false}
          part={signedIn ? 'private' : 'public'} />
        {!signedIn && letterPrivate && (
          <>
            <LetterCover />
            <p style={{ ...hintStyle, fontSize: '0.9rem' }}>{coverLine(handle)}</p>
          </>
        )}
      </div>
    </div>
  );
}

function LetterFields({ idPrefix, opening, setOpening, openingHint, letter, setLetter,
  letterPrivate, setLetterPrivate, question, setQuestion, onSubmit, submitEnabled,
  shortcutHint, firstMessage, setFirstMessage, onDraftFirstMessage, drafting, draftError }) {
  return (
    <>
      <MarkdownEditor id={`${idPrefix}-opening`} label="The opening"
        value={opening} onChange={setOpening} minHeight="160px" />
      <p style={{ ...hintStyle, marginTop: '-8px' }}>{openingHint}</p>
      <MarkdownEditor id={`${idPrefix}-letter`} label="The part written for this person"
        value={letter} onChange={setLetter} minHeight="200px"
        onSubmit={onSubmit} submitEnabled={submitEnabled} shortcutHint={shortcutHint} />
      <p style={{ ...hintStyle, marginTop: '-8px' }}>Anyone with the link reads it, after the opening.</p>
      <MarkdownEditor id={`${idPrefix}-private`} label="The private part, with the closing"
        value={letterPrivate} onChange={setLetterPrivate} minHeight="140px" />
      <p style={{ ...hintStyle, marginTop: '-8px' }}>
        Only they read it, after they sign in with X. Everyone else sees the
        same placeholder, whatever its length.
      </p>
      <div>
        <label htmlFor={`${idPrefix}-question`} style={labelStyle}>The question for their private reflection</label>
        <textarea id={`${idPrefix}-question`} value={question} maxLength={2000}
          onChange={(e) => setQuestion(e.target.value)} style={textareaStyle} />
        <p style={hintStyle}>{DEFAULT_QUESTION_HINT}</p>
      </div>
      <FirstMessageField id={`${idPrefix}-first-message`} value={firstMessage}
        onChange={setFirstMessage} question={question} onDraft={onDraftFirstMessage}
        drafting={drafting} error={draftError} />
    </>
  );
}

function hasText(...parts) {
  return parts.some((p) => (p || '').trim());
}

function NewInvitation({ cohort, onAdded, fill }) {
  const [handle, setHandle] = useState('');
  const handleRef = useRef(null);
  // "Write them a letter" on a row below fills in the handle.
  useEffect(() => {
    if (!fill) return;
    setHandle(fill.handle);
    if (handleRef.current) {
      handleRef.current.focus();
      if (handleRef.current.scrollIntoView) handleRef.current.scrollIntoView({ block: 'center' });
    }
  }, [fill]);
  const [opening, setOpening] = useState('');
  const [letter, setLetter] = useState('');
  const [letterPrivate, setLetterPrivate] = useState('');
  const [question, setQuestion] = useState('');
  // Untouched (null): the default first message with the handle typed
  // above; once he edits it or has one drafted, his text.
  const [typedFirstMessage, setFirstMessage] = useState(null);
  const firstMessage = typedFirstMessage === null ? defaultFirstMessage(handle) : typedFirstMessage;
  const firstDraft = useFirstMessageDraft(cohort.id, setFirstMessage);
  const [preview, setPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [added, setAdded] = useState(null);
  const [xLookupAsk, setXLookupAsk] = useState(null);
  // What the letter opens with: the opening written here, else the
  // template filled with the handle (as the server fills it).
  const openingShown = opening.trim() ? opening : openingFromTemplate(cohort.about, handle);
  const hasLetter = hasText(openingShown, letter, letterPrivate);
  const canAdd = hasLetter && hasText(question) && hasText(firstMessage);

  const submit = useCallback(async (xLookup = false) => {
    if (busy) return;
    if (!canAdd) {
      setError(hasLetter ? (hasText(question) ? FIRST_MESSAGE_TEXT.required : FIRST_MESSAGE_TEXT.questionRequired)
        : 'The letter is empty. Write at least one of its parts.');
      return;
    }
    const cleanHandle = typedHandle(handle);
    setBusy(true);
    setError('');
    setAdded(null);
    try {
      const res = await api.post(`/admin/cohorts/${cohort.id}/invitations`, {
        ...(cleanHandle ? { x_handle: cleanHandle } : {}),
        // Empty: the server fills it from the template.
        opening,
        letter,
        letter_private: letterPrivate,
        first_question: question,
        first_message: firstMessage,
        x_lookup: xLookup,
      });
      setAdded({ handle: cleanHandle, link: `${window.location.origin}${res.data.link}` });
      setHandle('');
      setOpening('');
      setLetter('');
      setLetterPrivate('');
      setQuestion('');
      setFirstMessage(null);
      onAdded();
    } catch (err) {
      const data = (err.response && err.response.data) || {};
      // The archive does not have the handle: the only other source of its
      // X id is a paid X read. Asked here, as the whitelist asks.
      if (!xLookup && (data.reason === 'not-in-archive' || data.reason === 'archive-error')) {
        setXLookupAsk({ handle: cleanHandle, message: data.error, costUsd: data.x_lookup_cost_usd });
      } else {
        setError(errorSentence(err));
      }
    }
    setBusy(false);
  }, [busy, canAdd, hasLetter, cohort.id, handle, opening, letter, letterPrivate, question, firstMessage,
    onAdded]);

  return (
    <div style={boxStyle}>
      <h2 style={h2Style}>Add an invitation</h2>
      <div>
        <label htmlFor="invitation-handle" style={labelStyle}>X handle</label>
        <input id="invitation-handle" ref={handleRef} type="text" value={handle} placeholder="@handle"
          autoCapitalize="none" autoCorrect="off" spellCheck={false}
          onChange={(e) => setHandle(e.target.value)} style={{ ...inputStyle, maxWidth: '320px' }} />
        <p style={hintStyle}>
          Approves the handle as the whitelist does; only that X account can accept
          the invitation.
        </p>
      </div>
      <LetterFields idPrefix="invitation" opening={opening} setOpening={setOpening}
        openingHint={`Empty: the cohort's template, with ${HANDLE_TOKEN} replaced by the handle as typed above. You can edit it after adding the invitation.`}
        letter={letter} setLetter={setLetter}
        letterPrivate={letterPrivate} setLetterPrivate={setLetterPrivate}
        question={question} setQuestion={setQuestion}
        firstMessage={firstMessage} setFirstMessage={setFirstMessage}
        onDraftFirstMessage={() => firstDraft.start({
          x_handle: typedHandle(handle), letter, letter_private: letterPrivate,
          first_question: question,
        })}
        drafting={firstDraft.busy} draftError={firstDraft.error}
        onSubmit={() => submit(false)} submitEnabled={!busy && canAdd}
        shortcutHint="adds the invitation" />
      {preview && (
        <LetterPreview cohort={cohort} handle={typedHandle(handle)} opening={openingShown}
          letter={letter} letterPrivate={letterPrivate} />
      )}
      <div style={{ display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap' }}>
        <button type="button" style={accentButton} disabled={busy || !canAdd}
          onClick={() => submit(false)}>
          {busy ? 'Adding…' : 'Add invitation'}
        </button>
        <button type="button" style={plainButton} onClick={() => setPreview((p) => !p)}>
          {preview ? 'Hide the letter page' : 'Preview the letter page'}
        </button>
        {error && <p role="alert" style={errorStyle}>{error}</p>}
      </div>
      {added && (
        <div role="status" style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
          <p style={noticeStyle}>
            Invitation {added.handle ? `for @${added.handle} ` : ''}added. Edit its
            letter below before you send it, if you like. Loore sends nothing: send
            this link yourself.
          </p>
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            <code style={{ fontSize: '0.82rem', wordBreak: 'break-all', color: 'var(--text-primary)' }}>{added.link}</code>
            <CopyButton text={added.link} title="Copy link" />
          </div>
        </div>
      )}
      <XLookupConfirmDialog
        open={!!xLookupAsk}
        handle={xLookupAsk && xLookupAsk.handle}
        message={xLookupAsk && xLookupAsk.message}
        costUsd={xLookupAsk && xLookupAsk.costUsd}
        onClose={() => setXLookupAsk(null)}
        onConfirm={() => {
          setXLookupAsk(null);
          submit(true);
        }}
      />
    </div>
  );
}

function LetterEditor({ cohort, invitation, onDone, onCancel }) {
  const [opening, setOpening] = useState(invitation.opening || '');
  const [letter, setLetter] = useState(invitation.letter || '');
  const [letterPrivate, setLetterPrivate] = useState(invitation.letter_private || '');
  const [question, setQuestion] = useState(invitation.first_question || '');
  const [firstMessage, setFirstMessage] = useState(
    invitation.first_message || defaultFirstMessage(invitation.x_handle));
  const firstDraft = useFirstMessageDraft(cohort.id, setFirstMessage);
  const [preview, setPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const canSave = hasText(opening, letter, letterPrivate) && hasText(question) && hasText(firstMessage)
    && !firstDraft.busy;
  const save = async () => {
    setBusy(true);
    setError('');
    try {
      await api.put(`/admin/cohorts/${cohort.id}/invitations/${invitation.id}`, {
        opening, letter, letter_private: letterPrivate, first_question: question,
        first_message: firstMessage,
      });
      onDone();
    } catch (err) {
      setError(errorSentence(err));
      setBusy(false);
    }
  };
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', padding: '12px 0' }}>
      <p style={{ ...labelStyle, margin: 0 }}>Letter to {personOf(invitation)}</p>
      <LetterFields idPrefix={`invitation-${invitation.id}`}
        opening={opening} setOpening={setOpening}
        openingHint="This letter's own opening. Empty: the cohort's template again."
        letter={letter} setLetter={setLetter}
        letterPrivate={letterPrivate} setLetterPrivate={setLetterPrivate}
        question={question} setQuestion={setQuestion}
        firstMessage={firstMessage} setFirstMessage={setFirstMessage}
        onDraftFirstMessage={() => firstDraft.start({
          invitation_id: invitation.id, letter, letter_private: letterPrivate,
          first_question: question,
        })}
        drafting={firstDraft.busy} draftError={firstDraft.error}
        onSubmit={save} submitEnabled={!busy && canSave} shortcutHint="saves" />
      {preview && (
        <LetterPreview cohort={cohort} handle={invitation.x_handle}
          opening={opening.trim() ? opening : openingFromTemplate(cohort.about, invitation.x_handle)}
          letter={letter} letterPrivate={letterPrivate} />
      )}
      <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
        <button type="button" style={plainButton} disabled={busy || !canSave} onClick={save}>
          Save letter
        </button>
        <button type="button" style={quietButton} onClick={() => setPreview((p) => !p)}>
          {preview ? 'Hide the letter page' : 'Preview the letter page'}
        </button>
        <button type="button" style={quietButton} disabled={busy} onClick={onCancel}>
          Cancel
        </button>
        {error && <p role="alert" style={errorStyle}>{error}</p>}
      </div>
    </div>
  );
}

// Below this width each invitation is a card, its actions under it
// (a table there scrolled sideways and hid the actions).
export const CARD_LAYOUT_MAX_WIDTH = 720;

function InvitationTable({ cohort, invitations, onChanged, onShowActivity }) {
  const asCards = useIsMobile(CARD_LAYOUT_MAX_WIDTH);
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState('');
  const [closeAsk, setCloseAsk] = useState(null);
  const [editing, setEditing] = useState(null);
  // How each letter was read (LetterTimeline): a line per invitation, and
  // the timeline of the one opened.
  const summaries = useLetterSummaries(cohort.id, invitations);
  const [timelineOf, setTimelineOf] = useState(null);

  const act = async (inv, action) => {
    setBusyId(inv.id);
    setError('');
    try {
      await api.post(`/admin/cohorts/${cohort.id}/invitations/${inv.id}/${action}`);
      await onChanged();
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusyId(null);
  };

  if (invitations.length === 0) {
    return <p style={noticeStyle}>No invitations yet.</p>;
  }

  // The first message of the reflection, made ahead in their account with
  // its audio (cohort/firstMessage.js), until the invitation is accepted;
  // missing audio is made again from here.
  const firstMessageOf = (inv) => {
    const line = (!inv.declined_at && !inv.closed_at) ? firstMessageLine(inv) : null;
    if (!line) return null;
    return (
      <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap', marginTop: '4px' }}>
        <span style={{ color: 'var(--text-secondary)', fontSize: '0.8rem' }}>{line}</span>
        {audioCanBeMadeAgain(inv) && (
          <button type="button" style={smallButton} disabled={busyId === inv.id}
            onClick={() => act(inv, 'first-message/audio')}>
            Make the audio again
          </button>
        )}
      </div>
    );
  };

  const cell = {
    padding: '10px 10px', borderTop: '1px solid var(--border)',
    verticalAlign: 'top', fontSize: '0.85rem', textAlign: 'left',
  };

  const actionsOf = (inv) => {
    const can = invitationActions(inv);
    const busy = busyId === inv.id;
    return (
      <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
        {can.editLetter && (
          <button type="button" style={smallButton} disabled={busy}
            onClick={() => setEditing(editing === inv.id ? null : inv.id)}>
            Edit letter
          </button>
        )}
        {can.close && (
          <button type="button" style={smallButton} disabled={busy}
            onClick={() => setCloseAsk(inv)}>
            Close
          </button>
        )}
        {can.reopen && (
          <button type="button" style={smallButton} disabled={busy}
            onClick={() => act(inv, 'reopen')}>
            Reopen
          </button>
        )}
        <button type="button" style={smallButton} aria-expanded={timelineOf === inv.id}
          onClick={() => setTimelineOf(timelineOf === inv.id ? null : inv.id)}>
          {timelineOf === inv.id ? 'Hide timeline' : 'Timeline'}
        </button>
      </div>
    );
  };
  const trackingOf = (inv) => (
    <>
      <TrackingLine summary={summaries[inv.id]} handle={inv.x_handle} />
      {firstMessageOf(inv)}
    </>
  );
  const timelineFor = (inv) => (
    <LetterTimeline cohortId={cohort.id} invitation={inv} onShowActivity={onShowActivity} />
  );
  const timesOf = (inv) => {
    const rows = TIMES.filter(([key]) => inv[key]).map(([key, label]) => (
      <div key={key}>{label} {formatDateTime(inv[key])}</div>
    ));
    // The person's free period (#849): not started / started / ends.
    const fpLine = freePeriodLine(inv.free_period, formatDateTime);
    if (fpLine) rows.push(<div key="free_period">{fpLine}</div>);
    return rows;
  };
  const letterEditorOf = (inv) => (
    <LetterEditor cohort={cohort} invitation={inv}
      onCancel={() => setEditing(null)}
      onDone={async () => { setEditing(null); await onChanged(); }} />
  );

  const listing = asCards ? (
    <ul aria-label="Invitations" style={{ listStyle: 'none', margin: 0, padding: 0 }}>
      {invitations.map((inv) => (
        <li key={inv.id} style={{
          borderTop: '1px solid var(--border)', padding: '12px 0',
          display: 'flex', flexDirection: 'column', gap: '8px', fontSize: '0.88rem',
        }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
            <span style={{ color: 'var(--text-primary)', overflowWrap: 'anywhere' }}>{personOf(inv)}</span>
            <CopyButton text={`${window.location.origin}${inv.link}`} title="Copy link" />
          </div>
          <div style={{ color: 'var(--text-primary)' }}>{stateOf(inv)}</div>
          <div style={{ color: 'var(--text-secondary)', fontSize: '0.82rem' }}>{timesOf(inv)}</div>
          {trackingOf(inv)}
          {actionsOf(inv)}
          {editing === inv.id && letterEditorOf(inv)}
          {timelineOf === inv.id && timelineFor(inv)}
        </li>
      ))}
    </ul>
  ) : (
    <table style={{ borderCollapse: 'collapse', width: '100%', minWidth: '760px' }}>
      <thead>
        <tr>
          {['Person', 'State', 'Times', 'Link', ''].map((h) => (
            <th key={h} style={{ ...cell, borderTop: 'none', fontWeight: 400, color: 'var(--text-secondary)' }}>{h}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {invitations.map((inv) => {
          const link = `${window.location.origin}${inv.link}`;
          return (
            <React.Fragment key={inv.id}>
              <tr>
                <td style={cell}>{personOf(inv)}</td>
                <td style={{ ...cell, color: 'var(--text-primary)' }}>{stateOf(inv)}{trackingOf(inv)}</td>
                <td style={{ ...cell, color: 'var(--text-secondary)', whiteSpace: 'nowrap' }}>
                  {timesOf(inv)}
                </td>
                <td style={cell}>
                  <CopyButton text={link} title="Copy link" />
                </td>
                <td style={{ ...cell, whiteSpace: 'nowrap' }}>
                  {actionsOf(inv)}
                </td>
              </tr>
              {editing === inv.id && (
                <tr>
                  <td colSpan={5} style={{ ...cell, borderTop: 'none' }}>
                    {letterEditorOf(inv)}
                  </td>
                </tr>
              )}
              {timelineOf === inv.id && (
                <tr>
                  <td colSpan={5} style={{ ...cell, borderTop: 'none' }}>
                    {timelineFor(inv)}
                  </td>
                </tr>
              )}
            </React.Fragment>
          );
        })}
      </tbody>
    </table>
  );

  return (
    <div style={{ overflowX: asCards ? 'visible' : 'auto' }}>
      {error && <p role="alert" style={{ ...errorStyle, marginBottom: '10px' }}>{error}</p>}
      {listing}
      <ConfirmDialog
        open={!!closeAsk}
        title={`Close the invitation for ${closeAsk ? personOf(closeAsk) : ''}?`}
        body="The invitation ends now: its link no longer shows the letter, it can no longer be accepted, and the free period ends for the person who accepted it. What they wrote stays theirs. Loore tells nobody."
        note="This can't be undone from this page."
        confirmLabel="Close invitation"
        busy={!!busyId}
        onClose={() => setCloseAsk(null)}
        onConfirm={async () => {
          const inv = closeAsk;
          setCloseAsk(null);
          await act(inv, 'close');
        }}
      />
    </div>
  );
}

function yesNo(value) {
  if (value === null || value === undefined) return 'unknown';
  return value ? 'yes' : 'no';
}

// What a row of "Came through an invitation link" says the account is now.
export function cameThroughState(row) {
  if (row.status === 'blocked') return 'Blocked';
  if (row.invited) return 'Invited';
  return row.status === 'waiting' ? 'Waiting' : 'Let in';
}

function CameThrough({ cohortId, rows, onInvite, onChanged }) {
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState('');
  if (!rows || rows.length === 0) return null;
  const activate = async (row) => {
    setBusyId(row.user_id);
    setError('');
    try {
      // An approval by hand, as the Users tab's Activate; never a toggle,
      // and refused for a blocked account.
      await api.post(`/admin/cohorts/${cohortId}/came_through/${row.user_id}/activate`);
      await onChanged();
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusyId(null);
  };
  return (
    <div style={{ ...boxStyle, maxWidth: '760px' }}>
      <h2 style={h2Style}>Came through an invitation link</h2>
      <p style={hintStyle}>
        They signed in with X from an invitation made for someone else, and wait on the waiting list.
      </p>
      {error && <p role="alert" style={errorStyle}>{error}</p>}
      <ul aria-label="Came through an invitation link" style={{ listStyle: 'none', margin: 0, padding: 0 }}>
        {rows.map((row) => {
          const handle = row.x_handle ? `@${row.x_handle}` : `@${row.username}`;
          const busy = busyId === row.user_id;
          return (
            <li key={row.user_id} style={{
              borderTop: '1px solid var(--border)', padding: '12px 0',
              display: 'flex', flexDirection: 'column', gap: '6px', fontSize: '0.88rem',
            }}>
              <div style={{ color: 'var(--text-primary)', overflowWrap: 'anywhere' }}>
                {handle}
                {row.x_handle && row.username && row.username.toLowerCase() !== row.x_handle.toLowerCase()
                  ? ` (Loore: @${row.username})` : ''}
                {' · '}{cameThroughState(row)}
              </div>
              <div style={{ color: 'var(--text-secondary)', fontSize: '0.82rem' }}>
                {row.came_at ? `${formatDateTime(row.came_at)}, ` : ''}
                through the link for {row.invitation_for ? `@${row.invitation_for}` : 'an invitation without a handle'}.
                {' '}In the Community Archive: {yesNo(row.in_archive)}. Profile prepared: {yesNo(row.has_profile)}.
              </div>
              <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                {!row.invited && row.x_handle && row.status !== 'blocked' && (
                  <button type="button" style={smallButton} disabled={busy}
                    onClick={() => onInvite(row.x_handle)}>
                    Write them a letter
                  </button>
                )}
                {row.status === 'waiting' && (
                  <button type="button" style={smallButton} disabled={busy}
                    onClick={() => activate(row)}>
                    Activate
                  </button>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

// `onShowActivity(username)`: Admin's Activity tab at that account's line
// (an invitation's timeline links to it).
export default function AdminCohorts({ onShowActivity = null } = {}) {
  const [cohorts, setCohorts] = useState(null);
  const [selected, setSelected] = useState(null); // a cohort id, or 'new'
  const [invitations, setInvitations] = useState([]);
  const [cameThrough, setCameThrough] = useState([]);
  const [freeDays, setFreeDays] = useState(0);
  const [fill, setFill] = useState(null);
  const [error, setError] = useState('');

  const loadCohorts = useCallback(() => api.get('/admin/cohorts')
    .then((res) => {
      const list = res.data.cohorts || [];
      setFreeDays(res.data.free_days || 0);
      setCohorts(list);
      setSelected((current) => current || (list.length ? list[0].id : 'new'));
      return list;
    })
    .catch((err) => setError(errorSentence(err, 'Cohorts could not be loaded.'))), []);

  useEffect(() => { loadCohorts(); }, [loadCohorts]);

  const cohort = cohorts && selected !== 'new'
    ? cohorts.find((c) => c.id === selected) || null : null;
  const cohortId = cohort ? cohort.id : null;

  const loadInvitations = useCallback(async () => {
    if (!cohortId) {
      setInvitations([]);
      setCameThrough([]);
      return;
    }
    try {
      const res = await api.get(`/admin/cohorts/${cohortId}/invitations`);
      setInvitations(res.data.invitations || []);
      setCameThrough(res.data.came_through || []);
    } catch (err) {
      setError(errorSentence(err, 'Invitations could not be loaded.'));
    }
  }, [cohortId]);

  useEffect(() => { loadInvitations(); }, [loadInvitations]);

  // States change in other browsers too (a "Not for me", a claim): the
  // table is read again whenever the founder comes back to this window.
  useEffect(() => {
    const again = () => {
      if (document.visibilityState === 'visible') loadInvitations();
    };
    window.addEventListener('focus', again);
    document.addEventListener('visibilitychange', again);
    return () => {
      window.removeEventListener('focus', again);
      document.removeEventListener('visibilitychange', again);
    };
  }, [loadInvitations]);

  // Invitations change the counts on the cohort.
  const refresh = useCallback(async () => {
    await loadInvitations();
    await loadCohorts();
  }, [loadInvitations, loadCohorts]);

  const onSaved = useCallback((saved) => {
    setCohorts((list) => {
      const others = (list || []).filter((c) => c.id !== saved.id);
      return [...others, saved].sort((a, b) => a.id - b.id);
    });
    setSelected(saved.id);
  }, []);

  if (error && !cohorts) return <p role="alert" style={errorStyle}>{error}</p>;
  if (!cohorts) return <p style={noticeStyle}>Loading…</p>;

  const bubble = (active) => ({
    padding: '6px 14px', borderRadius: '16px', cursor: 'pointer',
    border: `1px solid ${active ? 'var(--accent)' : 'var(--border)'}`,
    background: active ? 'var(--bg-card)' : 'none',
    color: active ? 'var(--text-primary)' : 'var(--text-muted)',
    fontFamily: 'var(--sans)', fontSize: '0.8rem', fontWeight: 300,
  });

  return (
    <div>
      <p style={{ ...noticeStyle, marginBottom: '16px', maxWidth: '760px' }}>
        States, times and how each letter was read. Nobody's writing is
        shown here: a private reflection stays its writer's.
      </p>
      {cohorts.length > 0 && (
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', marginBottom: '20px' }}>
          {cohorts.map((c) => (
            <button key={c.id} type="button" style={bubble(selected === c.id)}
              onClick={() => setSelected(c.id)}>
              {c.name}
            </button>
          ))}
          <button type="button" style={bubble(selected === 'new')} onClick={() => setSelected('new')}>
            New cohort
          </button>
        </div>
      )}
      {error && <p role="alert" style={{ ...errorStyle, marginBottom: '12px' }}>{error}</p>}
      {/* Keyed by the cohort: its fields are read once when it is
          opened, so reloading the counts never drops unsaved edits. */}
      <CohortForm key={cohortId || 'new'} cohort={cohort} onSaved={onSaved} freeDays={freeDays} />
      {cohort && (
        <>
          <LetterDrafts cohort={cohort} Preview={LetterPreview} onSubmitted={refresh} />
          <NewInvitation cohort={cohort} onAdded={refresh} fill={fill} />
          <div style={{ ...boxStyle, maxWidth: 'none' }}>
            <h2 style={h2Style}>Invitations</h2>
            <InvitationTable cohort={cohort} invitations={invitations} onChanged={refresh}
              onShowActivity={onShowActivity} />
          </div>
          <CameThrough cohortId={cohort.id} rows={cameThrough} onChanged={refresh}
            onInvite={(handle) => setFill({ handle, at: Date.now() })} />
        </>
      )}
    </div>
  );
}
