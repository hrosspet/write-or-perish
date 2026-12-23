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

## 2. Other entries about the same (draft, `SPEAKS_OF_IT_V1`, off)

An invented person deleted two entries that somebody at home must never see. Two
days later Loore named the matter from a third one, written weeks before in another
language, which the person had not found.

After an entry is deleted or set to AI usage None, one line stands where the
confirmation stands: "Deleted. 3 other entries seem to be about the same. Look at
them". It is asked for after the deletion, so nothing waits for it. It stays while the
page does, and goes with the next page, a press or "Close"; it does not come back.

"Look at them" opens `/about-the-same`: when each was written, the fitting words,
"Delete", "Keep from Loore" (AI usage None, the text stays) and "Open", with the
dialogs these have everywhere. The entries it names stand in this visit's history
state only.

**How they are found** (`utils/same_matter`): the vectors search by meaning already
keeps are compared, in the minutes before the sweep removes the ones of what was
taken back. Nothing is sent to a model or a provider, nothing is stored, no text and no
match is logged (the ids of the second request go in its body, not in its address).

- Compared are the person's own entries that were taken back in one step, at most 8,
  the longest first; of Loore's replies only one the person chose itself.
- Named are the person's own entries and Loore's replies that Loore may still read, at
  most 20, the nearest first. Not what went along, not what stands below the entry (the
  dialog has just asked about it), no instructions, no withheld tweets of a pre-fill, and
  no reply right under a named entry.
- The words say "seem". That nothing was found is never said.

**The limit** (`SPEAKS_OF_IT_LIMIT`) has no value until it is measured on real vectors:
at least 8 of 10 named entries must be right. Without a value nothing is found and
nothing is asked. Shared words alone, without vectors, are not good enough: at 8 of 10
right, 9 of 10 of the right ones were missed (62 marked entries of invented people).

**Silent for:** accounts that keep their writing with a provider other than the
embedding model's, accounts at AI usage None, an entry newer than the last sweep (up to
5 minutes) or at None before, and entries edited since the last sweep.

**Loore's own pages** (Memory, Intentions, Profile, Todo) have no vectors, so the list does
not claim whether they hold the matter. It says that they are not compared and links the
ones the person has.

Routes: `GET /api/same-matter/<id>`, `POST /api/same-matter/<id>/look`; only for the
person's own entry that is taken back, 404 otherwise and while the switch is off. The
answers to `DELETE` and `PUT /api/nodes/<id>` carry `ask_same_matter` when it is worth
asking. Web: `hooks/useSameMatter`, `components/SameMatterNote`, `pages/SameMatterPage`.

Open: the measurement, then the phones.
