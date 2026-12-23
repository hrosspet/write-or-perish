// The entry that begins a Text or Voice session is the instruction text for
// Loore, by default Loore's own (is_system_prompt), kept in the tree under the person's account.
// Somebody without craft mode sees one line in its place that opens it
// (components/SessionInstructionsLine); with craft mode it is a card.
//
// Not here, so still cards: Glean's entries, which are where a gleaning is
// asked for again and carry its model picker, and the first reflection's,
// whose text is the letter written for this one person.
const SESSION_KEYS = ['textmode', 'voice', 'reflect', 'orient'];

export const isSessionInstructions = (node) => !!node
  && !node.deleted && !node.inaccessible
  && !!node.is_system_prompt && SESSION_KEYS.includes(node.prompt_key);

// Whether *user* sees the line instead of the card.
export const showsInstructionsAsLine = (node, user) => (
  !user?.craft_mode && isSessionInstructions(node)
);

// Whose instructions they are. `instructions_by_loore` is the server's word
// (utils/prompts.is_loores_prompt): a person can write their own on the
// Prompts page, or for one thread, and these are never called Loore's. Of
// somebody else's public thread, the name on the entry.
export const instructionsName = (node, user) => {
  if (node.instructions_by_loore) return "Loore's instructions";
  const mine = !!user && (node.user_id ?? node.user?.id) === user.id;
  const writer = node.username ?? node.user?.username;
  return mine ? 'Your instructions' : `${writer}'s instructions`;
};

// The person changed the text for this thread ("Edit prompt for this thread
// only?"): the entry keeps its key and loses the link to the version it was
// made from, so the text exists here alone.
export const isChangedInstructions = (node) => (
  isSessionInstructions(node) && !node.user_prompt_id
);
