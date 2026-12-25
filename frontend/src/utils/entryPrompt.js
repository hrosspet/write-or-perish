import { accountAiOff } from './aiUsage';

// The question the homepage, Voice and Text screens ask (#391). Until the
// user has written an entry in Loore (imports and AI replies don't count;
// the server's `has_own_entries` says), it is the welcome page's question;
// after that, the everyday one. A person who signed up uninvited while the
// free period without a card is on (Peter, 2026-12-11) is asked the
// question Loore prepares for them instead of the welcome question: the
// server sends it (`free_period.question`, one place).
export const WELCOME_QUESTION =
  'What brought you to Loore — and what are you hoping to find here?';
export const EVERYDAY_QUESTION = "What's on your mind?";

// Only an explicit `false` means a newcomer: a user object without the
// flag (still loading, or an older response) gets the everyday question.
export const isNewcomer = (user) => user?.has_own_entries === false;

// Their question as a heading (Home; a Text or Voice screen opened by its
// address): the first sentence only. The whole of it is Loore's first
// message in the thread (Peter, 2026-12-22).
const uninvitedQuestion = (user) => {
  const fp = user?.free_period;
  const q = fp && fp.source === 'signup' ? fp.question : null;
  return (q && (q.lead || q.text)) || null;
};

// Home's Voice and Text open the thread that asks an uninvited person their
// first question: their free period runs, they have written nothing yet,
// the account allows AI, and the question waits, or its thread was made and
// left unanswered (the server opens that one again).
export const firstQuestionWaits = (user) => {
  const fp = user?.free_period;
  const q = fp && fp.source === 'signup' && fp.state === 'running' ? fp.question : null;
  return !!(q && q.text && isNewcomer(user) && !accountAiOff(user)
    && (q.pending || q.node_id != null));
};

// Voice opened under the node that holds an uninvited person's first
// question: { text, spoken }, else null. Spoken: Loore says it as its first
// message, so the screen does not write it as well (Peter, 2026-12-22: "the
// prompt shouldn't be in text in Voice mode").
export const questionAt = (user, nodeId) => {
  const fp = user?.free_period;
  const q = fp && fp.source === 'signup' ? fp.question : null;
  if (!q || !q.text || q.node_id == null || nodeId == null) return null;
  return Number(nodeId) === Number(q.node_id)
    ? { text: q.text, spoken: !!q.audio } : null;
};

// The welcome page's question: an uninvited person's first question, else
// the welcome question.
export const welcomeQuestion = (user) =>
  uninvitedQuestion(user) || WELCOME_QUESTION;

export const entryQuestion = (user) => {
  if (!isNewcomer(user)) return EVERYDAY_QUESTION;
  return uninvitedQuestion(user) || WELCOME_QUESTION;
};
