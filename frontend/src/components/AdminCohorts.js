import React, { useCallback, useEffect, useRef, useState } from 'react';
import api from '../api';
import CopyButton from './CopyButton';
import XLookupConfirmDialog from './XLookupConfirmDialog';
import { CircleConfirmDialog, accentButton, plainButton, quietButton } from './CircleDialogs';
import MarkdownEditor from './cohort/MarkdownEditor';
import { LetterCover, RevealMarkdown } from './cohort/LetterView';
import { coverLine } from '../pages/InvitationPage';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import { formatDateTime } from '../utils/date';
import { useIsMobile } from '../hooks/useIsMobile';
import { errorSentence, fromLocalInput, toLocalInput } from '../utils/cohort';

// Admin → Cohorts (the first cohort, docs/experiments/FIRST-COHORT.md,
// "Your side"): the founder creates the cohort and edits it, adds an
// invitation (an X handle and his letter), copies its link to send it
// himself, and follows each invitation by its state and times, with Call
// done, Admit and Close. The server answers states, timestamps and the
// founder's own letters only: nothing anyone wrote in Loore is here.
// Below the invitations, the accounts that came through one of the
// group's links without being the person invited (Peter, 2026-11-30):
// they wait on the waiting list, and each row offers Invite to this group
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
  interview_started: 'Interview begun',
  report_drafted: 'Report drafted',
  report_sent: 'Report sent',
  report_skipped: 'Sent nothing',
  call_done: 'Call done',
  admitted: 'Admitted',
  declined: 'Declined',
  closed: 'Closed',
};

const TIMES = [
  ['created_at', 'Invited'],
  ['first_opened_at', 'Opened'],
  ['claimed_at', 'Signed in'],
  ['reflection_started_at', 'Reflection begun'],
  ['interview_started_at', 'Interview begun'],
  ['report_drafted_at', 'Report drafted'],
  ['report_sent_at', 'Report sent'],
  ['report_skipped_at', 'Sent nothing'],
  ['call_done_at', 'Call done'],
  ['admitted_at', 'Admitted'],
  ['declined_at', 'Declined'],
  ['closed_at', 'Closed'],
];

const EMPTY_FORM = {
  name: '', founder_name: '', about: '', booking_url: '', call_url: '',
  next_call_at: '', question: '', free_until: '', group_about: '',
  offers_group: true,
};

// The free period by default: the trial's length (the server's
// SUBSCRIPTION_TRIAL_DAYS, sent with the cohorts), from today, as the
// local date the date input shows.
export function freeUntilDefault(days, now = new Date()) {
  if (!days) return '';
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + days);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function formFromCohort(c, freeDays = 0) {
  if (!c) return { ...EMPTY_FORM, free_until: freeUntilDefault(freeDays) };
  return {
    name: c.name || '',
    founder_name: c.founder_name || '',
    about: c.about || '',
    booking_url: c.booking_url || '',
    call_url: c.call_url || '',
    next_call_at: toLocalInput(c.next_call_at),
    question: c.question || '',
    free_until: c.free_until || '',
    group_about: c.group_about || '',
    offers_group: c.offers_group !== false,
  };
}

// The body of POST / PUT /api/admin/cohorts: the next call goes as UTC
// (with a Z); an empty field clears it.
export function cohortBody(form) {
  return {
    name: form.name.trim(),
    founder_name: form.founder_name.trim(),
    about: form.about,
    booking_url: form.booking_url.trim(),
    call_url: form.call_url.trim(),
    next_call_at: fromLocalInput(form.next_call_at),
    question: form.question,
    free_until: form.free_until || null,
    group_about: form.group_about,
    offers_group: form.offers_group !== false,
  };
}

// Which buttons an invitation's row offers.
export function invitationActions(inv) {
  const live = !inv.declined_at && !inv.closed_at;
  const claimed = !!inv.username || !!inv.claimed_at;
  return {
    callDone: live && claimed && !inv.call_done_at,
    admit: live && claimed && !inv.admitted_at,
    close: live,
    editLetter: live && !claimed,
    // A "Not for me" given before anyone accepted the invitation can be
    // undone: the link shows the letter again.
    reopen: !!inv.declined_at && !inv.closed_at && !claimed,
  };
}

function viewerZone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || '';
  } catch (e) {
    return '';
  }
}

// What Admit does, for its dialog.
export function admitBody(inv, cohortName) {
  return `${personOf(inv)} joins ${cohortName} and can at once read everything the group has shared so far, introductions included. They get a note in Loore about the newest entries.`;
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
  const opening = (inv.letter || '').replace(/[#*_>`]/g, '').trim().split('\n')[0].slice(0, 32);
  return opening ? `No handle: "${opening}…"` : 'No handle';
}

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
  const zone = viewerZone();

  return (
    <form onSubmit={save} style={boxStyle}>
      <h2 style={h2Style}>{cohort ? cohort.name : 'New cohort'}</h2>
      {cohort && (
        <p style={hintStyle}>
          Short name: {cohort.slug}.{' '}
          {Object.keys(cohort.state_counts || {}).length > 0
            ? Object.entries(cohort.state_counts)
              .map(([state, n]) => `${n} ${(STATE_LABELS[state] || state).toLowerCase()}`)
              .join(', ')
            : 'No invitations yet.'}
        </p>
      )}
      <div>
        <label htmlFor="cohort-name" style={labelStyle}>Name</label>
        <input id="cohort-name" ref={nameRef} type="text" value={form.name}
          maxLength={60} onChange={set('name')} style={inputStyle} />
        <p style={hintStyle}>Members see it as the name of the group and of its circle.</p>
      </div>
      <div>
        <label htmlFor="cohort-founder-name" style={labelStyle}>Your name, as the invited people read it</label>
        <input id="cohort-founder-name" type="text" value={form.founder_name}
          maxLength={64} onChange={set('founder_name')} style={inputStyle} />
        <p style={hintStyle}>For example on the button "Send to …". Empty: your username.</p>
      </div>
      <MarkdownEditor id="cohort-about" label="The part of the letter everyone reads"
        value={form.about} onChange={set('about')} minHeight="160px" />
      <p style={{ ...hintStyle, marginTop: '-8px' }}>
        Who you are, what Loore is, what people who use it say, and what you are
        inviting to. It opens every letter of this cohort, before the part you
        write for each person.
      </p>
      <div>
        <label style={{ ...labelStyle, display: 'flex', gap: '8px', alignItems: 'center', cursor: 'pointer' }}>
          <input type="checkbox" checked={form.offers_group !== false}
            onChange={(e) => setForm((f) => ({ ...f, offers_group: e.target.checked }))} />
          Offers the group
        </label>
        <p style={hintStyle}>
          On: the letter offers a private reflection and the interview for the
          group (a report they redact and send, a call with you, the group's
          calls). Off: a batch of invitations with the letter and a private
          reflection only.
        </p>
      </div>
      <div>
        <label htmlFor="cohort-group-about" style={labelStyle}>What the group is, in a sentence or two</label>
        <textarea id="cohort-group-about" value={form.group_about} onChange={set('group_about')}
          maxLength={2000}
          style={{ ...inputStyle, minHeight: '70px', padding: '10px 12px', lineHeight: 1.5, resize: 'vertical' }} />
        <p style={hintStyle}>Shown with the choice "Interview for {form.name || 'the group'}" and on the group page.</p>
      </div>
      <div>
        <label htmlFor="cohort-booking" style={labelStyle}>Link to your calendar</label>
        <input id="cohort-booking" type="url" value={form.booking_url}
          onChange={set('booking_url')} style={inputStyle} placeholder="https://" />
        <p style={hintStyle}>Offered to a person after they sent their report, or sent nothing.</p>
      </div>
      <div>
        <label htmlFor="cohort-call" style={labelStyle}>Link to the weekly call</label>
        <input id="cohort-call" type="url" value={form.call_url}
          onChange={set('call_url')} style={inputStyle} placeholder="https://" />
      </div>
      <div>
        <label htmlFor="cohort-next-call" style={labelStyle}>Next call</label>
        <input id="cohort-next-call" type="datetime-local" value={form.next_call_at}
          onChange={set('next_call_at')} style={inputStyle} />
        <p style={hintStyle}>
          In your time zone{zone ? ` (${zone.replace(/_/g, ' ')})` : ''}. Each member sees it in their own.
        </p>
      </div>
      <div>
        <label htmlFor="cohort-question" style={labelStyle}>Question of the week</label>
        <textarea id="cohort-question" value={form.question} onChange={set('question')}
          style={{ ...inputStyle, minHeight: '90px', padding: '10px 12px', lineHeight: 1.5, resize: 'vertical' }} />
      </div>
      <div>
        <label htmlFor="cohort-free-until" style={labelStyle}>Free until</label>
        <input id="cohort-free-until" type="date" value={form.free_until}
          onChange={set('free_until')} style={{ ...inputStyle, maxWidth: '220px' }} />
        <p style={hintStyle}>
          The last free day. Until then a person who accepted an invitation has
          full access without a card, within the trial's limit on model costs
          (counted from when they accepted). A new cohort starts with the
          trial's length: Loore, the call with you, and two group calls.
          Empty: nobody gets access for free while payments are on.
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

// The empty-question line of the form: what Loore asks then (Peter's
// default, round 3).
export const DEFAULT_QUESTION_HINT = 'Loore asks it word for word, after one or two sentences saying the conversation is private. Empty: Loore asks them to reflect on what brought them into this moment in time, and what they expect from, or hope for, Loore.';

/**
 * The letter page as the invited person sees it (round 3): signed out,
 * with the private part covered by the same placeholder every invitation
 * has; or signed in, with the private part in place. "Play" writes the
 * text out as the first opening does.
 */
export function LetterPreview({ cohort, handle, letter, letterPrivate }) {
  const [signedIn, setSignedIn] = useState(false);
  const [play, setPlay] = useState(0);
  const founder = cohort.founder || 'you';
  const parts = [
    { key: 'shared', text: cohort.about, style: { marginBottom: '1.2em' } },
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
        <button type="button" style={smallButton} onClick={() => setPlay((n) => n + 1)}>
          Play
        </button>
      </div>
      <div style={{ fontFamily: 'var(--reading-serif)', fontSize: '1.05rem', lineHeight: 1.65, color: 'var(--text-primary)' }}>
        <h3 style={{ ...h2Style, fontSize: '1.4rem', margin: '0 0 0.8em' }}>A letter from {founder}</h3>
        <RevealMarkdown key={`${play}-${signedIn}`} parts={parts} animate={play > 0}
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

function LetterFields({ idPrefix, letter, setLetter, letterPrivate, setLetterPrivate,
  question, setQuestion, onSubmit, submitEnabled, shortcutHint }) {
  return (
    <>
      <MarkdownEditor id={`${idPrefix}-letter`} label="The part written for this person"
        value={letter} onChange={setLetter} minHeight="200px"
        onSubmit={onSubmit} submitEnabled={submitEnabled} shortcutHint={shortcutHint} />
      <p style={{ ...hintStyle, marginTop: '-8px' }}>Anyone with the link reads it, after the part everyone reads.</p>
      <MarkdownEditor id={`${idPrefix}-private`} label="The private part"
        value={letterPrivate} onChange={setLetterPrivate} minHeight="140px" />
      <p style={{ ...hintStyle, marginTop: '-8px' }}>
        Only they read it, after they sign in with X. Everyone else sees the
        same placeholder, whatever its length.
      </p>
      <div>
        <label htmlFor={`${idPrefix}-question`} style={labelStyle}>A question for their private reflection (optional)</label>
        <textarea id={`${idPrefix}-question`} value={question} maxLength={2000}
          onChange={(e) => setQuestion(e.target.value)}
          style={{ ...inputStyle, minHeight: '70px', padding: '10px 12px', lineHeight: 1.5, resize: 'vertical' }} />
        <p style={hintStyle}>{DEFAULT_QUESTION_HINT}</p>
      </div>
    </>
  );
}

function NewInvitation({ cohort, onAdded, fill }) {
  const [handle, setHandle] = useState('');
  const handleRef = useRef(null);
  // "Invite to this group" on a row below fills in the handle.
  useEffect(() => {
    if (!fill) return;
    setHandle(fill.handle);
    if (handleRef.current) {
      handleRef.current.focus();
      if (handleRef.current.scrollIntoView) handleRef.current.scrollIntoView({ block: 'center' });
    }
  }, [fill]);
  const [letter, setLetter] = useState('');
  const [letterPrivate, setLetterPrivate] = useState('');
  const [question, setQuestion] = useState('');
  const [preview, setPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [added, setAdded] = useState(null);
  const [xLookupAsk, setXLookupAsk] = useState(null);

  const submit = useCallback(async (xLookup = false) => {
    if (busy) return;
    if (!letter.trim()) {
      setError('letter is required.');
      return;
    }
    const cleanHandle = handle.trim().replace(/^@/, '');
    setBusy(true);
    setError('');
    setAdded(null);
    try {
      const res = await api.post(`/admin/cohorts/${cohort.id}/invitations`, {
        ...(cleanHandle ? { x_handle: cleanHandle } : {}),
        letter,
        letter_private: letterPrivate,
        first_question: question,
        x_lookup: xLookup,
      });
      setAdded({ handle: cleanHandle, link: `${window.location.origin}${res.data.link}` });
      setHandle('');
      setLetter('');
      setLetterPrivate('');
      setQuestion('');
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
  }, [busy, cohort.id, handle, letter, letterPrivate, question, onAdded]);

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
      <LetterFields idPrefix="invitation" letter={letter} setLetter={setLetter}
        letterPrivate={letterPrivate} setLetterPrivate={setLetterPrivate}
        question={question} setQuestion={setQuestion}
        onSubmit={() => submit(false)} submitEnabled={!busy && !!letter.trim()}
        shortcutHint="adds the invitation" />
      {preview && (
        <LetterPreview cohort={cohort} handle={handle.trim().replace(/^@/, '')}
          letter={letter} letterPrivate={letterPrivate} />
      )}
      <div style={{ display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap' }}>
        <button type="button" style={accentButton} disabled={busy || !letter.trim()}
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
            Invitation {added.handle ? `for @${added.handle} ` : ''}added. Loore sends nothing: send this link yourself.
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
  const [letter, setLetter] = useState(invitation.letter || '');
  const [letterPrivate, setLetterPrivate] = useState(invitation.letter_private || '');
  const [question, setQuestion] = useState(invitation.first_question || '');
  const [preview, setPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const save = async () => {
    setBusy(true);
    setError('');
    try {
      await api.put(`/admin/cohorts/${cohort.id}/invitations/${invitation.id}`, {
        letter, letter_private: letterPrivate, first_question: question,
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
      <LetterFields idPrefix={`invitation-${invitation.id}`} letter={letter} setLetter={setLetter}
        letterPrivate={letterPrivate} setLetterPrivate={setLetterPrivate}
        question={question} setQuestion={setQuestion}
        onSubmit={save} submitEnabled={!busy && !!letter.trim()} shortcutHint="saves" />
      {preview && (
        <LetterPreview cohort={cohort} handle={invitation.x_handle}
          letter={letter} letterPrivate={letterPrivate} />
      )}
      <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
        <button type="button" style={plainButton} disabled={busy || !letter.trim()} onClick={save}>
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

function InvitationTable({ cohort, invitations, onChanged }) {
  const asCards = useIsMobile(CARD_LAYOUT_MAX_WIDTH);
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState('');
  const [closeAsk, setCloseAsk] = useState(null);
  // Admit can't be undone without Close (which also ends the free period),
  // and the person reads the group's earlier entries at once: asked first.
  const [admitAsk, setAdmitAsk] = useState(null);
  const [editing, setEditing] = useState(null);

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
        {can.callDone && (
          <button type="button" style={smallButton} disabled={busy}
            onClick={() => act(inv, 'call_done')}>
            Call done
          </button>
        )}
        {can.admit && (
          <button type="button" style={smallButton} disabled={busy}
            onClick={() => setAdmitAsk(inv)}>
            Admit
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
      </div>
    );
  };
  const timesOf = (inv) => TIMES.filter(([key]) => inv[key]).map(([key, label]) => (
    <div key={key}>{label} {formatDateTime(inv[key])}</div>
  ));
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
          {actionsOf(inv)}
          {editing === inv.id && letterEditorOf(inv)}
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
                  <td style={{ ...cell, color: 'var(--text-primary)' }}>{stateOf(inv)}</td>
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
      <CircleConfirmDialog
        open={!!admitAsk}
        title={`Admit ${admitAsk ? personOf(admitAsk) : ''} to ${cohort.name}?`}
        body={admitAsk ? admitBody(admitAsk, cohort.name) : ''}
        note="This can't be undone from this page except by Close, which also ends their free period."
        confirmLabel="Admit"
        busy={!!busyId}
        onClose={() => setAdmitAsk(null)}
        onConfirm={async () => {
          const inv = admitAsk;
          setAdmitAsk(null);
          await act(inv, 'admit');
        }}
      />
      <CircleConfirmDialog
        open={!!closeAsk}
        title={`Close the invitation for ${closeAsk ? personOf(closeAsk) : ''}?`}
        body={closeAsk && closeAsk.admitted_at
          ? 'They leave the group: they are taken out of the group\'s circle and no longer read what the group shares. What they shared only with the group goes back to Only me. Their free period ends now. Loore tells nobody.'
          : 'The invitation ends now: it can no longer be accepted or continued, and the free period ends for the person who accepted it. A report they sent stays theirs to take back. Loore tells nobody.'}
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
                    Invite to this group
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

export default function AdminCohorts() {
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
        States and times only. Nobody's writing is shown here: a report reaches you
        under Shared with you, when its writer sends it.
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
          <NewInvitation cohort={cohort} onAdded={refresh} fill={fill} />
          <div style={{ ...boxStyle, maxWidth: 'none' }}>
            <h2 style={h2Style}>Invitations</h2>
            <InvitationTable cohort={cohort} invitations={invitations} onChanged={refresh} />
          </div>
          <CameThrough cohortId={cohort.id} rows={cameThrough} onChanged={refresh}
            onInvite={(handle) => setFill({ handle, at: Date.now() })} />
        </>
      )}
    </div>
  );
}
