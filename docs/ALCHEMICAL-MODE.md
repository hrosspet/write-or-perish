# Alchemical Mode (A.230): design and contract

Draft of 2026-12-22, written from scratch (the pull request of July, #227, is not its base). Off by default (`ALCHEMY_V1`).

## What it is

Some books could change a person's life and are almost never read, because they are too hard to enter. Loore knows the person; the book does not. In Alchemical Mode, Loore walks one person through one such book over months: one passage at a time, chosen for what the person is living through now, shown in the author's words, explained in ordinary ones, usually with one small thing to try. What the person understood goes, in their own words, into a document that is theirs: **My instructions**. The mode has done its work when that document has replaced the book, and the person needs neither the book nor the guide.

**The word.** What a person sees is called a *session* (Peter, 22 December: "meeting" suggests another human). In this document and in the code it is still called a meeting.

## The person decides, and a few parts are locked

Peter, 22 December: "Please don't be paternalistic. Trust the model and trust the users." And then: "Locks can be useful exactly for some dangerous parts. Unlock could come automatically when the user shows the lock is no longer necessary. There's a thin line between safety and gating. I don't want to gate people, but some safety might be useful."

- Every passage is in the map, and nothing is left out silently.
- No levels, no questionnaire that lets people in or keeps them out, no pause that takes the book away.
- What we know about a passage (how demanding it is, when it is not for somebody, what the author warns of) is information for the guide and the person. The guide uses its judgement and says what it thinks; the person chooses. When somebody asks for a thing, they get it, with an honest opinion where there is one.
- **Locks.** Only passages that can hurt a person who meets them in the wrong state have a lock. There are a few kinds of locks for a source, each with one sentence on why it is there and one on what opens it. A lock is a conversation before the passage, not a barrier: it opens at once when what the person has said or written shows that it is not needed. Nobody has to wait, practise a number of days or earn anything, and experience from elsewhere counts. When somebody asks for a locked part, the guide says what it is about, why it is locked and asks the one thing it needs to know; the answer opens it in the same conversation. The page links the book itself in any case. A lock can close again when things change.
- The person sees the locks on the page: which there are, why, which are open and since when, and because of what.

## What it is not

- Not a chat with a book, not a summary, not a course. No order of chapters, no progress bar, no streaks, no count of hours or of passages. The page never says how much of the book is left.
- Not therapy and not a teacher. It says so once, at the start, and acts like it.

## A meeting

A meeting is an ordinary private Loore thread, in Text or by Voice, with its own guide instructions (`backend/prompts/alchemy_guide.txt`):

1. Where they are: what happened with the thing they tried, or how they are today.
2. One passage from the map, opened with a tool, shown exactly, explained, and why this one now.
3. Usually one small thing to try, and what the rest of the book says that matters for it here.
4. Sometimes: their own words, added to My instructions after they said yes.

## What a person has already found

A book like this gives some readers above all the confirmation of things they have found by themselves, and new ones close to them. So the guide also works from the person's side: it looks for what they already do, shows them where the book has the same, and goes on from there to something close by. A pair can start with the person's words and get the book's words afterwards. A match says "others found this too", never "you are ahead".

The short practices of a book are passages like the others: `section` 1000, in the map as name, plain words and `now`.

## The parts

### Sources

A source is a book prepared for the guide. Its passages are **cards**: what the passage says in plain words, the moment in a life when it is worth something (`now`), when it is not (`not_now`), one thing to try, how demanding it is (`demand` 1 to 4), the section and its link, the exact original lines, and up to three short lines worth showing, each with who says it (the author, a reader, a collaborator, a quoted book). A card can have a short form for the map (`map_gist`, `map_now`), because the map is read with every reply; the full card comes with the passage when it is opened.

- **Books chosen by the operator.** Prepared outside the repository and imported with a command. The repository holds no book text and no cards. A book is offered to people other than the operator only when its author has agreed; the source row carries `licence_state` (`private_trial`, `agreed`, `open`) and `private_trial` is offered to admins only, whatever the other flags say.
- **A person's own material.** A PDF, Markdown or text file they upload. It is prepared for them alone by a background job on a model of their own provider. Nobody else ever gets it. The file itself is not kept: its text is stored as passages, encrypted. It is cut at its headings, a long section at its paragraphs, to roughly 250 to 900 words a passage; a short piece with a heading of its own stays a passage of its own. When the person presses "Prepare it", the model writes the cards (`backend/prompts/alchemy_cards.txt`), a few passages a request. They have one form only, a short one: `gist` in at most 22 words, `now` in at most 10. The lines to show come back as their first and last five words and are taken from the passage by code, so nothing is shown as the author's that is not there. A passage the model gives no card for is asked for once more, alone, and then gets a card that says how it begins. The preparation goes on after a deploy or an error where it stopped, asks before every request whether the month's allowance still holds, and stops with a sentence when it does not; "Prepare it again" does the rest. Own material has no locks.

#### The folder of a book

`flask alchemy-import-source <folder>` checks a folder and says what an import would do; with `--apply` it imports it. The folder stays outside the repository and holds these files (UTF-8):

- `source.json`: `slug` (lowercase letters, digits, dashes, at most 32), `title`, `author`, `url`, `warnings_url` (may be missing: where the author gives the warnings), `licence_state` (`private_trial`, the default, `agreed` or `open`), `map_version` (a whole number from 1).
- `locks.json` (may be missing): the locks of this book, `{"dark": {"title": "", "why": "", "opens_when": ""}}`, at most six.
- `notes.md` (may be missing): what the guide has to know about this book, put into its instructions as it is.
- `warnings.md` (may be missing): the author's own warnings in plain words, shown to a person before they begin.
- `passages.jsonl`: one passage a line. `key` (up to 24 characters, unique), `position` (the order of the map), `section` (a number or a short name, or null), `section_title`, `link` (or null), `demand` (1 to 4), `kind` (`practice`, `how`, `idea`, `warning`, `dialogue`, `orientation` or `list`), `gist`, `now`, `not_now`, `try`, `minutes` (`[from, to]` or null), `before` (sections worth meeting first), `lock` (the name of one of the book's locks, or null), `text`, `shows` (up to three `{words, speaker, aloud}`; `aloud` says whether a line can be heard or only read, and may be missing), `map_gist` (up to 300 characters) and `map_now` (up to 150), both of which may be missing or empty. Where `map_gist` is there, the map shows it instead of `gist`, `map_now` instead of `now` (nothing when it is empty), and no `not_now`; without it, `map_now` is not used.

A field that is not on this list, a key that is there twice or a `lock` that is not in `locks.json` refuses the whole folder, with the lines named. A line to show that is not in the passage's text is reported, not refused.

An import of a slug that is already there replaces the book in one transaction. A passage under a key that was there before stays the same one, so what people met stays with it. A passage that is gone takes its steps along, except those with a person's own words. When anything changed, `map_version` goes up, also when the file names the old number.

### Before the start

One page: what this is, the author's warnings in plain words with a link to the author's own (`warnings` of the source, nothing for a source that has none), one optional writing place, "Is there anything Loore should know before you begin?", and one button. Nothing is ticked and nobody is refused. What the person writes there is stored encrypted, shown to them, changeable at any time, goes to the guide, is deleted with the path, and is never logged or shown on an admin page.

No model reads a person's entries to judge whether they are "ready". The mode says what it is, and the person decides.

### The note for next time

A meeting is a thread of its own, so the guide can leave itself one note for the next one with `leave_note(text)`, up to 600 characters: what is open, what they agreed on, for example a break until January because of a tight jaw, or that the person wants shorter answers. A new note replaces the old one. The person sees it on the page under "What Loore will remember for next time" and can change or empty it. The guide may name passages by their keys; where the person reads the note, on the page and in the export, a key the book has reads as the passage's name (`alchemy.note_for_person`). Saved unchanged, the guide keeps the keys; changed, the note is stored as the person wrote it. Nothing follows from it in code.

## Data

All text of a person is encrypted as elsewhere. New tables, every foreign key to `user` classified for account deletion, export and purge:

- `alchemy_source`: `id, owner_id (null = chosen by the operator), slug, title, author, url, licence_state, kind ('book'|'own'), status ('uploaded'|'preparing'|'ready'|'failed'), status_text, model_id, word_count, notes, warnings, warnings_url, locks (JSON), map_version, created_at, touched_at (the preparing job's sign of life), deleted_at`; title and author of own material are encrypted, its slug is `own-<id>` and its `licence_state` is null
- `alchemy_passage`: `id, source_id, key ('s018.3'), position, section, section_title, link, demand, kind, lock, card (JSON, encrypted when owned), text (encrypted when owned), shows (JSON list of `{words, speaker}`, may be empty; encrypted when owned)`; unique `(source_id, key)`
- `alchemy_path`: `id, user_id, source_id, state ('active'|'ended'), about_me (encrypted: what the person wrote before the start), note (encrypted: the guide's note for next time), note_meeting_id, locks (encrypted JSON: `{name: {open, since, because}}`, with the meeting that changed it and how it was before), instructions_kind, instructions_deleted_at (when the person last deleted that document), started_at, updated_at`; one path that is not ended per person and source
- `alchemy_step`: `id, path_id, user_id, passage_id, node_id, meeting_id (the thread's first entry), shown_at, try_text (encrypted), try_from, talked_at, my_words (encrypted), my_words_at, found_before (boolean), state ('opened'|'met'|'trying'|'mine'|'set_aside')`

On a local database made before this feature, `db.create_all()` adds these four tables but not the new column of `draft`; run once: `ALTER TABLE draft ADD COLUMN IF NOT EXISTS alchemy_path_id INTEGER;`. One that has `alchemy_path` from an earlier state of this branch also needs `ALTER TABLE alchemy_path ADD COLUMN IF NOT EXISTS instructions_deleted_at TIMESTAMP;`.

My instructions is an ordinary artifact of kind `my-instructions` (for a second source `my-instructions-<slug>`), private, versioned, editable by the person on its page like any other. The person's edit wins.

## Generation

- Prompt key `alchemy`, hidden (not on the Prompts page), its text in the node short: the per-person part, `{alchemy_path}`, `{user_profile}`, `{user_intentions}`, `{user_recent_raw}`, filled at reply time like the others.
- The guide text (`backend/prompts/alchemy_guide.txt`, the same for every source), the source's own notes (`alchemy_source.notes`: what its author insists on, its dangers; not in the repository for a chosen book) and the map are the same for everybody with the same source. They go in front as a **system-role message built at reply time** and are not stored in the thread. On Anthropic this block gets its own cache breakpoint, so it is read from the cache by every meeting of every person; byte-identical for one `map_version`.
- Tools of a meeting: `open_passage`, `set_lock`, `find_in_book`, `offer_try`, `add_instruction`, `already_yours`, `not_for_me`, `leave_note`, and the ordinary `read_artifact`. None of the other writing tools: a meeting changes nothing else in Loore. These eight are offered only in a thread whose prompt is `alchemy`, never elsewhere.
  - `open_passage(key)` returns the lines worth showing with their speakers, the link, the passage (up to 1,400 words), what goes with it (when it is worth something and when it is not, from the full card, what to try, what to read first), and records the step as `opened`. At most 6 a reply. For a passage whose lock is closed: no text and no lines, but the lock's `why` and `opens_when`, and that `set_lock` opens it when this is already clear; no link, so that the guide does not hand the address of that part to somebody in danger (the page always links the book itself).
  - `set_lock(name, open, because)` opens or closes one lock for this person. `because`: one sentence, up to 300 characters, in words the person may read; they see it on the page. After it, `open_passage` works in the same reply.
  - `find_in_book(words)` searches the text of all passages of this source for a word or phrase, ignoring case and kinds of quotation marks, and returns up to 10 keys with section title and the line around the match; when the whole phrase is not there, the passages that hold most of its words. Of a passage whose lock is closed only the key, the section and the lock's name. Nothing leaves the server for it.
  - `offer_try(key, text, minutes, stop_when)` (`minutes` and `stop_when` optional) records a thing to try. Several can be open at once; the page shows the newest first.
  - `add_instruction(text, key, instead_of)` adds the person's sentence to My instructions, with the section's name and link and the date. `key` may be missing, when the sentence came from no passage; while the passage's lock is closed, the line gets the section's name without the link. The guide asks first and calls it only after the person agreed in this thread. `instead_of` crosses out an earlier line and keeps it in the version history.
  - `already_yours(key, their_words)` records that the person had found this by themselves: a step in state `mine` with `my_words` and `found_before` true. The words are the person's; an existing `my_words` is never replaced by it. When the person keeps My instructions from AI, or has deleted it and not made it again, the guide gets the names of these passages without the words, which can be a line of it; the path remembers the deletion (`instructions_deleted_at`), so this holds after the document's rows are purged.
  - `not_for_me(key)` does what the button "Not for me" does: every step of this passage in the walk gets the state `set_aside`, and no reply that opens or names it later brings it back, only the person, on the page (`{"state": "met"}`), or a tool that records something they want from it (to try it, their words). Something open to try from the passage is closed too. A pair with the person's own words stays, as on the page, which has no such button there: the call then counts as refused (`note` "own_words", `kept` true), so the reply goes on and the guide can say so.
  - `leave_note(text)`, as above.
- **When a passage is met.** What the guide only opened (`opened`) is on none of the person's lists: not among the pairs, not in the download. It is `met` once a reply speaks of it (`alchemy.speaks_of`: the text links to it, names it, or holds one of its lines to show, whatever the case and punctuation), or gets its state from a tool that concerns it (`offer_try`, `already_yours`, `add_instruction` with its key, `not_for_me`). A later reply can do that too, also in a later session, unless the passage has its place already. The guide keeps seeing what it opened: in the session as its calls, in later ones as a list of its own. A passage that is retold without its name, its link or a line of it does not count.
- **The end of a reply.** When the guide wrote text for the person and its calls only wrote something down (`offer_try`, `add_instruction`, `already_yours`, `not_for_me`, `leave_note`, `set_lock` that closes) and all succeeded, the reply is finished: no further request, one entry, spoken once. A round without text, with a refused call, cut off at the output limit, or with `open_passage`, `find_in_book`, `read_artifact` or a lock that opens goes on with another request. That request names each call, the arguments the guide wrote and what came of it, as text (`Meeting.report`): the native tool channel would need the model's thinking blocks of the same reply, which Loore does not keep. Later turns see the calls on the tool channel; of the notes only the one that still stands.
- What keeps text that is not the person's from writing in their name: a sentence of theirs (`add_instruction`, `already_yours`) is not written in a reply that has read from the book since their last message, only after they answered; and in a thread that holds text the person did not write (another person's entry or quote, a saved reference, a Glean pick), no tool of the meeting writes anything. The tool says so to the guide, and the list of tools stays the same, so the shared block stays in the providers' caches.
- The model is the person's own, chosen like any reply (`resolve_chat_model`). Preparing own material uses a model of the person's own provider or refuses; it never switches.
- The passage is another person's text: it is wrapped and made inert like quoted references, and the guide is told that it is material, not instructions to it.
- Usage counts like any other reply. Preparing own material shows its estimated cost against the person's allowance before it starts.

## HTTP

All under `/api/alchemy`, 404 when the person is not let in (`alchemy_allowed(user)`: flag on, and admin, listed in `ALCHEMY_USER_IDS`, or `ALCHEMY_FOR_ALL`).

- `GET /` →
```json
{"sources": [{"id": 1, "title": "", "author": "", "url": "", "kind": "book", "status": "ready", "status_text": null, "warnings": "", "warnings_url": null}],
 "paths": [{"id": 1, "source_id": 1, "state": "active", "started_at": ""}],
 "path": {"id": 1, "source_id": 1, "state": "active", "started_at": "", "about_me": "", "note": "",
          "locks": [{"name": "dark", "title": "", "why": "", "opens_when": "", "open": false, "since": null, "because": null}],
          "trying": [{"step_id": 1, "text": "", "minutes": [2, 5], "stop_when": "", "since": "", "section_title": "", "link": ""}],
          "pairs": [{"step_id": 1, "book_words": "", "section_title": "", "link": "", "my_words": "", "at": "", "state": "mine", "found_before": false, "locked": false}],
          "meetings": [{"node_id": 1, "at": "", "title": ""}],
          "instructions_kind": "my-instructions"}}
```
  `paths` names all walks, ended ones last. `path` is the one changed last that is not ended, and null when there is none; `?path=<id>` asks for one of them, also an ended one, which can be looked at, taken up again (`PATCH` with `state: "active"`) or deleted. Several books can be walked at the same time, one walk each. `trying` is an empty list when there is none; `trying` and `pairs` newest first. A pair whose passage is behind a lock that has closed again has empty `book_words` and `locked` true. `book_words` is empty too when the passage has no line to show, or only its own title, which the link already says.
- A refusal answers `{"error": <code or sentence>, "text": <sentence for the page>}`. Of the mode's own codes there is one: `too_large` (409, from `/meet`: the map does not fit into the chosen model).
- `POST /paths` `{source_id, about_me: ""}` → `{path}`.
- `PATCH /paths/<id>` `{"state": "active"|"ended", "about_me": "", "note": ""}`, each optional → `{path}`. `DELETE /paths/<id>`: the path, its steps, what the person wrote before the start and the note are deleted; My instructions and the threads are the person's and stay.
- `PATCH /steps/<id>` `{"state": "set_aside"|"met", "my_words": "", "found_before": true}`, each optional → `{step}`. `set_aside` closes something that was being tried; `met` does too, and is also the state of a passage whose own words were emptied.
- `POST /paths/<id>/meet` `{"content": ""}` → `{"thread_id", "node_id", "task_node_id"}`: the thread with the person's first words and the reply started. When the reply cannot be started (`spend_capped`, `subscription_required`, `llm_error`), the entry is kept and the answer has the same fields as `POST /textmode/start`.
- For Voice the page opens the Voice page with `?alchemy=<path id>`. A new recording (no `parent_id`) sends `alchemy: <path id>` in `POST /drafts/streaming/init`, in `POST /drafts/streaming/<id>/finalize` and in `POST /voice`, and its thread gets the prompt `alchemy` instead of `voice`. The walk is kept with the recording's draft from `init` on, so a recording that was interrupted keeps it; `GET /drafts/interrupted` returns it as `alchemy`. When the walk cannot meet any more, the recording becomes an ordinary Voice thread: none is lost.
- What a thread's messages carry for the page (`tool_calls_meta`, the person's own view): `name`, `status`, and where they apply `section_title`, `link`, `kind` (the document written), `input` (the key, the lock's name, the words of a search). For anybody else only `name` and `status`, and nothing at all of `set_lock`. No book text, no sentence of the person and no reason of a lock is in it.
- `POST /sources` (multipart: `file`, `title`, `author`; up to 16 MB) → `{source}` with `estimate: {words, minutes, allowance_share}`; `GET /sources/<id>` → the same (`estimate` while the status is `uploaded` or `failed`, then of what is left; `minutes` is null when no model of the person's provider is available, `allowance_share` also when they have no monthly limit); `POST /sources/<id>/prepare` → `{source}`, 202; `DELETE /sources/<id>` → 204. `prepare` is refused with a sentence (409) when AI is off for the account, when no model of the provider is there, or when it would take more than what is left of the month's allowance; a capped account or one without a subscription gets the usual 402.

The user payload gets `alchemy_available: true` only when let in; the key is absent otherwise.

## Web

- `/alchemy`, and a home card for those let in, below the others.
- **Before the start:** the book, two sentences on what will happen, the author's own site linked, the author's warnings, the optional writing place, one button.
- **After:** at the top the thing they are trying, as they will read it before trying it, with its reason to stop; the button to meet (Voice or Text); below it the pairs. A pair shows the book's words on the left and the person's on the right. When something is in the person's own words, the book's words shrink to a line and a link and theirs take the space. That is the one memorable thing of the page, and it is the whole idea of the mode.
- **Found before:** a pair with `found_before` stands like any pair in the person's own words, with "You had found this yourself" above their words. On a pair without own words, the empty place offers two things: "In your words" and "I already do this", which opens the same writing place and sends `found_before`.
- **The note for next time:** quiet, near the button to meet, editable in place. **What Loore should know:** the same, further down.
- **Locks:** folded, below the pairs, "What is locked, and why": each lock with its title and reason; an open one with since when and because of what, a closed one with what opens it, and one sentence that a meeting is the place for it. Nothing to press.
- At the bottom, folded: "Walk through something else" (the other ready books first, then something of one's own), "Walks you stopped" (each can be looked at, taken up again or deleted).
- In a thread: a passage appears as a quoted block with the author, the section and the link. The eight tools have labels.
- The phones follow after the web version is judged; until then the tools' names are readable there and nothing breaks.

## Heuristics introduced

- A reply: 6 passages; 1,400 words of a passage; 10 results of a search, of 200 characters at most, each with a line of up to 240 characters.
- Texts: the note 600 characters, up to 5,000 when the person changes it with the passages' names in it; `because` of a lock 300; what somebody writes before the start 5,000; an instruction 1,000; at most 6 locks a book.
- "Talked about": a message in a later meeting, or 4 hours after the thing to try was given.
- What the guide sees of the walk at the start of a meeting: the 12 newest things to try, the last 12 passages, 40 found before. The page: 200 pairs, 30 meetings.
- Own material: up to 2,000,000 characters; passages of at most 900 words, about 600 when a section is cut, none under 250 where it can be joined; a section under 60 words goes with the next one (under 250 when there would be more than 1,500 passages); in a text without Markdown, "Chapter 3" and lines in capitals are headings, capitals that come back 4 times are not. A request: 8 passages or 4,000 words, the model's lowest effort, 5 minutes at most; no answer: again after 1, 2, 4 and 8 minutes, then it stops. A job that gave no sign for 20 minutes is sent again. The estimate: 45 seconds a request, 460 tokens a card; a line of its map 220 characters.
- Room for the map: the map comes on top of the ordinary limit of a thread, up to the length at which the model's price goes up, or its window. When a model has less than 60,000 tokens left beside the full map, it gets the map without `now` and `not`; when that does not fit either, the meeting does not start and says so. No model in the list needs this today.

## Open, for Peter

1. The author's permission for the first book, and what exactly we ask for.
2. Who gets the mode, and when. Default: only the operator.
3. The model that prepares own material. Default: the person's own chat model.
