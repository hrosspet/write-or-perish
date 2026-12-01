import React, { useCallback, useEffect, useRef, useState } from 'react';
import { FaSpinner } from 'react-icons/fa';
import { Link } from 'react-router-dom';
import api from '../../api';
import { CircleConfirmDialog } from '../CircleDialogs';
import DeleteAccountDialog from '../DeleteAccountDialog';
import RedactionView from './RedactionView';
import { CohortChoice, ReflectionOption, WriteYourselfChoice } from './CohortChoice';
import {
  INTERVIEW_TEXT, ModeButtons, OpenError, interviewReplyFailed, useOpenSession,
} from './sessions';
import {
  Section, FoldedLetter, accentButton, quietButton,
  textStyle, smallStyle, errorStyle, readersStyle, rowStyle, accentLinkStyle,
  linkStyle,
} from './cohortUi';
import { DRAFTING, errorSentence, onDayText } from '../../utils/cohort';

// The invited person's steps before the group (docs/experiments/
// FIRST-COHORT.md and FIRST-COHORT-ROUND3.md): the two ways on from the
// letter, the interview, the report (redacted, not rewritten), and the
// call with the founder. The private reflection stays open beside them.
// `inv` is the invitation from GET /api/cohort/me; `onChanged` reads it
// again after anything the server records.

export { INTERVIEW_TEXT, interviewReplyFailed };

// How often a draft being written is asked about (heuristic).
export const DRAFT_POLL_MS = 3000;
// How long the free section waits after the last keystroke before it is
// saved (heuristic, round 3). Send saves it first in any case.
export const FREE_SAVE_MS = 1000;

function useDraftPoll(active, path, pick, onDone) {
  useEffect(() => {
    if (!active) return undefined;
    let alive = true;
    const timer = setInterval(() => {
      api.get(path).then((res) => {
        const status = pick(res.data);
        if (alive && !DRAFTING.has(status)) onDone();
      }).catch(() => {});
    }, DRAFT_POLL_MS);
    return () => { alive = false; clearInterval(timer); };
  }, [active, path, pick, onDone]);
}

const pickReportStatus = (data) => data && data.report && data.report.task_status;

function letterOf(inv) {
  return (
    <FoldedLetter founder={inv.cohort.founder} letter={inv.letter}
      letterPrivate={inv.letter_private} code={inv.code} />
  );
}

// ── The two ways on, and the interview ──────────────────────────────────

export function StartStep({ inv, user, onChanged, onOpenFailed, openError }) {
  return (
    <>
      <CohortChoice inv={inv} user={user} onChanged={onChanged} onOpenFailed={onOpenFailed} />
      <OpenError text={openError} />
      <p style={smallStyle}>
        The interview: {INTERVIEW_TEXT.comeBack(inv.cohort.name)} Nothing is sent
        to {inv.cohort.founder} until you choose to send it.
      </p>
      {letterOf(inv)}
    </>
  );
}

// A cohort that offers no group: the private reflection and the letter.
export function ReflectStep({ inv, user, onChanged }) {
  return (
    <>
      <ReflectionOption inv={inv} user={user} onChanged={onChanged} />
      {letterOf(inv)}
    </>
  );
}

export function InterviewStep({ inv, user, onChanged, openError, onOpenFailed }) {
  const founder = inv.cohort.founder;
  const interview = inv.interview || {};
  const { open, busy, error, noAi } = useOpenSession(onChanged, inv.cohort.name, onOpenFailed);
  const [drafting, setDrafting] = useState(false);
  const [draftError, setDraftError] = useState('');
  const paths = interview.open;

  const finish = async () => {
    setDrafting(true);
    setDraftError('');
    try {
      await api.post('/cohort/report/draft', {});
      await onChanged();
    } catch (err) {
      setDraftError(errorSentence(err));
      setDrafting(false);
    }
  };

  const started = onDayText(interview.started_at);
  // A failed last reply: its reason, and Try again (the start route asks
  // for it again under the same parent) instead of Continue.
  const failed = interviewReplyFailed(interview);
  return (
    <>
      <Section title="The interview" labelledBy="cohort-interview">
        {failed ? (
          <p role="alert" style={{ ...textStyle, color: 'var(--text-primary)' }}>
            {interview.tip_is_opening ? INTERVIEW_TEXT.openingFailed : INTERVIEW_TEXT.replyFailed}
            {interview.tip_error ? ` ${interview.tip_error}` : ''}
          </p>
        ) : (
          <p style={textStyle}>
            {started ? `You started the interview ${started}. ` : ''}
            Continue where you left off. When you have said what you want to say,
            Loore writes the report from it.
          </p>
        )}
        <ModeButtons verb={failed ? 'Try again' : 'Continue'}
          voice={!!user?.voice_mode_enabled} busy={busy} primary={failed}
          onOpen={(mode) => open(mode, failed ? null : paths && paths[mode])} />
        {noAi ? <p role="alert" style={errorStyle}>{error}</p>
          : <OpenError text={error || openError} />}
        {noAi && <WriteYourselfChoice founder={founder} onChanged={onChanged} />}
      </Section>
      <Section labelledBy="cohort-done">
        <div style={rowStyle}>
          <button type="button" style={accentButton} disabled={drafting} onClick={finish}>
            {drafting ? 'Starting the report…' : "I'm done: write the report"}
          </button>
        </div>
        <p style={smallStyle}>
          You read the report first, and black out anything you want to keep to
          yourself. Nothing is sent to {founder} until you choose to.
        </p>
        {draftError && <p role="alert" style={errorStyle}>{draftError}</p>}
      </Section>
      <ReflectionOption inv={inv} user={user} onChanged={onChanged} />
      {letterOf(inv)}
    </>
  );
}

// ── The report: redacted, not rewritten ─────────────────────────────────

export const REPORT_TEXT = {
  drafting: 'Loore is writing your report from the interview. It appears here when it is ready, usually within a minute or two.',
  failed: 'Loore could not write the report.',
  failedAgain: 'Loore could not write a new draft. This is your earlier one.',
  // report.nothing_reason "no_ai": the person's messages are all set to
  // No AI; "empty" (or none): they said nothing in the interview yet.
  nothing: 'Loore found nothing in the interview it may use (parts set to No AI are left out). You can write to Peter yourself.',
  nothingSaid: 'There is nothing of yours in the interview yet, so Loore has nothing to draft from. You can continue the interview, then ask again.',
  // Peter, 2026-12-01: the draft is read and blacked out, not rewritten.
  redact: (founder) => `Loore wrote this draft from your interview. Select anything you don't want ${founder} to read and press Redact, or the Delete key: it becomes a black bar. Press a bar to restore it.`,
  own: (founder) => `This is your report. Select anything you don't want ${founder} to read and press Redact, or the Delete key: it becomes a black bar.`,
  noDraft: (founder) => `Write what you want ${founder} to know.`,
  freeLabel: (founder) => `Anything else ${founder} should know?`,
  freeLabelAlone: (founder) => `What should ${founder} know?`,
  freeHint: 'Optional. Sent as you write it.',
  restoreAll: 'Restore everything',
  readers: (founder) => `Only ${founder} will be able to read this. You can take it back later.`,
  send: (founder) => `Send to ${founder}`,
  deleteAccount: 'Delete my account and all my data',
  closeLine: 'You can also close this page. Everything is kept, and you can come back.',
  takenBack: (founder) => `You took the report back, so ${founder} can't read it now. Change what you want, and send it again.`,
  cleared: 'Your draft was changed elsewhere, so the parts you had blacked out show again. Check it before you send.',
  linkSent: (email) => `Check your email: Loore sent a confirmation link to ${email}. Nothing changes until you open it and confirm there.`,
  more: 'More to say? Continue the interview, then ask Loore to draft again.',
  draftAgain: 'Draft again',
  draftAgainTitle: 'Draft again?',
  draftAgainBody: 'Loore writes a new draft from the interview as it is now. The parts you blacked out are not kept; what you wrote under "Anything else" stays. This draft stays among your entries.',
};

// The interview can go on from the report step: more said, then a new
// draft asked for (behind a dialog: the redactions are not kept).
function MoreToSay({ inv, user, onChanged, openError, onOpenFailed, onDraftAgain, busy }) {
  const { open, busy: opening, error } = useOpenSession(onChanged, inv.cohort.name, onOpenFailed);
  const paths = inv.interview && inv.interview.open;
  if (!inv.interview || !inv.interview.node_id) return null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', borderTop: '1px solid var(--border)', paddingTop: '16px' }}>
      <p style={smallStyle}>{REPORT_TEXT.more}</p>
      <ModeButtons verb="Continue the interview" voice={!!user?.voice_mode_enabled} busy={opening}
        onOpen={(mode) => open(mode, paths && paths[mode])} />
      {onDraftAgain && (
        <button type="button" disabled={busy}
          style={{ ...quietButton, alignSelf: 'flex-start' }} onClick={onDraftAgain}>
          {REPORT_TEXT.draftAgain}
        </button>
      )}
      <OpenError text={error || openError} />
    </div>
  );
}

/**
 * The draft with its redactions and the free section, then the two
 * choices: Send to the founder, or delete the account (the Account page's
 * own deletion, behind its own dialog). Every change is kept on the
 * server at once; Send names the state on screen, and the server builds
 * the text it shares from it.
 */
function Redactor({ inv, user, onChanged, onSent, onBack, more }) {
  const founder = inv.cohort.founder;
  const report = inv.report || {};
  const [state, setState] = useState(null);
  const [loadError, setLoadError] = useState('');
  const [free, setFree] = useState('');
  const [busy, setBusy] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [cleared, setCleared] = useState(false);
  const [askRestoreAll, setAskRestoreAll] = useState(false);
  const [askDraftAgain, setAskDraftAgain] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [linkSent, setLinkSent] = useState(false);
  const version = useRef(null);
  const queue = useRef(Promise.resolve(true));

  const apply = useCallback((redaction) => {
    version.current = redaction.version;
    setState(redaction);
  }, []);

  useEffect(() => {
    let alive = true;
    api.get('/cohort/report/redaction')
      .then((res) => {
        if (!alive) return;
        const redaction = res.data.redaction;
        apply(redaction);
        setFree(redaction.free_text || '');
        setCleared(!!redaction.cleared);
      })
      .catch((err) => { if (alive) setLoadError(errorSentence(err, 'Your report could not be loaded. Reload the page to try again.')); });
    return () => { alive = false; };
  }, [apply, report.node_id]);

  // One change at a time, each on the state the last one answered.
  const put = useCallback((body) => {
    queue.current = queue.current.then(async () => {
      setBusy(true);
      try {
        const res = await api.put('/cohort/report/redaction', { version: version.current, ...body });
        apply(res.data.redaction);
        setError('');
        return true;
      } catch (err) {
        const data = err.response && err.response.data;
        if (data && data.redaction) apply(data.redaction);
        setError(errorSentence(err));
        return false;
      } finally {
        setBusy(false);
      }
    });
    return queue.current;
  }, [apply]);

  const savedFree = state ? (state.free_text || '') : '';
  const freeDirty = !!state && free !== savedFree;
  useEffect(() => {
    if (!freeDirty) return undefined;
    const timer = setTimeout(() => { put({ free_text: free }); }, FREE_SAVE_MS);
    return () => clearTimeout(timer);
  }, [free, freeDirty, put]);

  const send = async () => {
    setSending(true);
    setError('');
    if (freeDirty && !(await put({ free_text: free }))) {
      setSending(false);
      return;
    }
    await queue.current;
    try {
      await api.post('/cohort/report/send', { version: version.current });
      if (onSent) onSent();
      await onChanged();
    } catch (err) {
      const data = err.response && err.response.data;
      if (data && data.redaction) apply(data.redaction);
      setError(errorSentence(err));
      setSending(false);
    }
  };

  const draftAgain = async () => {
    setAskDraftAgain(false);
    setBusy(true);
    setError('');
    try {
      if (freeDirty) await put({ free_text: free });
      await queue.current;
      await api.post('/cohort/report/draft', {
        regenerate: true, discard_redactions: true, version: version.current,
      });
      await onChanged();
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy(false);
  };

  // The Account page's deletion, as the subscribe page calls it.
  const requestDeletion = async (typed) => {
    const res = await api.post('/account/delete', { confirm: typed });
    setDeleteOpen(false);
    if (res.data.status === 'scheduled') {
      window.location.assign(`/account-deleted?on=${encodeURIComponent(res.data.delete_on || '')}`);
      return;
    }
    setLinkSent(true);
  };

  if (loadError) return <p role="alert" style={errorStyle}>{loadError}</p>;
  if (!state) return <p style={smallStyle}>Loading…</p>;

  const hasDraft = state.text !== null && state.text !== undefined;
  let lead;
  if (!hasDraft) lead = REPORT_TEXT.noDraft(founder);
  else lead = state.written_by_loore ? REPORT_TEXT.redact(founder) : REPORT_TEXT.own(founder);
  const working = busy || sending;

  return (
    <>
      {report.sent_at && !report.shared_with_founder && (
        <p role="status" style={{ ...textStyle, color: 'var(--text-primary)' }}>{REPORT_TEXT.takenBack(founder)}</p>
      )}
      <p style={textStyle}>{lead}</p>
      {report.task_status === 'failed' && <p style={smallStyle}>{REPORT_TEXT.failedAgain}</p>}
      {cleared && <p role="status" style={smallStyle}>{REPORT_TEXT.cleared}</p>}
      {hasDraft && (
        <RedactionView text={state.text} ranges={state.ranges} disabled={working}
          onRedact={(start, end) => put({ add: [start, end] })}
          onRestore={(index) => put({ ranges: state.ranges.filter((_, i) => i !== index) })} />
      )}
      {hasDraft && state.ranges.length > 0 && (
        <button type="button" disabled={working}
          style={{ ...quietButton, alignSelf: 'flex-start' }}
          onClick={() => setAskRestoreAll(true)}>
          {REPORT_TEXT.restoreAll}
        </button>
      )}
      <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
        <label htmlFor="cohort-free-text" style={{ ...textStyle, color: 'var(--text-primary)' }}>
          {hasDraft ? REPORT_TEXT.freeLabel(founder) : REPORT_TEXT.freeLabelAlone(founder)}
        </label>
        <textarea id="cohort-free-text" value={free} disabled={sending}
          onChange={(e) => setFree(e.target.value)}
          style={{
            width: '100%', boxSizing: 'border-box', minHeight: hasDraft ? '110px' : '220px',
            background: 'var(--bg-input)', border: '1px solid var(--border)', borderRadius: '8px',
            color: 'var(--text-primary)', fontFamily: 'var(--sans)', fontSize: '0.95rem',
            fontWeight: 300, padding: '12px 14px', lineHeight: 1.6, resize: 'vertical',
          }} />
        <span aria-live="polite" style={smallStyle}>
          {REPORT_TEXT.freeHint}{freeDirty ? ' Not saved yet.' : ''}
        </span>
      </div>
      <p style={readersStyle}>{REPORT_TEXT.readers(founder)}</p>
      <div style={rowStyle}>
        <button type="button" style={accentButton} disabled={working} onClick={send}>
          {sending ? 'Sending…' : REPORT_TEXT.send(founder)}
        </button>
        <button type="button" disabled={working}
          style={{ ...quietButton, color: 'var(--error)' }}
          onClick={() => setDeleteOpen(true)}>
          {REPORT_TEXT.deleteAccount}
        </button>
      </div>
      <p style={smallStyle}>{REPORT_TEXT.closeLine}</p>
      {linkSent && <p role="status" style={smallStyle}>{REPORT_TEXT.linkSent(user && user.email)}</p>}
      {error && <p role="alert" style={errorStyle}>{error}</p>}
      {onBack && (
        <button type="button" style={{ ...quietButton, alignSelf: 'flex-start' }}
          disabled={working} onClick={onBack}>
          Back
        </button>
      )}
      {more(hasDraft ? () => setAskDraftAgain(true) : null, working)}
      <CircleConfirmDialog
        open={askRestoreAll}
        title="Restore everything?"
        body="Every black bar shows its text again. You can black parts out again afterwards."
        confirmLabel={REPORT_TEXT.restoreAll}
        busy={working}
        onClose={() => setAskRestoreAll(false)}
        onConfirm={() => { setAskRestoreAll(false); put({ ranges: [] }); }}
      />
      <CircleConfirmDialog
        open={askDraftAgain}
        title={REPORT_TEXT.draftAgainTitle}
        body={REPORT_TEXT.draftAgainBody}
        confirmLabel={REPORT_TEXT.draftAgain}
        busy={working}
        onClose={() => setAskDraftAgain(false)}
        onConfirm={draftAgain}
      />
      <DeleteAccountDialog
        open={deleteOpen}
        username={user && user.username}
        email={user && user.email}
        info={user && user.account_deletion}
        xConnected={!!(user && user.data_deletion && user.data_deletion.x_connected)}
        onConfirm={requestDeletion}
        onClose={() => setDeleteOpen(false)}
      />
    </>
  );
}

/**
 * The report: being written, failed, or the redaction page. `onSent` runs
 * after Send; `onBack` (when the call step opened this page to send a
 * report after all) goes back without sending.
 */
export function ReportStep({ inv, user, onChanged, onSent, onBack, openError, onOpenFailed }) {
  const founder = inv.cohort.founder;
  const report = inv.report || {};
  const status = report.task_status;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useDraftPoll(DRAFTING.has(status), '/cohort/report', pickReportStatus, onChanged);

  const draft = async (body) => {
    setBusy(true);
    setError('');
    try {
      await api.post('/cohort/report/draft', body);
      await onChanged();
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy(false);
  };

  const more = (onDraftAgain, working) => (
    <MoreToSay inv={inv} user={user} onChanged={onChanged}
      openError={openError} onOpenFailed={onOpenFailed}
      onDraftAgain={onDraftAgain} busy={working} />
  );

  if (DRAFTING.has(status)) {
    return (
      <Section title="Your report" labelledBy="cohort-report">
        <p role="status" style={{ ...textStyle, display: 'flex', gap: '10px', alignItems: 'baseline' }}>
          <FaSpinner className="spin" aria-hidden="true" style={{ flexShrink: 0 }} />
          <span>{REPORT_TEXT.drafting}</span>
        </p>
      </Section>
    );
  }

  if (!report.node_id && status !== 'done') {
    const nothing = status === 'nothing_to_draft';
    const noAi = nothing && report.nothing_reason === 'no_ai';
    return (
      <Section title="Your report" labelledBy="cohort-report">
        <p style={textStyle}>
          {!nothing ? REPORT_TEXT.failed : noAi ? REPORT_TEXT.nothing : REPORT_TEXT.nothingSaid}
        </p>
        <div style={rowStyle}>
          {inv.interview && inv.interview.node_id && !noAi && (
            <button type="button" style={accentButton} disabled={busy} onClick={() => draft({})}>
              Ask again
            </button>
          )}
        </div>
        {noAi && <WriteYourselfChoice founder={founder} onChanged={onChanged} />}
        {error && <p role="alert" style={errorStyle}>{error}</p>}
        {onBack && (
          <button type="button" style={{ ...quietButton, alignSelf: 'flex-start' }}
            disabled={busy} onClick={onBack}>
            Back
          </button>
        )}
        {more(null, busy)}
      </Section>
    );
  }

  return (
    <Section title="Your report" labelledBy="cohort-report">
      <Redactor inv={inv} user={user} onChanged={onChanged} onSent={onSent}
        onBack={onBack} more={more} />
    </Section>
  );
}

// ── The call ────────────────────────────────────────────────────────────

export function CallStep({ inv, user, onChanged, onReview }) {
  const founder = inv.cohort.founder;
  const report = inv.report || {};
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [askTakeBack, setAskTakeBack] = useState(false);

  // Taking the report back: the report as sent goes back to Only me (the
  // same steps as the author's own edit to Only me).
  const takeBack = async () => {
    setAskTakeBack(false);
    setBusy(true);
    setError('');
    try {
      await api.post('/cohort/report/take_back');
      await onChanged();
    } catch (err) {
      setError(errorSentence(err));
    }
    setBusy(false);
  };
  let reportLine;
  if (report.shared_with_founder) {
    reportLine = `Only ${founder} can read your report.`;
  } else if (report.sent_at) {
    reportLine = `${founder} can't read your report.`;
  } else {
    reportLine = 'You sent no report.';
  }

  return (
    <>
      <Section title={`A call with ${founder}`} labelledBy="cohort-call">
        {inv.call_done_at ? (
          <p style={textStyle}>
            Your call with {founder} is done. When {founder} adds you to the
            group, this page shows it.
          </p>
        ) : (
          <>
            {inv.booking_url ? (
              <>
                <p style={textStyle}>Choose a time for a call with {founder}.</p>
                <a href={inv.booking_url} target="_blank" rel="noopener noreferrer"
                  style={accentLinkStyle}>
                  Choose a time
                </a>
              </>
            ) : (
              <p style={textStyle}>
                Reply to {founder}'s message on X to find a time.
              </p>
            )}
            <p style={textStyle}>
              The call happens outside Loore. After it, you and {founder} decide
              whether you join the group. If you do, this page shows the group:
              the other members, the question of the week and the time of the
              next call.
            </p>
          </>
        )}
      </Section>
      <Section labelledBy="cohort-report-line">
        <p style={smallStyle}>{reportLine}</p>
        <div style={rowStyle}>
          {report.shared_with_founder && report.sent_node_id && (
            <>
              <Link to={`/node/${report.sent_node_id}`} style={linkStyle}>Open the report as sent</Link>
              <button type="button" style={quietButton} disabled={busy}
                onClick={() => setAskTakeBack(true)}>
                Take it back
              </button>
            </>
          )}
          {!report.shared_with_founder && (
            // Sent only from the report's page, with the text on screen.
            <button type="button" style={quietButton} disabled={busy} onClick={onReview}>
              Read and send the report
            </button>
          )}
        </div>
        {error && <p role="alert" style={errorStyle}>{error}</p>}
      </Section>
      <ReflectionOption inv={inv} user={user} onChanged={onChanged} afterReport />
      <CircleConfirmDialog
        open={askTakeBack}
        title="Take your report back?"
        body={`${founder} can no longer open it, and it leaves ${founder}'s Shared with you. Your draft and the parts you blacked out stay here: you can change them and send it again.`}
        confirmLabel="Take it back"
        busy={busy}
        onClose={() => setAskTakeBack(false)}
        onConfirm={takeBack}
      />
    </>
  );
}

