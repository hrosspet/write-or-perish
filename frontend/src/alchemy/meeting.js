// How a meeting begins: with what happened with the thing they tried, or,
// when nothing is being tried, with how they are. The Alchemy page and the
// Voice page ask the same.
export const QUESTION_TODAY = 'How are you today?';
export const QUESTION_TRIED = 'What happened with it?';
export const QUESTION_SEVERAL = 'What happened with what you tried?';

export const meetingQuestion = (path) => {
  const open = ((path && path.trying) || []).length;
  if (open === 0) return QUESTION_TODAY;
  return open === 1 ? QUESTION_TRIED : QUESTION_SEVERAL;
};
