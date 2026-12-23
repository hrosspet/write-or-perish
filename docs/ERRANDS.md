# Errands (A.240)

Status: built, off by default (`ERRANDS_V1`), in review.

An errand is one piece of work Loore does for a person that belongs to one of their intentions: a question that has to be looked up, a letter that has to be drafted. Somebody goes out with a note in the hand and comes back with something. Whoever goes knows only the note.

## What the person meets

1. **The offer.** Under a reply stands one sentence, "I could find out ...", with "Write the note" and "Not now". At most one in a session, and only when something the person wants is waiting for something that public pages can answer (`prompts/errand_offer.txt`). They can also ask in their own words. In Voice a spoken yes writes the note; it never sends it.
2. **The questions,** none, one or two. An empty answer is allowed.
3. **The note,** on its own page `/errands/<id>`. The sheet holds the whole text that goes out; it is changed freely and saved by itself. Beside it: what Loore left out, for the person's eyes only. Below it: what stays theirs (a line they can strike), "Send it", and one sentence that says where the text goes.
4. **On its way.** The page says in plain words what is being looked for, with every search and every page, and has "Stop". Nothing calls the person back: no push, no email, no number of open errands.
5. **Back.** One line under "While you were away", without a word of what it was about; it disappears once the result has been looked at. In the session stand two entries of Loore's: what came back (the answer; how sure it is; details, if the note asked for steps or a comparison; what it rests on, each claim with its page, the sentence in it and whether Loore found it there; what wasn't found; a draft), and below it Loore's own words on what this means for the person.
6. **The judgement.** Under both entries and on the errand's page: "That's what I needed", or "Send it again with what is missing" (their own town, a sentence from a paper they have): it goes into a new note, read before it is sent like the first.

The phones show the offer's sentence and the two entries as text. The note is written and sent on the web.

## Two halves

| | knows the person | has the web |
|---|---|---|
| writes the questions and the note (`errand_note.txt`) | yes, like any reply | no |
| the one who goes (`errand_go.txt`, `errand_write.txt`) | no: the approved text and its prompt, nothing else | yes |
| Loore's own words at the end (`errand_meaning.txt`) | yes | no tools at all |

The request for the note is also told the time zone the person's browser reported, when it names a place, so that Loore needn't ask for the country. If the country matters it stands in the note, where the person can change it; the one who goes is never told the time zone, and gets the date in UTC.

The approved text passes from the first to the second only when the person presses "Send it" (`errands.send` stores what stood on the sheet at that moment; the request is built from it). So neither a search word nor a page that gives orders can carry their writing out. In the third request the pages' text and the person's writing meet: it has no tools, and its answer is stored as words only; whatever could become a link, a picture or an address is left out (`errand_text.loores_words`).

The same provider and model as the session do all three. The requests of the one who goes carry the text, the prompt and, on OpenAI, `safety_identifier` (the keyed hash that every request carries).

## The rules in the code

- **Every step asks again** whether the errand may go on: the person's access, their AI usage, the entry's AI usage, the spend cap, the entry not deleted, the state still "away" (`errands.refusal`, `_may_go_on`). While a stream runs the state is asked for about every two seconds; "Stop" ends the stream.
- **A quoted sentence is looked up by code** in the page it names (`errand_quotes.py`): there, not there, or the page couldn't be opened. Spaces, line breaks and the hyphens at them are no difference; the sentence has to begin and end where words do ("5 days" doesn't stand in "15 days"). A page that was too long to read whole never counts as "not there". Nothing is dropped because it wasn't found; it is said.
- **Addresses** are checked as a whole (`errand_text.address`); every other word of a result is escaped.
- **Text from the web is never for training.** The entries carry the mark `web` (`privacy.WEB_INPUT`), are Chat at most, and keep the thread on the chat key.
- **It counts as somebody else's text:** below such an entry every write to memory, todo and other documents waits for the person's approval (`foreign_text.ERRAND`). In the profile's and the recent writing's sources one line stands in place of the result; Loore's own words are there.
- **It is the person's:** encrypted, in their download ("Errands", with what was left out), gone with the entry under which it was agreed, with their data and with the account. A running errand is stopped before anything is deleted.
- **It fails plainly.** Every end has a sentence (`errands.FAILURES`). What was found before a limit or a break is written up, and the entry says why the search ended.

## Who meets what

| Person | |
|---|---|
| Errands off for them | no offer, every route 404, an old offer is plain text |
| AI usage None on the account or the entry | no offer; a note that exists is refused with the reason |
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
| `ERRAND_MAX_USD` | see config | the ceiling for one errand, search fees included |
| `ERRANDS_AT_ONCE` | 1 | for everybody together; the next one goes as soon as the place is free |

**How far the ceiling can be passed.**
- Anthropic: it is asked before every request, against what was spent plus what the last request cost. One request (about ten steps) and the writing up can go past it.
- OpenAI does all searches of an errand in one request, so the ceiling is translated into a number of calls (`_allowed`): 6,000 tokens a call are assumed, written into the cache once and read again at every later call. Longer pages and the model's own output are not in it, and if the provider didn't read its earlier steps from its cache, the request would cost several times the ceiling. The first real errand's cost row shows which it is; look at it before opening errands to people on OpenAI models.
- A request that breaks is made once more. With Anthropic it goes on from what was found; with OpenAI it begins again.

After "Stop" nothing more is paid than what has already run.

## Turning it on

`ERRANDS_V1=true` for admins and `ERRANDS_USER_IDS`; `ERRANDS_FOR_ALL=true` for everybody. Needs the beat task `poll-errands` (every minute: errands nobody has worked on for 90 seconds are sent again, after twelve hours they end). Errands run in the background queue, the note in the interactive one.

## The code

`backend/utils/errands.py` (what a person can do in which state, what the page is told), `backend/tasks/errands.py` (one step a task), `backend/utils/web_requests.py` (the two providers' requests and streams), `errand_private.py`, `errand_text.py`, `errand_quotes.py`, `backend/routes/errands.py`, `backend/prompts/errand_*.txt`; `frontend/src/pages/ErrandPage.js`, `components/ErrandOffer.js`, `components/ErrandJudgement.js`, `errand.css`. Tests: `backend/tests/test_errand_*.py` with `fake_web_provider.py`, which plays both providers' streams; `ErrandPage.test.js`, `NodeDetail.errand.test.js`, `VoicePage.errand.test.js`.

## Left out on purpose

Sending, signing in, buying, booking; files and calendars; errands that repeat or begin without a yes; a list of all errands; a message to the phone.
