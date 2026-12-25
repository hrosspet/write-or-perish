# Errands (A.240)

Status: built, off by default (`ERRANDS_V1`), in review.

An errand is one piece of work Loore does for a person that belongs to one of their intentions: a question that has to be looked up, a letter that has to be drafted. Somebody goes out with a note in the hand and comes back with something. Whoever goes knows only the note.

## What the person meets

1. **The offer.** Under a reply stands one sentence, "I could find out ...", with "Write the note" and "Not now". At most one in a session, and only when something the person wants is waiting for something that public pages can answer (`prompts/errand_offer.txt`). They can also ask in their own words. In Voice a spoken yes writes the note; it never sends it.
2. **The questions,** none, one or two. An empty answer is allowed.
3. **The note,** on its own page `/errands/<id>`. The sheet holds the whole text that goes out; it is changed freely and saved by itself. Beside it: what Loore left out, which no other user sees. Below it: what stays theirs (a line they can strike), "Send it", and one sentence that says where the text goes.
4. **On its way.** The page says in plain words what is being looked for, with every search and every page, and has "Stop". Several searches and pages opened at once stand under the one sentence said before them. Nothing calls the person back: no push, no email, no number of open errands.
5. **Back.** It is back when Loore's own words on it are there too, not before. One line under "While you were away", without a word of what it was about; it disappears once the result has been looked at. In the session stand two entries of Loore's: what came back (the answer; how sure it is; details, if the note asked for steps or a comparison; what it rests on, each claim with its page, the sentence in it and whether Loore found it there; what wasn't found; a draft), and below it what this means for the person. **The answer is never shown without these words:** on the web and the iPhone they stand directly under it, in the session and on the errand's page, and the long parts of the result are folded below them. If they can't come (AI switched off meanwhile, the month's usage reached, an error), one sentence stands in their place: "Loore hasn't compared this with your entries."
6. **The judgement.** Under both entries and on the errand's page: "That's what I needed", or "Send it again with what is missing" (their own town, a sentence from a paper they have): it goes into a new note, read before it is sent like the first.

The phones have all of this too (see "iPhone" and "Android").

## Two halves

| | knows the person | has the web |
|---|---|---|
| writes the questions and the note (`errand_note.txt`) | yes, like any reply | no |
| the one who goes (`errand_go.txt`, `errand_write.txt`, `errand_reread.txt`) | no: the approved text and its prompt, nothing else | yes |
| Loore's own words at the end (`errand_meaning.txt`) | yes | no tools at all |

The request for the note is also told the time zone the person's browser reported, when it names a place, so that Loore needn't ask for the country. If the country matters it stands in the note, where the person can change it; the one who goes is never told the time zone, and gets the date in UTC.

The approved text passes from the first to the second only when the person presses "Send it" (`errands.send` stores what stood on the sheet at that moment; the request is built from it). The requests that have the web hold nothing else of the person's.

In the third request the pages' text and the person's writing meet. It has no tools, and its answer is stored as words only: whatever could become a link, a picture or an address is left out (`errand_text.loores_words`). The note and the result stand in it between lines with a word made for this one request, so that nothing in a page's text can end them. When the session's replies had tools, the request begins like a reply, with the tools withdrawn by a system message, so that the provider's cache of the session is used (measured: everything the reply had written was read).

What a person's own prompt quotes (`{quote:ID}`, `{quote_ext:ID}`) stands in the first and the third request as in a reply, by the same rules. An archive it asks for (`{user_export}`) does not: a reply cuts that to the room it has, and these requests say in its place that it isn't there.

The same provider and model as the session do all of it; there is no other to fall back on. The requests of the one who goes carry the text, the prompt and, on OpenAI, `safety_identifier` (the keyed hash that every request carries).

## The second reading

The model reads its own answer once more against the pages before it comes back (`errand_reread.txt`, `ERRAND_READ_AGAIN`): first paragraphs that mislead although every sentence below them is right were the most common fault in tests, and this catches most of them. It answers with changes only; the code puts them in (`errand_text.merged`) and looks new sentences up like the others.

- With Anthropic the conversation goes on, the pages still in it, with at most two searches and two pages more. With OpenAI, whose pages can't be handed back, it is a request of its own: the note, the answer, and the quoted pages as Loore opens them, of a long one what stands around the quoted sentences (at most 90,000 characters together), marked like the third request.
- It only sees what the one who goes may see, and passes the same questions before it is sent.
- Its cost is kept free from the beginning, by the model's prices and the size of the conversation: rather the search ends earlier.
- Whatever goes wrong in it, the first answer comes, with one sentence that says so (`errand_text.ONCE`). "Stop" during it brings the first answer as well.
- What it changed stands in the person's download, not on the page.

## PDFs

With Anthropic the one who goes has a tool of Loore's own, `read_pdf` (`errand_pdf.py`): the provider's opener sends every page of a PDF as text and as a picture, whatever limit it is given. Loore loads the PDF as it loads a quoted page (public addresses only, limits of size and time), and gives its text, a long one in parts. It opens addresses that stand in the approved note, in the search results or on an opened page, and no others. A PDF is a page in the trail and in the count when it is opened. A scanned one has no text; the model is told so.

With each part the model is told which parts of the PDF it hasn't read, the second reading is told which PDFs were read only in part (then "sure" says it, if the answer rests on one), and the trail names the part behind the address.

## What every app shows as it comes

Two things in `GET /api/errands/<id>` are ready sentences or names, shown as plain text and never put together by an app:

- `result.remarks`: a list of sentences, mostly empty, that stand directly under the answer and above Loore's own words, each as a paragraph of its own, in this order: the search was ended early (and why), the answer was read only once (and why), quoted sentences weren't found on their pages. The session's entry has the same ones in the same place.
- `trail[].host`: the page's host, and for a part of a long PDF the part behind it ("law.example, part 1 of 3").

In the window "While you were away" the notice of an errand's end (type `errand`) has the same three buttons as every notice, but "Take a look" is the coloured one, in the last place, and "Got it" is plain. Every other notice keeps "Got it" as its main button.

On the page "On its way", "Stop" stands directly under the first sentence, above the trail, so that it doesn't move while the trail grows. In the last two steps (`checking`, `meaning`) there is nothing left to stop: the button is gone and its room stays empty.

## iPhone

Everything above can be done in the app, with the web's words, states and order (`ios/Loore/Features/Errands/`, `Core/Models/Errands.swift`). What a phone needed beyond that:

- **The sheet** is as tall as its text and doesn't scroll inside itself: whoever reads down to "Send it" has passed every line that goes out.
- **"Send it" sends what stood on the sheet when it was pressed.** The text is in the request itself. A change that wasn't saved goes too, and what the keyboard corrects while it closes doesn't. While the answer is awaited the sheet can't be changed; when the press didn't work, the text stays.
- **A save that failed** is tried again every five seconds, and once more when the page is left or the app goes to the background. Until then the page says "Your changes are not saved yet.", and the words are kept in memory: they stand there again when the page is opened again. They are gone when iOS or the person closes the app.
- **What the person did last wins.** What stands on the sheet, what the phone kept and what the server has are compared after the same cleaning as the server's (`ErrandText.seen`), and after a save or a "Send it" whose answer was lost, both texts count as possibly there. So a change that was taken back stays away, and a space at the end of a line is no other text.
- **Unsaved words never go without a sentence.** When the note went out, was changed in another place or was deleted while words here were not saved, the page says so and shows those words, to be read and copied until it is left. A note changed in another place stands on the sheet as it is there: nobody can say which change was the later one. The same errand open in two tabs: only the page that is up saves.
- **Voice:** under the player stands the offer of the last reply. After a spoken yes the way to the note stands there ("Open the errand"); nothing is sent from there.
- **On its way** is read every three seconds while the page is open, and at once when the app comes back.
- **Off for the person:** every request is answered with 404. A reply without an offer in its record is plain text, the address says "This errand is not there", and Home has no line. An offer made before errands were switched off keeps its buttons, as on the web: its record is still there, and the press says that it didn't work.
- The page's delete question is the app's own dialog.

Tests: `ios/LooreTests/ErrandTests.swift`; `ios/LooreUITests/ErrandUITests.swift` walks the whole errand against a server whose providers are played (not in CI).

## The rules in the code

- **A result that is there always comes back.** It is paid for: whatever happens after it (a page that can't be opened, a long break, the month's usage, AI switched off), it goes into the session, and what wasn't done is said. Only the person's own deletion ends it. If the session was closed to AI meanwhile, so are the entries that come.
- **Every step asks again** whether the errand may go on: the person's access, their AI usage, the entry's AI usage, the spend cap, the entry not deleted, the state still "away" (`errands.refusal`, `_may_go_on`). While a stream runs the state is asked for about every two seconds; "Stop" ends the stream.
- **A quoted sentence is looked up by code** in the page it names (`errand_quotes.py`): there, not there, or the page couldn't be opened. Spaces, line breaks and the hyphens at them are no difference; the sentence has to begin and end where words do ("5 days" doesn't stand in "15 days"). A quote may be two sentences; one of more than 800 characters ends behind a word with "[...]", and what is left of it is looked up. A page that was too long to read whole never counts as "not there". A page that turns Loore away and not the provider's opener: the sentence is looked up in the text the model was given, and the entry says that. Nothing is dropped because it wasn't found; it is said, and how many weren't stands directly under the answer.
- **Addresses** are checked as a whole (`errand_text.address`); every other word of a result is escaped, also a line that would open a card for sharing.
- **Text from the web is never for training.** The entries carry the mark `web` (`privacy.WEB_INPUT`), are Chat at most, and keep the thread on the chat key.
- **It counts as somebody else's text:** below such an entry every write to memory, todo and other documents waits for the person's approval (`foreign_text.ERRAND`). In the profile's and the recent writing's sources one line stands in place of the result; Loore's own words are there.
- **It is the person's:** encrypted, in their download ("Errands", with what was left out), gone with the entry under which it was agreed, with their data and with the account. A running errand is stopped before anything is deleted.
- **It fails plainly.** Every end has a sentence (`errands.FAILURES`). What was found before a limit or a break is written up, and the entry says why the search ended.

## Who meets what

| Person | |
|---|---|
| Errands off for them | no offer, every route 404. An old offer is plain text: the server leaves its entry out of the reply's record, so no app has buttons for it. What came back stays readable in the session, and the notice "Your errand is back" still leads there; the one of an errand that ended without a result has no link, its page isn't there |
| AI usage None on the account or the entry | no offer; a note that exists is refused with the reason |
| Where a note would be written from other people's words in a shared thread (Circles): in the thread, in their own branch below somebody's reply (`circles.among_others`), or in a session that quotes such a reply (`errand_private._context`) | no offer; if they ask, Loore says that it needs a session of their own without those words. Public entries of others may be quoted. Known and accepted: the person's memory, intentions and to-do list can hold Loore's own paraphrase of something from a shared thread, and an errand's note is written with them in view, as every reply is |
| No access (lapsed, waiting list) | the same, with the reason |
| No chosen model | the session's model, else their default, like a reply |
| Spend cap reached | the errand ends there, with the reason; what it looked at stays on its page |
| The review account | it has no AI, so nothing is written and nothing goes out |
| Deletes the entry while it is away | it is stopped, and nothing is said about it |

## Limits

All in `backend/config.py`, with their reasons there.

| Setting | Default | |
|---|---|---|
| `ERRAND_MAX_SEARCHES`, `ERRAND_MAX_PAGES` | 15, 12 | told to the one who goes and held by the provider's own parameter; with Anthropic by the code too. An address that doesn't open counts. OpenAI only knows the sum of both |
| `ERRAND_PAGE_TOKENS` | 12000 | how much of one page is read; Anthropic only |
| `ERRAND_MAX_REQUESTS` | 4 | requests that search (Anthropic pauses after about ten steps) |
| `ERRAND_MAX_MINUTES` | 25 | from the first request; writing up comes on top |
| `ERRAND_MAX_USD` | see config | the ceiling for one errand, search fees and the second reading included |
| `ERRAND_READ_AGAIN` | true | the second reading |
| `ERRANDS_AT_ONCE` | 1 | for everybody together; the next one goes as soon as the place is free |

**How the ceiling is held.**
- Anthropic: before every request the next one is estimated (the conversation read from the cache, the steps still allowed at the length they had so far, a quarter more), and the second reading with it. If that doesn't fit, it writes up what it has. One request with unusually long pages can still go past the ceiling.
- OpenAI does all searches of an errand in one request and bills the conversation once, so the ceiling is translated into a number of calls (`_allowed`).
- A request that breaks is made once more. With Anthropic it goes on from what was found; with OpenAI it begins again.

After "Stop" nothing more is paid than what has already run.

## The cost rows

Every request has its row in `api_cost_log` before it goes out. While it runs, the row holds an estimate in `running_microdollars` (raised with every search and page) and a cost of 0: it counts for the errand's own ceiling, and nobody is refused anything because of an estimate. When the request ends, the provider's numbers go in, the date is set to that moment and the estimate is cleared. A request that was cut off after the provider had begun is booked by its steps; one that never began costs nothing. The row of a worker that was killed is settled at its estimate after 70 minutes, longer than any request runs (`errands.count_lost`, while errands are switched on).

## Turning it on

`ERRANDS_V1=true` for admins and `ERRANDS_USER_IDS`; `ERRANDS_FOR_ALL=true` for everybody. Needs the beat task `poll-errands` (every minute: errands nobody has worked on for 90 seconds are sent again, after twelve hours they end). Errands run in the background queue, the note in the interactive one.

Still to be done first:

- Before anybody gets it: the privacy page says what an errand sends to whom, and that Loore's server opens the quoted pages. The proposed text stands in the description of pull request 996; it goes live together with the setting.
- Before other people get it: somebody who didn't build it tests from outside that the two halves stay apart.

## The code

`backend/utils/errands.py` (what a person can do in which state, what the page is told), `backend/tasks/errands.py` (one step a task), `backend/utils/web_requests.py` (the two providers' requests and streams), `errand_private.py`, `errand_text.py`, `errand_quotes.py`, `errand_pdf.py`, `errand_reread.py`, `backend/routes/errands.py`, `backend/prompts/errand_*.txt`; `frontend/src/pages/ErrandPage.js`, `components/ErrandOffer.js`, `components/ErrandJudgement.js`, `errand.css`. Tests: `backend/tests/test_errand_*.py` with `fake_web_provider.py`, which plays both providers' streams; `ErrandPage.test.js`, `NodeDetail.errand.test.js`, `VoicePage.errand.test.js`.

## Android

Everything a person can do with an errand on the web, in the same words and the same order. `core/.../feature/Errands.kt` holds the rules and the words, `ErrandModel.kt` the page, the offers, what stands under the answer and the judgement; `app/.../feature/errand/` draws them. What differs from the web:

- **What is sent is what stands on the sheet.** "Send it" posts the sheet's own text, so a change that was not saved goes with it, and a save that failed can't let an older text out. While it is being sent nothing can be written on the sheet, and an answer to an earlier save that comes afterwards is dropped. If the answer to the sending is lost, the page asks the server how the errand stands; it never sends a second time by itself.
- A change that couldn't be saved ("Your changes are not saved yet.") is tried again every three seconds while the page is open, and when the person comes back to it. Leaving the page or the app saves at once. The unsaved text stays on the sheet as long as the app runs.
- What the person did last wins, on the sheet, in what is kept and in what goes out. The page waits for a save under way before it asks the server, and drops an answer to a question asked before a save ended. What was typed and taken back is saved like any other change. The server leaves out spaces at the ends of lines; the sheet stays as it was written.
- If the note is out and words were written on the sheet after that (another device sent it, or the answer to "Send it" was lost), the page says: "The note had already gone out. What you wrote after that isn't in it."
- The page asks for news every three seconds, only while it is on the screen and the app is open. No push, no notification, nothing in the background: whoever comes back sees how it stands then.
- The narrow order of the web: the sheet, what Loore left out, what stays theirs, "Send it" and where the text goes. Whether the last change is saved stands directly under the sheet.
- "Delete" is asked in a dialog, as everywhere in the app. A page that couldn't be read says so and has "Try again".
- The errand opens over the page it was opened from, and "Back to the session" leads there: to the thread, or to Voice while the reply still stands there. Otherwise the thread opens. In Voice the offer stands under the player; "Write the note" doesn't leave the conversation, the note is a link there.
- The app has no list "Actions taken", so under a reply that heard a yes stands that list's row on its own: "Note for the errand, open it", or "Note for the errand not written".
- Pages in the trail and in the findings open like every other link in the app.

Tests: `ErrandsTest` (rules, states, what is sent, lost connections, 404), `ErrandScreensTest` (each state, the order of the parts, the offer in a thread and in Voice).

## Left out on purpose

Sending, signing in, buying, booking; files and calendars; errands that repeat or begin without a yes; a list of all errands; a message to the phone.
