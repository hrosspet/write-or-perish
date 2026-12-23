// The entry that begins a Text or Voice session is Loore's own instruction
// text (is_system_prompt), kept in the tree under the person's account.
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

// The person changed the text for this thread ("Edit prompt for this thread
// only?"): the entry keeps its key and loses the link to Loore's version.
export const isChangedInstructions = (node) => (
  isSessionInstructions(node) && !node.user_prompt_id
);
