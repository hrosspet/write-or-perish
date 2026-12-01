import React from 'react';
import { Link } from 'react-router-dom';
import api from '../../api';
import {
  Section, textStyle, errorStyle, rowStyle, plainButton, linkStyle,
} from './cohortUi';
import {
  INTERVIEW_TEXT, ModeButtons, OpenError, interviewReplyFailed, useOpenSession,
} from './sessions';
import { errorSentence } from '../../utils/cohort';

// The two ways on from the letter (round 3; Peter, 2026-12-01): a private
// reflection on a question prepared for the person, and, where the cohort
// offers a group, the interview for it. Both stay open: someone who
// reflected first can start the interview later, and the other way round.
// `inv` is the invitation from GET /api/cohort/me.

export const CHOICE_TEXT = {
  reflectTitle: 'Reflect in private',
  question: 'Loore has a question prepared for you.',
  noQuestion: 'Loore has a question for you to start with.',
  // After the report is sent (Peter's words).
  afterReport: 'Loore has a question prepared for you based on your public tweets, that you might benefit from asking yourself.',
  onlyYou: 'Only you can read this conversation.',
  reflectionBegun: 'Your private reflection. Only you can read it.',
  interviewTitle: (name) => `Interview for ${name}`,
  interviewText: (founder) => `An interview with Loore about how the arrival of AI is landing on you, and a report from it that you can black out in parts before you decide whether to send it to ${founder}. Then one call with ${founder}, and the group's calls.`,
  interviewBegun: (name) => `Continue on the ${name} page`,
};

function ThreadFailed({ thread }) {
  return (
    <p role="alert" style={{ ...textStyle, color: 'var(--text-primary)' }}>
      {thread.tip_is_opening ? INTERVIEW_TEXT.openingFailed : INTERVIEW_TEXT.replyFailed}
      {thread.tip_error ? ` ${thread.tip_error}` : ''}
    </p>
  );
}

/**
 * The private reflection: start it, or continue it where it is (Try again
 * when its last reply failed). `afterReport`: the report step is behind
 * the person, and the page says where the question comes from.
 */
export function ReflectionOption({ inv, user, onChanged, afterReport = false, titled = true }) {
  const thread = inv.reflection || {};
  const started = !!thread.node_id;
  const failed = interviewReplyFailed(thread);
  const { open, busy, error } = useOpenSession(onChanged, inv.cohort.name, null, 'reflection');
  let lead;
  if (!started) {
    lead = inv.has_question
      ? (afterReport ? CHOICE_TEXT.afterReport : CHOICE_TEXT.question)
      : CHOICE_TEXT.noQuestion;
  }
  return (
    <Section title={titled ? CHOICE_TEXT.reflectTitle : null}
      labelledBy={titled ? 'cohort-reflect' : undefined}>
      {failed ? <ThreadFailed thread={thread} /> : (
        <p style={textStyle}>
          {started ? CHOICE_TEXT.reflectionBegun : `${lead} ${CHOICE_TEXT.onlyYou}`}
        </p>
      )}
      <ModeButtons verb={!started ? 'Reflect' : failed ? 'Try again' : 'Continue'}
        voice={!!(user && user.voice_mode_enabled)} busy={busy} primary={!started || failed}
        onOpen={(mode) => open(mode, started && !failed && thread.open ? thread.open[mode] : null)} />
      <OpenError text={error} />
    </Section>
  );
}

/**
 * The interview for the group: what it is and what it asks, then Start,
 * or, once begun, the way to the group's page where its steps are.
 */
export function InterviewOption({ inv, user, onChanged, onOpenFailed }) {
  const { name, founder, group_about: groupAbout } = inv.cohort;
  const started = !!(inv.interview && inv.interview.node_id);
  const { open, busy, error, noAi } = useOpenSession(onChanged, name, onOpenFailed, 'interview');
  return (
    <Section title={CHOICE_TEXT.interviewTitle(name)} labelledBy="cohort-interview-choice">
      {groupAbout && <p style={textStyle}>{groupAbout}</p>}
      <p style={textStyle}>{CHOICE_TEXT.interviewText(founder)}</p>
      {started ? (
        <Link to="/cohort" style={linkStyle}>{CHOICE_TEXT.interviewBegun(name)}</Link>
      ) : (
        <>
          <ModeButtons verb="Start the interview" voice={!!(user && user.voice_mode_enabled)}
            busy={busy} onOpen={(mode) => open(mode)} />
          {noAi ? <p role="alert" style={errorStyle}>{error}</p> : <OpenError text={error} />}
          {noAi && <WriteYourselfChoice founder={founder} onChanged={onChanged} />}
        </>
      )}
    </Section>
  );
}

/**
 * For an account set to No AI: no interview, no draft. What the person
 * wants the founder to know goes in the report's free section.
 */
export function WriteYourselfChoice({ founder, onChanged }) {
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState('');
  const write = async () => {
    setBusy(true);
    setError('');
    try {
      await api.post('/cohort/report/draft', { blank: true });
      if (onChanged) await onChanged();
    } catch (err) {
      setError(errorSentence(err));
      setBusy(false);
    }
  };
  return (
    <>
      <div style={rowStyle}>
        <button type="button" style={plainButton} disabled={busy} onClick={write}>
          Write to {founder} yourself
        </button>
      </div>
      {error && <p role="alert" style={errorStyle}>{error}</p>}
    </>
  );
}

/** Both ways on, as the letter ends. */
export function CohortChoice({ inv, user, onChanged, onOpenFailed }) {
  const group = inv.cohort.offers_group !== false;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '28px' }}>
      <ReflectionOption inv={inv} user={user} onChanged={onChanged} />
      {group && (
        <InterviewOption inv={inv} user={user} onChanged={onChanged} onOpenFailed={onOpenFailed} />
      )}
    </div>
  );
}
