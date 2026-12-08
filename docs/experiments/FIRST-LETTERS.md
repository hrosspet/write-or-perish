# First letters

An experiment, dark behind `COHORT_V1` (off by default). The founder writes a letter to one person and sends them its link himself, on X. The letter's page needs no sign-in. The person it is for signs in with X, reads the whole letter, and then reflects in private (by voice or in text, starting from one question prepared for them) or declines. Anyone else who signs in from the link waits on the waiting list for the Beta, and the founder is told.

This is the individual part of the first cohort experiment, built on `feat/first-letters` from `main`. The group variant stays on the unmerged branch `experiment/first-cohort` (on top of Circles); this one has none of it, without the group: no interview, no report, no call, no admission, no group page, nothing of Circles. The names `Cohort`, `CohortInvitation` and `COHORT_V1` are kept from there. Here a cohort is a batch of invitations with one letter template and one free period.

## What the person sees

1. **The letter at `/invitation/<code>`**, outside the app's frame (no navigation bar), the same for everyone signed out. Three parts: the opening, the part written for the person, and the private part. The private part never reaches the page before the invited account accepts the invitation: in its place lies a blurred stand-in, the same for every invitation (it tells nothing of the length), under a panel that says the rest is private for the person, with "Sign in with X to read the rest". The first time a part is opened on a device it is written out word by word; opened again, it is there in full (reduced motion: at once). A list of quotes after a line that ends with a colon is a row of testimonial cards. A link in the letter shows a small card on hover or keyboard focus (who wrote the post, its words, its date), and a "note" (a link to `#note-<name>`) is words with a card that lead nowhere. The cards come from the server, for this letter only (below).
2. **Sign in with X** from the letter comes back to the letter at the place the reader left. The invited X account (matched by its X id, else its handle) accepts the invitation after the terms, and the private part is written out in place. Then three cards: "Reflect by voice", "Reflect in text" and "Not for me". The reflection is a private thread of the person's own, under a prompt of its own without tools, whose first message welcomes them, says the conversation is private and asks the prepared question word for word (or, without one, what brought them into this moment and what they hope for from Loore). The thread and its first message, with its audio, are already in their account (made when the invitation was made, below, "The first reflection"), so the card opens it at once: Voice plays the first message, Text shows it. Begun, the cards continue it; when its last reply failed, they ask for it again. "Not for me" declines at once; only the invited account can press it, and it removes the thread made ahead when it holds nothing of theirs.
3. **Someone else** who signs in from the link is put on the waiting list at once (held, as the gate's daily hold holds), the founder gets one email (their X handle, which invitation, whether they are in the Community Archive, whether a profile exists for them; nothing they wrote), and they are sent to `/beta-thank-you`, where a dialog says whom the invitation is for. An account let in already reads the letter with the cover and a line saying whom it is for.
4. **The free period.** An account bound to a live invitation is let in without a card until the cohort's Free until (UTC), with the trial's model-cost ceiling counted from its acceptance; an account with its own subscription keeps it. The ceiling's sentence names the founder to write to, never a payment.
5. **Afterwards.** The navigation bar has no link to the letter (Peter, 2026-12-07): the way back to it is the link in the message that invited the person. After the first reflection, a banner asks once whether the person has seen the private profile Loore prepared from their public tweets (only when one exists).

The founder never reads the reflection. His routes answer states, times and his own letters.

## Admin → Cohorts (the founder)

The tab shows while `COHORT_V1` is on. A cohort has a name (for the founder only), the name letters are signed with, the **letter template** (the opening of every new invitation), and Free until (a new cohort starts at today plus the trial's days). Adding an invitation takes an X handle (approved through the admin whitelist's own function, so the person's X sign-in finds an approved account), the letter's four parts: the opening (left empty, it is the template with every `[handle]` replaced by the handle as typed, without the `@`), the part for the person, the private part with the closing, and the question for the reflection; and the reflection's first message, written by hand or with "Draft it" (below, "The first reflection"). Each invitation keeps its own copy of every part, encrypted like entries; "Edit letter" changes any of them, the first message too, until the invitation is accepted (changing "@handle" to a name, small edits). Until then each row also says whether the first message is ready in the person's account and whether its audio is ready, being made or missing, with "Make the audio again" when it is missing. A later change to the template changes no letter made already. "Preview the letter page" shows it signed out and signed in, with Play. Each row shows the state and times, a line on how the letter was read, Copy link, Close (the link stops, the free period ends), Timeline (the reading record, below) and Reopen (undoes a "Not for me": given before anyone accepted, the link shows the letter again; given by the account that had accepted it, that account has it again as it was, its free period too). The founder opening his own link does not mark it opened. The exception is an invitation the founder makes for his own X account, to go through a letter as the person it is for: on that one he is the invited person and nothing else (he accepts it, his openings are recorded, the page shows him what an invited person sees). Below, "Came through an invitation link" lists the accounts that came through a link, with "Write them a letter" and Activate.

## The flag and settings

| Setting | Default | What it does |
|---|---|---|
| `COHORT_V1` | `false` | Off: every route below answers 404, the Admin tab is hidden, and no rule of the experiment changes anything else. |
| `COHORT_ALLOW_OPEN_INVITATIONS` | `false` | For trying it locally only: an invitation without an X handle, which any signed-in account holding the link may accept. Never on a server people use. |
| `LETTER_ASSETS_DIR` | `<repo root>/data/letter-assets` | The folder of the preview cards and their pictures. `data/` is git-ignored. |

## The preview cards: server data, never in git, served per letter

The cards name other people and carry their posts and pictures, so they live only in `LETTER_ASSETS_DIR` on the server. The table covers every letter, and a card can tell who was invited, so it is never served whole: a letter's caller gets only the cards of the links and notes in the parts of that letter they may read (the opening and the part for the person while the letter is served at its link; the private part too for the account that accepted it), and a picture only through that letter's URL when one of those cards names it.

```
letter-assets/
  previews.json
  avatar-someone.png
  post-someone.jpg
```

`previews.json`:

```json
{
  "links": {
    "x.com/someone/status/1": {
      "site": "X", "kind": "post", "handle": "someone", "name": "Some One",
      "date": "Jan 1, 2026", "text": "The post's words.",
      "avatar": "avatar-someone.png", "image": "post-someone.jpg",
      "quoted": {"name": "Other", "handle": "other", "date": "Jan 1, 2026",
                 "text": "The quoted post.", "avatar": "avatar-other.png"}
    },
    "x.com/someone": {"site": "X", "kind": "profile", "handle": "someone",
                      "name": "Some One", "description": "A line or two."}
  },
  "notes": {
    "feeds": {"kind": "note", "text": "like:",
              "items": [{"before": "the ", "text": "an archive", "after": " / X",
                         "href": "https://archive.example"},
                        {"text": "news feeds"}]}
  }
}
```

- A link's key is its host and path as the web app's `previewKey` makes it: `www.` and `mobile.` dropped, `twitter.com` read as `x.com`, no query, fragment or trailing slash, and an X path in lower case.
- A note is written in a letter as a link to `#note-<name>` and gets `notes[<name>]`.
- A link counts for a letter when its address (a link's target, an autolink or a bare address) is in that letter's text with the same key; a note when `#note-<name>` is.
- Pictures are named by file name only: one path segment, letters, digits, `.`, `_` and `-`, ending in `.png`, `.jpg`, `.jpeg` or `.webp`. The server turns each into `/api/invitation/<code>/assets/<name>`; a name that fails the check is left out of the card.
- Only the fields above are passed on (text fields as text; a note's `href` only when it is `http` or `https`).
- The server keeps the table in memory until the file's modification time changes. A missing file, one over 1 MB, or one that can't be read and checked as a table (bad JSON, nesting too deep) means no cards; the page works without them.

## The API

All routes answer `404 {"error": "Not found"}` while `COHORT_V1` is off. Refusals are `{"error": "<a sentence to show>", "code": "<code>"}`; branch on `code`.

### The letter page (no sign-in)

- `GET /api/invitation/<code>`: `{cohort: {name}, founder, state: "open"|"claimed"|"declined"|"closed", viewer}`; while open also `opening`, `letter`, `for` (the X handle, or null) and `has_private` (never the private text or its length). `viewer` is null signed out, else `{invited, founder, let_in, on_waitlist}`. Records the first opening as a time (not the founder's own), and each opening in the reading record (below; not the founder's either). Headers `X-Robots-Tag: noindex, nofollow` and `Cache-Control: private, no-store`. Changes nothing else.
- `POST /api/invitation/<code>/decline`: "Not for me". The invited account only (401 `cohort_sign_in_first` signed out, 403 `cohort_not_yours`, 409 `cohort_not_open`). `{state: "declined"}`.
- `POST /api/invitation/<code>/waitlist` with a JSON body: sent by the page when it loads for a signed-in account that is not the invited one; puts it on the waiting list once (live invitations only) and queues the founder's notice. `{viewer}`.
- `GET /api/invitation/<code>/previews`: `{links, notes}` as above, only this letter's cards that the caller may see (`routes/letter_cards.py`). `GET /api/invitation/<code>/assets/<name>`: a picture one of those cards names, cached privately for an hour, else 404.
- `POST /api/invitation/<code>/events`: the page's part of the reading record (below); `204` to everything.

These routes are open to an account waiting for approval and to one without a subscription.

### The invited person (signed in)

- `GET /api/cohort/me`: `{invitation}`, the caller's own (a live one first): `{id, code, state, cohort: {name, founder}, opening, letter, letter_private, has_question, claimed_at, declined_at, closed_at, reflection: {node_id, started_at, tip_node_id, tip_is_ai, tip_status, tip_error, tip_is_opening, open: {text, voice}}}`. The question itself is never answered by any route; it is in the first message only. The thread made ahead counts once the person has opened it from the letter: before, `reflection` has no `node_id` and the cards say "Reflect".
- `POST /api/cohort/claim {code}`: accepts the invitation (once; idempotent for the account it is bound to). Refusals: 409 `cohort_not_open`, `cohort_taken`, `cohort_owner`, `cohort_other`; 403 `cohort_sign_in_with_x`, `cohort_wrong_account`.
- `POST /api/cohort/reflection/start {mode: "text"|"voice"}`: opens the reflection (the cards' press). The thread made ahead opens with no request: 200 `{created, reflection_node_id, opening_node_id, task_id: null, open}`, `created` true on the first press (which marks the reflection begun), `opening_node_id` the reply holding the first message while the thread opens at it; `open.voice` is `/voice?resume=<reply>&parent=<reply>` (Voice plays it, its audio made ahead; Voice asks for the audio only when it is missing), `open.text` `/node/<reply>`. Without the thread it is made now from the stored first message, again with no request. Without a stored first message the person's own model writes it now (202 with the reply waited for: `/node/<id>?awaitLlm=<id>`, `/voice?resume=<id>&parent=<id>`). A thread ending in a failed AI reply gets a new one under the same parent (the first message by the drafting request, a later reply by the reply task). 403 `ai_usage_none` (No AI), 403 `voice_unavailable`, 404 `cohort_none`, 409 `cohort_not_open`, and the app-wide 402s when a reply is asked for.
- `POST /api/cohort/profile-seen`: ends the profile banner for good.
- The current user (`GET /api/dashboard/`) carries `cohort`: null, or for an account bound to a live invitation `{role: "invited", code, profile_seen, profile_banner}` (`code` is the person's own). The key is there for every account while the flag is on.
- `GET /api/cohort/reflection/tracking?node=<id>` and `POST /api/cohort/reflection/signals {node_id, kind}`: the reflection pages' signals (the reading record, below).

### The founder (admin, his own cohorts only)

- `GET /api/admin/cohorts` → `{cohorts, free_days}`; `POST /api/admin/cohorts {name, about?, founder_name?, free_until?}`; `GET`/`PUT /api/admin/cohorts/<id>` (only the fields present change).
- `GET /api/admin/cohorts/<id>/invitations` → `{invitations, came_through}`. An invitation: `{id, x_handle, username, account_deleted, state, link, opening, letter, letter_private, first_question, first_message, first_message_audio, created_at, first_opened_at, claimed_at, reflection_started_at, declined_at, closed_at}`. `first_message` (his text) and `first_message_audio` (`ready`, `making`, `stalled`, `missing`, or null without the thread made ahead) until the invitation is accepted, null afterwards. No node id, no text of the person's.
- `POST /api/admin/cohorts/<id>/invitations {x_handle, opening?, letter?, letter_private?, first_question?, first_message?, x_lookup?}`: 201 `{invitation, link}`. Without `opening` (or with an empty one) the opening is the template filled with the handle as typed. A letter with no text in any part is refused. The whitelist's answers come through with `code: "cohort_handle"` (404 with `x_lookup_cost_usd` offers the paid X lookup). With a first message, the thread is made in the person's account now.
- `PUT /api/admin/cohorts/<id>/invitations/<iid>`: any of the four parts and the first message; only before acceptance (409 `cohort_claimed`). An emptied opening falls back to the template. A change of the letter or the first message makes the thread again (an emptied first message removes it).
- `POST /api/admin/cohorts/<id>/first-message {invitation_id | letter_draft_id | x_handle, letter?, letter_private?, first_question?}`: "Draft it", 202 `{job: {id, state: "drafting", model}}`; `GET /api/admin/cohorts/<id>/first-message/<job_id>` → `{job: {id, state: "drafting"|"done"|"failed", text, error, model, cost_usd, created_at, finished_at}}`, `text` null once the invitation is accepted (the request itself goes at acceptance). Codes: `first_message_no_account`, `first_message_used`, `first_message_ai_off`, `first_message_capped`, `first_message_no_model`, `first_message_profile` (a profile without its SHADOW MAP heading), `first_message_failed`, `cohort_claimed`, `cohort_not_open`, `letter_submitted`.
- `POST /api/admin/cohorts/<id>/invitations/<iid>/first-message/audio`: "Make the audio again" (the thread made ahead when it is not there), before acceptance only; `{invitation}`.
- `POST …/invitations/<iid>/close` (before acceptance it removes the thread made ahead); `POST …/invitations/<iid>/reopen` (makes it again) (undoes a "Not for me", also one given after acceptance; 409 `cohort_not_reopenable` for a closed invitation, or when the account that accepted it is gone, being deleted, or has accepted another since); `POST /api/admin/cohorts/<id>/came_through/<user_id>/activate`.
- `GET /api/admin/cohorts/<id>/letter-tracking` and `GET …/invitations/<iid>/timeline`: how each letter was read (the reading record, below).

States, in order of precedence: `declined` > `closed` > `reflection_started` > `claimed` > `opened` > `invited`.

## Data

- `Cohort`: `name`, `about` (the letter template, the founder's own words, plain text), `founder_name`, `owner_user_id`, `free_until`, `created_at`.
- `CohortInvitation`: `cohort_id`, `code` (32 characters), `x_handle` (lowercased), `x_id`, `user_id`, `opening`, `letter`, `letter_private`, `first_question`, `first_message` (all five encrypted like node content), `created_at`, `first_opened_at`, `claimed_at`, `declined_at`, `closed_at`, `reflection_node_id`, `reflection_reply_node_id` (the thread made ahead: its prompt node and the reply with the first message; no foreign keys), `reflection_started_at`, `profile_banner_done_at`.
- `FirstMessageDraft` (one "Draft it" request): `cohort_id`, `user_id` (the invited person's account), `invitation_id` or `letter_draft_id`, `state`, `model_id`, `material` (the letter and the question it was drafted from) and `text` (both encrypted), `error`, `cost_microdollars`, the times. A newer request for the account in the cohort replaces the older ones.
- `LetterDraft.first_message` (encrypted) and `first_message_at`.
- `User.came_through_invitation_id`, `came_through_at`, `came_through_in_archive`.
- A deleted account closes its invitations and leaves them without it, and the letter written for the person (opening, both parts, the question, the first message) is emptied on every invitation bound to the account or made for its X id, its thread ids cleared (the thread itself goes with the account's nodes, in its purge, as do its `FirstMessageDraft` rows); the X handle, the X id and the times stay, so that the founder can see not to write to this person again; a deleted founder leaves the cohort without an owner.
- `LetterEvent` (the reading record, below): `invitation_id` (ON DELETE CASCADE), `at`, `kind`, `reader`, `detail` (JSON).
- The deploy generates the migration from the models.

## The reading record

Peter, 2026-12-07: "a detailed tracking of the initial user experience, where did the user go, ideally at what timestamp". The founder sees, on each invitation in Admin → Cohorts, a line (opened N×, read to …, how long, signed in as …, chose …, N turns) and a **Timeline**: each visit (one load of the letter page) with its reader, phone or computer, the site it came from, its visible time, how far it got and the testimonial cards seen; what happened in it, each at its time; the private reflection's turns and signals; and the days after the first reflection, in the Activity tab's terms, with a button to that account's line in the Activity tab.

Each event is a `LetterEvent`: a time, a kind, who the reader was and a small detail. The reader is `signed_out`, `invited` (the account the invitation is for or bound to) or `other` (another signed-in account); the founder's own openings are not recorded (his Reopen is, with the reader `founder`: the only event of his). Nothing is recorded once the invitation is closed (by the founder's Close, or because the account that accepted it was deleted). Code: `backend/utils/letter_tracking.py`, `backend/routes/letter_tracking.py`, `frontend/src/components/cohort/letterTracking.js`, `reflectionSignals.js`, `LetterTimeline.js`.

**Never stored:** anything anyone wrote or said (no text, transcript, draft, word count or length), an IP address, a user agent, a user id, a node id, anything kept in the reader's browser (no cookie, no storage key). The device is decided in the browser and sent as one word; the site as its host only. A visit is one page load; the server tells visits apart by time (each `opened` starts one for its reader; the page's events of the same reader until that reader's next `opened` are its own).

### Recorded by the server, in the routes that know

| Kind | When | Detail |
|---|---|---|
| `opened` | `GET /api/invitation/<code>` (the page loaded) | `state`: open / claimed / declined / closed |
| `sign_in_started` | Sign in with X pressed on the letter (`/auth/login?cohort=<code>`) | none |
| `signed_in` | back from X with the code; the reader says as whom (`invited` or `other`) | none |
| `accepted` | `POST /api/cohort/claim` bound the invitation | none |
| `declined` | Not for me | none |
| `reflection_start` | `POST /api/cohort/reflection/start` | `mode`: voice / text; `how`: new (the first press) / retry (a reply that failed, asked for again) / going (a later press) |
| `reopened` | the founder's Reopen undid a Not for me (reader `founder`) | none |

### Sent by the letter page

`POST /api/invitation/<code>/events`, body (as text) `{"events": [{"kind", "detail", "ago"}]}`, `ago` = milliseconds before the request (at most an hour). Sent in batches every 10 s while something is waiting, and with `navigator.sendBeacon` (else `fetch` with `keepalive`) when the page is hidden, left, or a card at the end is pressed.

| Kind | When | Detail (anything else is dropped) |
|---|---|---|
| `visit` | once per page load | `device`: phone / computer; `from`: the referrer's host, or the app's own host after a move inside the app, or null |
| `preview_shown` | a link's card shown (hover, keyboard focus), once per link per visit | `link`: its key (as `previewKey` makes it); must be a link in the parts of this letter the reader may read |
| `note_opened` | a note's card shown, once per note per visit | `note`: its name; must be a note those parts name |
| `link_clicked` | a link in the letter, a testimonial or a note's card clicked (also with the middle button) | `link` (a link in those parts or in their notes' cards), `where`: letter / quote / card |
| `quotes_seen` | more testimonial cards seen (60 % of a card on screen and in its row) | `seen`, `of` (0–50) |
| `quotes_more` | the reader first moved the testimonials | `via`: arrow / scroll |
| `read_to` | the reader got further down | `part`: opening / quotes / opening_after / personal / cover / private / choices (the furthest reached and begun to show); `pct`: how much of the letter's height has come above the window's bottom, in steps of 10 |
| `visible` | the page hidden or left | `seconds` it was visible (1–3,600 per event) |
| `choice` | a card at the end pressed (the invited account only) | `button`: voice / text / decline; `verb`: reflect / continue / try_again |

The endpoint is public and answers `204` with an empty body to everything: a code that does not exist, a refused event, a body over 8,192 bytes, a batch over 25 events, the founder's events. Only these kinds are accepted (never the server's); each detail is checked (a link key against the links in the parts of this letter the reader may read and in their notes' cards, the same parts the reader gets cards for (`utils/cohort.letter_texts_for`), so the covered part's links count only for the account that accepted the invitation; numbers against their ranges; the choice only from the invited account). The answer is the same whether an event was kept or not, so it tells nobody which links the covered part has. An invitation keeps at most 2,000 events; past that every new event is dropped except `signed_in`, `accepted`, `declined` and `reflection_start` (one act each of a signed-in person), so a full record still shows how it ended. The endpoint has no rate limit of its own (it costs about what the letter's own GET costs), and refused events do not count against the cap, so anyone holding the link can fill the cap with accepted events in about 80 requests; the timeline then says the record is full. The cap is counted before the rows are written, so concurrent requests can pass it by up to 25 events each. A refused event and an accepted one take the same steps up to the write (both end with a commit), and every event a reader can get kept names only what that reader can read. With `COHORT_V1` off it answers 404 like every route of the experiment. A request from another site carries no session (the cookie is SameSite=Lax), so it can only ever be recorded as signed out.

### Sent by the reflection's Voice and Text pages

Only for an invited account (the current user's `cohort.role`) and only in its reflection thread: the Text page knows it from the thread's root (`prompt_key` `cohort_first_reflection`); the Voice page asks once, `GET /api/cohort/reflection/tracking?node=<id>` → `{tracking}`. Then `POST /api/cohort/reflection/signals {node_id, kind}` (204 always; the server checks the node is in the caller's own reflection thread and keeps neither the node id nor anything else sent). Such a signal is stored without a time: only the turn of the person's it came before (their writes in the thread so far, plus one). A signal sent before the Voice page's question is answered waits for the answer.

| Kind | When | Detail |
|---|---|---|
| `reply_heard` | Voice: Loore's reply played to its end (the player's queue finished; a reply that failed partway and whose audio so far played to its end counts too) | `turn` |
| `recording_started` | Voice: a recording started | `turn` |
| `draft_started` | Text: the first input in the reply form on a node | `turn` |

### Counted when the founder opens it, never stored

- **The reflection's turns**: from the thread's rows below its root (the first message made ahead counts as Loore's first turn at the time of the first press, not of its making), by the Activity tab's definitions (`utils/activity.write_filters`, `voice_filters`): the person's writes (and how many were recorded), Loore's replies (and how many did not come), each with its time to the minute (a time to the second beside a signal's would tell how long a turn took to say or type); the signals are shown with the turn they came before, and those of a turn not sent as "not sent"; ids, types and times only, never a content column. A thread its writer deleted shows as gone.
- **After the first reflection**: on how many of the 14 UTC days after the day it began the person used Loore, with that tab's own function (`utils/activity.user_day_counts`: a write or an ask makes an active day), its writes, asks and voice and the tab's day strip (`components/ActivityStrip.js`, now shared by both).

### Founder's routes

- `GET /api/admin/cohorts/<id>/letter-tracking` → `{summaries: {<invitation id>: {opened, opened_by, last_opened_at, read_to, seconds (by reader), sign_in {started, invited, other}, chose (null after the founder's Reopen until a new choice), reopened (a Not for me he reopened since), previews, clicks, quotes, writes, voice}}}`.
- `GET /api/admin/cohorts/<id>/invitations/<iid>/timeline` → `{summary, visits, events, reflection, after_reflection, cap, full}`.

Both are his own cohorts' only (another admin gets 404), and like every route here they carry states, times and counts, never anything the person wrote.

### Deletion

An invitation's events go with it (the foreign key's ON DELETE CASCADE, and the ORM relationship's cascade). When the invited account is deleted (after its grace period, `account_deletion.delete_identity`), every event of the invitations bound to it or made for its X id goes. "Delete all my content" leaves the events, as it leaves `reflection_started_at`; the turns, counted from the thread, are gone with the thread, and the invitation's first message and question are emptied at its purge (above, "The first reflection").

### What the record cannot tell

Visible time is wall-clock time while the browser says the page is visible; Safari and Firefox say so for a desktop window behind other windows, so a page left open can count for hours. A tab restored from the back/forward cache makes no new `opened`, so its events join that reader's latest visit. None of the record's requests changes the Activity tab's "where they last were" (`utils/activity.UNINFORMATIVE_PREFIXES` and the events path).

## The link's preview (A.159)

Peter, 2026-12-08: a letter's link sent in Signal showed Loore's generic preview; "It should be clear that it's personal to that account only." A messenger or a crawler reads the page's head without running the web app, so nginx sends `/invitation/<code>` to the backend (the server-rendered pages' location in `configs/nginx.txt` and `configs/nginx-staging.txt`, the code as letters, digits, `-` and `_`), and `routes/public_pages.letter_page` answers the built `index.html` with its head changed. While `COHORT_V1` is on and the invitation is open (not accepted, declined or closed) and has an X handle, the title is "A letter for @<handle>" (the tab's `<title>` with " — Loore" after it) and the description "Written for one person. Only @<handle> can read all of it." ("Written for one person: @<handle>." for a letter without a private part, which anyone with the link reads whole), with `noindex, nofollow`; the picture stays Loore's own (`og-image.png`, `loore-logo.png` on X). Only the handle goes in, escaped, which the letter's API gives anyone holding the link while it is open; nothing of the letter. Every other case (the flag off, an unknown code, an accepted, declined or closed invitation, one without a handle) gets `index.html` unchanged with its generic tags and status 200, so the preview does not tell them apart. Every answer is `Cache-Control: private, no-store` and `X-Robots-Tag: noindex, nofollow`, and never goes into the page cache. The route records nothing (no first opening, no event of the reading record: the page's own requests do that once it runs in a browser). The body is the web app's page, so the person sees the page as before; with the backend down, nginx serves the static page. `robots.txt` is unchanged: X's card crawler obeys it, and a disallowed address would get no card there. Locally the dev server on :3001 serves its own page for every app address (only `/api`, `/auth`, `/media` reach the backend), so the head is seen at `http://localhost:5010/invitation/<code>` (with a build in `frontend/build`; else the minimal shell).

Admin's tabs have addresses of their own (`/admin/<tab>`, Peter, 2026-12-08), so Admin → Cohorts is `/admin/cohorts` and a reload stays on it; the letter page's "Its state is in Admin → Cohorts" links there.

## Deploying it

1. Merge as usual; the deploy generates and commits the migration for the new tables and columns.
2. Copy the assets folder to the server, into `data/letter-assets/` under the app's directory (or set `LETTER_ASSETS_DIR` to where it is), for example with `scp -r letter-assets <server>:<app directory>/data/`. The service's user must be able to read it. No restart is needed for a later change of `previews.json`; a new picture is served at once.
3. The nginx config needs no step by hand: the server-rendered page list names `/beta-thank-you` beside `/alpha-thank-you` and the letter's link (`/invitation/<code>`, A.159) (`configs/nginx.txt`, `configs/nginx-staging.txt`), and the deploy installs a changed config, tests it and reloads nginx (`deploy.sh`; the staging deploy likewise). The letter page's routes are under `/api/`, which need nothing new.
4. Set `COHORT_V1=true` in the server's environment and restart the app and the workers (the founder's notice is a background task, `backend.tasks.cohort_notices.notify_came_through`; the first message's requests are `backend.tasks.first_reflection`, on the interactive queue).
5. In Admin → Cohorts: make the cohort, write its template and Free until, add the invitations, edit each letter, copy its link and send it.

To switch it off: `COHORT_V1=false` and a restart. Invitations, reflections and accounts stay as they are.

## Trying it locally

`COHORT_V1=true` and `COHORT_ALLOW_OPEN_INVITATIONS=true` in the root `.env` (local accounts sign in by email, so invitations there have no handle). Sync the schema with `db.create_all()` in a flask shell; never `flask db migrate` locally. In the Docker stack, `data/` is a named volume inside the backend container: copy the assets folder into it (`docker compose cp letter-assets backend:/app/data/`) or point `LETTER_ASSETS_DIR` at a mounted path. Sign in with X can't be done locally: open the link, then sign in with a sign-in link that comes back to it (`make_link_token(<email>, next_url="/invitation/<code>")` from `backend.utils.sign_in_links`). Local model calls bill a real key.

## The first reflection (A.158)

Peter, 2026-12-07: the reflection had a wait at the press (the model wrote the first message, then its audio was made), and its agentic prompt made the model start by writing to memory. Now:

**A prompt of its own, without tools.** `backend/prompts/cohort_first_reflection.txt` (key `cohort_first_reflection`): the situation (invited by the founder with a letter, their first conversation, private, nobody else reads it), the letter written for the person, their profile (`{user_profile}`) and intentions (`{user_intentions}`), filled from the versions pinned on the thread's prompt node, and how to go on (follow the person, answer plainly and briefly, no headings or lists in voice). One prompt for Voice and Text. The key is in `session_helpers.TOOLLESS_PROMPT_KEYS`: a reply under it gets no tools, no proposal parsing and no agentic notes on any turn; it is told the mode (`llm_completion.TOOLLESS_MODE_NOTES`); it is cached on Anthropic like an agentic thread, and its voice pre-warm is sent without tools. Voice and Text continue the thread under it and never attach the agentic prompt below it (`SESSION_PROMPT_KEYS`), and a Glean in it leaves it out as it leaves out the agentic prompts.

**The first message, drafted for the founder.** "Draft it" (the letter screen's step 8, and "Add an invitation" / "Edit letter") sends ONE request on the invited person's own model, the model a reply of theirs would run on (their saved model, its provider's when it is no longer offered, else the server's default; never another provider's: without a model or key of their provider here the request is refused with a sentence), with the thread's prompt as the system prompt (their current intentions and their current profile filled in, the profile without its SHADOW MAP part, as the letter screen's draft gets it, since the founder reads the result; a profile without that heading is refused, never sent whole) and this instruction, which is not part of the stored prompt:

> Write the first message of this conversation. A short welcome in one or two sentences that fits this person and this moment, then that this conversation is private (nobody else can read it, {founder_name} included), then that a question was prepared for them from their public tweets (the word is "tweets"), one they might benefit from asking themselves. Then the question below, word for word, without changing, shortening or explaining it. Nothing after the question. It will be spoken aloud: plain sentences, no headings, no lists.

Without a question: the same welcome and privacy, then "ask them to reflect on what brought them into this moment in time, and what their expectations from, or hopes for, Loore are." It runs in the background (`tasks/first_reflection.draft_first_message`, the interactive queue); the page asks for it every 2 s and puts its text into the field. Its cost is on the invited person's account (`APICostLog.request_type` `cohort_first_message`). Only for an account nobody uses, as the letter screen's steps (`letter_drafts.source_refusal`): the request reads its profile and intentions, and the founder reads what it wrote; for anyone else he writes the first message by hand. The thread made ahead (below) and its prompt version are Loore's, not a sign of a person. Refused too: an account set to No AI, one at its spending limit, no account yet for the handle (in "Add an invitation": add it first, then draft it in Edit letter, or write it by hand), an accepted invitation.

**Ask first, then the question alone** (Peter, 2026-12-08; this replaces what the next paragraphs say about the question inside the first message). The first message no longer holds the question: it welcomes the person, says the conversation is private and that a question was prepared for them, and asks whether they are ready for it. The question is in the thread's prompt (`{first_question}` in `cohort_first_reflection.txt`, filled by `cohort.reflection_prompt_text`, its braces made plain; `cohort.DEFAULT_FIRST_QUESTION` when none is stored). The prompt has the model say the question, word for word and nothing else, once the person says they are ready, and not again when the opening message already asked it. If the person is not ready or begins elsewhere, the model follows them and never presses; whether to offer the question again is the model's judgement. The drafting instruction ("Draft it") asks for such a first message and forbids asking or hinting at the question. The form notes when a first message contains the question. A changed question makes the thread again, as a changed letter does. The cost: the question arrives after one reply of the model, with a reply's wait.

**The default first message** (Peter, 2026-12-08). The forms start with "Welcome to Loore, [handle]. Upon reading your public tweets I noticed a question you've been circling that I think you'd benefit from asking yourself. Are you ready for the question now?", the handle as written (`first_reflection.default_first_message`; the web app's `defaultFirstMessage`). "Add an invitation" and "Edit letter" prefill it in the page; the letter screen's draft answers it until one is saved, and Submit sends it.

**Coming back to the reflection by voice** (Peter, 2026-12-08). When the thread ends with a finished reply of Loore's, "Reflect by voice" opens Voice on that reply (`/voice?resume=<reply>&parent=<reply>`): it is played again, the record button beside it. This held for the first message only; now for every reply. After something of the person's own, Voice opens at the record button.

**The Cohorts tab's preview has no "Play".** While the letter is written out, a list item's bullet or number appears with the item's first word (`index.css`).

**The question is compulsory too** (Peter, 2026-12-08). The server refuses an invitation without a question (400 `cohort_question_required`) and refuses emptying it; the forms require it, and the letter screen has no "No prepared question" choice: Submit waits for one of the three. `cohort.DEFAULT_FIRST_QUESTION` remains only for rows from before this rule. The default first message has the handle without the @ (it is read aloud; the letter keeps the @).

**After "Not for me"** (Peter, 2026-12-08). The page says "This invitation was declined." and, for the invited account while it is signed in, offers "Delete my account and everything in it" under it: one confirmation, then the account's own deletion (`POST /api/account/delete` with the account's username, as the Account page sends it), with its days of grace. That deletes what Loore prepared from the person's public tweets (the letter's text, the profile, the intentions) and anything of their own. What else a declined account may do is left to the pricing decisions.

**The first message is compulsory** (Peter, 2026-12-08). The server refuses an invitation without one (400 `cohort_first_message_required`) and refuses emptying it; the manual form, "Edit letter" and the letter screen's Submit require it. The path where the person's model writes the opening at the press remains only for a row without a first message from before this rule.

**Speech says "Lore".** Every speech request sends "Loore" as "Lore" (`tasks/tts.spoken_text`; Peter, 2026-12-08), in every account and every reply, not only here. The stored and shown text keeps "Loore"; a chunk's digest is made from the stored text, so audio made earlier is kept.

**The thread, made ahead in the person's account.** When the invitation is made with a first message, its account (the one the whitelist made or found for the X id) gets the thread at once (`first_reflection.build_thread`): the prompt node (private, theirs, the prompt with the founder's name and the letter filled in, a prompt version of theirs with `generated_by` "cohort", the profile and intentions pinned) and under it an AI reply holding the first message (on the model their next reply runs on; tokens the prompt layer acts on made inert, so a question with braces is asked as written), its audio asked for at once (the account's voice, `tasks/tts.generate_tts_audio`, cost `cohort_tts`, which does not count as something the person did). The prompt node is not voiced; Text shows it like any prompt. The thread is in the person's Log before they accept (accepted by Peter). It is not the account's own writing nor a sign that someone used it, wherever that is asked (`cohort.made_ahead_node_ids` and the `generated_by` "cohort" prompt versions): the letter screen's privacy rule, the bundle load's own-writing rule (`prefill_bundle_load.own_writing_reason`), the public-only rule of profile builds and the private mark a pass sets (`profile_providers.entries_public_only`, `needs_private_mark`), prepared accounts' writing (`prepared_accounts.holds_writing`), the bundle export's check (`scripts/prefill_bundles.holds_other_material`), and the unclaimed accounts' signals, so a pre-filled account nobody claimed is still deleted after its 90 days, which closes the invitation. Once the person opened the thread it counts as theirs. Without an account at that time (an invitation without a handle, local testing only), it is made when an account accepts the invitation, and its audio is asked for then; acceptance also asks again for audio that failed. Without AI allowed on the account nothing is made.

- An edit of the letter or the first message before acceptance makes the thread again, text and audio (an emptied first message removes it); a changed question alone changes no thread (the forms say when the first message no longer asks the question word for word). After acceptance nothing is editable, and no founder route answers anything of the thread.
- "Not for me", the founder's Close before acceptance, and the deletion of an invitation not yet accepted (a hook on the row; no route deletes one) remove the prompt node, the reply, the prompt version and the audio for good, while the thread holds nothing of the person's: no other node under the prompt (alive or deleted), no edit of the two (a version row), no name they gave the thread, no draft they began on it. Otherwise nothing is deleted. Reopen makes it again.
- The founder's line (until acceptance): the first message ready in their account, its audio ready / being made / stalled / missing, with "Make the audio again" when it is missing or stalled; or no first message (their model writes it when they open the reflection, and they wait). Stalled: pending or being made with no change for 15 minutes (its task died without saying so); acceptance and the press ask for it again.
- After acceptance no founder route answers the first message: the invitation's row, the "Draft it" request (`GET …/first-message/<job>`) and the letter screen's draft give none of it. At acceptance the founder's copies nothing needs go (the account's "Draft it" requests in the cohort, the letter screen's copy).

**The press.** "Reflect by voice" opens Voice on the reply (`/voice?resume=<reply>&parent=<reply>`): it plays the audio made ahead at once, also for an account at its spend cap (`POST /nodes/<id>/tts` answers speech that exists or is being made whatever the cap; only a new run is refused); when it is missing (a failed run), Voice asks for it then, and when it is stalled the press asks for it again; the text shows whatever happens to the audio. "Reflect in text" opens the thread at the reply. No model request and no speech request otherwise. A thread the person deleted is made again from the stored first message. Without a stored first message the person's own model writes it at the press (`first_reflection.run_opening`, the same instruction, the reply waited for as before); a failure there is asked for again by the cards' Try again.

**Deletion.** The first message and its audio hold the person's information (Peter, 2026-12-07). The thread is the account's own: "Delete all my content" hides it at once with the rest, and its purge deletes the prompt node, the reply, the prompt version and the audio files, and empties the copy of the first message on the invitation and the question it asks (`cohort.forget_reflection_texts`, called by `user_purge`; the rest of the letter stays the founder's). An account's deletion does the same in its purge, and `close_for_deleted_account` then empties the whole letter. `FirstMessageDraft` is in `user_purge._USER_TABLES`.

### Numbers chosen for the first reflection

| Number | What | Where |
|---|---|---|
| 4,000 characters | the longest first message stored | `utils/first_reflection.MAX_FIRST_MESSAGE_CHARS` |
| 30 minutes | a "Draft it" request that has not ended is failed | `JOB_TIMEOUT` |
| 15 minutes | the first message's audio pending or being made with no change this long is stalled: offered again, asked for again at acceptance and at the press | `AUDIO_STALE_AFTER` |
| 2 s | how often the founder's page asks for a "Draft it" request | `firstMessage.DRAFT_POLL_MS` (web) |

## The letter screen (A.155)

Admin → Cohorts → "A letter from prepared material", above "Add an invitation", for the founder's own cohorts while `COHORT_V1` is on. For one X handle, each step with its state (not started, running, done, skipped, failed with the reason), kept on the server, so a reload or another browser shows where it is:

1. **Find.** What the bucket holds for the handle (the "Make ready" check: counts and dates), the Loore account with that X id (the bucket's, else the Community Archive's), whether anyone has signed in to it, and whether the cohort already has an invitation for it. "Check again" asks once more.
2. **Make the account ready.** From the bucket, through the admin's "Make ready" (`prefill_bundle_load.start_admin_load`, never forced, without the final merge: step 4 builds the profile again). When the bucket has nothing and there is no account, one is opened for the handle as the whitelist opens one; when the account exists, the step is skipped and says so. Skipped, with the sentence, for an account someone uses.
3. **Bring in the newest tweets.** The admin's "Pre-fill from CA" for the account (`admin.start_ca_prefill`).
4. **Update the profile.** The admin's "Build profile" (`admin.queue_profile_build`, a from-scratch batch build). A batch step already in flight (the pre-fill starts an update when enough is new) is waited for instead. Done when nothing is in flight and the account's current profile is a version saved since the step started. A build that has not ended 48 hours after the step started fails the step, so it can be started again.
5. **Infer intentions.** The account's public posts read in windows on GPT-6 Luna, then one merge on the account's own model (A.157, #846; "Intentions read in windows" below). Saved as the admin's "Infer intentions" saves a list, so the letter's input reads it unchanged; that button on a user's page is unchanged and still reads the whole archive in one call. On by default in "Run steps 2–6" (Peter, 2026-12-07, once the step read in windows for cents a person; it was off while it was the admin's one call at several dollars a person): the checkbox beside the button is ticked, and unticking it leaves step 5 out (`POST /<id>/run {intentions: false}`).
6. **Generate the draft.** A background task assembles the input as Peter's `build_input.py` did and sends ONE request to Opus 4.5 (`claude-opus-4.5`, 12,000 output tokens) through the Anthropic Batch API; the beat collects it. The input: the prompt (`backend/prompts/first_letter.md`), `# The person: @<handle as the archive spells it>`, the account's intentions list (its newest version, two heading levels down, under "## Their intentions list") or "There is no intentions list.", the current profile's SURFACE MAP and LIGHT MAP parts (the SHADOW MAP part is left out; a profile without that heading is refused), and the newest 400 public tweets from the Community Archive's API v1 with the tweets they replied to (the format below). The state, the last run's cost and every run's cost show; "Generate again" shows the approximate price beside it (the last run's tokens, else the estimate below) and asks nothing more. The draft shown stays until the new one arrives. Before anything is sent, the input's tokens are counted (Anthropic's free count, else the local estimate); an input that does not fit Opus 4.5's context with room for the letter is refused with a sentence and nothing is cut. The batch is registered for deletion when it is sent (`anthropic_batch_deletion`, source `letter_draft`, needed while a draft waits for it). A run the model declined, or that came back empty, does not replace the draft: its text is kept beside it ("The last run's text") and the draft's own raw output and parts stay.
7. **Review and edit.** Left: the letter's four parts as editable fields (the opening, the public part, the covered part, the closing), "Preview the letter page" (the same preview as the manual form, signed out and signed in, with the link cards of the draft's text as last saved: a draft has no invitation code yet, so they come from a route of the draft's own, below), and the three candidate questions, each editable, with the model's pick chosen and "No prepared question" (Loore's default). Right, read only: the tweets to reply under, the notes for the first message, the evidence and confidence, the read-through line, and the raw output. An output that cannot be read into the four parts shows its raw text open and empty fields; the raw output is always kept. Save keeps the founder's edits; they win over the parse and over a newer output, which the screen then offers ("Use the newer draft", in a dialog).
8. **The first message.** The reflection's first message (below, "The first reflection"): "Draft it" saves the screen's edits and has the account's own model draft it from the letter and the chosen question as saved; the text lands on the draft (`LetterDraft.first_message`), he edits it and saves it. A line says when the message does not ask the chosen question word for word.
9. **Submit.** Makes the invitation through the manual form's own code (`routes/cohort.create_invitation`): the opening, the public part as the letter, the covered part, a blank line and the closing as the private part, the chosen question, the first message (which makes the thread in the account, with its audio). It shows the link with a copy button: Loore sends nothing. A submitted draft shows its invitation's link and can no longer be changed (the invitation is edited in its row). Submit waits while a new draft is being generated or the intentions step runs (the button and the server, each with its sentence), so every batch is collected into its draft and every intentions run ends before the letter goes out; the beat also collects any batch still out, and moves on an intentions run still under way (two requests at once), whatever the draft's state.

"Run steps 2–6" runs them in order with the same calls as their buttons; a step that fails stops it with its sentence, and "Stop after this step" ends it. The beat (`poll-letter-drafts`, every minute) starts each next step; a page's request only records where the chain is.

**The privacy rule** (`letter_drafts.source_refusal`, checked by every step from 2 to 6, again by the task right before it reads anything, and shown by Find). The screen reads or changes an account only while it is public-only: nobody ever signed in to it (no sign-in or terms on record, no X sign-in, no connected X, no answer to the tweet-seed question, not an admin, no draft, token, feedback, poll answer, to-do list or saved prompt of a person's), it is not being deleted or purged, it allows AI, every entry in it is a pre-filled public tweet (provenance `prefill_ca` or `prefill_x`, deleted ones included) whose text nobody changed, no other account's entry hangs above or below one of its own, no profile version was written by a person, and its only artifacts are intentions lists a model made, never edited in place. For any other account the steps refuse with that sentence and the screen says to write the letter by hand in "Add an invitation". It differs from `profile_providers.writing_is_public_only`, which can't serve here: that one also requires `profile_private_read` unset (a bundle load sets it on every account it fills) and every profile row to name pre-filled tweets as its only source, and it refuses the "default" prompt rows a profile build saves. An account whose saved model is another provider's is refused too (a user's provider is never switched).

**The tweets as the prompt reads them.** `# @handle (display name)`, a blank line, `Bio:`, `Location:`, `Website:`, `Followers: N | Following: N | Tweets in CA: N | Likes: N` ("unknown" where the archive has no number), a blank line, then one line per tweet, newest first: `YYYY-MM-DD HH:MM | [reply to @x] [RT] text | likes N` (UTC; the tweet's own line breaks kept), each reply followed by the tweet it replied to, every line of it as `    > …`. Read as Peter's script read them: `GET /accounts?usernames=` (exact, and it must hold the account's X id), `GET /accounts/{id}/tweets?order=desc&limit=200` pages, `GET /tweets?ids=` in groups of 100.

**Cost.** One row in `APICostLog` per collected run, on the invited person's account (`request_type` `letter_draft`, `request_ref` `letter_draft:<id>`), at the batch price. Step 5 adds one row per window that came back (`intentions_window`, `letter_draft:<id>`) and one for the merge (`intentions_infer`, as the admin's inference writes it), all at the batch price. The per-user spend cap reads it as any other row of the account: with `PER_USER_MONTHLY_LIMIT_USD` set (or payments on), the row schedules the cap check, which counts the account's calendar month (the preparation's pre-fill, profile, intentions and letter rows together) against that limit and blocks the account for the rest of the month when they reach it. The free period's own ceiling counts only from the invitation's acceptance, so preparation costs never count against it.

**Data.** `LetterDraft` (one per cohort and handle): the handle, X id and account, the steps' states (`steps`, `chain`: states, ids, times, sentences), the generation (state, run, model, prompt version = the SHA-256 of the prompt file, batch, times, tokens, the last and the total cost, the error), the raw output, the parsed parts and the founder's edits (all three encrypted like the invitation's letter), and the invitation once submitted. Deleting the account deletes its drafts (`user_purge._USER_TABLES`, which "Delete all my content" also runs); deleting an invitation deletes its draft (a `before_delete` hook). A batch still out when its draft goes is cancelled at Anthropic and registered: when the draft is deleted on the screen, and by the account's purge (`user_purge.stop_in_flight`); "Delete all my content" cancels it at the request (`cancel_batches_read_before`), and the beat still collects what ran. A draft deleted with its invitation leaves its batch to the hourly sweep, which cancels and deletes a batch no draft waits for.

**Deploying it.** The deploy generates the migration for the new table. Restart the web service, both workers and the beat (new task modules, `backend.tasks.letter_drafts` and `backend.tasks.intentions_windows`, and the `poll-letter-drafts` beat). It needs `COMMUNITY_ARCHIVE_API_KEY` (the tweets), the Anthropic key, an OpenAI key (step 5's windows on GPT-6 Luna; `OPENAI_API_KEY_BATCH` when set, as for every batch job), and, for step 2 from the bucket, `PREFILL_BUNDLES_ENABLED` and `PREFILL_BUNDLE_LOCATION` (docs/PREFILL-BUNDLES.md); without the bucket, step 2 opens an account and step 3 brings in the whole archive.

### The API

Under `/api/admin/cohorts/<cohort_id>/letter-drafts`, admins only, the founder's own cohorts (404 otherwise and while `COHORT_V1` is off). Refusals: `{error, code}`.

- `GET` → `{drafts: [{id, x_handle, handle, state, submitted, updated_at}], model, estimate_usd}`.
- `POST {x_handle}` → 201 `{draft}`: Find; the handle's draft, made now or the one there is.
- `GET /<id>`, `POST /<id>/find` → `{draft}`: `{id, handle, x_id, account, used: {code, message} | null, steps: {find, load, tweets, profile, intentions: {state, started_at, finished_at, note, error, path, phase, models: {windows, merge}, cost_usd}}, chain, generation: {state, model, prompt_version, requested_at, submitted_at, generated_at, error, cost_usd, total_cost_usd, estimate_usd, input_tokens, output_tokens}, review: null | {raw, letter_found, problems, parts, questions, question_notes, chosen, model_pick, pick_note, sections, edited_at, newer_output}, invitation: null | {id, link, state}}`.
- `POST /<id>/steps/<load|tweets|profile|intentions|generate>` → 202; `POST /<id>/run {intentions}` → 202; `POST /<id>/stop`.
- `PUT /<id> {parts, questions, chosen}` saves the edits; `DELETE /<id>/edits` drops them.
- `GET /<id>/previews` → `{links, notes}`: the preview cards (utils/letter_assets.cards_for) of the links and notes in the draft's four parts as saved, nothing else of the server's table, pictures as URLs under `GET /<id>/assets/<name>`, which serves only a picture those cards name (`Cache-Control: private`). The same gate as every route here (COHORT_V1, an admin, the owner of the draft's cohort), so nobody else gets a draft's cards.
- `POST /<id>/submit` → 201 with `draft.invitation`, or the manual form's own refusals. 409 `letter_busy` while a new draft is being generated or the intentions step runs. `DELETE /<id>` deletes the draft, cancelling and registering a batch still out for it.
- Codes: `letter_used`, `letter_no_account`, `letter_deleted`, `letter_ai_opt_out`, `letter_prefill_declined`, `letter_provider`, `letter_busy`, `letter_submitted`, `letter_no_draft`, `letter_handle`, `letter_field`, `letter_storage`.

### Intentions read in windows (A.157)

Peter's design (#846, 2026-12-07), from an experiment on three long public histories: about a tenth of the cost of the one-call inference, with most of the difference in which intentions appear within what two runs of the same kind differ by. `utils/intentions_windows.py`, its task `tasks/intentions_windows.py`, the prompts `backend/prompts/intentions_window.txt` and `intentions_merge.txt` (in git, not on the Prompts page, as the public intentions prompt).

1. **Windows on GPT-6 Luna, for every prepared account.** The account's public posts are cut into windows by the profile pipeline's own planner (`profile_windows`: `next_window_budget`'s equal split at the chunk target, `fit_window` at Luna's cap with the provider's token count and Luna's tokens per unit, as a profile pass sizes Luna's windows; cut around the account's blocked ranges), and every window is read by GPT-6 Luna (`intentions_windows.WINDOW_MODEL`), whatever the account's provider, and also for an account loaded from the bucket. This is Peter's decision (2026-12-07: "same as what we evaluated"; the experiment read its windows with Luna), for this step only. Why it is not a provider switch: the windows read only the public posts of a prepared account that nobody has used (the privacy rule, `source_refusal`, checked before every slice), so this is the public-only route, and the person's own model is not changed. The profile pipeline's own choice is unchanged: for its profiles an account loaded from the bucket still counts as private and is read on its own provider's model (#687). Without Luna here (no OpenAI key, or the model not offered or deprecated) the step is refused with a sentence; no other model reads the windows. Each window lists every intention it gives evidence for, with the first and last date, the number of posts behind it and an ending only where a post says it ended. The windows are independent (nothing of one goes into another), so they go out together through the Batch API, in slices of `PROFILE_BATCH_MAX_BYTES`. The task renders for at most `PROFILE_WINDOW_RENDER_SECONDS` (the profile pass's budget) and queues itself again for the rest.
2. **One merge on the account's own model, from the window lists alone.** The model the admin's "Infer intentions" uses for the account (`tasks/intentions.model_for_user`: never another provider's), one request through the Batch API. Its input: each window's list under "Window No. i" and "Covers the writing from A to B: N tweets over D days (about M tweets a month)", oldest first, then the merge prompt. No post goes into it, and no rule depends on the number of windows. Each merged intention keeps a time stamp on its status line: `*evidenced <first date> to <last date> — active*` (or `— fulfilled`, `— inferred, unconfirmed`), which the web and iPhone views read as before (they look for the status word).
3. **Saved** by `tasks/intentions._save`: a new version of the "intentions" artifact with the tokens the run cost (windows and merge), unless a version a person saved is current or the account's writing was deleted while the run was out. The earlier versions stay. A list loaded from the bucket without its token count is replaced, as before (the step carries that version's confirmation, checked again when the list is saved).

The beat (`poll-letter-drafts`) moves a run on, also on a submitted draft; a page's request makes no provider call. A draft whose look fails (it was deleted meanwhile, a database error) is logged and the beat goes on to the next one. Phases: "rendering" (the task; the privacy rule, the windows' model and the merge model's provider are checked again before each part and before each slice is sent, as a profile pass checks before each slice), "windows" (every window batch ended: their costs logged, the lists checked, the privacy rule checked again, the merge model resolved again, the merge's input counted against the merge model's limit and the merge sent; the window batches deleted then), "merge" (collected, saved, the batch deleted). The merge model is resolved again when the merge is sent, as each part resolves the windows' model: the account's model at that moment; one of another provider than the run started with fails the step, and the lists go to neither model. The merge is sent at most once: the run enters "merge" before the request goes out. Its batch is recorded on the step and registered for deletion in one commit; when that commit fails (the draft was deleted meanwhile, a database error), the batch is cancelled and registered for the sweep, and the next look fails the step. The window lists are never stored in Loore: they stay at the provider until the merge is sent. A window without a usable list (it failed, was declined, cut off or empty) fails the step with which window and why, the cost of what ran logged; Infer intentions starts it again. A window the provider's content filter blocked is not read and the merge is told so in its place, as a profile build skips such a window. A merge input over the merge model's limit is not sent (nothing is cut). A declined, cut-off-before-any-text or empty merge saves nothing. A run that has not ended 48 hours after it started fails, and what it still has out is cancelled. Every Anthropic batch is registered for deletion when it is sent (`anthropic_batch_deletion`, source `letter_intentions`, needed while the run names it among the batches it has out); an OpenAI batch's files are deleted once it has been read, or when it is dropped. Deleting the draft or the account cancels and drops what a run has out. The step's state on the draft holds ids, dates, counts, model ids and sentences (`steps.intentions`); the screen sees its state, sentences, phase, models and cost only.

Known limits (from the experiment): an intention visible only in the newest posts can be missed when the last window does not list it; wording about "lately" can be less current; an item out of date in the posts stays out of date.

### Numbers chosen for the letter screen

| Number | What | Where |
|---|---|---|
| `claude-opus-4.5`, 12,000 tokens | the model and the output allowance (Peter's runs wrote about 5,500 to 5,800) | `utils/letter_drafts.MODEL_ID`, `MAX_TOKENS` |
| 400 | tweets read (Peter, 2026-12-07) | `TWEET_COUNT` |
| 200 / 100 | tweets per page of the timeline / ids per lookup of the replied-to tweets | `TWEET_PAGE`, `IDS_PER_LOOKUP` |
| 50,000 / 6,000 tokens | the estimate shown before a first run (Peter's two runs read 77,000 and 91,000 tokens with 800 tweets) | `ESTIMATED_INPUT_TOKENS`, `ESTIMATED_OUTPUT_TOKENS` |
| 30 minutes | a request whose task never sent its batch is failed | `SUBMIT_TIMEOUT` |
| 25 hours | a step's task that answers nothing is failed (a Celery result is kept 24 hours) | `STEP_TIMEOUT` |
| 48 hours | a profile build that has not ended fails its step | `PROFILE_STEP_TIMEOUT` |
| 48 hours | an intentions run that has not ended fails its step and what it has out is cancelled (two batch rounds of up to 24 hours) | `utils/intentions_windows.STEP_TIMEOUT` |
| 1 hour | how long the lock on one draft's intentions run is held at most (the rendering task's hard limit) | `intentions_windows.LOCK_SECONDS` |
| 30.4 days | a month, for the tweets-a-month rate in a window's header (as the experiment wrote it) | `intentions_windows.DAYS_A_MONTH` |
| GPT-6 Luna | the model of every window, for every prepared account (Peter, 2026-12-07, "same as what we evaluated"); never replaced by another model | `intentions_windows.WINDOW_MODEL` |
| the profile pass's | the windows' size (`CHUNK_TARGET_UNITS`, Luna's cap), the render budget per task (`PROFILE_WINDOW_RENDER_SECONDS`), the bytes per Batch submission (`PROFILE_BATCH_MAX_BYTES`) | `utils/chunk_plan`, `tasks/profile_windows` |
| the admin inference's | the merge's output allowance and input limit | `tasks/intentions.token_limits` |
| 200,000 − 12,000 tokens | the largest input sent (Opus 4.5's context less the output allowance) | `letter_drafts.input_limit` |
| 60 s | the beat that collects and moves the steps on | `celery_app` `poll-letter-drafts` |
| 5 s | how often the open draft is asked for while a step runs | `LetterDrafts.POLL_MS` (web) |

## Numbers chosen (heuristics)

| Number | What | Where |
|---|---|---|
| `[handle]` | the word in the template that becomes the handle as typed | `utils/cohort.HANDLE_TOKEN`, `AdminCohorts.HANDLE_TOKEN` |
| "A letter for @handle"; "Written for one person. Only @handle can read all of it." / "Written for one person: @handle." | the link's preview while the letter is open (A.159) | `routes/public_pages.LETTER_PREVIEW_TITLE`, `LETTER_PREVIEW_DESCRIPTION`, `LETTER_PREVIEW_DESCRIPTION_NO_PRIVATE` |
| `/admin/<tab>`: `users`, `activity`, `feedback`, `polls`, `subscriptions`, `cohorts` | each Admin tab's address; `/admin` and any other name show Users | `AdminPanel.adminTabPath`, `adminTabFromAddress` |
| 20,000 / 20,000 / 2,000 characters | each part of a letter / the template / the question | `routes/cohort.MAX_LETTER_CHARS`, `MAX_ABOUT_CHARS`, `MAX_FIRST_QUESTION_CHARS` |
| 60 / 64 characters | cohort name / founder name | `routes/cohort.MAX_NAME_CHARS`, `MAX_FOUNDER_NAME_CHARS` |
| 1 hour | how long a browser keeps a preview picture (privately) | `routes/letter_cards.PICTURE_MAX_AGE_SECONDS` |
| 1 MB | the largest `previews.json` read | `utils/letter_assets.MAX_PREVIEWS_BYTES` |
| 128 characters; png, jpg, jpeg, webp | a picture's file name | `utils/letter_assets._PICTURE_NAME` |
| 2,000 | nodes of the reflection thread walked to find its tip | `utils/cohort.MAX_THREAD_NODES` |
| 24 bytes | invitation code (`secrets.token_urlsafe`, 32 characters) | `utils/cohort.new_code` |
| 10 s | the Community Archive lookup's budget for the founder's notice | `utils/cohort.ARCHIVE_LOOKUP_SECONDS` |
| 30 days | how long the code waits in the browser for a sign-in | `utils/cohort.COHORT_CODE_MAX_AGE_DAYS` (web) |
| 30 minutes | how long the reading place waits for the return from X | `utils/cohort.READING_PLACE_MAX_AGE_MS` (web) |
| 60 ms a word, 10 to 20 s; 3 s at least | the letter written out the first time; the private part | `utils/cohort.js` |
| 250 ms | a mouse rests on a link this long before its card shows | `LinkPreviews.PREVIEW_HOVER_DELAY_MS` |
| 720 px | below it Admin's invitations are cards | `AdminCohorts.CARD_LAYOUT_MAX_WIDTH` |
| the trial's days and ceiling | the free period's default length and its model-cost ceiling, from acceptance | `SUBSCRIPTION_TRIAL_DAYS`, `SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD` |
| 2,000 events | the reading record kept per invitation (a careful reader leaves a few dozen a visit) | `utils/letter_tracking.MAX_EVENTS_PER_INVITATION` |
| 25 events, 8,192 bytes | one request of the letter page's events (the page sends at most 25 and 7,000 characters) | `MAX_BATCH_EVENTS`, `MAX_BODY_BYTES`; `letterTracking.MAX_BATCH`, `MAX_BODY_CHARS` |
| 1 hour | how long before its request an event may have happened (`ago`); the longest visible time one event carries | `MAX_AGO_MS`, `MAX_VISIBLE_SECONDS`; the same in `letterTracking.js` |
| 200 / 100 / 64 characters; 50 cards | a link's key, a site's host, a note's name; testimonial cards counted | `MAX_KEY_CHARS`, `MAX_HOST_CHARS`, `MAX_NOTE_CHARS`, `MAX_QUOTES` |
| 14 days | the days after the day of the first reflection whose use is counted | `utils/letter_tracking.DAYS_AFTER_REFLECTION` |
| 200 turns | the reflection's turns listed one by one in the timeline (all are counted) | `MAX_TURNS_LISTED` |
| 1 minute | the resolution of a reflection turn's time in the founder's timeline (its signals keep none) | `utils/letter_tracking._to_minute` |
| 10 s | events wait this long to go out together while the page is open | `letterTracking.FLUSH_MS` |
| 10 % steps; 20 % of the window | how far down the letter is counted; a part counts as reached once its top is this far above the window's bottom | `PCT_STEP`, `PART_REACHED_SHARE` |
| 60 % | the share of a testimonial card on screen that counts it as seen | `QUOTE_SEEN_SHARE` |
| 2 s; 300 ms | the page is looked at again this often while visible; at most this often on scroll | `MEASURE_EVERY_MS`, `MEASURE_SCROLL_MS` |
| 600 px | a touch screen whose shorter side is at most this is a phone (tablets are computers); a phone's user agent is a phone | `letterTracking.PHONE_MAX_SIDE` |
