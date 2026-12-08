import React, { useCallback, useEffect, useState } from 'react';
import api from '../../api';
import CopyButton from '../CopyButton';
import MarkdownBody from '../MarkdownBody';
import MarkdownEditor from './MarkdownEditor';
import { LinkPreviews } from './LinkPreviews';
import { ConfirmDialog, accentButton, plainButton, quietButton } from './cohortUi';
import { errorSentence } from '../../utils/cohort';
import { FIRST_MESSAGE_TEXT, FirstMessageField } from './firstMessage';
import { formatDateTime } from '../../utils/date';
import { useIsMobile } from '../../hooks/useIsMobile';

// Admin -> Cohorts -> "A letter from prepared material" (first letters,
// docs/experiments/FIRST-LETTERS.md, "The letter screen"). For one X
// handle: find what the bucket and Loore hold, make the account ready,
// bring in its newest tweets, update its profile, optionally infer its
// intentions, generate the letter's draft, review and edit it, and submit
// it as an invitation (the manual form's own code on the server). Every
// step shows its state and survives a reload. An account someone uses is
// never read: the screen says to write that letter by hand.

// How often an open draft is asked for again while a step runs.
export const POLL_MS = 5000;

export const STEP_ROWS = [
  { key: 'find', n: 1, title: 'Find' },
  { key: 'load', n: 2, title: 'Make the account ready', button: 'Make ready' },
  { key: 'tweets', n: 3, title: 'Bring in the newest tweets', button: 'Bring in tweets' },
  { key: 'profile', n: 4, title: 'Update the profile', button: 'Update profile' },
  { key: 'intentions', n: 5, title: 'Infer intentions', button: 'Infer intentions' },
  { key: 'generate', n: 6, title: 'Generate the draft', button: 'Generate' },
];

const STATE_WORDS = {
  none: 'Not started', running: 'Running…', done: 'Done',
  skipped: 'Skipped', failed: 'Failed',
};

const GENERATION_STATE = { none: 'none', generating: 'running', ready: 'done', failed: 'failed' };

const PART_FIELDS = [
  { key: 'opening', label: 'The opening' },
  { key: 'public', label: 'For you, public (anyone with the link reads it)' },
  { key: 'covered', label: 'For you, covered (only they read it, after they sign in)' },
  { key: 'closing', label: 'The closing (covered too)' },
];

const SECTIONS = [
  { key: 'tweets', title: 'Tweets to reply under' },
  { key: 'notes', title: 'Notes for your first message' },
  { key: 'evidence', title: 'Evidence and confidence' },
  { key: 'read_through', title: 'Read through' },
];

const boxStyle = {
  border: '1px solid var(--border)', borderRadius: '10px', padding: '20px',
  marginBottom: '24px', display: 'flex', flexDirection: 'column', gap: '16px',
};
const h2Style = {
  margin: 0, fontFamily: 'var(--serif)', fontWeight: 400, fontSize: '1.5rem',
  color: 'var(--text-primary)',
};
const h3Style = { ...h2Style, fontSize: '1.15rem' };
const hintStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.82rem', lineHeight: 1.5,
  color: 'var(--text-secondary)', margin: 0,
};
const errorStyle = { color: 'var(--error)', fontSize: '0.9rem', margin: 0 };
const inputStyle = {
  minHeight: '42px', padding: '0 12px', borderRadius: '6px', boxSizing: 'border-box',
  border: '1px solid var(--border)', backgroundColor: 'var(--bg-input)',
  color: 'var(--text-primary)', fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
};
const textareaStyle = {
  width: '100%', boxSizing: 'border-box', minHeight: '64px', padding: '10px 12px',
  borderRadius: '6px', border: '1px solid var(--border)', backgroundColor: 'var(--bg-input)',
  color: 'var(--text-primary)', fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.92rem',
  lineHeight: 1.5, resize: 'vertical',
};
const smallButton = {
  minHeight: '34px', padding: '0 12px', borderRadius: '6px',
  border: '1px solid var(--border-hover)', background: 'transparent',
  color: 'var(--text-primary)', fontFamily: 'var(--sans)', fontWeight: 300,
  fontSize: '0.82rem', cursor: 'pointer',
};
const readOnlyStyle = {
  border: '1px solid var(--border)', borderRadius: '8px', padding: '10px 14px',
  background: 'var(--bg-surface)', fontSize: '0.88rem', overflowWrap: 'anywhere',
};

/** The state of a step row: the generation's for step 6. */
export function stepState(draft, key) {
  if (key === 'generate') return GENERATION_STATE[draft.generation.state] || 'none';
  const state = ((draft.steps || {})[key] || {}).state || 'none';
  // An account someone uses is never made ready here.
  if (key === 'load' && state === 'none' && draft.used) return 'skipped';
  return state;
}

/** Whether something is under way, so the screen asks again: a step,
 * the chain, or a "Draft it" for the first message. */
export function isWorking(draft) {
  if (!draft) return false;
  if (draft.chain && !draft.chain.done) return true;
  if (draft.first_message_job && draft.first_message_job.state === 'drafting') return true;
  return STEP_ROWS.some((row) => stepState(draft, row.key) === 'running');
}

/** The cohort's template with every [handle] replaced by the handle, as
 * the manual form fills an empty opening (utils/cohort.opening_from_template). */
export function openingFromTemplate(template, handle) {
  const text = template || '';
  return handle ? text.split('[handle]').join(handle) : text;
}

/** The invitation's private part as the server makes it. */
export function privatePart(covered, closing) {
  return [covered, closing].map((p) => (p || '').trim()).filter(Boolean).join('\n\n');
}

export function formFromReview(review) {
  if (!review) return null;
  return {
    parts: { opening: '', public: '', covered: '', closing: '', ...(review.parts || {}) },
    questions: [0, 1, 2].map((i) => (review.questions || [])[i] || ''),
    chosen: review.chosen === undefined ? null : review.chosen,
    first_message: review.first_message || '',
  };
}

/** The question the invitation would get: the chosen one, or none. */
export function chosenQuestion(form) {
  if (!form || form.chosen === null || form.chosen === undefined) return '';
  return form.questions[form.chosen] || '';
}

function draftKey(draft) {
  const review = draft.review || {};
  return `${draft.id}|${review.edited_at || ''}|${draft.generation.generated_at || ''}`
    + `|${review.first_message_at || ''}`;
}

function firstMessageNote(job) {
  if (!job || job.state !== 'done') return null;
  const cost = job.cost_usd != null ? `, ${usd(job.cost_usd)}` : '';
  return `Drafted by ${job.model}${cost}, on their account.`;
}

function usd(v) {
  if (v == null) return '?';
  return v < 0.01 ? `$${v.toFixed(4)}` : `$${v.toFixed(2)}`;
}

function findDetail(find) {
  if (!find || !find.state) return null;
  const lines = [];
  if (find.bundle) {
    const k = find.bundle.counts || {};
    lines.push(`Prepared material in the bucket: @${find.bundle.handle}, `
      + `${k.nodes != null ? `${k.nodes} entries, ` : ''}`
      + `${k.profiles != null ? `${k.profiles} profile versions, ` : ''}`
      + `exported ${(find.bundle.exported_at || '?').slice(0, 10)}, `
      + `tweets up to ${(find.bundle.newest_entry_at || '?').slice(0, 10)}.`);
  } else {
    lines.push(`No prepared material: ${find.bundle_error || 'the bucket has nothing for this handle.'}`);
  }
  if (find.x_id) lines.push(`X id ${find.x_id}.`);
  else if (find.archive_note) lines.push(find.archive_note);
  if (find.account) {
    const signed = find.account.sign_in === 'never' ? 'nobody has signed in to it'
      : find.account.sign_in === 'unknown' ? 'it may have been signed in to (it predates the record)'
        : 'someone has signed in to it';
    lines.push(`Loore account @${find.account.username}: ${signed}.`);
  } else {
    lines.push('No Loore account with this X id yet.');
  }
  if (find.invitation_id) lines.push('This cohort already has an invitation for this handle.');
  return lines;
}

function stepDetail(draft, row) {
  if (row.key === 'find') return findDetail(draft.find);
  if (row.key === 'generate') {
    const g = draft.generation;
    const lines = [];
    if (g.state === 'generating') {
      lines.push(g.submitted_at ? `Sent ${formatDateTime(g.submitted_at)}; the batch usually takes minutes.`
        : 'Preparing the request…');
    }
    if (g.generated_at) {
      lines.push(`Last draft ${formatDateTime(g.generated_at)}, ${usd(g.cost_usd)}`
        + `${g.total_cost_usd > g.cost_usd ? ` (${usd(g.total_cost_usd)} in all)` : ''}.`);
    }
    if (g.error) lines.push(g.error);
    return lines;
  }
  const s = (draft.steps || {})[row.key] || {};
  const lines = [];
  if (row.key === 'load' && !s.state && draft.used) {
    lines.push('Skipped: someone uses this account, so its letter is written by hand.');
  }
  if (s.state === 'running' && s.total) lines.push(`${s.done || 0} of ${s.total}`);
  if (s.note) lines.push(s.note);
  if (s.error) lines.push(s.error);
  if (s.started_at && s.state) lines.push(`Started ${formatDateTime(s.started_at)}.`);
  return lines;
}

function StepRow({ draft, row, busy, blocked, onStart, estimate }) {
  const state = stepState(draft, row.key);
  const detail = stepDetail(draft, row) || [];
  let label = row.button;
  if (row.key === 'generate' && draft.review) label = `Generate again (about ${usd(estimate)})`;
  if (row.key === 'generate' && !draft.review) label = `Generate (about ${usd(estimate)})`;
  return (
    <li data-testid={`step-${row.key}`} style={{
      display: 'flex', gap: '12px', alignItems: 'flex-start', padding: '10px 0',
      borderTop: '1px solid var(--border)',
    }}>
      <span style={{ ...hintStyle, minWidth: '1.4em', fontSize: '0.95rem' }}>{row.n}.</span>
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: '4px' }}>
        <div style={{ display: 'flex', gap: '10px', alignItems: 'baseline', flexWrap: 'wrap' }}>
          <strong style={{ fontWeight: 400, color: 'var(--text-primary)' }}>{row.title}</strong>
          <span style={{
            ...hintStyle, color: state === 'failed' ? 'var(--error)'
              : state === 'done' ? 'var(--accent)' : 'var(--text-secondary)',
          }}>{STATE_WORDS[state]}</span>
        </div>
        {detail.map((line) => <p key={line} style={hintStyle}>{line}</p>)}
      </div>
      {row.key !== 'find' && (
        <button type="button" style={smallButton} disabled={!!busy || blocked || state === 'running'}
          onClick={() => onStart(row.key)}>
          {busy === row.key ? 'Starting…' : label}
        </button>
      )}
    </li>
  );
}

function QuestionChoice({ index, form, setForm, review }) {
  const modelPick = review.model_pick === index;
  const notes = (review.question_notes || [])[index];
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
      <label style={{ ...hintStyle, color: 'var(--text-primary)', display: 'flex', gap: '8px', alignItems: 'center' }}>
        <input type="radio" name="letter-question" checked={form.chosen === index}
          onChange={() => setForm((f) => ({ ...f, chosen: index }))} />
        Use question {index + 1}{modelPick ? ' (the model\'s pick)' : ''}
      </label>
      <textarea aria-label={`Question ${index + 1}`} value={form.questions[index]} maxLength={2000}
        style={textareaStyle}
        onChange={(e) => {
          const value = e.target.value;
          setForm((f) => ({ ...f, questions: f.questions.map((q, i) => (i === index ? value : q)) }));
        }} />
      {notes && (
        <details>
          <summary style={hintStyle}>What it rests on, and what speaks against it</summary>
          <div style={readOnlyStyle}><MarkdownBody>{notes}</MarkdownBody></div>
        </details>
      )}
    </div>
  );
}

function Review({ draft, cohort, Preview, onChanged, isMobile }) {
  const review = draft.review;
  const formKey = draftKey(draft);
  const [form, setForm] = useState(() => formFromReview(review));
  // The saved state the fields were last filled from: the fields count as
  // changed against it, not against what the server says now.
  const [baseline, setBaseline] = useState(() => JSON.stringify(formFromReview(review)));
  const [savedKey, setSavedKey] = useState(formKey);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [dropAsk, setDropAsk] = useState(false);
  const [preview, setPreview] = useState(false);
  const dirty = JSON.stringify(form) !== baseline;

  const fillFrom = useCallback((next) => {
    const filled = formFromReview(next.review);
    setForm(filled);
    setBaseline(JSON.stringify(filled));
    setSavedKey(draftKey(next));
  }, []);

  // A new saved state (his save, a newer output) fills the fields again,
  // unless he has changed them since they were filled.
  useEffect(() => {
    if (formKey !== savedKey && !dirty) fillFrom(draft);
  }, [formKey, savedKey, dirty, draft, fillFrom]);

  // The preview's link cards: the server's cards of this draft's saved
  // text (a draft has no invitation code yet; only its cohort's founder
  // gets them). Read when the preview opens and after each saved state.
  const [cards, setCards] = useState(null);
  useEffect(() => {
    if (!preview) return undefined;
    let alive = true;
    api.get(`/admin/cohorts/${cohort.id}/letter-drafts/${draft.id}/previews`)
      .then((res) => { if (alive && res && res.data) setCards(res.data); })
      .catch(() => {});
    return () => { alive = false; };
  }, [preview, cohort.id, draft.id, formKey]);

  const save = useCallback(async () => {
    setBusy('save');
    setError('');
    try {
      const res = await api.put(`/admin/cohorts/${cohort.id}/letter-drafts/${draft.id}`, form);
      onChanged(res.data.draft);
      fillFrom(res.data.draft);
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy('');
  }, [cohort.id, draft.id, form, onChanged, fillFrom]);

  const dropEdits = useCallback(async () => {
    setBusy('drop');
    setError('');
    try {
      const res = await api.delete(`/admin/cohorts/${cohort.id}/letter-drafts/${draft.id}/edits`);
      onChanged(res.data.draft);
      fillFrom(res.data.draft);
    } catch (err) {
      setError(errorSentence(err));
    }
    setDropAsk(false);
    setBusy('');
  }, [cohort.id, draft.id, onChanged, fillFrom]);

  const submit = useCallback(async () => {
    setBusy('submit');
    setError('');
    try {
      if (dirty) {
        await api.put(`/admin/cohorts/${cohort.id}/letter-drafts/${draft.id}`, form);
      }
      const res = await api.post(`/admin/cohorts/${cohort.id}/letter-drafts/${draft.id}/submit`);
      onChanged(res.data.draft, true);
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy('');
  }, [cohort.id, draft.id, dirty, form, onChanged]);

  // "Draft it" for the first message: what is changed here is saved
  // first, then the person's own model drafts it from the letter and the
  // chosen question as saved; the text lands on the draft.
  const draftFirstMessage = useCallback(async () => {
    setBusy('first');
    setError('');
    try {
      if (dirty) {
        const saved = await api.put(`/admin/cohorts/${cohort.id}/letter-drafts/${draft.id}`, form);
        onChanged(saved.data.draft);
        fillFrom(saved.data.draft);
      }
      await api.post(`/admin/cohorts/${cohort.id}/first-message`, { letter_draft_id: draft.id });
      const res = await api.get(`/admin/cohorts/${cohort.id}/letter-drafts/${draft.id}`);
      onChanged(res.data.draft);
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy('');
  }, [cohort.id, draft.id, dirty, form, onChanged, fillFrom]);

  const submitted = !!draft.invitation;
  // A generation under way: its batch must be collected before the draft
  // becomes an invitation (the server refuses Submit meanwhile too).
  const generating = draft.generation.state === 'generating';
  // An intentions run under way: it ends before the draft becomes an
  // invitation (the server refuses Submit meanwhile too).
  const inferring = stepState(draft, 'intentions') === 'running';
  const job = draft.first_message_job;
  const draftingFirst = busy === 'first' || !!(job && job.state === 'drafting');
  const setPart = (key) => (value) => setForm((f) => ({ ...f, parts: { ...f.parts, [key]: value } }));
  const templateOpening = openingFromTemplate(cohort.about, draft.handle);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
      <h3 style={h3Style}>7. Review and edit</h3>
      {!review.letter_found && (
        <p role="alert" style={errorStyle}>
          The output could not be read into the letter&apos;s parts ({(review.problems || []).join(', ')}).
          Its raw text is on the right; fill the parts by hand.
        </p>
      )}
      {review.newer_output && (
        <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
          <p style={hintStyle}>A newer draft arrived after your edits. Your edits are kept.</p>
          <button type="button" style={smallButton} disabled={submitted}
            onClick={() => setDropAsk(true)}>Use the newer draft</button>
        </div>
      )}
      <div style={{
        display: 'grid', gap: '20px',
        gridTemplateColumns: isMobile ? '1fr' : 'minmax(0, 3fr) minmax(0, 2fr)',
      }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
          {PART_FIELDS.map((f) => (
            <React.Fragment key={f.key}>
              <MarkdownEditor id={`letter-draft-${f.key}`} label={f.label}
                value={form.parts[f.key]} onChange={setPart(f.key)} minHeight="140px"
                disabled={submitted} />
              {f.key === 'opening' && templateOpening && templateOpening.trim() !== (form.parts.opening || '').trim()
                && !submitted && (
                <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap', marginTop: '-6px' }}>
                  <p style={hintStyle}>
                    This is the model&apos;s copy of the prompt&apos;s opening; the cohort&apos;s template differs.
                  </p>
                  <button type="button" style={smallButton}
                    onClick={() => setPart('opening')(templateOpening)}>
                    Use the cohort&apos;s template
                  </button>
                </div>
              )}
            </React.Fragment>
          ))}
          <div>
            <button type="button" style={plainButton} onClick={() => setPreview((p) => !p)}>
              {preview ? 'Hide the letter page' : 'Preview the letter page'}
            </button>
          </div>
          {preview && Preview && (
            <LinkPreviews scope=".loore-letter-draft-preview"
              table={cards && cards.links} notes={cards && cards.notes}>
              <div className="loore-letter-draft-preview">
                <Preview cohort={cohort} handle={draft.handle} opening={form.parts.opening}
                  letter={form.parts.public} letterPrivate={privatePart(form.parts.covered, form.parts.closing)} />
              </div>
            </LinkPreviews>
          )}
          {preview && dirty && (
            <p style={hintStyle}>The cards on its links follow the text as last saved.</p>
          )}
          <h3 style={h3Style}>The question for their reflection</h3>
          {[0, 1, 2].map((i) => (
            <QuestionChoice key={i} index={i} form={form} setForm={setForm} review={review} />
          ))}
          <label style={{ ...hintStyle, color: 'var(--text-primary)', display: 'flex', gap: '8px', alignItems: 'center' }}>
            <input type="radio" name="letter-question" checked={form.chosen === null}
              onChange={() => setForm((f) => ({ ...f, chosen: null }))} />
            No prepared question (Loore asks its default)
          </label>
          {review.pick_note && (
            <div style={readOnlyStyle}><MarkdownBody>{review.pick_note}</MarkdownBody></div>
          )}
          <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
            <button type="button" style={plainButton} disabled={!dirty || !!busy || submitted}
              onClick={save}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
            {review.edited_at && <span style={hintStyle}>Your edits, saved {formatDateTime(review.edited_at)}.</span>}
          </div>
        </div>
        <aside style={{ display: 'flex', flexDirection: 'column', gap: '12px' }} aria-label="The model's notes">
          {SECTIONS.map((s) => (review.sections || {})[s.key] ? (
            <section key={s.key}>
              <h3 style={{ ...h3Style, fontSize: '1rem', marginBottom: '6px' }}>{s.title}</h3>
              <div style={readOnlyStyle}><MarkdownBody>{review.sections[s.key]}</MarkdownBody></div>
            </section>
          ) : null)}
          <details open={!review.letter_found}>
            <summary style={hintStyle}>The model&apos;s raw output</summary>
            <pre data-testid="raw-output" style={{ ...readOnlyStyle, whiteSpace: 'pre-wrap', fontFamily: 'var(--mono, monospace)' }}>
              {review.raw}
            </pre>
          </details>
        </aside>
      </div>
      <h3 style={h3Style}>8. The first message</h3>
      <FirstMessageField id="letter-draft-first-message" value={form.first_message}
        onChange={(value) => setForm((f) => ({ ...f, first_message: value }))}
        question={chosenQuestion(form)} onDraft={draftFirstMessage}
        drafting={draftingFirst} disabled={submitted || !!busy}
        error={job && job.state === 'failed' ? job.error : ''}
        note={firstMessageNote(job)} />
      <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
        <button type="button" style={plainButton} disabled={!dirty || !!busy || submitted}
          onClick={save}>{busy === 'save' ? 'Saving…' : 'Save the first message'}</button>
      </div>
      <h3 style={h3Style}>9. Submit</h3>
      {submitted ? (
        <SubmittedLink invitation={draft.invitation} />
      ) : (
        <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
          <button type="button" style={accentButton} disabled={!!busy || generating || inferring || !form.first_message.trim()} onClick={submit}>
            {busy === 'submit' ? 'Making the invitation…' : 'Submit: make the invitation'}
          </button>
          <span style={hintStyle}>
            {generating
              ? 'A new draft is being generated: Submit waits until it arrives.'
              : inferring
                ? 'The intentions are being inferred: Submit waits until the step ends.'
                : !form.first_message.trim()
                  ? FIRST_MESSAGE_TEXT.required
                  : 'Makes the invitation as "Add an invitation" does: the private part is the covered part and the closing; the question is the one chosen; the first message goes to their account with its audio.'}
          </span>
        </div>
      )}
      {error && <p role="alert" style={errorStyle}>{error}</p>}
      <ConfirmDialog open={dropAsk} title="Use the newer draft?"
        body="Your saved edits of this letter and its questions are dropped."
        confirmLabel="Use the newer draft" busy={busy === 'drop'}
        onClose={() => setDropAsk(false)} onConfirm={dropEdits} />
    </div>
  );
}

function SubmittedLink({ invitation }) {
  const link = `${window.location.origin}${invitation.link}`;
  return (
    <div role="status" style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
      <p style={hintStyle}>
        The invitation is made. Loore sends nothing: send this link yourself.
      </p>
      <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
        <code style={{ fontSize: '0.82rem', wordBreak: 'break-all', color: 'var(--text-primary)' }}>{link}</code>
        <CopyButton text={link} title="Copy link" />
      </div>
    </div>
  );
}

function DraftView({ cohort, draft, setDraft, Preview, onSubmitted, estimate }) {
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  // Step 5 is in the chain unless he unticks it (Peter, 2026-12-07).
  const [withIntentions, setWithIntentions] = useState(true);
  const isMobile = useIsMobile(720);
  const base = `/admin/cohorts/${cohort.id}/letter-drafts/${draft.id}`;

  const call = useCallback(async (key, method, path, body) => {
    setBusy(key);
    setError('');
    try {
      const res = await api[method](`${base}${path}`, body);
      setDraft(res.data.draft);
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy('');
  }, [base, setDraft]);

  const chainRunning = !!(draft.chain && !draft.chain.done);
  const submitted = !!draft.invitation;
  const blocked = !!draft.used || submitted || chainRunning;
  const onChanged = useCallback((next, didSubmit) => {
    setDraft(next);
    if (didSubmit && onSubmitted) onSubmitted();
  }, [setDraft, onSubmitted]);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
      <div style={{ display: 'flex', gap: '10px', alignItems: 'baseline', flexWrap: 'wrap' }}>
        <h3 style={h3Style}>@{draft.handle}</h3>
        {draft.account && <span style={hintStyle}>Loore account @{draft.account.username}</span>}
        <button type="button" style={smallButton} disabled={!!busy || submitted}
          onClick={() => call('find', 'post', '/find')}>Check again</button>
      </div>
      {draft.used && (
        <p role="alert" style={{ ...errorStyle, color: 'var(--text-primary)' }}>{draft.used.message}</p>
      )}
      {submitted && (
        <p style={hintStyle}>This letter was submitted as an invitation; it is in the list below.</p>
      )}
      <ol style={{ listStyle: 'none', margin: 0, padding: 0 }}>
        {STEP_ROWS.map((row) => (
          <StepRow key={row.key} draft={draft} row={row} busy={busy} estimate={estimate}
            blocked={blocked}
            onStart={(key) => call(key, 'post', `/steps/${key}`)} />
        ))}
      </ol>
      <div style={{ display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap' }}>
        <button type="button" style={accentButton} disabled={!!busy || blocked}
          onClick={() => call('run', 'post', '/run', { intentions: withIntentions })}>
          {busy === 'run' ? 'Starting…' : 'Run steps 2–6'}
        </button>
        <label style={{ ...hintStyle, display: 'flex', gap: '6px', alignItems: 'center' }}>
          <input type="checkbox" checked={withIntentions} disabled={blocked}
            onChange={(e) => setWithIntentions(e.target.checked)} />
          with step 5, Infer intentions (windows on GPT-6 Luna, then one merge on the account's model: cents a person)
        </label>
        {chainRunning && (
          <button type="button" style={quietButton} disabled={!!busy}
            onClick={() => call('stop', 'post', '/stop')}>Stop after this step</button>
        )}
      </div>
      {draft.chain && draft.chain.error && <p role="alert" style={errorStyle}>{draft.chain.error}</p>}
      {draft.generation.unused_output && (
        <details>
          <summary style={hintStyle}>The last run&apos;s text, which did not become the draft</summary>
          <pre data-testid="unused-output" style={{ ...readOnlyStyle, whiteSpace: 'pre-wrap', fontFamily: 'var(--mono, monospace)' }}>
            {draft.generation.unused_output}
          </pre>
        </details>
      )}
      {error && <p role="alert" style={errorStyle}>{error}</p>}
      {draft.review && (
        <Review key={draft.id} draft={draft} cohort={cohort} Preview={Preview}
          onChanged={onChanged} isMobile={isMobile} />
      )}
      {!draft.review && submitted && <SubmittedLink invitation={draft.invitation} />}
    </div>
  );
}

/**
 * The letter screen. ``Preview`` renders the letter page as the invited
 * person sees it (AdminCohorts' LetterPreview, passed in so the two files
 * do not import each other).
 */
export default function LetterDrafts({ cohort, Preview, onSubmitted }) {
  const [list, setList] = useState([]);
  const [estimate, setEstimate] = useState(null);
  const [handle, setHandle] = useState('');
  const [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const base = `/admin/cohorts/${cohort.id}/letter-drafts`;

  const loadList = useCallback(async () => {
    try {
      const res = await api.get(base);
      setList(res.data.drafts || []);
      setEstimate(res.data.estimate_usd);
    } catch (err) {
      setError(errorSentence(err, 'The letter drafts could not be loaded.'));
    }
  }, [base]);

  useEffect(() => {
    setDraft(null);
    loadList();
  }, [loadList]);

  const open = useCallback(async (id) => {
    setError('');
    try {
      const res = await api.get(`${base}/${id}`);
      setDraft(res.data.draft);
    } catch (err) {
      setError(errorSentence(err));
    }
  }, [base]);

  // While a step runs, the draft is asked for again.
  const working = isWorking(draft);
  const draftId = draft ? draft.id : null;
  useEffect(() => {
    if (!working || !draftId) return undefined;
    const timer = setInterval(() => {
      api.get(`${base}/${draftId}`).then((res) => setDraft(res.data.draft)).catch(() => {});
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [working, draftId, base]);

  const find = useCallback(async (e) => {
    if (e) e.preventDefault();
    if (!handle.trim() || busy) return;
    setBusy(true);
    setError('');
    try {
      const res = await api.post(base, { x_handle: handle.trim() });
      setDraft(res.data.draft);
      setHandle('');
      loadList();
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy(false);
  }, [base, handle, busy, loadList]);

  const updateDraft = useCallback((next) => {
    setDraft(next);
    setList((rows) => rows.map((r) => (r.id === next.id ? { ...r, state: next.generation.state,
      submitted: !!next.invitation } : r)));
  }, []);

  const bubble = (active) => ({
    padding: '5px 12px', borderRadius: '16px', cursor: 'pointer',
    border: `1px solid ${active ? 'var(--accent)' : 'var(--border)'}`,
    background: active ? 'var(--bg-card)' : 'none',
    color: active ? 'var(--text-primary)' : 'var(--text-muted)',
    fontFamily: 'var(--sans)', fontSize: '0.8rem', fontWeight: 300,
  });

  return (
    <div style={boxStyle} data-testid="letter-drafts">
      <h2 style={h2Style}>A letter from prepared material</h2>
      <p style={hintStyle}>
        For one X handle: makes the account ready from the bucket, brings in its newest tweets,
        updates its profile, and drafts the letter with the letter prompt (Opus 4.5). You review
        and edit the draft, then submit it as an invitation. Only an account nobody has used is
        read; for anyone else, write the letter by hand in &quot;Add an invitation&quot;.
      </p>
      <form onSubmit={find} style={{ display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
        <label htmlFor="letter-draft-handle" style={{ position: 'absolute', left: '-9999px' }}>The X handle to prepare a letter for</label>
        <input id="letter-draft-handle" type="text" value={handle} placeholder="@handle"
          autoCapitalize="none" autoCorrect="off" spellCheck={false}
          onChange={(e) => setHandle(e.target.value)} style={{ ...inputStyle, width: '240px' }} />
        <button type="submit" style={plainButton} disabled={busy || !handle.trim()}>
          {busy ? 'Finding…' : 'Find'}
        </button>
      </form>
      {list.length > 0 && (
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          {list.map((d) => (
            <button key={d.id} type="button" style={bubble(draft && draft.id === d.id)}
              onClick={() => open(d.id)}>
              @{d.handle}{d.submitted ? ' · submitted' : d.state === 'ready' ? ' · draft' : ''}
            </button>
          ))}
        </div>
      )}
      {error && <p role="alert" style={errorStyle}>{error}</p>}
      {draft && (
        <DraftView key={draft.id} cohort={cohort} draft={draft} setDraft={updateDraft}
          Preview={Preview} estimate={draft.generation.estimate_usd != null
            ? draft.generation.estimate_usd : estimate}
          onSubmitted={() => { loadList(); if (onSubmitted) onSubmitted(); }} />
      )}
    </div>
  );
}
