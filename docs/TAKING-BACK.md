# Taking something back (A.243)

Invented people lived in the app for two weeks (December 2026). Two of them took
entries back and pressed through the dialogs without knowing what a "node", a
"placeholder" or a "system prompt" is; "Send" was the button that saved a setting
("send to who??").

## 1. The words

- **Save.** In Edit the button is "Save" ("Saving..."). "Send" stays for a new
  entry and for a reply.
- **Entry and reply.** What the person wrote is an "entry", what Loore wrote a
  "reply". "Node", "placeholder" and "they own them" are gone from the delete
  dialogs, from "Apply to replies too?", from the notes after deleting and from the
  place where a deleted entry stood ("[Deleted]", "[Quoted entry deleted]").
- **What goes, what stays.** "Delete only this entry" says that the replies stay
  and may repeat what the entry said.
- **Other people** are named only where they can read along: the entry isn't
  private, or below it on the page stands a reply that isn't, or somebody else's
  (`othersMayReply`). Under a private entry the old sentence made people wonder who
  else is there. The Log knows its cards only: a public reply below a private entry
  counts when it has a card of its own. A card without a level shows somebody else's
  reply, so it counts as not private.
- **A reply pinned in somebody else's thread** has a card in the Log (`can_rename`
  false). There it is "Delete reply": the reply and what is below it go, not the
  thread.
- **The note** says what went besides the entry: "Deleted, with 3 replies and
  Loore's instructions for the session."
- **A deletion that fails** leaves the page as it is and says so in a note. It
  replaced the whole page with an error.
- With craft mode "system prompt" stays; it is on all their pages.
- The dialogs say nothing about the 30 days a deleted text is still stored (Peter,
  2026-05-06).

Unchanged on purpose: the texts the server writes for exports and for the models
("[Node deleted by author]", "[Quoted node deleted: node N]"), and "[Node
inaccessible]".

Where: `utils/deleteWords`, `components/DeleteConfirmDialog`,
`components/ApplyToRepliesDialog`; iPhone `DeleteWords` in
`Features/Write/WritingDialogs.swift`; Android `core/feature/DeleteWords.kt`. The
three say the same and have the same tests.
