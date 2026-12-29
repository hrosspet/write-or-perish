# Your year

Loore looks back at a calendar year with a person, in their own words. Setting `YEAR_V1`, off by default: every route answers 404, no entry among the artifacts, nobody is shown the section in What's new, and nothing is made in advance. Roadmap number A.232.

## What the person meets

1. **What's new** has a section "Your look back on 2026" with a link to the page. It lies in `backend/user_changelog.md` with the mark `<!-- needs: year 2026 -->`, and somebody is shown it once their look back on 2026 is finished (`utils/changelog.needs_met`): nobody is sent to an empty page, and somebody without one never sees it. Only on the web, see "What the phone apps need". Nothing about it stands on Home or in the menu.
2. **Artifacts** is its lasting place: "Your 2026" in the row, after the built-in artifacts, for everybody with a year or part of a year to look back on (`year_page.years_in_artifacts`). Every finished look back keeps its entry, so in December 2027 "Your 2026" stands beside "Your 2027". It is a page and a table of its own and no artifact: an artifact's text is read as it is stored.
3. **The page** `/year/2026`. A finished look back is there at once, and its end says what was read and what was not, and which model wrote it; made in advance, it says that too, and that it counts toward their usage. Somebody who had the whole year in Loore doesn't have to ask for it, see "Ready in advance". Without one (part of a year, an older year, or before Loore has made it) the page says the same before anything is made, and that it counts toward their usage; it starts when they press "Look back on 2026", takes a few minutes, a long year up to half an hour, and goes on when they leave.
4. **Three parts.**
   - *What you wanted*: their own sentence with its day, what came of it (it happened, it became something else, you let it go, still open), and the entries that show it.
   - *What you may not have noticed*: at most three pairs, a wish and a day on which something of it was already true, next to each other. Often there is none; then the part is not there.
   - *What kept coming back*: one question, person or thing from at least three entries of different months.
5. **One question**, which they answer by voice or in text. That opens an ordinary session about what they want in the next year. What they want goes into their Intentions only after they say yes, in their words.
6. **One sentence as a picture**, only if they want it: chosen by them, drawn in the browser, saved or shared by them.

Every passage has "That's not how it was", also a wish that stands without a word of Loore's: they write how it was, or take it out. Their version stands in place of Loore's words, stays when the year is made again, and what they took out stays out, in every part a quote of it could come back in. While they write, the page keeps the version they write under; a newer one is shown once they have saved or closed the field. What they save under the older version goes on into the newer one, to the passage with the same quotes and not the one with the same number (`year_making.carried_over`). What they put back while a new version is being made is in that version as it stood (`year_page.finish`), although the writer was told to leave it alone. Everything can be deleted for good.

One making at a time for each person: pressing for another year meanwhile answers with a sentence that names the one being made. (One that waits for its batch is in nobody's way.) A year deleted while it is made holds its lock until its last request returns; a new making waits for that (`tasks/year.py`). The message of a making that failed has "Close" and is gone for good then.

**Two presses at the same moment.** Every change of a person's years goes through `year_page.changing` (the lock of `utils/todo_lock`, for years): inside it rows are looked at and written, nothing else. Encrypting, decrypting, Redis and sending the task come before or after it. A change of the stored text (`year_page._change`: a correction, the end of a making, the daily cleanup) is prepared first, and prepared again when another one was saved meanwhile, so both stay. Of two presses of "Look back" one making starts, of two presses for a session one opens. When there is no room for a change in time, the answer is 503 `year_busy` with a sentence, and nothing was saved. On the page a pressed button is off until its answer is there; when none comes, the page says so. The test `test_nothing_else_is_waited_for_while_a_row_is_held` goes through every route and a whole making: a new route belongs in it.

**A making that waits long** is given to the worker again when the page is read (`year_page.settle`). Sent twice, it is still made once.

Somebody whose writing begins in July or later has no year: the page says since when they have been writing and offers the time since then. With fewer than five entries it offers nothing.

## Ready in advance

Once a year is over, Loore makes the look back by itself (`utils/year_ahead.py`), so that it is there when What's new speaks of it. For whom: somebody with a whole year (`year_entries.span` "year") and no look back on it, neither made nor deleted. When:

- **`flask make-years 2026`** for the people who wrote something themselves in the last 30 days (`WROTE_WITHIN`; typed or spoken, imports don't count). One after the other in the background queue, each a message of its own (`tasks/year.make_years`), so other background work gets its turn in between. `--look` counts the people, prints for each year its size in tokens and the estimated dollars in advance and on the button, without names, and starts nothing, opens no entry and asks no model. The command can be given again at any time: what is made already is told from the rows, and a run that goes on ends after the person it is at.
- **When they next open Loore** for everybody else, and for those the command has not reached (`on_open` in `GET /api/updates`, which the web and both apps ask at the start; `tasks/year.make_ahead`). An opening looks at most once in 12 hours. Only the page's year (`current_year`): an older one is made at the button only.

Not before 1 January where the person is, because days would be missing. The command passes over whoever is still in the old year; theirs comes when they open Loore.

**The gates** (`why_not`, the same for the command, an opening and a task in the queue) are those of background work: the current terms accepted, an approved account on a plan with profiles (`User.profile_eligible_query`), its AI usage, no deletion under way, `PROFILE_UPDATES_PAUSED` off, no import running or just ended (`import_settling`), under its usage limit, and a key for the person's own model and provider. Whoever hasn't accepted the current terms gets theirs when they have and open Loore. Which entries are read is `may_be_read`'s, as at the button.

**The cost counts toward the person's usage**, as that of the profile Loore builds by itself (`request_type` "year_review"; `request_ref` "year:2026:ahead:<row>" for a making in advance, "year:2026" for the button). It blocks nobody:

- When it cost more than 1 dollar (`spend.AHEAD_RAISES_FROM_USD`), the person's limit is raised once by what it cost, in the period its cost rows lie in. That holds for every kind of limit: the level's, a trial's or a free period's, one set by hand. Nothing is stored for it: the cost rows name the making, and `spend.limit_raised_microdollars` adds them up wherever a limit is compared with what was spent (`_counted_between`). The admin's table shows it below the limit as "+$4.50 once".
- Nobody gets one who has not 1 dollar left in the period. So its first dollar, which counts until there is a second one, can't block them either; a block their own use set meanwhile is looked at again at the end (`unblock_after_making`). Whoever is at their limit gets theirs when it has lifted, at their next opening.

**Not for a handful of sentences**: from 3,000 tokens in the year on, as Loore counts them (`FROM_TOKENS`). Below that nothing is made in advance and What's new says nothing; "Your 2026" stands among the artifacts, and its page has the button.

**When it fails** the person sees nothing of it, and the page offers its button. It is tried again once, 12 hours later or more (`AGAIN_AFTER`), when they open Loore or the command is given again; then no more. When the provider refuses Loore's account as a whole (no credit, a wrong key), nobody loses a try, and the command stops. How a long year fails and goes on is in "A long year".

**Whoever deletes their look back** gets no other one by itself: an empty row in state "deleted" stays, with the year and nothing else. The button makes one whenever they want.

## Another look

A finished look back has no button for a new one, because there is seldom a reason: passages are corrected and taken out on the page. It is offered when there is something new to read: one line at the end of the page, "120 entries from 2026 were added, or opened to AI, after this was made", with "Look back again" (`year_page.added_since`; each making keeps the ids of the entries it could read, `YearReview.read_nodes`). From 10 such entries on, or from 3,000 tokens in two or more (`NEW_ENTRIES`, `NEW_TOKENS`). One made before the year was over gets the line with the first later entry, once the year is over. The versions and their list stay. Whoever wants a wholly new one deletes theirs; the page then has its button.

## What is read

`utils/year_entries.may_be_read` is the one rule, for what a request reads and for what a stored quote rests on: their own entries (typed, spoken, and what came in through Import: posts, notes, Word and PDF documents), with AI usage Chat or Train, not deleted. Not read: Loore's replies, saved references (other people's texts), session prompts, public copies made by Share, tweets a pre-fill brought in after the person said no to them. Inside an entry, quoted lines and quote markers are replaced by `[quoted]`, so nobody else's words can come back as the person's. For somebody who only has tweets, the year is made of those.

**The day of an export is not a day of writing.** An imported file carries the date the file has, and an export gives every file the same one. When `MANY_FILES_A_DAY` (5) or more imported files carry one day, none of them is read, and the page says how many of the year's files that are and why: before the start, and where it says that there is not enough writing. Files, not entries, are counted, so one document of many chapters is one file; files at AI usage None count toward the five and are not in the number shown. What the person typed or said on that day is read.

## How it is made (`tasks/year.py`, `utils/year_making.py`)

1. Up to `DIRECT_TOKENS` (120,000) of entries go to the person's chat model whole, counted as that model's tokenizer counts them (`utils/tokens.TOKENS_PER_UNIT_PRIOR`). For the current Anthropic models that is about 220,000 characters of ordinary entries, 35,000 to 40,000 English words. A longer year is read in windows first, see "A long year"; the steps after it are the same.
2. The chat model writes (`prompts/year_write.txt`).
3. Code looks up every quote word for word in its entry (only the shape of quotation marks, dashes and white space may differ). A quote that is not there takes along what was said about it. A day must come after its wish. The name of what came back must stand in one of its quotes. A question must name entries that exist, two at least. An outcome other than "open" needs an entry that shows it, before and after the second reading. A date or month in what is said must be the date of a quote beside it or stand in its words (English names of months only). What fails takes what was said with it; the wish itself stays.
4. The same model reads the draft once more as a second reader (`prompts/year_check.txt`): would the person say "yes, that's it, and I had not seen it"? Is every statement carried by the quotes beside it? What it does not answer for does not stay. An answer in another shape, or one that answers for less than half of the passages (`MIN_ANSWERED`), is asked for once more; then the making fails and the version before it stays. The same holds when nothing is left after the second reading.
5. The person's corrections are put in place.

The two requests of steps 2 and 4 begin with the same bytes, so the second one reads the entries from the prompt cache. Never another provider, not as a fallback either; without a key for the person's provider the page says so. Always the chat key, never the training key.

**Cost**: two requests to the chat model, the second mostly read from the prompt cache. `DIRECT_TOKENS` is what bounds it, and a test keeps the longest year that is read whole within the bound (`test_the_longest_year_read_whole_stays_within_its_cost`). A longer year costs as much as reading all of it once, see below. It counts toward the person's usage; what is made in advance may raise their limit once, see "Ready in advance". The one real run (Ines, 24,500 tokens) cost 0.31 dollars; `year_making.estimate` gives the estimates that `make-years --look` prints, from the token counts stored with the entries.

## A long year (`utils/year_windows.py`)

A year of more than `DIRECT_TOKENS` is read whole by the person's own chat model, in windows of about 100,000 of its tokens (`WINDOW_TOKENS`), whole entries, all windows about the same size. There is room for 3.5 million tokens (`MAX_TOKENS`); above that the longest imported texts are left out, and the page says so.

1. **The first quarter of the windows**, at the same time. Each answers with notes by topic (`prompts/year_window.txt`): who people and what things are, wishes, what came of them, what changed, what happened, and small facts that stand in an entry about something else. Every note names its entries by number; some have the person's own sentence. The notes don't depend on the form of the look back: a text about the year's topics could be written from them as well as the three parts.
2. **The other windows**, at the same time too, each with the topics and wishes found so far, so that what came of a wish of January is noticed in October.
3. **One short request over the notes**, without the entries (`prompts/year_join.txt`): what belongs together across windows, the main topics, the wishes with what bears on them.
4. **Code chooses** up to `DIRECT_TOKENS` of entries for the writer: those named in step 3, by turns; then those in which a search finds a word of a wish, because a model overlooks a sentence in the middle of an entry about something else; then what was noted and not named, spread over the year. Of a long entry the writer gets the sentences around the ones that were noted. Beside them it reads the notes on the main topics. The writer and the second reader follow as for every year.

**Made in advance**, steps 1 and 2 are one provider batch each, at half the price (table `year_batch_job`, as the profile and the recent context have theirs). Between sending a batch and its answer no worker holds the run: it is in state "batched". `tasks/year.collect_year_batches` looks every minute, books the cost, puts the answers into the row in the same commit and sends the run on. Most batches end within the hour, a batch that has not ended after 25 hours is given up. **Made on the button**, they are ordinary requests, three at a time (`AT_ONCE`); the page says that a long year takes up to half an hour and counts more.

**What happens between sending and answer.** An answer is kept as it came, and every use of it looks at the entries as they are at that moment (`LongYear.found`): a note goes when one of its entries was deleted, set to None or edited since it was read, a quote when it does not stand in its entry word for word. When the year is deleted, the account's AI usage is turned off or its provider changed, the batch is cancelled; what had run is booked.

**When something fails.**
- The model declines a window: it is not asked again, the others go on, and the page says that nothing from that part is here. More than a quarter declined: the making stops.
- A request of a batch fails: it is asked for again with an ordinary request. More than a quarter of a batch: the making stops and counts as a try.
- The provider takes no batch (its queue is full, or it refuses Loore's account), or nothing in it ran for such a reason: the making stops and costs nobody a try.
- A making that stopped leaves what was read in its row for 3 days (`KEEP_WORK`), and the next one goes on with it, in advance or on the button: nothing is read or paid twice. The page says so in place of "Nothing was saved"; closing the message leaves what was read.
- A lost worker or message is found by the same task every minute (`year_page.settle`).

**What it costs**, estimated with Opus 5.5 (4 dollars for a million tokens read, 20 written, half of it in a batch): a year of 500,000 of the model's tokens about 2.30 dollars in advance and 3.50 on the button, 2 million about 6.30 and 11.40, 3 million about 9.00 and 16.60. No long year was made with a real model yet.

## What is kept, and when it is gone

`YearReview`: one row for each making, encrypted, private, at AI usage Chat whatever the entries are set to. Beside the text stand the ids of the quoted entries. While a long year is made, what was read of it (`work`, encrypted) stands in its row; it is emptied when the year is finished, and 3 days after a making that stopped.

- **At every display** (`year_page.shown`) each quote is looked up in its entry. Deleted, set to None, withheld, or edited so that the words are no longer there: the quote is gone, and what was said about it. The page says that something is gone and why. A wish whose own sentence still stands keeps it. The question goes as soon as any entry it rests on was edited at all.
- **Before every request** of the making the entries are looked up again, and so are the row, the account, its AI usage and its provider. A year deleted while it is being made sends and saves nothing more.
- **When a deleted entry's text is wiped**, its quotes leave the stored rows (`forget_deleted`, in the daily cleanup; it finds them by the ids, opens only those rows, and makes up for a day that failed).
- **In the download of the person's own data** (`year_page.iter_export_part`) stand all finished versions of every year, each as its page shows it at that moment: the same check of every quote, their corrections in place of Loore's words, and what they took out only by its name, as under "What you took out". A making that failed or is not finished is left out, and so is a deleted year. It does not depend on the setting. Only the download has it, never `{user_export}`, which goes to a model.
- **"Delete all my content" and the deletion of the account** hide the rows at once and delete them with the others (`user_purge`, `HIDDEN_ROW_TABLES`).
- **In the session** every turn gets the newest finished version of that year as the page shows it at that moment, with what the person corrected and without what they took out, also when the session began from an older version, and the turn's licence hears of the quoted entries before the key is chosen. Loore's first message is the question they pressed on, word for word, if at that moment every entry it rests on is there, unchanged and not at None; else "What do you want in …?". From then on it is a message like any other and stays, also when such an entry is deleted. That is why the question may tell nothing one entry alone could have told: no quote, no name, no event, no illness. The writer is told so, the second reader drops a question that does, and code (`year_making.fit_to_stay`) drops one that rests on a single entry, holds a number other than the next year's, quotation marks, or five words in a row from an entry. On the page the question goes as soon as an entry it rests on changes. What Loore says later in the session is an ordinary reply and stays until the person deletes it.

## Numbers somebody chose

In `year_entries.py`: a year begins before July and has entries in at least 4 months; at least 5 entries; quotes of 8 to 600 characters; 20,000 tokens of one entry; 5 imported files of one day. In `year_making.py`: 120,000 tokens of the chat model read in one request, 3.5 million in all; an answer for at least half of the passages; two sentences on each side of a found word, at most 16 search words for a topic; at most 7 wishes and 3 finds, 3 entries of different months for what came back. For the estimate: 5,000 tokens of notes from a window and 60 % of them read by the joining request (guesses). In `year_windows.py`: windows of 100,000 tokens, the first quarter of them before the others, 3 ordinary requests at a time; at most 10 topics and 60 notes from a window; 40 wishes told to the later windows, the first ten from the start of the year and the rest spread over it; at most 8 topics of 25 entries, 12 wishes and 8 pairs from the joining request; of an entry above 1,500 tokens only what stands around the noted sentences; two thirds of the room left after the named entries for what the search finds; a quarter of the requests of a batch may fail, and a quarter of the windows be declined; 3 days for what a failed making read. In `tasks/year.py`: a making that finds another one's lock asks again every 20 seconds, for at most two hours. In `year_page.py`: a request waits at most 5 seconds for another change of the same person's years, prepares its own again for at most 10 seconds and a finished making for at most 5 minutes; a making that still waits after 10 minutes is sent again, at most once in 10 minutes. Another look from 10 new entries on, or 3,000 tokens in two. In `year_ahead.py`: written within 30 days for the command, at least 3,000 tokens in the year, a second try after 12 hours and no third, an opening that looks at most once in 12 hours. In `spend.py`: a limit raised from more than 1 dollar on.

## What the phone apps need

Not built. An app without the page leads a link to `/year/2026` to its own Home, so the section in What's new is only given to a browser (`needs_met`, by `client_platform.request_client`); it stays unread and is shown at the person's next visit on the web. An app that has the page has to say so with its request, and `needs_met` has to hear it.

Both apps read the same routes:

- `GET /api/artifacts/`: `years`, newest first (no key while the setting is off), one entry "Your <year>" each.
- `GET /api/year` gives the year, `GET /api/year/<year>[?version=]` the page, `POST /api/year/<year>/start` (409 with a sentence while another year is being made), `DELETE /api/year/<year>`, `DELETE /api/year/<year>/failed` (closes the message of a failed making), `PUT /api/year/reviews/<id>/passages/<passage>` with `{own}` or `{out}`, `POST /api/year/reviews/<id>/session {mode}`.
- Screens: the entry in the row of artifacts, the page (one column as on the web at phone width; a day opens the entry's thread), correcting a passage, the question. `session.open.text` and `.voice` are web paths; the node ids in them open the app's own Text and Voice.
- The picture: drawn on the device, handed to the system's share sheet. Nothing is sent to Loore.
- While a year is being made: ask again every 4 seconds while the page is open (every minute while its run is in state "batched"), and once when the app comes to the front. No notification when it is done.
- While a field is open in which the person corrects a passage, keep the version on the screen and save to its id.
- Ask for the page again whenever the app comes to the front, so that a quote whose entry was closed elsewhere is not left standing. Do not keep the page on the device.
- Every button is off until its answer is there. 503 `year_busy` comes with a sentence to show.
- No price anywhere; "counts toward your usage" is all that is said.
