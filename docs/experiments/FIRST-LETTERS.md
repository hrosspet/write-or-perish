# First letters

An experiment, dark behind `COHORT_V1` (off by default). The founder writes a letter to one person and sends them its link himself, on X. The letter's page needs no sign-in. The person it is for signs in with X, reads the whole letter, and then reflects in private (by voice or in text, starting from one question prepared for them) or declines. Anyone else who signs in from the link waits on the waiting list for the Beta, and the founder is told.

This is the individual part of the first cohort experiment, built on `feat/first-letters` from `main`. The group variant stays on the unmerged branch `experiment/first-cohort` (on top of Circles); this one has none of it, without the group: no interview, no report, no call, no admission, no group page, nothing of Circles. The names `Cohort`, `CohortInvitation` and `COHORT_V1` are kept from there. Here a cohort is a batch of invitations with one letter template and one free period.

## What the person sees

1. **The letter at `/invitation/<code>`**, outside the app's frame (no navigation bar), the same for everyone signed out. Three parts: the opening, the part written for the person, and the private part. The private part never reaches the page before the invited account accepts the invitation: in its place lies a blurred stand-in, the same for every invitation (it tells nothing of the length), under a panel that says the rest is private for the person, with "Sign in with X to read the rest". The first time a part is opened on a device it is written out word by word; opened again, it is there in full (reduced motion: at once). A list of quotes after a line that ends with a colon is a row of testimonial cards. A link in the letter shows a small card on hover or keyboard focus (who wrote the post, its words, its date), and a "note" (a link to `#note-<name>`) is words with a card that lead nowhere. The cards come from the server, for this letter only (below).
2. **Sign in with X** from the letter comes back to the letter at the place the reader left. The invited X account (matched by its X id, else its handle) accepts the invitation after the terms, and the private part is written out in place. Then three cards: "Reflect by voice", "Reflect in text" and "Not for me". The reflection is a private thread of the person's own whose first message asks the prepared question word for word (or, without one, what brought them into this moment and what they hope for from Loore). Begun, the cards continue it; when its last reply failed, they ask for it again. "Not for me" declines at once; only the invited account can press it.
3. **Someone else** who signs in from the link is put on the waiting list at once (held, as the gate's daily hold holds), the founder gets one email (their X handle, which invitation, whether they are in the Community Archive, whether a profile exists for them; nothing they wrote), and they are sent to `/beta-thank-you`, where a dialog says whom the invitation is for. An account let in already reads the letter with the cover and a line saying whom it is for.
4. **The free period.** An account bound to a live invitation is let in without a card until the cohort's Free until (UTC), with the trial's model-cost ceiling counted from its acceptance; an account with its own subscription keeps it. The ceiling's sentence names the founder to write to, never a payment.
5. **Afterwards.** The navigation bar has "Your letter" (the way back to the letter and the reflection). After the first reflection, a banner asks once whether the person has seen the private profile Loore prepared from their public tweets (only when one exists).

The founder never reads the reflection. His routes answer states, times and his own letters.

## Admin → Cohorts (the founder)

The tab shows while `COHORT_V1` is on. A cohort has a name (for the founder only), the name letters are signed with, the **letter template** (the opening of every new invitation), and Free until (a new cohort starts at today plus the trial's days). Adding an invitation takes an X handle (approved through the admin whitelist's own function, so the person's X sign-in finds an approved account) and the letter's four parts: the opening (left empty, it is the template with every `[handle]` replaced by the handle as typed, without the `@`), the part for the person, the private part with the closing, and the question for the reflection. Each invitation keeps its own copy of every part, encrypted like entries; "Edit letter" changes any of them until the invitation is accepted (changing "@handle" to a name, small edits). A later change to the template changes no letter made already. "Preview the letter page" shows it signed out and signed in, with Play. Each row shows the state and times, Copy link, Close (the link stops, the free period ends) and Reopen (undoes a "Not for me": given before anyone accepted, the link shows the letter again; given by the account that had accepted it, that account has it again as it was, its free period too). The founder opening his own link does not mark it opened. Below, "Came through an invitation link" lists the accounts that came through a link, with "Write them a letter" and Activate.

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

- `GET /api/invitation/<code>`: `{cohort: {name}, founder, state: "open"|"claimed"|"declined"|"closed", viewer}`; while open also `opening`, `letter`, `for` (the X handle, or null) and `has_private` (never the private text or its length). `viewer` is null signed out, else `{invited, founder, let_in, on_waitlist}`. Records the first opening as a time (not the founder's own). Headers `X-Robots-Tag: noindex, nofollow` and `Cache-Control: private, no-store`. Reads only.
- `POST /api/invitation/<code>/decline`: "Not for me". The invited account only (401 `cohort_sign_in_first` signed out, 403 `cohort_not_yours`, 409 `cohort_not_open`). `{state: "declined"}`.
- `POST /api/invitation/<code>/waitlist` with a JSON body: sent by the page when it loads for a signed-in account that is not the invited one; puts it on the waiting list once (live invitations only) and queues the founder's notice. `{viewer}`.
- `GET /api/invitation/<code>/previews`: `{links, notes}` as above, only this letter's cards that the caller may see (`routes/letter_cards.py`). `GET /api/invitation/<code>/assets/<name>`: a picture one of those cards names, cached privately for an hour, else 404.

These routes are open to an account waiting for approval and to one without a subscription.

### The invited person (signed in)

- `GET /api/cohort/me`: `{invitation}`, the caller's own (a live one first): `{id, code, state, cohort: {name, founder}, opening, letter, letter_private, has_question, claimed_at, declined_at, closed_at, reflection: {node_id, started_at, tip_node_id, tip_is_ai, tip_status, tip_error, tip_is_opening, open: {text, voice}}}`. The question itself is never answered by any route; it is in the reflection's prompt only.
- `POST /api/cohort/claim {code}`: accepts the invitation (once; idempotent for the account it is bound to). Refusals: 409 `cohort_not_open`, `cohort_taken`, `cohort_owner`, `cohort_other`; 403 `cohort_sign_in_with_x`, `cohort_wrong_account`.
- `POST /api/cohort/reflection/start {mode: "text"|"voice"}`: 202 with `{created, reflection_node_id, opening_node_id, task_id, open}`; 200 with `created: false` when the thread is going; a thread ending in a failed AI reply gets a new one under the same parent. The thread is a private agentic thread under a prompt node with the key `cohort_first_reflection` (the person's own Voice or Text prompt, then `backend/prompts/cohort_first_reflection.txt` filled in, saved as a prompt version of theirs); the AI writes the first message on the person's own model. 403 `ai_usage_none` (No AI), 403 `voice_unavailable`, 404 `cohort_none`, 409 `cohort_not_open`, and the app-wide 402s.
- `POST /api/cohort/profile-seen`: ends the profile banner for good.
- The current user (`GET /api/dashboard/`) carries `cohort`: null, or for an account bound to a live invitation `{role: "invited", code, profile_seen, profile_banner}` (`code` is the person's own). The key is there for every account while the flag is on.

### The founder (admin, his own cohorts only)

- `GET /api/admin/cohorts` → `{cohorts, free_days}`; `POST /api/admin/cohorts {name, about?, founder_name?, free_until?}`; `GET`/`PUT /api/admin/cohorts/<id>` (only the fields present change).
- `GET /api/admin/cohorts/<id>/invitations` → `{invitations, came_through}`. An invitation: `{id, x_handle, username, account_deleted, state, link, opening, letter, letter_private, first_question, created_at, first_opened_at, claimed_at, reflection_started_at, declined_at, closed_at}`. No node id, no text of the person's.
- `POST /api/admin/cohorts/<id>/invitations {x_handle, opening?, letter?, letter_private?, first_question?, x_lookup?}`: 201 `{invitation, link}`. Without `opening` (or with an empty one) the opening is the template filled with the handle as typed. A letter with no text in any part is refused. The whitelist's answers come through with `code: "cohort_handle"` (404 with `x_lookup_cost_usd` offers the paid X lookup).
- `PUT /api/admin/cohorts/<id>/invitations/<iid>`: any of the four parts; only before acceptance (409 `cohort_claimed`). An emptied opening falls back to the template.
- `POST …/invitations/<iid>/close`; `POST …/invitations/<iid>/reopen` (undoes a "Not for me", also one given after acceptance; 409 `cohort_not_reopenable` for a closed invitation, or when the account that accepted it is gone, being deleted, or has accepted another since); `POST /api/admin/cohorts/<id>/came_through/<user_id>/activate`.

States, in order of precedence: `declined` > `closed` > `reflection_started` > `claimed` > `opened` > `invited`.

## Data

- `Cohort`: `name`, `about` (the letter template, the founder's own words, plain text), `founder_name`, `owner_user_id`, `free_until`, `created_at`.
- `CohortInvitation`: `cohort_id`, `code` (32 characters), `x_handle` (lowercased), `x_id`, `user_id`, `opening`, `letter`, `letter_private`, `first_question` (all four encrypted like node content), `created_at`, `first_opened_at`, `claimed_at`, `declined_at`, `closed_at`, `reflection_node_id`, `reflection_started_at`, `profile_banner_done_at`.
- `User.came_through_invitation_id`, `came_through_at`, `came_through_in_archive`.
- A deleted account closes its invitations and leaves them without it; a deleted founder leaves the cohort without an owner.
- The deploy generates the migration from the models.

## Deploying it

1. Merge as usual; the deploy generates and commits the migration for the new tables and columns.
2. Copy the assets folder to the server, into `data/letter-assets/` under the app's directory (or set `LETTER_ASSETS_DIR` to where it is), for example with `scp -r letter-assets <server>:<app directory>/data/`. The service's user must be able to read it. No restart is needed for a later change of `previews.json`; a new picture is served at once.
3. The nginx config: the server-rendered page list now names `/beta-thank-you` beside `/alpha-thank-you` (`configs/nginx.txt`, `configs/nginx-staging.txt`); install it and reload nginx. The letter page (`/invitation/<code>`) is a page of the web app and its routes are under `/api/`, which need nothing new.
4. Set `COHORT_V1=true` in the server's environment and restart the app and the workers (the founder's notice is a background task, `backend.tasks.cohort_notices.notify_came_through`).
5. In Admin → Cohorts: make the cohort, write its template and Free until, add the invitations, edit each letter, copy its link and send it.

To switch it off: `COHORT_V1=false` and a restart. Invitations, reflections and accounts stay as they are.

## Trying it locally

`COHORT_V1=true` and `COHORT_ALLOW_OPEN_INVITATIONS=true` in the root `.env` (local accounts sign in by email, so invitations there have no handle). Sync the schema with `db.create_all()` in a flask shell; never `flask db migrate` locally. In the Docker stack, `data/` is a named volume inside the backend container: copy the assets folder into it (`docker compose cp letter-assets backend:/app/data/`) or point `LETTER_ASSETS_DIR` at a mounted path. Sign in with X can't be done locally: open the link, then sign in with a sign-in link that comes back to it (`make_link_token(<email>, next_url="/invitation/<code>")` from `backend.utils.sign_in_links`). Local model calls bill a real key.

## Numbers chosen (heuristics)

| Number | What | Where |
|---|---|---|
| `[handle]` | the word in the template that becomes the handle as typed | `utils/cohort.HANDLE_TOKEN`, `AdminCohorts.HANDLE_TOKEN` |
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
