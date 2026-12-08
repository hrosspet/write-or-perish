import React from 'react';
import { Section, textStyle } from './cohortUi';
import {
  ModeCards, OpenError, SESSION_TEXT, replyFailed, useOpenReflection,
} from './sessions';

// The way on from the letter (Peter, 2026-12-01): a private reflection on
// a question prepared for the person, by voice or in text, as the small
// cards at the end of the letter, with `trailing` (Not for me) beside
// them. Begun, the same cards continue it; when its last reply failed,
// they ask for it again. `inv` is the invitation from GET /api/cohort/me.

export const CHOICE_TEXT = {
  question: 'Loore has a question prepared for you.',
  noQuestion: 'Loore has a question for you to start with.',
  onlyYou: 'Only you can read this conversation.',
  reflectionBegun: 'Your private reflection. Only you can read it.',
};

function ThreadFailed({ thread }) {
  return (
    <p role="alert" style={{ ...textStyle, color: 'var(--text-primary)', textAlign: 'center', maxWidth: 'none' }}>
      {thread.tip_is_opening ? SESSION_TEXT.openingFailed : SESSION_TEXT.replyFailed}
      {thread.tip_error ? ` ${thread.tip_error}` : ''}
    </p>
  );
}

export function ReflectionChoice({ inv, user, onChanged, trailing = null }) {
  const thread = inv.reflection || {};
  const started = !!thread.node_id;
  const failed = replyFailed(thread);
  const { open, busy, error } = useOpenReflection(onChanged);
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
      <OpenError text={error} />
    </Section>
  );
}
