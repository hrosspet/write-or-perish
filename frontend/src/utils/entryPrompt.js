// The question the homepage, Voice and Text screens ask (#391). Until the
// user has written an entry in Loore (imports and AI replies don't count;
// the server's `has_own_entries` says), it is the welcome page's question;
// after that, the everyday one. A person who signed up uninvited while the
// free period without a card is on (Peter, 2026-12-11) is asked the
// question Loore prepares for them instead of the welcome question (also
// after skipping it on its own page): the server sends it
// (`free_period.question.text`, one place).
export const WELCOME_QUESTION =
  'What brought you to Loore — and what are you hoping to find here?';
export const EVERYDAY_QUESTION = "What's on your mind?";

// Only an explicit `false` means a newcomer: a user object without the
// flag (still loading, or an older response) gets the everyday question.
export const isNewcomer = (user) => user?.has_own_entries === false;

const uninvitedQuestion = (user) => {
  const fp = user?.free_period;
  return (fp && fp.source === 'signup' && fp.question?.text) || null;
};

// Voice opened under the node that holds an uninvited person's first
// question (the thread made when they chose to answer it): that question,
// else null.
export const questionAt = (user, nodeId) => {
  const fp = user?.free_period;
  const q = fp && fp.source === 'signup' ? fp.question : null;
  if (!q || !q.text || q.node_id == null || nodeId == null) return null;
  return Number(nodeId) === Number(q.node_id) ? q.text : null;
};

// The welcome page's question: an uninvited person's first question, else
// the welcome question.
export const welcomeQuestion = (user) =>
  uninvitedQuestion(user) || WELCOME_QUESTION;

export const entryQuestion = (user) => {
  if (!isNewcomer(user)) return EVERYDAY_QUESTION;
  return uninvitedQuestion(user) || WELCOME_QUESTION;
};
