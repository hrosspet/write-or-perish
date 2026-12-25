// Mirrors backend/utils/privacy.py: the set of ai_usage values that
// permit AI to read the node's content (chat or train). ai_usage
// 'none' means the node is excluded from any LLM prompt context.
//
// Keep in sync with `AI_ALLOWED` in backend/utils/privacy.py.
export const AI_ALLOWED = new Set(['chat', 'train']);

/** True if the given ai_usage value lets AI see the node. */
export function isAiAllowed(aiUsage) {
  return AI_ALLOWED.has(aiUsage);
}

// Peter, 2026-12-14: "account ai usage None means no AI requests go out".
// While the account's Default AI usage is None nothing is sent to a model,
// whatever an entry is marked: the server refuses with this sentence
// (backend/utils/llm_nodes.py ACCOUNT_REFUSED_MESSAGE, scope "account").
export const ACCOUNT_AI_OFF_TEXT =
  "Your account's AI usage is set to None, so nothing is sent to an AI. "
  + 'You can change this on your Account page.';

/** True when the signed-in account's Default AI usage is None. A user
 * object without the setting leaves it to the server (false). */
export function accountAiOff(user) {
  return !!user && user.default_ai_usage != null
    && !isAiAllowed(user.default_ai_usage);
}

/**
 * True if every node in the given list has ai_usage in AI_ALLOWED.
 * Use for "can I auto-generate an LLM reply on this thread?" checks —
 * if ANY ancestor is 'none', auto-gen should be suppressed (the
 * omitted content would produce partial / incoherent replies).
 */
export function contextAllowsAi(nodes) {
  if (!Array.isArray(nodes) || nodes.length === 0) return true;
  return nodes.every(n => n && AI_ALLOWED.has(n.ai_usage));
}

// The server refuses a reply, or a Voice turn, where AI may not read the
// thread: 403 {"error", "code": "ai_usage_none", "scope": "account" |
// "thread"} (backend/utils/llm_nodes.py AIUsageRefused).
export const AI_USAGE_NONE_CODE = 'ai_usage_none';

/** True for the server's ai_usage refusal (see AI_USAGE_NONE_CODE). */
export function isAiUsageRefusedError(err) {
  const data = err && err.response && err.response.data;
  return !!data && data.code === AI_USAGE_NONE_CODE;
}

/** "account" or "thread": whose setting the refusal came from. */
export function aiUsageRefusalScope(err) {
  const scope = err && err.response && err.response.data
    && err.response.data.scope;
  return scope === 'thread' ? 'thread' : 'account';
}

// An entry Loore fetched through the X API is never at Train (#689): the
// node JSON carries `train_refused`, the editor offers no Train, and the
// server refuses it with this text (backend/utils/privacy.py
// TRAIN_REFUSED_MESSAGE; the iPhone app has the same words).
export const TRAIN_REFUSED_MESSAGE =
  "Posts fetched from X can't be used for training, under X's rules for developers.";

/** The import result's line for the X posts it kept at Chat (#689). */
export function keptFromTrainNote(count) {
  if (!count) return null;
  return `${count.toLocaleString()} ${count === 1 ? 'post' : 'posts'} that Loore fetched from X ${count === 1 ? 'stays' : 'stay'} at Chat. ${TRAIN_REFUSED_MESSAGE}`;
}

/** The toast after "apply to my replies" left replies off Train (#689):
 * replies written from posts fetched from X stay at Chat, and so do those
 * written from an errand's pages. *reason*: the server's sentence on it. */
export function keptFromTrainRepliesNote(count, reason) {
  if (!count) return null;
  return `${count} ${count === 1 ? 'reply stays' : 'replies stay'} at Chat. ${reason || TRAIN_REFUSED_MESSAGE}`;
}
