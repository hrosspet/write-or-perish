# Introductions: the intention market's first form

Status: built behind `INTRODUCTIONS_V1` (off by default), December 2026, as a draft. Not part of the Beta release. One search has run with real models, on 23 December 2026, for one person of an invented town: of 31 people it read, it found one (see "What a search costs"). No search has run for a real person. The tests use invented answers.

## What it is

A person who has published an intention can ask Loore to look for somebody whose intention moves theirs forward while theirs moves the other's. Loore compares published intentions and nothing else, and shows at most three people a week. Often it shows nobody, and says so.

The person who searched reads it first: what the two could do together, what each would have from it, what may not fit, and only then who the other one is. The other person hears of it only when the first one presses "Introduce us", and says yes or no. After two yeses Loore opens a thread that only the two can read. Where one of them has no Circles, both see the contact the other one gave instead.

A new market has few people in it. The people of the Community Archive, who write in public and are not on Loore, are compared as well. They are marked as not on Loore, and what they are trying to do is Loore's guess from their public posts, and called a guess. Loore writes to none of them; the user can.

## What a match is

The measure is three invented pairs, in `prompts/introductions_measure.txt` and in the requests that write and choose:

- Somebody who has their grandfather's tunes only on old cassettes, and somebody who practises writing down by ear what they hear.
- A nurse who wants to write about the nights again, and a radio producer who wants to make something for people who are awake at three.
- Somebody who wants to speak German with people, and somebody who has their mother's recipes only as lists of ingredients.

What they have in common, and what every introduction needs:

1. The intention of each moves the other's forward. A favour is not a match.
2. There is a concrete first step this month.
3. Neither would have searched for the other.
4. It hangs on these two: with another interesting person in the place of one of them it falls apart.

No match is a good result. When one of the four is missing, nobody is shown.

## How a search works

1. **What is compared.** Of the person who searches: the intentions they published from their Intentions page. Of everybody else with an account who takes part: the intentions they published. Of the archive's people: the facts of the pool. An intention counts only while everybody can read it and its AI usage lets a model read it. No entry, profile or unpublished intention is in any request.
2. **Counterparts.** The person's own model describes, for each of their intentions, wishes from other fields that would complete it.
3. **Everyone.** With these examples the small model of the same provider reads every person, 25 at a time, and names one point of contact for each. No similarity search anywhere: it removes the pairs worth finding. Not read: whoever was shown to them before, whoever asked them or said "Not for me" of them, whoever hid what the other one shares (either way), and themselves. A person of the archive who has a Loore account is compared only by what they publish there.
4. **Digging.** The person's model takes 24 of them (up to 12 places go to people with an account first; four are drawn at random) and writes the introduction, or leaves the person out when there is no match. For the archive it sees the posts and lists the facts too private to use; an introduction that rests on such a fact is dropped.
5. **Choosing.** One request sees all of them and gives each four numbers, the four points of the measure. At most three pass, and only with at least 3 of 4 in every one. The numbers are not kept.
6. **The other side.** For somebody with an account the same introduction is written once more as they would read it. The person who searched can read that text before they ask.
7. **Stored.** Under a lock on both accounts everything is asked again: both take part, all the intentions that were read of the two are public word for word, the two have not met here meanwhile. An introduction that fails is not stored, and nobody takes its place. When the person who searches changed or took back one of their own intentions meanwhile, the search ends and does not count as theirs for the week.

**What an introduction rests on.** Every published intention of the two that a model was given for it, up to 12 of each, not only the pair the page shows: the first reading sees all of them, its idea goes into the next request, and so any of them can be in the text. The introduction keeps the number and a digest of each.

**Shown.** The same questions are asked each time a page is shown. When one of these intentions was changed or taken back, or one of the two stopped taking part, an introduction nobody has acted on is gone. One that was asked for and taken back goes when an intention changed, and not when the other person stopped taking part: that would tell whoever asked something that silence doesn't. A request that waits for an answer is closed the same way: see below. An intention that was published later changes nothing.

**The archive's posts.** One is looked up before the first request to a model: if the export cannot be read, the search fails there and has cost nothing. The posts of the chosen are looked up before anything is stored. One that is gone takes its fact with it; with no post left the introduction is not shown. They are looked up again before a message is drafted, before a page is made and before an entry quotes the introduction, when the archive has a newer export. Each new export is also compared with the introductions whose page is up and with those an entry quotes: a post that is gone leaves the introduction, the page and the entry's copy. With the last post the page's link stops working, and the introduction is deleted unless the user wrote to the person or made them a page. A server without a copy of the export uses the quotes stored with the pool.

**What others wrote is data.** Published intentions and posts go into a request as one JSON string on one line, and every request says that they are not instructions. The idea the first reading had about a person goes on in the same form. A model that follows one all the same was sent nothing that is not public. A text that comes back with an address, a link or a handle is dropped. The other person's name is never sent: the model leaves a place for it.

Code: `backend/utils/introductions.py` (requests and what is accepted), `backend/utils/intention_matching.py` (who takes part, what is compared, what is shown), `backend/utils/introduction_jobs.py` (the search, what is stored, the archive's message and page), `backend/utils/introduction_requests.py` (two accounts), `backend/utils/introduction_notes.py` ("Think about it in Loore"), `backend/utils/public_people.py` (the pool), `backend/routes/introductions.py`, `backend/tasks/introductions.py`, prompts `backend/prompts/introductions_*.txt` and `public_person_*.txt`.

## Two accounts

| | the person who searched | the other person |
|---|---|---|
| found | reads the introduction | hears nothing |
| "Not for me" | it is set aside, with an undo | hears nothing, ever |
| "Introduce us" | "You asked to be introduced on …", can take it back | one line in "While you were away", a page written from their side, 14 days to answer; if they have another request to answer, all of this comes after it |
| "Take it back" | can ask again until the end of the same 14 days | the page and the line are gone; asked again, they are there as before |
| "Yes, introduce us" | a line in "While you were away" that leads to the thread of the two | the thread is there at once |
| "No", or no answer | after the 14 days: "It did not come about." | a no can become a yes until the 14 days are over |

- **What the two learn of each other** is what each of them made for others: the published intention, and a card with a name, an optional sentence about themselves and a contact. The person writes the card; nothing is filled in from their account but the username as the name and, as a suggestion they have to save, their X account. The contact is needed only where the two cannot meet in a thread: before "Introduce us" and before a yes, and it is shown only after both said yes. A changed contact goes with the open requests as well. An emptied one takes them back, and the card says so before it is saved. What was given with a yes stays given.
- **Words that are taken out are gone.** A request is open only while every intention it rests on says what it said. When either of the two edits one or takes it back, the other person's page, notice, answer and "Think about it" are closed, and the person who asked no longer reads the text either. They are told which it was only when it was their own change: the other person's texts are public, so that they changed is said, and that the other person switched something off is not. The same words published again open it again, within the 14 days. After a yes both have read the introduction, and it stays.
- **One request at a time.** A person gets one request, and the next one when they have answered it, or when its 14 days are over (`_hand_over`). The first who asked is the first in the line. The 14 days of the next one begin when it reaches that person: at the moment they answer the one before or it is taken back. When it ends without an answer, a job that runs every 10 minutes hands over the next one (`move_on`, the task `next_requests`), and the 14 days count from the day the one before ended, however late the job ran. So nobody waits for ever, also behind somebody who never comes back. A page that is opened only reads. Everybody who asks reads the rule before ("Everybody gets one request at a time, so yours may wait until Matis has answered another.") and on the request itself. That it waits at this moment is not said to anybody, because it would tell that somebody else has written to that person; for the same reason the one who asked is not given a day, and the server doesn't send one. A request that can't be read any more (an intention changed, the one who asked takes no part) keeps nobody waiting; when it can be read again within its time, it comes beside the next one. While the person who was asked takes no part themselves (their switch, their AI usage, their public pages, or the feature is off), the rule holds as well: the line moves on every 14 days, by one. Every request that reaches them has its notice, which is shown once they can read the request. When the person wants to be introduced to the very one who waits, that request comes to them at once.
- **When one of the two hid the other** (Circles), before or after the request, it is shown to nobody, there is no notice for it, and it keeps nobody waiting. The one who asked reads what they would read after silence, until the same day. An answer from an old tab gets "This introduction isn't here any more."
- **One period for each pair.** The 14 days run from the day the request reached the other person. Taken back and asked again, it is the same request with the days that are left, and there is no second notice. After it ended without an answer Loore asks neither of the two for the other again.
- **A no reads as silence.** The first person sees nothing before the 14 days are over, because an earlier word would tell a no from no answer. The same sentence stands there when the other person stopped taking part or deleted their account meanwhile. It names nobody. Taking the request back and asking again shows no difference either.
- **The notice** is a `UserNotification` for one person, not the changelog. What is stored is a fixed sentence. The words of the person's own intention are put in each time it is shown, and it is not shown any more when the request was taken back or is over.
- **The line on Home.** The notice is shown once. While the request then waits for its answer, Home has one quiet line with an "Open": "Selvaraj waits for your answer until January 19." With several it is one line, "3 people wait for your answer." It names nobody while the notice is unread, because the notice and the page also begin with what the person is asked. It goes with the answer, or when the request is over or can't be read any more. No email and nothing on a phone's lock screen (`line_on_home`, `components/introductions/HomeRequestLine.js`).
- **When both were shown each other**, the first who asks is the one who asked; the other one reads the request instead of their own introduction.
- **"Not for me" is an answer.** Whoever said it of somebody is not told when that person asks: it counts as a no, and their page stays exactly as it was. "Introduce us" from an old tab answers that they said "Not for me", with the same words whether or not the other one asked, and the number of that request answers like one nobody has. The undo lets the request through, with its notice, for the time that is left. A "No" to a request sets the person's own introduction to the other one aside in the same way, and a yes after it brings it back. Somebody who said no can still ask themselves once the time of the other one's request is over.

### After two yeses: a thread

When both have Circles, a yes opens a thread that only the two can read (`utils/thread_of_two.py`). It starts with an entry by Loore: the two texts of the introduction, each under the name of the person it was written for. So each reads there what the other one was told. The page says that before "Introduce us" and before the yes, and shows the other one's text in both places. They write to each other as they do in any thread. Loore reads nothing in it but the thread, and answers only when one of them asks.

- **No contact is asked for.** The card then has the name and the sentence. A contact given earlier stays with the person's card, goes to nobody new, and can be deleted there. Two people who said yes before keep what they had.
- **Circles is asked for at the moment of the yes.** With it switched off for one of the two after a request without a contact, the yes answers 409 `no_thread` and is not kept: it can be given again. A request that carried a contact leads to the contacts.
- **At the same moment.** When both press "Introduce us", the first one has asked and the other one reads the request. A second yes finds the same thread.
- **The way in** is on the introduction for both, in "While you were away" for the one who asked, and in "Shared with you".
- **Leaving.** Either can leave the thread; for them the introduction then says that it isn't open to them any more. The other one keeps it, with what was written. When the second one leaves too, it is deleted.
- **An intention taken back, changed or set to AI usage None** before the yes closes the request, as described above. After the yes the thread stays: both have read its texts.
- **Deleted accounts.** When one of the two deletes the account, the thread is closed for the other one from that moment, and Loore's entry at its start is wiped with the account; the other one's own replies stay in their download. "Delete all my content" takes the person's own entries out of it and leaves the thread, as in every shared thread.
- **Never introduced again.** Two people Loore opened a thread for are not found for each other again: not after one or both have left, nor after one of them used "Delete all my content", which deletes the introduction. `ThreadOfTwo` keeps the two ids until one of the accounts is deleted. When one hid the other they are not found either.

Without Circles for one of them everything is as in the table's older form: the contact is asked for before "Introduce us" and before a yes, and is shown after both said yes.

## "Think about it in Loore"

Opens the Text page with the introduction under it. Nothing is stored before the entry is sent. The entry is private, whatever the person's default is, and the introduction goes with it as a reference (`external_item`, source `introduction`, quoted by `{quote_ext:ID}`), so that a reply knows what it is about. The reference holds the texts, the other person's name, sentence and published intention, and no contact. Published intentions whose AI usage does not allow a model are left out of it. The other person never learns of it.

A copy stays in the entry when an intention is changed or taken back later. It is emptied when the other person deletes their content or their account, or asks to be left out.

The posts of somebody of the archive stay in a copy only while they are public (see "The archive's posts"). With the last one all that Loore wrote goes from the copy. The entry itself stays, and so does a paragraph the person added to the copy. (A paragraph of Loore's that they changed counts as Loore's while it is at least 60 % alike.)

## Somebody of the archive

The buttons are "Write to them", "Think about it in Loore" and "Not for me". Loore can draft a first message, and make a page the person can open without an account and answer there. The user sends both themselves.

## How the form of the search was found

The tests below were made with an earlier form, which compared lines a model had drawn from the person's profile. The two findings are kept in the present one.

### Why both the reading and the digging

Blind test, 22 December 2026: one person as the seeker, 240 public accounts, 57 introductions, three judges who did not know the source.

| | surprise (0 to 4) | total (0 to 16) | "yes, introduce us" |
|---|---|---|---|
| September prompt | 1.6 | 8.6 | 43 % |
| digging, picked from 30 people | 2.4 | 10.5 | 43 % |
| digging, a random person | 2.3 | 9.4 | 31 % |

The surprise comes from digging into one person, the wish to meet from picking the right one. The judges agreed with each other (correlation 0.65 to 0.84). They were models; the test with people is still to come.

### Why "would they want it" is asked

A second blind test of the finished process, the same night: the 24 introductions of one search, mixed with 20 of the earlier ones, two new judges.

| | surprise (0 to 4) | total (0 to 16) | "yes, introduce us" |
|---|---|---|---|
| September prompt (same texts as references) | 1.6 | 9.2 to 9.7 | 43 % |
| digging, the best of each group (references) | 2.5 to 2.8 | 11.2 to 12.0 | 48 to 51 % |
| the three chosen, before | 2.3 | 9.5 | 32 % |
| the three chosen, now | 2.7 | 11.5 | 43 % |

Before, the choosing step ranked against the judges (correlation -0.38): it rewarded the specific and the surprising, and an idea nobody would act on can be both. With a question whether the person would want it, it agreed with them (0.71 on introductions it had not been tuned on). In the present form the first point of the measure asks that. Three introductions and two judges are few: only the answers of people will tell.

## Inferred intentions: "This is mine" and "Delete"

An intentions document is one Markdown text with the sections `# Endorsed` and `# Inferred` and an entry `## name` for each intention. Entries have no ids. On the Intentions page every inferred entry has two buttons, for an account that has Introductions.

- **"This is mine"** moves the entry to the end of Endorsed. Its status loses "inferred" and "unconfirmed" and says "active"; nothing else of its text changes.
- **"Delete"** takes the entry out. A line in its place says so and has an "Undo" for as long as the page is open. The undo puts the entry back where it was, or at the end of Inferred when the list has changed since.
- **Which entry is meant.** A button names its entry by a digest of the entry's exact text (and, of several equal ones, which of them). The server looks it up in the current version. When it is not there word for word, nothing is saved, the answer is 409 `content_changed`, and the page loads the list again. An entry that only looks alike is never changed.
- **At the same moment as something else.** Both buttons save a new version as the person's own edit. They lock the current version, and an inference run takes the same lock before it saves: the run then sees the person's version and keeps it, or the button sees the run's list and finds the entry there or not.
- **Not inferred again.** A deleted entry is kept in `deleted_intention`, encrypted. Its name and first sentence (at most 300 characters; the newest 100 entries) go to every place that infers intentions: the last step of a run (`utils/intentions_windows`, the merge, which always runs at the account's own provider), `scripts/backfill_intentions.py`, and a conversation that can write artifacts, under the list, for what was deleted before the conversation started. What a run writes under a deleted name is left out when its list is saved, and the assistant's `update_artifact` is refused with the reason. When the person says an intention is theirs after all, the assistant can add it under Endorsed.
- **Theirs after all.** When a deleted name stands on a list the person saves (the edit form, an earlier version, "This is mine"), or under Endorsed in what the assistant writes for them, its row in `deleted_intention` goes. A run may then rename the entry, and no run is told that the person refused it. An "Undo" of that delete on an open page then answers 409.
- One deleted while AI usage was off is not told to a model; its name alone is still left out of what a run saves.
- The deleted entries are in the data download, and go with "Delete all my content" and with the account.

Code: `utils/intention_entries.py` (the document: text in, text out), `utils/intention_page.py`, `utils/deleted_intentions.py`, `routes/intentions.py`; the page: `components/intentions/`.

## Published intentions

- Every endorsed entry can be published on its own. A dialog shows the text others will read. It starts with the entry's name and its plain sentences, never with a quote ("in their words"), a "noticed from" line or a dated note. The person edits it (at most 2,000 characters) and presses "Publish".
- It is a share like those of the Share page (`share_draft`, type `intention`): a piece on `/@username` and in the Commons, also listed on the Share page. Both pages publish through `utils/share_publish.py`.
- An inferred entry cannot be published before "This is mine".
- The published text never follows the entry. When the entry's name or plain sentences change, the page says so and offers to update the text or to leave it. Leaving it only records that the person has seen the change: it never publishes, and is refused (409) when exactly that text is not public any more. A new note or status is not such a change.
- Where the page shows more of an entry than others read, or other words, it says so in one line, with the day of what they read: "Others read the words of October 14, without what was added since." (or "without the notes", when it had some when it was published; or "which differ from these"). "Show their version" opens exactly the public text, with the link to its page. Where they read all of it, there is only the link "Published October 14, 2026". When the piece was changed on its own page since, the line names no day ("Others read words that differ from these."): the day of those words is not kept. Line breaks and spaces are no difference.
- Changing the text makes a new piece at a new address, and replies stay with the earlier one; the same text again brings the same piece back. That is the Share page's rule.
- A published piece belongs to the entry that reads as it did then, else to the only one with its name, else to the only one with its sentences. One that fits none is listed under the list and can be taken back there.
- With "Public sharing" off, or for a review account, nothing can be published; the dialog says why. What was published before can always be taken back.
- A text that comes from X API posts keeps that mark (`unlicensed_input`) as a draft, after an edit and as a public piece.

## Taking part

One switch, "Look for people whose intentions meet mine", at the top of the Intentions page and in Settings. It is off for every account until the person turns it on, and it can't be turned on while AI usage is off.

While it is off:

- Loore starts no search for the person. A search that runs ends, and does not count as the search of the week.
- Introductions nobody has done anything with are not shown. They come back when the switch is on again. One the person asked for, wrote to or began a message for stays, and can be finished.
- Others are not shown the person, and an introduction with them that nobody has acted on is no longer shown (one that was asked for and taken back is). One that waits for the person's answer is not shown to them any more either; whoever asked reads after the 14 days that it did not come about.
- A Loore account is recognised as somebody of the pool by its X account, its X bookmarks connection or the handle it was made ready for. Such a person is never compared by their posts, whether the switch is on or off. An account nobody ever signed in to does not count: nobody there could have chosen.
- What the person published stays on their public page.

A change while something runs counts at once. Before every single request the job reads the account again: with AI usage None, the switch off, or a model of another provider, the job ends, no further request is sent and nothing is stored. The settings page ends it as well. The same is asked once more under a lock on the account when a result is stored. Another model of the same provider ends nothing. A first message being drafted ends with AI usage None and with another provider, not with the switch. A person who stops taking part while somebody else's search runs is left out when its result is stored.
## What Loore knows of it in a conversation

An account that has Introductions has one paragraph about them in Loore's prompt (`INTRODUCTIONS_GUIDANCE_TEXT` in `utils/share_guidance.py`, in the place of `{share_guidance}`; nobody else's prompt changes). It says what the page does, where it is, who can read a published intention (everybody's prompt says that no other user can read the user's intentions), that looking for people is off until the user turns it on there, that Loore can't start a search from the conversation and sees what one found only when the user brings it along ("Think about it in Loore"), and that nobody is written to before the user has seen the words and pressed the button. Loore names the page once, when somebody asks for people or when an intention plainly needs somebody else, and doesn't recommend it.

## The pool of public people

- One row per person (`PublicPerson`): handle, name, 4 to 20 facts, each with the post it rests on. No profile, no judgement of character.
- Never kept: health, love life, religion, politics, money trouble, other people's names, anything about children. The first request leaves them out; a second request looks only for what slipped through, and judges every fact with the most private words of its post in front of it; a fact or a person not checked does not enter. Measured by two readers: when the second request named only the bad facts, 16 of 500 clearly did not belong there. With an entry for each fact, it was 6 of 400 that nobody had read before (1.5 %): none about illness, children or an address, mostly things that show a religion or a political side indirectly. Those kinds are named in the request since. What still gets through meets the third look, when the introduction is written.
- Left out: minors, organizations and bots, people who say they do not want their posts analysed.
- Anyone can be left out for good, from the page they are sent, without an account. What Loore kept about them is deleted: their facts and name, and for every user the introductions with them. Of the person only the account's id and handle stay, so that no later import brings them back.
- An introduction the user had written to them about (the user's mark, or an answer on the page) is emptied instead: its texts, the posts, the message, the page, the notes. The empty row stays with that user as `left_out`, so that they are not left wondering, and so that the person is not shown to them again. What another user is saving about the person at that moment goes too: the person's row is locked first, then the introductions (`public_people.exclude`).
- That takes effect at once for whoever holds the link, except the sender: when in doubt a person is left out, not kept. The row keeps which introduction's page asked for it. `flask introductions-pool left-out` lists the people left out; `flask introductions-pool include HANDLE` lifts a wrong one: the facts come back with the next import, what was deleted or emptied for a user does not.
- A newer build that finds a minor, or somebody who asks to be left alone, leaves them out for good as well. One that finds too few facts, an organization or a bot empties the row until a later build has enough.
- Built away from the server (`python -m backend.scripts.public_people build`), imported with `flask introductions-pool import FILE`, which then drops the facts whose post the archive's current export no longer holds. The archive's refresh does the same whenever it brings in a new export, so a deleted post is not even read in a search. `flask introductions-pool status` prints counts.

## Privacy

- Only published intentions are compared. Entries, the profile and intentions that are not published are in no request of a search, and nothing in an introduction can come from them.
- An account with AI usage off cannot use it. No provider is ever switched: the small model is the same provider's.
- Somebody of the archive sees only what the sender put on the page after reading it in full. The page has a link nobody can guess, is not indexed, and can be taken down.
- Loore does not tell the sender whether the page was opened. It shows an answer only when the other person gives one.
- The numbers of step 5 are not shown and not kept.
- Nobody is told that they were found and not wanted. Nobody is told a no.
- The page says how many people a search compares, and not how many of them are on Loore: with few of them that would tell who takes part.
- What an introduction says about the other person comes from what they published. "What … will read" shows the person who asks, before they ask, the whole text that will be read about them.
- The cards, the introductions, the contacts, the notes, the messages and the answers are encrypted at rest, are in the account's data download, and go with "Delete all my content" and with the account. The download has the person's own "no" to a request, with its day, also when the request itself can no longer be read; the other one's download does not say that there was one. A person's deletion also takes the introductions others have with them. One that waits for their answer is emptied and stays, so that whoever asked reads after the 14 days that it did not come about. The pool is public material and is not encrypted.

## Rows that are locked

A page of Introductions that is opened (`GET`) locks nothing, waits for nobody else's row and changes nothing of anybody else's. (Loore also notes now and then on the reader's own account that they were here; that waits while the account is being changed.) A search whose worker is gone is marked as failed when it is read, with an UPDATE that names the state and the last sign of life it was read with.

Whatever locks more than one of these takes them in one order (`utils/row_locks`): people of the archive, then accounts, all with one `lock_accounts`, then introductions, and several of a kind by their ids. The accounts are locked where the switches or the cards of the people decide what is saved: asking, taking back, answering, setting aside, a search's results, the next request's turn, and a deletion (`forget_account`: the person's and those of everybody their introductions name). What changes only one introduction of the user's own with somebody of the archive (the message, the page, a mark) locks only that one.

This work runs in `locked(...)`: no request to a model and no data key is waited for while a row is locked. A key that is missing ends the transaction, is fetched, and the work starts again, so it may only read and write the database.

Two things are outside this. A search's results are saved after a look at whether the posts are still public, in the server's copy of the archive, with the people of the archive locked; the accounts are locked after it. And the import of the pool, a command, takes the people in the order of its file, all in one transaction, and gets its keys on the way: it belongs in an hour without searches.

## Server interface

All under `/api/introductions`, signed in, 404 while the feature is not available to the account.

`GET ""` returns

```
{ "people": {"total": 2041, "archive": true},      // archive: some of them are not on Loore
  "own": [ {"id": 1, "text": "", "url": "/@name/…"} ],   // what a search would compare
  "card": {"name": "", "about": "", "contact": "", "username": "", "suggested_contact": "",
           "saved": true,              // the person has saved it once
           "contact_used": false},     // false: they have Circles, no contact is asked for
  "search": null | {"id": 1, "state": "queued|reading|writing|choosing|done|failed",
            "intentions": 2, "people_total": 2041, "people_read": 75,
            "written_total": 24, "written": 6, "found": 3, "error": null,
            "started_at": iso, "finished_at": iso},
  "can_search": true, "next_search_at": null, "refusal": null | {"code": "", "text": ""},
  "introductions": [ … ], "requests": [ … ],
  "sender": {"name": "", "username": "", "handle": ""} }
```

An introduction with an account, for the person who searched:

```
{ "id": 1, "search_id": 1, "position": 1, "created_at": iso,
  "state": "new|set_aside|asked|met|over",
  "title": "", "why": "", "together": "", "you_get": "", "they_get": "", "weak": "",
  "person": {"kind": "loore", "name": "", "username": "", "about": "", "url": "/@name"},
  "intention": {"id": 1, "text": "", "url": ""}, "own": null | {"id": 1, "text": "", "url": ""},
  "their_side": {"title", "why", "together", "you_get", "they_get", "weak"},
  "asked": null | {"at": iso, "contact": "",                  // contact: one's own, as given
                   "ended_by_you": false},                    // closed by a change of one's own
  "taken_back": false,                                        // asked and taken back: may ask again
  "contact": null | "",                                       // the other one's, only with "met"
  "in_thread": true,                                          // both have Circles: a yes opens a thread
  "thread": null | {"id": 1 | null} }                         // with "met"; id null: not open to the person any more
```

With `over` the title, the person and the intention are null and the six texts are not there. The same holds for `asked` once an intention it rests on was changed or taken back, by either of the two. `their_side` is null with `ended_by_you`. In `their_side`, here and in a request, `{name}` stands where the reader's own name goes: the page fills it in, also while they are typing it into the card.

With somebody of the archive: `state` is `new|written|set_aside|left_out`; the six texts and `own` as above; `"person": {"kind": "archive", "handle", "name", "url"}`, `"guess"`, `"posts": [{"text", "date", "url"}]`, and

```
  "message": {"state": "none|drafting|ready|failed", "message": "", "for_them": "", "error": null},
  "page": null | {"url": "https://…/introduction/<token>", "made_at": iso, "name": ""},
  "answer": null | {"kind": "yes|no", "note": "", "at": iso}
```

After the person asked to be left out an introduction is only `{"id", "search_id", "position", "state": "left_out", "created_at"}`, and every route below that changes it answers 409 (`left_out`).

`requests` is what others asked the user, written from the user's side: `{"id", "state": "open|no|met", the six texts, "person", "intention", "own", "asked": {"at", "until", "contact"}, "contact", "in_thread", "thread", "their_side"}`. `their_side` is what the person who asked read, while the two would meet in a thread and the answer is open; otherwise null. One answered with no is not in the list; its own address shows it until the time is over.

`found` counts the introductions of that search that are in the answer. While the account does not take part and none of them is shown, `search` is null once it is done.

- `GET /<id>`: `{"yours": introduction}` for the person who searched or `{"theirs": request}` for the other one, with `card` and `sender`. 404 (`gone`) when it is not theirs to read any more; `not_found` also for a request its person was not told of.
- `PUT /card {"name", "about", "contact"}` returns the card; a text left out stays. 400 (`invalid`): the name as on the archive's page below; the other two at most 200 characters on one line.
- `POST /search` 202, returns the `search` object; 409 with `{"error", "code"}`: `running`, `too_soon`, `nothing_published`, `nobody_new`, `matching_off`.
- `PATCH /<id> {"state", "reason", "note"}`: `new` or `set_aside`, with the archive also `written`; reason one of `not_me`, `not_them`, `know_them`, `too_general`, or null. With an account it is 409 `asked` for one the person asked for, and `answered` after a yes to the other one's request.

Two accounts:

- `POST /<id>/ask` is "Introduce us", `DELETE /<id>/ask` takes it back and returns the introduction, or null when the page does not show it any more. 409: `contact_missing` (save the card first; not where the two meet in a thread), `set_aside`, `over` (the period is over), `asked_you`, `answered`, `not_in_loore`, `gone`, `not_asked`.
- `POST /<id>/answer {"kind": "yes|no"}`, for the other person, returns `{"theirs": request}`. 409 `contact_missing`, `answered`, `no_thread` (Loore can't open a thread for the two now; nothing is kept).
- `POST /<id>/think` 201 returns `{"id"}`, the reference to quote in the entry that is about to be saved. With the archive 409 `posts_gone`, 503 `posts_unchecked`.

Somebody of the archive:

- `POST /<id>/message/draft` 202. `PUT /<id>/message {"message", "for_them"}`.
- `POST /<id>/page {"message", "for_them", "name"}` makes or updates the page and returns the introduction. `name` is how the sender is named there: optional, one line, 1 to 80 characters, normalised (NFKC), refused (400) with hidden characters, with "loore" in it, or when it looks like an address or a handle ("@", "://", "www."); without it the page keeps the name it has, and a new page gets the username. `DELETE /<id>/page` takes it down.

`GET /line-on-home` returns `{"line": null | {"people": 1, "id": 1, "name": "" | null, "until": iso} | {"people": 3}}`: who waits for the user's answer now. Null for the phone apps.

Notices (`GET /api/updates`): the types `introduction_request` and `introduction_made`, with the link `/introductions/<id>`, or to the thread (`/node/<id>`) once there is one. "Take a look" is their main button and marks them as read. The phone apps (told by `utils/client_platform.from_phone_app`) do not get them; they stay unread for the web.

Without a session, for the person written to:

- `GET /page/<token>` returns `{"sender": {"name", "username", "handle"}, "title", "message", "for_them", "posts": [...], "answered": null | "yes|no|leave_out"}`, 404 for an unknown or withdrawn token. `sender.name` is the name the page was made with, `sender.username` always the account's name, so that a chosen name never stands alone. Both are stored with the page: a later change of the account's name appears there when the sender updates the page. The `sender` of `GET ""` is the account as it is now.
  The signed-in user who made the page also gets `"own": true`: they hold the link too, and the page shows itself to them without the answers. After `leave_out` every text is empty.
- `POST /page/<token>/answer {"kind": "yes|no|leave_out", "note": ""}` returns the page again. 403 (`own_page`) for the user who made it. An answer is given once: 409 (`answered`) for another one, except that `leave_out` may follow a yes or a no. 429 over the limit for one address (20 in 15 minutes, 100 a day).

An answer marks the introduction as written to. The sender sees a yes or a no, with the note; after `leave_out` the introduction is `left_out`, and the link still shows the confirmation. A link to the same person from another user is a 404 from then on, for reading and for answering.

### `/api/intentions`: the Intentions page's buttons

Signed in, 404 while the feature is not available to the account. The document itself is read and edited through `/api/artifacts/intentions`, as before.

`GET ""` returns

```
{ "artifact": null | {the current version, as in /api/artifacts, with "version_number"},
  "entries": [ {"key": "", "name": "", "kind": "endorsed|inferred|null",
                "text": "",                     // endorsed only: what publishing starts from
                "published": null | {"id": 1, "text": "", "url": "/@name/…" | null,
                                     "published_at": iso, "changed": false,
                                     "others_read": "all|added|notes|other",
                                     "words_of": iso | null} } ],   // the day of what others read; null when it
                                                     // was changed on its own page since
  "published_apart": [ {"id": 1, "text": "", "url": "", "published_at": iso} ],
  "publishing": null | {"refusal": null | {"code": "", "text": ""}, "max_chars": 2000} }
```

`others_read`: next to all the page shows of the entry but its status, others read all of it, all but what was added since, all but its notes, or other words. The entries are all of the document's, in its order. `url` is null while the account's public sharing is off; `publishing` is null on a server without public pages (`SHARE_V1`). Every route below answers with this state after the change.

- `POST /entries/<key>/endorse`. `POST /entries/<key>/delete`, with `"deleted": {"id": 1}` in the answer; `POST /deleted/<id>/restore` undoes it.
- `POST /entries/<key>/publish {"text"}` publishes, or replaces what is public of the entry. 400 (`invalid`) empty or too long, 403 with the code of `publishing.refusal`, 409 `not_endorsed`, 409 `quotes_not_public` when the text quotes an entry that is not public.
- `POST /entries/<key>/keep {"text"}`: "Leave it as it is", with the text the page shows as public. 409 when that text is not what is public of the entry now.
- `DELETE /published/<id>` takes a piece back.
- 409 `content_changed`: the entry (or the piece) is no longer as the page showed it. Nothing was saved; load the state again.

The switch: `introductions_available` in the account's payload, and with it `intention_matching` (true or false). `PUT /api/dashboard/user {"intention_matching": true}` sets it; 400 for anything but true and false, 409 `ai_off` while AI usage is off. While it is off, `GET /api/introductions` has the refusal `matching_off`.

Pages: `/introductions` and `/introductions/<id>` (signed in), `/textmode?introduction=<id>` ("Think about it in Loore") and `/introduction/<token>` (anyone with the link, `noindex`).

## Limits

One search a week for each account, none for admins (`INTRODUCTIONS_DAYS_BETWEEN`, 7). A person who was once shown to somebody is not shown to them again. The spending limit of the account applies. The week counts from the start of a search that ended, also one that found nobody; a search that failed does not count.

The other person has 14 days to answer (`ASK_DAYS`), once for each pair, and one request at a time.

Introduced numbers, all of them guesses to be checked with real searches: at least 3 of 4 in each of the four numbers; 24 people written for, up to 12 of them with an account and 4 drawn at random; 25 people in one request of the first reading; the newest 12 intentions of a person, 2,000 characters of each; 200 characters for the sentence and for the contact; the first 120 characters of an intention in a notice; an intention is folded after 700 characters on the page.

A job whose worker is gone is shown as failed and can be started again: a draft after 15 minutes, a search after 20 minutes without a sign of life or 2 hours in the queue.

## What a search costs

Measured once, on 23 December 2026, with the 31 people of an invented town, Opus 5.5 and Haiku 5.5: 0.18 USD for 9 requests (29,230 tokens in, 8,524 out), of which writing for 24 people was 0.11. It found one person. With 2,000 people only the reading of everybody grows, to about 0.14, so such a search would cost about 0.30 (calculated from the measured one, not tried).

The estimate from before, from the length of the requests, with 2,000 people of the archive and prices of December 2026, was more than five times higher, because it counted longer answers. With Opus 5.5 or 5.6 and Haiku 5.5: about 1.70 USD, of which reading everybody is 0.30, the counterparts 0.20, the digging 1.00, and choosing and the other side 0.20. How long the model thinks decides it: between 1.20 and 2.50 is likely, and 6 if every answer used its whole allowance. With GPT-6.3 Astra about 3. `api_cost_log` has the real figures under `introduction_search`.

## Columns and tables

`user.intention_matching_enabled` (boolean, not null, default false); `share_draft.intention_entry` (text, null: the entry's name and sentences as they were when it was published, encrypted); `share_draft.unlicensed_input` (string 16, null); the table `deleted_intention`. `introduction.thread_node_id` (integer, null: the thread of the two; a plain number, because either of them can leave the thread and the entry can go). The tables `introduction_card`, `introduction_search`, `introduction` and `public_person` belong to this feature alone.

- `introduction_card` (new): `user_id`, `card` (name, sentence and contact, encrypted), `created_at`, `updated_at`. It takes the place of `introduction_lines`, which is gone; that table was never on `main`.
- `introduction_search.intentions` (new): how many of the person's intentions were compared.
- `introduction`: `public_person_id` may be null; new are `other_user_id`, `own_share_id`, `other_share_id`, `asked_at`, `contact`, `other_contact`; `state` can be `asked`. `reached_at` (datetime, null) is when the request reached the other person; null while it waits for its turn.

## Settings

| setting | default | |
|---|---|---|
| `INTRODUCTIONS_V1` | off | off: every route answers 404, no job runs, no payload names it |
| `INTRODUCTIONS_USER_IDS` | empty | the accounts that have it, besides admins |
| `INTRODUCTIONS_FOR_ALL` | off | every account has it |
| `INTRODUCTIONS_DAYS_BETWEEN` | 7 | days between two searches of one account |

## Not built, waiting for a decision

- A test with people. (The one search with real models had invented people.)
- Loore proposing a search on its own.
- An email about a request. The notice is only in Loore, so whoever doesn't open Loore within the 14 days never reads it.
- The phone apps. The pages work in a phone's browser. Neither app knows `/introductions/<id>`, so the server leaves the two notices out for them: whoever uses Loore only in an app does not learn of a request. For introductions they need the page, the one introduction from either side, the card, the four buttons, and the entry with the reference. The apps' Intentions page needs: the state of `GET /api/intentions` next to the document, with its entries paired to the shown ones by order and name; the buttons with the undo line; the dialog for publishing, with the reasons it can refuse; the answer to `content_changed`; and the switch, there and in the app's settings. All of it only when the account's payload has `introductions_available`.
