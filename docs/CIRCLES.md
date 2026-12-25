# Circles (A.111): the rules as built

An entry can be read by people its author chose. Dark behind `CIRCLES_V1` (everybody) and `CIRCLES_USER_IDS` (named accounts), both off by default. The decisions of November and December are in `docs/DECISION-LOG.md`; this file says how the parts work together, and what was added on 23 December 2026.

## Turning it on

While Circles is off the Terms say what is true then: "Circles: shared with specific groups *(coming soon, not yet available)*". Peter decided the sentence for the day it goes on, without a new version of the Terms (`docs/DECISION-LOG.md`, 11 November 2026): "Circles: shared with the people you choose". It is one line in `frontend/src/legal/terms.json`, section 7; `ios/scripts/check_terms_text.py --write` and `android/scripts/check_terms_text.py --write` bring it to the phones.

Turned off again, every shared entry is closed to its readers at once, and open to its author.

## Who reads what

- A **circle** is a named list of people that only its owner sees. An entry is shared with circles, with names for this entry only, or both. Who reads it is worked out from the membership of now, each time it is opened (`privacy.CircleSets`): nothing is copied to a reader.
- A shared entry is the root of an **audience** (`node.audience_root_id == node.id`). A reply written in its thread points at it for good and is read by the entry's audience and nobody else.
- What stands **above** a shared entry stays closed, unless the author ticks "Share also the discussion leading up to this node?". An entry that is taken back takes that discussion back with it.
- Readers never find somebody else's shared entry in their Log, export, search, profile builds or recent context. It is under "Shared with you".
- **What the pages say about it:** "No other user can read it", never "only you" or "nobody else". What is written here isn't encrypted end to end, so whoever runs the server could decrypt it; a sentence about readers speaks of users. "Only me" stays the name of the choice. The note at the end of a request to a model follows the same rule. When sharing is a second request (a recording, an upload, Text mode), the form says that no other user can read the entry only if Loore itself refused it; without Loore's own answer it asks the author to open the entry and look.
- A reply form that stands open while the entry above it is shared, taken back or shared with other people goes by what is true now: the web and the iPhone ask the server again, on Android the page above the form names the readers.
- Taking back, removing a person, leaving, hiding, deleting an entry and asking for the deletion of an account close at once, by address and for the recording too.

## Asking Loore in a shared thread

Whoever asks, asks for themselves: under a node of their own, with their own model, on the chat key, at their cost. The answer is Only me until they share it. The end of the request tells the model so: who asked, that only they read the answer until they share it, and that it is written to them and may speak about the others, not to them (`_circle_thread_note`).

What a request holds, in an ordinary shared thread:

| | The author asks | A reader asks |
|---|---|---|
| The shared entry and the replies above the asked node | yes | yes |
| What stands above the shared entry | **yes**, also when it is not shared: the author can read it | no |
| Profile, memory, intentions, to-do list, recent writing | when a prompt of the thread names them | the **reader's own**, when a prompt shared with them names them |
| Tools (look things up, change documents) | when the thread is a session | the same, on the reader's own data |
| A reply marked AI usage None | asked anywhere below it: refused, as in a private thread | left out; asked right under it: refused |

So an answer can hold something private **of the person who asks**, never of somebody else. Two things stand between that and the thread: the answer is Only me, and the sentence below.

### "Loore wrote this with …"

`node.written_with` (JSON, written when the request is made, from what the request really held): the kinds of the asker's documents that were filled in, the ids of the nodes whose text it held (quoted ones included), the reading tools the model used, and whether it was asked for in a thread Loore reads alone. No text. `circles.written_with_line` makes one sentence of it, counted against who can read those nodes now: the asker's private ones, and others that not everybody in the thread can read. "From this thread only" is said when every node it held is in the thread and everybody there can read it. `GET /nodes/<id>/audience` gives it to the owner of the reply, and the share step shows it once somebody else is to read the reply. A reply without a record says that there is none. It is emptied with the reply's text.

### "Loore reads only this thread"

`node.circle_loore_reads = "thread"` on the shared entry; the author's tick in the share step, off by default, seen by everybody in the thread. Then every request made there, whoever asks:

- holds the shared entry and the way down to the asked node; what was shared with it above; nothing else;
- fills no placeholder and sends no prompt node, whoever wrote it; offers no tools and runs none a model calls anyway;
- shows a quote only when everybody in the thread can read the quoted entry;
- holds what the asker can read of the thread now: a reply in between that its writer took back is left out, the entries above it stay, and the model is told that something was there (`TAKEN_BACK_NOTICE`), not what;
- tells the model that it was given nothing else, so that it says what is missing instead of guessing.

The setting is read when the reply is asked for and again when it is made; the stricter one counts. Glean is refused there: it needs the profile.

### Right before each request

`circles.request_still_allowed` looks at the database again before every request of a reply in a shared thread, continuations and batches included. If anything the request holds was taken back, deleted, closed, or set to None (the entry or the account), nothing is sent and the reply says so (`THREAD_CHANGED`).

Text of other people in a shared thread never goes out on the training key, whatever anybody's setting says.

## A thread of two, opened by Loore

`backend/utils/thread_of_two.py`, `open_thread_of_two(first, second, first_text, second_text)`: for two people who both said yes to an introduction. It returns the entry; the caller commits and tells the two.

- **One shared entry with two named readers**, not a circle: a circle has an owner, who could add a third person. The entry belongs to the account `loore-introductions`, which nobody can sign in to, find or hide. Both have the same rights: write, ask Loore, leave. Neither can edit it, add anybody, or make anything in it public.
- **Its text** holds both texts, each under the name of the person who read it before. The page where they say yes has to say that.
- **"Loore reads only this thread" is on, for good**, whatever prompt or session somebody starts there. If the account of either is at AI usage None, no AI reads the thread, and the sentence doesn't say whose setting it is.
- **Home has one line** when the other person wrote ("@ben wrote to you." and "Open"), until the thread's page showed it, on any device. That page says which entries it has on the screen (`POST /api/circles/threads/<entry id>/shown`); a form that reads an entry says nothing. One line however many entries and threads there are, the newest; no number, no mail, no push. A changed text is no news; an answer of Loore's is, once it is shared. Each of the two can turn it off for the thread in its banner; the other isn't told. `GET /api/circles/line-on-home`, `PUT /api/circles/threads/<entry id>/tells`; `NodeReader.seen_ids` holds what somebody has had on the screen, `no_line` the switch. An ordinary shared entry has no such line.
- **Leaving** tells nobody. The other's banner says "No user but you can read it now." When the second has left, the entry is deleted. That the two have met stays (`ThreadOfTwo`, then without the entry's id), so that Loore doesn't introduce them to each other again.
- **Deleting an account** closes the thread for the other the same day, opens it again if the account comes back, and wipes the entry with the purge, also when that person had left before (`ThreadOfTwo` keeps the two ids for this). The other's own replies stay theirs. "Delete all my content" doesn't touch the entry: it is not that person's writing.
- **Called again** for the same two while both still read it: the open thread is returned.
- Nothing is opened, and `CannotOpen` raised before anything is written: the same person twice, an account that is deleted, without Circles, a test or system account, one that hides the other, an empty text, a text with a quote.

## Tests

`test_circles*.py`; for this file `test_circles_only_thread.py` (what each request holds, for the author, a reader and two strangers, with every kind of prompt), `test_circles_thread_of_two.py`, `test_circles_line_on_home.py`, `test_circles_deletion.py`; web `NodeForm.onlyThisThread.test.js`, `NodeDetail.circles.test.js`, `SharedWithYouPage.byLoore.test.js`, `HomeThreadLine.test.js`, `utils/circles.test.js`.

## Not built

Asking somebody before they are added to a circle; groups in which everybody can share; mails about shared entries. On Android nobody can be chosen yet (the level is listed as "coming soon"): it says who reads what is shared already, and names the people before a reply goes into a shared thread (`CirclesFormTest.kt`).
