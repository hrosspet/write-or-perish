import React, { useCallback, useEffect, useRef, useState } from 'react';
import { FaSpinner } from 'react-icons/fa';
import api from '../../api';
import { CircleConfirmDialog } from '../CircleDialogs';
import MarkdownBody from '../MarkdownBody';
import DeleteAccountDialog from '../DeleteAccountDialog';
import RedactionView from './RedactionView';
import { CohortChoice, ReflectionOption, WriteYourselfChoice } from './CohortChoice';
import {
  INTERVIEW_TEXT, ModeButtons, OpenError, interviewReplyFailed, useOpenSession,
} from './sessions';
import {
  Section, FoldedLetter, accentButton, quietButton,
  textStyle, smallStyle, errorStyle, readersStyle, rowStyle, accentLinkStyle,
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
  // Peter, 2026-12-01: sending is one-off.
  readers: (founder) => `Only ${founder} will be able to read this. Once you send it, ${founder} can read it, and it can't be taken back.`,
  sendTitle: (founder) => `Send the report to ${founder}?`,
  sendBody: (founder) => `Once sent, ${founder} can read it, and it can't be taken back. Nothing of the report changes afterwards.`,
  // The facts of what is about to be sent, from the state the dialog
  // shows (review of round 3).
  sendCount: (n) => (n === 0 ? 'Nothing is blacked out.'
    : n === 1 ? '1 part is blacked out.' : `${n} parts are blacked out.`),
  send: (founder) => `Send to ${founder}`,
  deleteAccount: 'Delete my account and all my data',
  closeLine: 'You can also close this page. Everything is kept, and you can come back.',
  // Kept on screen until the person blacks something out again or
  // dismisses it.
  cleared: (founder) => `The draft changed, so your black bars were removed. Black out again anything you don't want ${founder} to read before you send.`,
  dismiss: 'Dismiss',
  changed: 'The report changed. Look at it again before sending.',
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
  // The version on screen when Send's dialog opened (null: closed). Send
  // sends exactly that state, or nothing.
  const [confirmVersion, setConfirmVersion] = useState(null);
  // How many parts were blacked out in the state the dialog shows.
  const [confirmCount, setConfirmCount] = useState(0);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [linkSent, setLinkSent] = useState(false);
  const version = useRef(null);
  const stateRef = useRef(null);
  const queue = useRef(Promise.resolve(true));
  // A change of this page's was refused since the dialog opened.
  const refused = useRef(false);
  // Send is waiting for this page's saves before its dialog opens.
  const [asking, setAsking] = useState(false);
  // The free section as typed, and as the server last answered it: Send
  // goes on only when they are the same.
  const freeTyped = useRef('');
  const freeSaved = useRef('');

  // Every state applied (a load, a change, a refusal) that says the
  // redactions were dropped shows the notice; it stays until the person
  // blacks something out again or dismisses it.
  const apply = useCallback((redaction) => {
    version.current = redaction.version;
    freeSaved.current = redaction.free_text || '';
    if (redaction.cleared) setCleared(true);
    stateRef.current = redaction;
    setState(redaction);
  }, []);
  useEffect(() => { freeTyped.current = free; }, [free]);

  useEffect(() => {
    let alive = true;
    api.get('/cohort/report/redaction')
      .then((res) => {
        if (!alive) return;
        const redaction = res.data.redaction;
        apply(redaction);
        setFree(redaction.free_text || '');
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
        refused.current = true;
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

  // Send: first every change of this page's is saved; then the dialog
  // opens on the state now on screen, with editing off while it is open.
  const askToSend = async () => {
    setError('');
    setAsking(true);
    refused.current = false;
    try {
      if (freeDirty && !(await put({ free_text: free }))) return;
      await queue.current;
      if (refused.current) return;
      if (freeTyped.current !== freeSaved.current) {
        setError(REPORT_TEXT.changed);
        return;
      }
      setConfirmCount(stateRef.current ? stateRef.current.ranges.length : 0);
      setConfirmVersion(version.current);
    } finally {
      setAsking(false);
    }
  };

  const send = async () => {
    const seen = confirmVersion;
    setConfirmVersion(null);
    await queue.current;
    // The state changed since the dialog opened (a refused change, a new
    // draft elsewhere): nothing is sent; the person looks again.
    if (refused.current || version.current !== seen
        || freeTyped.current !== freeSaved.current) {
      setError(REPORT_TEXT.changed);
      return;
    }
    setSending(true);
    setError('');
    try {
      await api.post('/cohort/report/send', { version: seen });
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
  const confirming = confirmVersion !== null;
  const working = busy || sending || confirming || asking;

  return (
    <>
      <p style={textStyle}>{lead}</p>
      {report.task_status === 'failed' && <p style={smallStyle}>{REPORT_TEXT.failedAgain}</p>}
      {cleared && (
        <div role="alert" style={{ ...rowStyle, alignItems: 'baseline' }}>
          <p style={{ ...textStyle, color: 'var(--text-primary)', flex: '1 1 260px' }}>
            {REPORT_TEXT.cleared(founder)}
          </p>
          <button type="button" style={quietButton} onClick={() => setCleared(false)}>
            {REPORT_TEXT.dismiss}
          </button>
        </div>
      )}
      {hasDraft && (
        <RedactionView text={state.text} ranges={state.ranges} disabled={working}
          onRedact={async (start, end) => {
            if (await put({ add: [start, end] })) setCleared(false);
          }}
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
        <textarea id="cohort-free-text" value={free} disabled={sending || confirming || asking}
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
        <button type="button" style={accentButton} disabled={working} onClick={askToSend}>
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
        open={confirming}
        title={REPORT_TEXT.sendTitle(founder)}
        body={`${REPORT_TEXT.sendCount(confirmCount)} ${REPORT_TEXT.sendBody(founder)}`}
        confirmLabel={REPORT_TEXT.send(founder)}
        busy={busy || sending}
        onClose={() => setConfirmVersion(null)}
        onConfirm={send}
      />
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

export const CALL_TEXT = {
  canRead: (founder) => `${founder} can read your report. It was sent once and can't be taken back.`,
  setPrivate: (founder) => `${founder} can't read your report: it was set to Only me.`,
  noReport: 'You sent no report.',
  sentTitle: (founder) => `The report as ${founder} reads it`,
  interviewStays: 'Your interview stays yours to go on with, as a private conversation. Nothing more is drafted or sent from it.',
};

// The report as sent, read-only (one-off: nothing of it changes).
function SentReport({ nodeId, founder }) {
  const [text, setText] = useState(null);
  useEffect(() => {
    let alive = true;
    api.get(`/nodes/${nodeId}`)
      .then((res) => { if (alive) setText((res.data && res.data.content) || ''); })
      .catch(() => { if (alive) setText(null); });
    return () => { alive = false; };
  }, [nodeId]);
  if (text === null) return null;
  return (
    <details>
      <summary style={{ cursor: 'pointer', fontSize: '0.94rem', color: 'var(--text-secondary)', minHeight: '32px' }}>
        {CALL_TEXT.sentTitle(founder)}
      </summary>
      <div data-testid="sent-report" style={{
        marginTop: '10px', padding: '14px 16px', border: '1px solid var(--border)',
        borderRadius: '8px', fontFamily: 'var(--reading-serif)', fontSize: '1.02rem',
        lineHeight: 1.65, color: 'var(--text-primary)',
      }}>
        <MarkdownBody paragraphMargin="0 0 0.9em">{text}</MarkdownBody>
      </div>
    </details>
  );
}

export function CallStep({ inv, user, onChanged, onReview, openError, onOpenFailed }) {
  const founder = inv.cohort.founder;
  const report = inv.report || {};
  const interview = inv.interview || {};
  const { open, busy, error } = useOpenSession(onChanged, inv.cohort.name, onOpenFailed);
  let reportLine;
  if (report.sent_at) {
    reportLine = report.shared_with_founder ? CALL_TEXT.canRead(founder) : CALL_TEXT.setPrivate(founder);
  } else {
    reportLine = CALL_TEXT.noReport;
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
        {report.sent_at && report.sent_node_id && (
          <SentReport nodeId={report.sent_node_id} founder={founder} />
        )}
        {!report.sent_at && (
          // An earlier round's "Send nothing": the report is sent only
          // from its page, with the text on screen.
          <div style={rowStyle}>
            <button type="button" style={quietButton} onClick={onReview}>
              Read and send the report
            </button>
          </div>
        )}
      </Section>
      {interview.node_id && (
        <Section labelledBy="cohort-interview-after">
          <p style={smallStyle}>{CALL_TEXT.interviewStays}</p>
          <ModeButtons verb="Continue the interview" voice={!!user?.voice_mode_enabled} busy={busy}
            onOpen={(mode) => open(mode, interview.open && !interviewReplyFailed(interview)
              ? interview.open[mode] : null)} />
          <OpenError text={error || openError} />
        </Section>
      )}
      <ReflectionOption inv={inv} user={user} onChanged={onChanged} afterReport />
    </>
  );
}
