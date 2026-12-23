# A session as a newcomer sees it (A.242)

Invented people lived in the app for two weeks (December 2026) and said what
they did not understand. This file says how the things they named on the page of an
ordinary session are drawn now, and why. All of it is for
somebody **without craft mode**, except the sentence under the record button of
Voice: the Voice screen has no privacy or AI usage control in craft mode either, so
it stands there for everybody. With craft mode everything else is as it was, but
for the draft at the end.

## 1. Loore's instructions are one line

The first entry of a Text or Voice session is Loore's own instruction text. It is
a real entry, kept under the person's account, and stood as a card above their
first words, under their name.

- Without craft mode the thread shows one quiet line in its place: "Loore's
  instructions for this session". It is a link to the entry, so nothing is hidden:
  the page has the whole text, Edit ("Edit prompt for this thread only?") and
  Delete.
- Whose text it is, the server says (`instructions_by_loore`,
  `utils/prompts.is_loores_prompt`). A person can write their own on the Prompts
  page or for one thread; these are "Your instructions for this session", and in
  a public thread others read "<name>'s instructions for this session". A restored
  version is judged by its text. The entry's own page names Loore as the author to
  its owner only, and only for Loore's text; everybody else sees the person's name.
- Which entries: `utils/sessionInstructions` (`SESSION_KEYS`: textmode, voice,
  reflect, orient). Glean's entries stay cards (a gleaning is asked for again
  there, with its model picker), and so does the first reflection's.
- The tree, the counts of replies, links, quotes and the Log are unchanged. A
  public thread shows other people no private instruction entry, as before.
- Deleting the last entry of a session takes unchanged instructions along without
  a second question, and the toast says so. Ones changed for this thread exist in
  their entry alone and are asked about as "your instructions". The page sends
  `delete_orphaned_prompt=unchanged` when it didn't ask; if they were changed
  meanwhile (another tab), the server deletes nothing and answers 409
  `instructions_changed`, and the page asks. After a delete the page goes to the Log (Commons in a
  public thread), not to the instructions.

## 2. The line that says who can read it

Without craft mode the privacy and AI usage controls are hidden. One quiet line at
the field says what the entry will be (`utils/whoReads`,
`components/WhoReadsLine`): Text sessions, replies, Write new entry. The same line
stands under the record button of Voice, with craft mode too.

- "This entry will be private. No other user can read it." / "This entry will be
  public." and the same with "reply". In Voice, which always saves private: "This
  recording will be private. No other user can hear or read it."
- "No other user", never "only you": the server decrypts entries to show them and
  to send them to AI, and the operator could (`legal/privacy.json`).
- With AI usage None or Train a second sentence says that. With Chat nothing is
  said about Loore (Peter, 2026-12-14).
- The line is made from the values that are sent. A reply says nothing before the
  settings of the entry above it are known. It stands every time, also when "This
  reply will be public" was switched off with "Don't show this again".
- Circles have no sentence yet.
- `GET /api/voice/availability` names the AI usage of the next Voice turn, so that
  a continued thread says its own and not the account's. It does so for a new
  session and under the user's own node; elsewhere the line says nothing about AI
  usage.

## Phones

Not built. The places are listed in the pull request.

## "Public" on an entry that exists (#990)

One's own public entry says "Public" in its footer after the date, in the thread
and in the Log (`utils/sharedThread` `saysPublic`). A private one says nothing,
nor does somebody else's. `GET /api/log` names `privacy_level` for the user's own
entries only: a deleted entry may be shown there by somebody else's reply.

## Where the code is

Instructions: `utils/sessionInstructions`, `components/SessionInstructionsLine`,
`utils/prompts.is_loores_prompt`. Readers: `utils/whoReads`, `components/WhoReadsLine`,
`GET /api/voice/availability`.

## What Loore changed, under the reply that announces it (draft)

Behind `LOORE_CHANGES_V1`, off by default. Off: the change stands in "Actions
taken" on the reply's page only, and `/api/loore-changes` answers 404.

Loore writes to memory, intentions and pages without asking, by design (Peter,
2026-11-06: the difference on demand, in "Actions taken"). With the setting on, a
reply that did so shows the change under its card and on its own page:

- One line: the changed text as it stands in the page now, cut where the line
  ends; a press opens all of it. Above it "Added to Intentions, which no other user
  can read" with a link to the page; below it "Take it out" and "Change". A change
  of a line offers "Put the old words back", a removed line "Put it back". Of
  several changes the first, and "2 more".
- "Take it out" and "Change" save the person's own next version of the page and
  touch only the lines of that change. "Undo" while that version is the newest.
  The page's history keeps the older versions, and the line says so. "Change" shows
  the text as it stands, blank lines included; those around it stay in the page.
- These versions take the lowest AI usage (None, Chat, Train) of the page's latest
  version, the account's default and the version the lines come back from. The card
  doesn't show the setting, so a press never raises it.
- If the lines are not in the page any more as Loore wrote them, nothing is changed
  (409 `content_changed`) and it says so, with the link. The same where it is in
  doubt: a person may have the same line elsewhere. So it must stand under the same
  heading, next to a line it stood next to, with every other copy under that heading
  still there (`_place_in`). A line the person moved elsewhere is theirs. Something
  already taken out or put back, by the button or by hand, is not done again.
- What the person did is kept with the reply's record (`person` in the
  `update_artifact` entry of `tool_calls_meta`), and later turns of the same thread
  are told, so that the model does not write it again.
- Left out: writes approved in the approval dialog (seen before they were saved),
  the digest of references (a job rebuilds it), pages deleted since.
- `GET /api/nodes/<id>` lists the replies that have changes (names only, nothing is
  decrypted); the words come from `GET /api/loore-changes/<reply>` when the card
  comes near the window. Only the reply's owner gets either.
- Voice reads nothing more aloud and shows nothing of it.

Code: `utils/loore_changes.py`, `routes/loore_changes.py`,
`components/LooreChanges.js`.
