# A session as a newcomer sees it (A.242)

Invented people lived in the app for two weeks (December 2026) and said what
they did not understand. This file says how the things they named on the page of an
ordinary session are drawn now, and why. All of it is for
somebody **without craft mode**, except the sentence under the record button of
Voice: the Voice screen has no privacy or AI usage control in craft mode either, so
it stands there for everybody. With craft mode everything else is as it was.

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
