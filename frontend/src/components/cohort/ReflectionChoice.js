import React from 'react';
import { Section, errorStyle, textStyle } from './cohortUi';
import {
  ModeCards, OpenError, SESSION_TEXT, replyFailed, termsDue, useOpenReflection,
} from './sessions';
import TermsLinks, { AGREE_ON_START_LEAD } from '../TermsLinks';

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

export const CHOICE_TEXT = {
  question: 'Loore has a question prepared for you.',
  noQuestion: 'Loore has a question for you to start with.',
  onlyYou: 'Only you can read this conversation.',
  reflectionBegun: 'Your private reflection. Only you can read it.',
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
  const due = termsDue(user);
  const { open, busy, error, termsError } = useOpenReflection(onChanged, {
    due, onAccepted: onTermsAccepted,
  });
  const lead = inv.has_question ? CHOICE_TEXT.question : CHOICE_TEXT.noQuestion;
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
