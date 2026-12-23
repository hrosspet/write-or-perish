// The words around deleting an entry, for the dialogs and the notes after
// them (A.243). The person wrote an "entry"; what Loore wrote under it is a
// "reply". Other people are named only where they can read along: under a
// private entry the sentence made people wonder who else is there.

export const isLooreReply = (n) => !!n && (n.node_type === 'llm' || !!n.llm_model);

const personsOf = (n) => (isLooreReply(n) ? null : n.user_id ?? n.user?.id ?? null);

// Whether other people's replies can stand under *n*: others can read it, or
// one of the replies this page holds is somebody else's.
export function othersMayReply(n, user) {
  if (!n) return false;
  if ((n.privacy_level || 'private') !== 'private') return true;
  const theirs = (kids) => (kids || []).some((c) => {
    const writer = c.inaccessible ? null : personsOf(c);
    return (writer !== null && !!user && writer !== user.id) || theirs(c.children);
  });
  return theirs(n.children);
}

// "Deleted, with 3 replies and Loore's instructions for the session."
// *replies*: what went besides the entry itself. *instructions*: the
// session's instructions by the name the page has for them, when they went.
export function deletedNote(replies, instructions = null) {
  const parts = [];
  if (replies > 0) parts.push(`${replies} repl${replies === 1 ? 'y' : 'ies'}`);
  if (instructions) parts.push(instructions);
  return parts.length ? `Deleted, with ${parts.join(' and ')}.` : 'Deleted.';
}

export const DELETE_FAILED = 'This could not be deleted. Please try again.';
