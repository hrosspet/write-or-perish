# Your year

Loore looks back at a calendar year with a person, in their own words. Setting `YEAR_V1`, off by default: every route answers 404, no key in the user payload, nothing on Home or in the menu. Roadmap number A.232.

## What the person meets

1. **Home**, between 26 December and 15 January (their time zone): one line, "Look back on 2026", for somebody who has a year to look back on. A small cross closes it for good; an Undo stands in its place until they leave Home. The menu keeps "Your year".
2. **The page** `/year/2026`. Before anything is made it says what Loore reads and what it does not, which model does it, that it counts toward their usage. It starts when they press "Look back on 2026", takes a few minutes, and goes on when they leave.
3. **Three parts.**
   - *What you wanted*: their own sentence with its day, what came of it (it happened, it became something else, you let it go, still open), and the entries that show it.
   - *What you may not have noticed*: at most three pairs, a wish and a day on which something of it was already true, next to each other. Often there is none; then the part is not there.
   - *What kept coming back*: one question, person or thing from at least three entries of different months.
4. **One question**, which they answer by voice or in text. That opens an ordinary session about what they want in the next year. What they want goes into their Intentions only after they say yes, in their words.
5. **One sentence as a picture**, only if they want it: chosen by them, drawn in the browser, saved or shared by them.

Every passage has "That's not how it was": they write how it was, or take it out. Their version stands in place of Loore's words, stays when the year is made again, and what they took out stays out. Everything can be deleted for good.

Somebody whose writing begins in July or later has no year: the page says since when they have been writing and offers the time since then. With fewer than five entries it offers nothing.

## What is read

`utils/year_entries.may_be_read` is the one rule, for what a request reads and for what a stored quote rests on: their own entries (typed, spoken, imported), with AI usage Chat or Train, not deleted. Not read: Loore's replies, saved references, session prompts, public copies made by Share, uploaded PDF and Word documents, tweets a pre-fill brought in after the person said no to them. Inside an entry, quoted lines and quote markers are replaced by `[quoted]`, so nobody else's words can come back as the person's. For somebody who only has tweets, the year is made of those.

## How it is made (`tasks/year.py`, `utils/year_making.py`)

1. Up to `DIRECT_TOKENS` (60,000) of entries go to the person's chat model whole. A longer year is first read twice in windows by the small model of the same provider (`PROFILE_VERSION_MODEL_*`): for the wishes and the words by which their place, people and thing are found again, then, with that list, for the entries that bear on them. The small model overlooks a sentence in the middle of an entry about something else (tried on the invented year: it did not name the day that matters in six runs of six), so code also searches the whole year for those words and gives the chat model the sentences around each match. In the invented year that brought the day in when 60 % of the year's text fits, and in one of two runs at 40 %. The longer the year is above 60,000 tokens, the more likely a find is missed; nothing wrong is said because of it.
2. The chat model writes (`prompts/year_write.txt`).
3. Code looks up every quote word for word in its entry (only the shape of quotation marks, dashes and white space may differ). A quote that is not there takes along what was said about it. A day must come after its wish. The name of what came back must stand in one of its quotes. A question must name entries that exist, two at least.
4. The same model reads the draft once more as a second reader (`prompts/year_check.txt`): would the person say "yes, that's it, and I had not seen it"? Is every statement carried by the quotes beside it? What it does not answer for does not stay.
5. The person's corrections are put in place.

The two requests of steps 2 and 4 begin with the same bytes, so the second one reads the entries from the prompt cache. Never another provider, not as a fallback either; without a key for the person's provider the page says so. Always the chat key, never the training key.

**Cost**: two requests to the chat model, the second mostly read from the prompt cache; for a longer year also two small ones for every 25,000 tokens. The numbers below keep an ordinary year well under a dollar; the estimate is in the pull request. It counts toward the usage limit (`request_type` "year_review").

## What is kept, and when it is gone

`YearReview`: one row for each making, encrypted, private, at AI usage Chat whatever the entries are set to. Beside the text stand the ids of the quoted entries.

- **At every display** (`year_page.shown`) each quote is looked up in its entry. Deleted, set to None, withheld, or edited so that the words are no longer there: the quote is gone, and what was said about it. The page says that something is gone and why. A wish whose own sentence still stands keeps it. The question goes as soon as any entry it rests on was edited at all.
- **Before every request** of the making the entries are looked up again, and so are the row, the account, its AI usage and its provider. A year deleted while it is being made sends and saves nothing more.
- **When a deleted entry's text is wiped**, its quotes leave the stored rows (`forget_deleted`, in the daily cleanup; it finds them by the ids, opens only those rows, and makes up for a day that failed).
- **In the session** every turn gets the year as the page shows it at that moment, and the turn's licence hears of the quoted entries before the key is chosen. Loore's first message is the question they pressed on, word for word, if at that moment every entry it rests on is there, unchanged and not at None; else "What do you want in …?". From then on it is a message like any other and stays, also when such an entry is deleted. That is why the question may tell nothing one entry alone could have told: no quote, no name, no event, no illness. The writer is told so, the second reader drops a question that does, and code (`year_making.fit_to_stay`) drops one that rests on a single entry, holds a number other than the next year's, quotation marks, or five words in a row from an entry. On the page the question goes as soon as an entry it rests on changes. What Loore says later in the session is an ordinary reply and stays until the person deletes it.

## Numbers somebody chose

In `year_entries.py`: a year begins before July and has entries in at least 4 months; at least 5 entries; quotes of 8 to 600 characters; 20,000 tokens of one entry. In `year_making.py`: 60,000 tokens read directly, windows of 25,000, 1.5 million in all, of a longer year a quarter of the room for what the small model picked and two sentences on each side of a found word, at most 7 wishes and 3 finds, 3 entries of different months for what came back. Home's line: 26 December to 15 January.

## What the phone apps need

Not built. Both apps read the same routes:

- `GET /api/dashboard`: `year_v1_enabled`, `year_line` (`{year, made}` or null). `PUT /api/year/line {closed}`.
- `GET /api/year` gives the year, `GET /api/year/<year>[?version=]` the page, `POST /api/year/<year>/start`, `DELETE /api/year/<year>`, `PUT /api/year/reviews/<id>/passages/<passage>` with `{own}` or `{out}`, `POST /api/year/reviews/<id>/session {mode}`.
- Screens: Home's line, an entry in the menu, the page (one column as on the web at phone width; a day opens the entry's thread), correcting a passage, the question. `session.open.text` and `.voice` are web paths; the node ids in them open the app's own Text and Voice.
- The picture: drawn on the device, handed to the system's share sheet. Nothing is sent to Loore.
- While a year is being made: ask again every 4 seconds while the page is open, and once when the app comes to the front. No notification when it is done.
- Ask for the page again whenever the app comes to the front, so that a quote whose entry was closed elsewhere is not left standing. Do not keep the page on the device.
- No price anywhere; "counts toward your usage" is all that is said.
