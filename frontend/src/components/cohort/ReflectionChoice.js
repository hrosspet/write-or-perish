import React from 'react';
import { Section, errorStyle, textStyle } from './cohortUi';
import {
  ModeCards, OpenError, SESSION_TEXT, reflectionReadOnly, replyFailed, termsDue,
  useOpenReflection,
} from './sessions';
import { ChoiceCard, ChoiceRow } from './ChoiceCards';
import TermsLinks, { AGREE_ON_START_LEAD } from '../TermsLinks';
import { FirstReflectionEnded } from '../FirstReflectionClosed';

// The way on from the letter (Peter, 2026-12-01): a private reflection on
// a question prepared for the person, by voice or in text, as the small
// cards at the end of the letter, with `trailing` (Not for me) beside
// them. Begun, the same cards continue it; when its last reply failed,
// they ask for it again. `inv` is the invitation from GET /api/cohort/me.
//
// The terms (the first-visit stories, 2026-12-14): no dialog stands
// before the letter. While the account's terms are not up to date, a line
// under the cards says that starting the reflection agrees to them, and a
// card that starts or continues it first agrees to them (useOpenReflection)
// and then calls `onTermsAccepted`, which updates the app's user. Not for
// me agrees to nothing.
//
// After the free days ended without a subscription (sessions.
// reflectionReadOnly, the thread page's own condition), a begun reflection
// is open for reading only: one card opens its thread, with Not for me
// beside it. One never begun cannot start: the thread page's "Your free
// days have ended" notice with Subscribe, and Not for me.

export const CHOICE_TEXT = {
  question: 'Loore has a question prepared for you.',
  noQuestion: 'Loore has a question for you to start with.',
  onlyYou: 'No other user can read this conversation.',
  reflectionBegun: 'Your private reflection. No other user can read it.',
  readReflection: 'Read your reflection',
  readOnly: 'Your private reflection, open for reading. No other user can read it.',
};

const termsLineStyle = {
  ...textStyle, fontSize: '0.85rem', color: 'var(--text-muted)',
  textAlign: 'center', maxWidth: 'none',
};

function ThreadFailed({ thread }) {
  return (
    <p role="alert" style={{ ...textStyle, color: 'var(--text-primary)', textAlign: 'center', maxWidth: 'none' }}>
      {thread.tip_is_opening ? SESSION_TEXT.openingFailed : SESSION_TEXT.replyFailed}
      {thread.tip_error ? ` ${thread.tip_error}` : ''}
    </p>
  );
}

export function ReflectionChoice({
  inv, user, onChanged, onTermsAccepted, trailing = null,
}) {
  const thread = inv.reflection || {};
  const started = !!thread.node_id;
  const failed = replyFailed(thread);
  const ended = reflectionReadOnly(user);
  const readOnly = started && ended;
  // Reading, or the way to subscribe, agrees to nothing.
  const due = termsDue(user) && !ended;
  const { open, busy, error, termsError } = useOpenReflection(onChanged, {
    due, onAccepted: onTermsAccepted,
  });
  const lead = inv.has_question ? CHOICE_TEXT.question : CHOICE_TEXT.noQuestion;
  if (ended && !started) {
    // Never begun, and the free days have ended: the server refuses a
    // start (`no_subscription`), so no reflection cards; the thread
    // page's own notice instead, "Your free days have ended. Loore opens
    // again as soon as a subscription starts." with Subscribe (the first-
    // visit stories, 2026-12-14). Not for me still declines the
    // invitation and offers to delete what was prepared.
    return (
      <Section>
        <FirstReflectionEnded style={{ maxWidth: 'none' }} />
        {trailing && <ChoiceRow>{trailing}</ChoiceRow>}
      </Section>
    );
  }
  if (readOnly) {
    const readPath = (thread.open && thread.open.text)
      || `/node/${thread.tip_node_id || thread.node_id}`;
    return (
      <Section>
        <ChoiceRow>
          <ChoiceCard kind="text" label={CHOICE_TEXT.readReflection}
            disabled={!!busy} onClick={() => open('text', readPath)} />
          {trailing}
        </ChoiceRow>
        <p style={{ ...textStyle, textAlign: 'center', maxWidth: 'none' }}>
          {CHOICE_TEXT.readOnly}
        </p>
      </Section>
    );
  }
  return (
    <Section>
      <ModeCards verb={!started ? 'Reflect' : failed ? 'Try again' : 'Continue'}
        voice={!!(user && user.voice_mode_enabled)} busy={busy} trailing={trailing}
        onOpen={(mode) => open(mode, started && !failed && thread.open ? thread.open[mode] : null)} />
      {failed ? <ThreadFailed thread={thread} /> : (
        <p style={{ ...textStyle, textAlign: 'center', maxWidth: 'none' }}>
          {started ? CHOICE_TEXT.reflectionBegun : `${lead} ${CHOICE_TEXT.onlyYou}`}
        </p>
      )}
      {due && (
        <TermsLinks lead={AGREE_ON_START_LEAD} end="." style={termsLineStyle}
          testId="reflection-terms-line" />
      )}
      {termsError && <p role="alert" style={{ ...errorStyle, textAlign: 'center' }}>{termsError}</p>}
      <OpenError text={error} />
    </Section>
  );
}
