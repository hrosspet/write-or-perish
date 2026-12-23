// The line at a writing field that hides the privacy and AI usage controls
// (no craft mode), and under the Voice record button: who can read what is
// about to be saved (A.242). It is made from the values that are sent, never
// from a guess: what isn't known yet gets no sentence.
//
// With AI usage Chat nothing is said about Loore: that it reads and answers
// is what a person expects (Peter, 2026-12-14). None and Train are said.
export const ONLY_YOU = 'Only you can read this.';
export const ONLY_YOU_VOICE = 'Only you can read or hear what you record.';
export const ENTRY_WILL_BE_PUBLIC = 'This entry will be public.';
export const REPLY_WILL_BE_PUBLIC = 'This reply will be public.';
export const AI_NONE = "AI usage is None, so Loore doesn't read it and doesn't answer.";
export const ACCOUNT_AI_NONE =
  "Your account's AI usage is None, so Loore doesn't read it and doesn't answer.";
export const AI_TRAIN =
  'AI usage is Train, so AI providers and Loore may also use it to train models.';

const audience = (privacy, { reply, voice }) => {
  if (privacy === 'private') return voice ? ONLY_YOU_VOICE : ONLY_YOU;
  if (privacy === 'public') return reply ? REPLY_WILL_BE_PUBLIC : ENTRY_WILL_BE_PUBLIC;
  // Circles name their readers elsewhere; not known: nothing.
  return null;
};

const aiPart = (aiUsage, accountOff) => {
  // The account's None stops every request, whatever the entry's mark is.
  if (accountOff) return ACCOUNT_AI_NONE;
  if (aiUsage === 'none') return AI_NONE;
  if (aiUsage === 'train') return AI_TRAIN;
  return null;
};

/**
 * The sentences for what will be saved with *privacy* and *aiUsage* (null
 * while not known), or null when there is nothing to say.
 */
export function whoReads({ privacy, aiUsage, accountOff = false, reply = false, voice = false }) {
  return [audience(privacy, { reply, voice }), aiPart(aiUsage, accountOff)]
    .filter(Boolean).join(' ') || null;
}
