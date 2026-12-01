# First cohort: the backend API

For the web frontend of the experiment (`docs/experiments/FIRST-COHORT.md`, `FIRST-COHORT-SPEC.md`). Everything here is dark behind `COHORT_V1` (default off). With it off, every route below answers `404 {"error": "Not found"}` and no field marked "COHORT_V1 only" appears.

**Round 3 (1 December):** section 7 at the end changes the page at the link, the invitation object, the report's routes (redaction, one-off Send; the take-back by an edit to Only me and "Send nothing" are no longer the page's) and adds the private reflection, cohorts without a group and the profile banner. Where it differs from the sections above, section 7 wins.

Conventions:

- Bodies are JSON. Times are ISO 8601 UTC with a `Z` (`"2026-12-03T18:00:00Z"`), or `null`. Days are `"YYYY-MM-DD"`.
- A refused request answers `{"error": "<a sentence to show as it is>", "code": "<code>"}`. Some answers carry more fields; they are listed. Show `error` to the person; branch on `code` or the status, never on the text.
- "Signed in" routes answer `401 {"error": "Authentication required"}` when nobody is signed in.
- The existing app-wide answers can come from any route below: `402 {"error": "no_subscription", "message"}` (payments on, account not let in), `402 {"error": "subscription_required", "message"}`, the spend-cap `402` (`"error": "monthly_spend_limit_reached"`, see `utils/spend.spend_cap_payload`), and `403` for an account waiting for approval.

## Invitation states

One state per invitation, from its timestamps (`utils/cohort.invitation_state`), in this order of precedence:

`declined` > `closed` > `admitted` > `call_done` > `report_sent` | `report_skipped` (the later of the two) > `report_drafted` > `interview_started` > `claimed` > `opened` > `invited`

`report_sent` stays after the person takes the report back (it records the act). Whether the founder can read it now is `report.shared_with_founder` on the person's side.

The page at the link has its own, coarser state: `open` | `claimed` | `declined` | `closed`.

Draft task statuses (`report.task_status`, `intro.task_status`): `null` (never asked) | `"pending"` | `"processing"` | `"done"` | `"failed"` (refused, empty, cut off at the output cap, an error, or AI switched off meanwhile: offer to ask again; a cut-off text is never saved) | `"nothing_to_draft"` (the interview has nothing of the person's that the model may read, or the report is empty). Poll the GET route while it is `pending` or `processing`. A draft still `pending` or `processing` ten minutes after it was asked for (its worker died) is answered as `"failed"`, and asking again, `regenerate` and `blank` work again.

---

## 1. The page at the link (no sign-in)

### GET /api/invitation/&lt;code&gt;

Anyone holding the link. Records `first_opened_at` once (a time, nothing else about the visitor). Response headers: `X-Robots-Tag: noindex, nofollow`, `Cache-Control: private, no-store`.

200:

```json
{
  "cohort": {"name": "First Eight", "about": "markdown text or null"},
  "founder": "Peter",
  "state": "open",
  "letter": "markdown text"
}
```

- `founder`: the name the founder signs with (`founder_name`), else his username.
- `for`: the X handle the invitation is for (no `@`), only while `state` is `"open"`; `null` for an invitation made without a handle.
- `viewer`: `null` when nobody is signed in. Otherwise `{"invited": bool, "founder": bool, "let_in": bool, "on_waitlist": bool}`: whether the invitation is the signed-in account's (bound to it, or made for its X account), whether it founded the group, whether it is let in (approved), and whether it waits on the waiting list for having come through an invitation's link. This GET changes nothing about the viewer (another site could make a browser fetch it); for a signed-in account that is not the invited one, not the founder, not let in and not on the list, the page sends `POST .../waitlist` (below) when it loads.
- `letter` is present only while `state` is `"open"`. For `claimed`, `declined`, `closed` it is absent: show one plain sentence. The bound person reads the letter through `GET /api/cohort/me`. An invitation accepted once never shows `"open"` again (when the account that accepted it is deleted, it is closed).

Errors: `404 {"error": "Not found"}` for an unknown code (no other detail).

### POST /api/invitation/&lt;code&gt;/decline

"Not for me". No body, no reason asked. Before the invitation is accepted, anyone holding the link may decline (signed out, the page can't tell who is there; the founder's Reopen undoes a mistaken one); afterwards only the signed-in account it is bound to. A signed-in account the invitation is not for is refused (403 below), before and after.

200: `{"state": "declined"}` (also when it was declined already).

Errors:
- 404 `{"error": "Not found"}`: unknown code.
- 409 `{"error": "This invitation is no longer open.", "code": "cohort_not_open"}`: closed by the founder.
- 403 `{"error": "Only the person who accepted this invitation can decline it.", "code": "cohort_not_yours"}`.
- 403 `{"error": "This invitation is for someone else, so only they can decline it.", "code": "cohort_not_yours"}`: signed in with an account it is not for.

### POST /api/invitation/&lt;code&gt;/waitlist

Sent by the page when it loads for a signed-in account that is not the invited one (Peter, 2026-11-30: that account exists already, so it is on the waiting list at once, with nothing to press). Body: `{}` as JSON (a request without a JSON body answers 400: another site can't make a signed-in browser send one). The account goes on the waiting list when the invitation is live (not declined, not closed) and the account is not the invited one, not the founder, not let in and not blocked; once per account, whichever link (the founder's notice goes once). The page then shows the letter and, in place of the buttons, "This invitation is for one person. You are on the waiting list for the Loore Beta; Peter has been told."

200: `{"viewer": Viewer}` as in the GET. Errors: 400 `{"error": "JSON body required"}`, 401, 404.

### Someone else at the link (Peter, 2026-11-30)

- Sign in with X from the page carries the code: `GET /auth/login?next=<path>&cohort=<code>` ("Start the interview" with `next=/cohort`; the quiet line "Not you? Join the waiting list for the Beta" with `next=/alpha-thank-you`). When X's return makes or finds an account that is not the invited one and is not let in, it waits on the waiting list (not approved; held from letting itself in while payments are on), `user.came_through_invitation_id` is set, and the founder gets one email. The invited account signs in as before.
- The waiting list is the Alpha's: the waiting page (`/alpha-thank-you`), the Users tab's Waiting and Activate.
- Nothing about the visitor's own writing is read or sent.

Declining an admitted member takes them out of the group's circles.

---

## 2. The invited person (signed in)

The account must be signed in. Before the claim, `POST /api/cohort/claim` and `GET /api/cohort/me` (and the two invitation routes) are reachable also for an account that is not let in otherwise (payments on, no subscription).

### GET /api/cohort/me

200:

```json
{
  "invitation": { ...Invitation, see below... } ,
  "owner_of": [{"id": 1, "name": "First Eight", "slug": "first-eight"}]
}
```

- `invitation`: the caller's invitation (a live one first, else the newest), or `null`.
- `owner_of`: the cohorts the caller founded (empty list for everyone else).

**Invitation** object (also returned by `/claim`):

```json
{
  "id": 7,
  "state": "claimed",
  "cohort": {
    "name": "First Eight",
    "slug": "first-eight",
    "about": "markdown or null",
    "founder": "Peter",
    "founder_username": "hrosspet",
    "free_until": "2027-01-08"
  },
  "letter": "markdown",
  "booking_url": null,
  "claimed_at": "…Z", "call_done_at": null, "admitted_at": null,
  "declined_at": null, "closed_at": null,
  "interview": {
    "node_id": 123,
    "started_at": "…Z",
    "tip_node_id": 130,
    "tip_is_ai": true,
    "tip_status": "completed",
    "tip_error": null,
    "tip_is_opening": false,
    "open": {"text": "/node/130", "voice": "/voice?parent=130"}
  },
  "report": {
    "node_id": 140,
    "task_status": "done",
    "drafted_at": "…Z",
    "sent_at": null,
    "skipped_at": null,
    "shared_with_founder": false,
    "written_by_loore": true
  },
  "intro": {"node_id": null, "task_status": null, "shared_with_group": false}
}
```

- `booking_url`: the founder's calendar link, only once the report was sent or skipped; else `null`.
- `interview.node_id`: the interview thread's prompt node (root), or `null` before it starts. `tip_node_id`: the newest node of the person's own in that thread (`null` when there is none). `tip_is_ai`: the tip is an AI reply. `tip_status`: its `llm_task_status` (`"pending"`, `"processing"`, `"completed"`, `"failed"`, `"cancelled"`), `null` for a person's message. `tip_error`: for a failed or cancelled AI tip, why, when the text written for its owner says something of its own (a spend limit, the provider not answering); `null` for the generic "Loore couldn't write this reply" and for every other tip. `tip_is_opening`: the tip is the thread's first message (its parent is the root). `open`: where to send the person to continue (see section 5), or `null`. When the tip is a failed or cancelled AI reply, offer "Try again" through `POST /api/cohort/interview/start`, which asks for it again; do not send the person to the failed node.
- `report.node_id` / `intro.node_id`: the person's own node, `null` when there is none (or it was deleted).
- `report.shared_with_founder`: the founder can read the report right now (sent and not taken back).
- `report.nothing_reason`: with `task_status` `"nothing_to_draft"`, `"no_ai"` when the person's messages in the interview are all set to No AI, else `"empty"` (they said nothing yet); `null` otherwise.
- `report.written_by_loore`: the report now on the invitation is a draft a model wrote (`false` for the headings of `{"blank": true}`, and when there is no report). Pages say "Loore wrote this draft" only when it is `true`.
- `intro.shared_with_group`: the introduction is shared with the member's group circle.

### POST /api/cohort/claim

Body: `{"code": "<code from the link>"}`. Binds the invitation to the signed-in account. Idempotent for the account it is bound to.

200: `{"invitation": Invitation}`.

Errors:
- 404 `{"error": "Not found"}`: unknown code.
- 409 `cohort_not_open`: "This invitation is no longer open." (declined or closed)
- 409 `cohort_taken`: "This invitation was accepted from another account." (also when that account no longer exists)
- 409 `cohort_owner`: "You started this group. The invitation is for someone else."
- 409 `cohort_other`: "You have already accepted another invitation."
- 403 `cohort_sign_in_with_x`: "This invitation is for @mara. Sign in with X as @mara to accept it." (the account has no X sign-in)
- 403 `cohort_wrong_account`: "This invitation is for @mara. Sign in with that X account to accept it."

The X check: when the invitation was made for a handle, the account's X id must be the one the handle resolved to when the invitation was made (or, if that id is unknown, the X handle seen at the account's last X sign-in, case ignored). An invitation made without a handle can be accepted by any signed-in account holding the code.

To send someone to X sign-in and back to `/cohort`: `GET /auth/login?next=/cohort` (the existing X sign-in keeps `next` through the round trip).

### POST /api/cohort/interview/start

Body: `{"mode": "text" | "voice"}` (default `"text"`).

Starts the interview: a private thread of the person's own whose root is a prompt node with key `cohort_interview` (their own Voice or Text agentic prompt, then the interview section with the cohort's name, its about, the founder's name and their letter filled in; the name is how the interviewer points to the web app's link back to `/cohort` at the end), and the AI writes the first message on the person's own model. Idempotent: once the thread has anything below its root, it answers that thread and writes nothing, except when the thread ends in an AI reply that failed or was cancelled (the opening, or a later reply): then a new reply is written under the same parent (202, `opening_node_id` is the new reply's id, `open` points at it). The interview section also gets `{profile_note}`: whether a profile the model may read was prepared for the person.

202 (started now, or a failed opening asked again):

```json
{
  "created": true,
  "interview_node_id": 123,
  "mode": "text",
  "opening_node_id": 124,
  "task_id": "…",
  "open": {"text": "/node/124?awaitLlm=124", "voice": "/voice?resume=124"}
}
```

200 (already started): same keys with `"created": false`, `"opening_node_id": null`, `"task_id": null`, and `open` pointing at the thread's tip.

202 with the thread kept and the opening skipped: `"opening_node_id": null`, `"task_id": null`, `"open": null`, plus either `"llm_error": "<text>"` (the person's own prompt asks for an export their plan does not allow) or `"llm_error": "<text>", "llm_error_code": "<code>"` (thread too long, or too many replies in progress: `thread_size.reply_skipped_fields`). Show the text; the person can try again.

Errors:
- 404 `cohort_none`: "You have no invitation to a group."
- 409 `cohort_not_open`: "This invitation is no longer open."
- 400 `{"error": "mode must be text or voice"}`.
- 403 `ai_usage_none`: "Your account is set to No AI, so Loore can't hold the interview. You can still send a report you write yourself, or send nothing." Offer `POST /report/draft {"blank": true}` and `POST /report/skip`.
- 403 `voice_unavailable`: "Voice mode is not available on this account. Choose text."
- 402 `subscription_required` / spend cap, as everywhere (nothing is kept).

### POST /api/cohort/report/draft

Body (all optional): `{"regenerate": true}` for a new draft over an unsent one (the old node stays among the person's entries; it is not deleted), `{"blank": true}` for no model call: a node with the report's headings for the person to write themselves.

- With a report already there and no `regenerate`: 200 with the current report, nothing new (also with `blank`).
- While a draft is being written: 202 with the current status, nothing new queued (also for two presses at the same moment: one draft is queued).
- Model draft queued: 202. Poll `GET /api/cohort/report`.
- Blank: 201, `task_status` `"done"`.

Response (all cases): `{"report": Report}` where Report is the `report` object of the Invitation above.

The draft reads only the person's own interview thread (their messages and the interviewer's on the thread's latest path, without anything marked No AI) and is saved as a new private node owned by the person (`ai_usage` `"chat"`).

Errors:
- 404 `cohort_none`, 409 `cohort_not_open`.
- 409 `cohort_report_sent`: "The report has been sent. Take it back first (set it to Only me) to draft a new one."
- 409 `cohort_interview_first`: "Start the interview first." (model draft only)
- 403 `ai_usage_none`: "Your account is set to No AI, so Loore drafts nothing. You can write it yourself."
- 402 `subscription_required` / spend cap.
- 503 `{"error": "Loore could not start the draft. Try again in a moment."}` (the queue could not be reached; status set to `"failed"`).

### GET /api/cohort/report

200: `{"report": Report, "founder": "Peter", "founder_username": "hrosspet"}`.

Errors: 404 `cohort_none`.

The report's text is read and saved through the normal node routes (section 6).

### POST /api/cohort/report/send

No body. "Send to Peter": shares the report node with exactly one named reader, the founder, through the same Circles step as `PUT /api/nodes/<id>/audience` (any other audience the node had is replaced). He finds it under Shared with you, with the usual note. Sets `report_sent_at`.

200: `{"report": Report, "booking_url": "https://…" | null}`.

Errors:
- 404 `cohort_none`, 409 `cohort_not_open`.
- 409 `cohort_no_report`: "There is no report yet."
- 400 `cohort_report_empty`: "The report is empty. To send nothing, choose Send nothing."
- 409 `cohort_no_founder`: "This group has no founder to send it to."
- Any answer of the Circles share step, passed through as it is (it runs the audience route's own gate first, answering 404 `{"error": "Node not found"}` when it refuses; for example 409 `"code": "quotes_not_shared"` when the report quotes an entry the founder cannot read, 400 `circle_unknown_name`).

The sentence under the button ("Only Peter will be able to read this. You can take it back later.") is the frontend's.

Take back: set the node to Only me with the normal edit (section 6). `report.shared_with_founder` then reads `false`; the state stays `report_sent`.

### POST /api/cohort/report/skip

No body. "Send nothing": nothing is shared. Sets `report_skipped_at` (each press moves it to now).

200: `{"report": Report, "booking_url": "https://…" | null}`.

Errors:
- 404 `cohort_none`, 409 `cohort_not_open`.
- 409 `cohort_report_sent`: "The report has been sent. Take it back first (set it to Only me) if you want to send nothing."

### POST /api/cohort/intro/draft

Admitted members only. No body. Drafts a short introduction from the CURRENT text of the member's report node (their edited version), into a new private node of theirs. Poll `GET /api/cohort/intro`.

202: `{"intro": Intro}` (Intro is the `intro` object of the Invitation above). Also 202, nothing new queued, while one is being written.

Errors:
- 404 `cohort_none`, 409 `cohort_not_open`.
- 403 `cohort_members_only`: "Only members of the group can do this."
- 409 `cohort_intro_shared`: "Your introduction is already shared with the group."
- 409 `cohort_no_report`: "There is no report to draft an introduction from. You can write your introduction yourself."
- 403 `ai_usage_none`: "The report is set to No AI, so Loore can't draft from it. You can write your introduction yourself." or the account's No AI sentence above.
- 402, 503 as for the report.

### GET /api/cohort/intro

200: `{"intro": Intro}`. Errors: 404 `cohort_none`, 409 `cohort_not_open`.

### POST /api/cohort/intro

Admitted members only. Body: `{"node_id": 150, "share": true}`. Marks one of the member's own entries as their introduction. It must be shared with their group circle; `share: true` shares it there in the same call (added to whatever the entry is shared with already).

200: `{"intro": Intro}`.

Errors:
- 400 `{"error": "node_id is required"}`.
- 404 `{"error": "Not found"}`: no such node, or deleted.
- 403 `cohort_not_yours`: "That entry is not yours." (also a prompt node)
- 403 `cohort_members_only`.
- 409 `cohort_intro_not_shared`: "Share it with the group first."
- Any answer of the Circles share step, passed through: for example 404 `{"error": "Node not found"}` for an entry the audience route would not share (an AI reply from a thread now closed to the member), 400 `circle_reply_audience` for a node written in someone else's thread.

### GET /api/cohort/page

The group page, for its members: admitted members and the founder. Query: `?cohort=<slug>` (optional; without it, the caller's own group: their admitted invitation's, else the first one they founded).

200:

```json
{
  "cohort": {
    "id": 1, "slug": "first-eight", "name": "First Eight",
    "about": "markdown or null",
    "founder": "Peter", "founder_username": "hrosspet",
    "question": "text or null", "question_set_at": "…Z" ,
    "next_call_at": "…Z", "call_url": "https://…",
    "free_until": "2027-01-08"
  },
  "is_founder": false,
  "circle_id": 33,
  "members": [
    {"username": "hrosspet", "intro_node_id": null, "is_founder": true},
    {"username": "mara", "intro_node_id": 150, "is_founder": false}
  ],
  "entries": [
    {"node_id": 160, "author_username": "mara", "shared_at": "…Z",
     "created_at": "…Z", "title": "First line", "preview": "Up to 160 characters…",
     "last_reply_by": "ben"}
  ]
}
```

- `circle_id`: the group's circle (the founder's, which every member is in; the same id for everyone in the group). To share an entry with the group, share it with this circle id (it is also in each member's `GET /api/circles`, marked `cohort`).
- `members`: the founder first, then by username. `intro_node_id` only when the introduction is shared with the group and the caller can open it; else `null`.
- `entries`: newest share first, at most 50: what members (and the founder) shared with the group's circle that the caller reads, and the caller's own entries shared with it. `title`/`preview` as Shared with you computes them. Open an entry at `/node/<node_id>`.

Errors: 403 `cohort_members_only`: "Only members of the group can do this." (also for an unknown slug).

---

## 3. The founder (admin routes)

Signed in, admin, and the cohort's owner. A non-admin gets `403 {"error": "Forbidden"}`; a cohort the caller does not own (or that does not exist) answers `404 {"error": "Not found"}`. These routes return states, timestamps and the founder's own letters: never a node's text, never the id of an interview, report or introduction.

**Cohort** object:

```json
{
  "id": 1, "slug": "first-eight", "name": "First Eight",
  "about": "markdown or null",
  "founder_name": "Peter", "founder": "Peter",
  "booking_url": "https://…", "call_url": "https://…",
  "next_call_at": "…Z", "question": "…", "question_set_at": "…Z",
  "free_until": "2027-01-08", "created_at": "…Z",
  "state_counts": {"claimed": 2, "invited": 5}
}
```

`founder_name` is the stored field (may be `null`); `founder` is what pages show.

**AdminInvitation** object:

```json
{
  "id": 7, "x_handle": "mara", "username": "mara",
  "state": "report_sent",
  "link": "/invitation/Q2x…",
  "letter": "markdown",
  "created_at": "…Z", "first_opened_at": "…Z", "claimed_at": "…Z",
  "interview_started_at": "…Z", "report_drafted_at": "…Z",
  "report_sent_at": "…Z", "report_skipped_at": null,
  "call_done_at": null, "admitted_at": null,
  "declined_at": null, "closed_at": null
}
```

`link` is a path: the full link is the site's origin + `link`. `username` is the bound account's (`null` before the claim). `x_handle` is stored lowercased, without `@` (`null` for an invitation made without one).

### GET /api/admin/cohorts

200: `{"cohorts": [Cohort, …], "free_days": 14}` (the caller's own, oldest first). `free_days`: the trial's length (`SUBSCRIPTION_TRIAL_DAYS`); the new-cohort form sets Free until to today plus it.

### POST /api/admin/cohorts

Body: `{"name", "slug"?, "about"?, "founder_name"?, "booking_url"?, "call_url"?, "next_call_at"?, "question"?, "free_until"?}`.

- `name`: required, at most 60 characters (the members' circles carry it).
- `slug`: optional, `[a-z0-9][a-z0-9-]{0,63}`; made from the name when absent.
- `about`: at most 20,000 characters. `question`: at most 5,000. `founder_name`: at most 64.
- `booking_url`, `call_url`: must start with `https://` or `http://`, at most 512.
- `next_call_at`: ISO date and time. A `Z` or an offset is converted to UTC; a time without either is stored as it is, as UTC (so a `datetime-local` value must be converted first: the Admin page sends the founder's local time as UTC with a `Z`). It is answered as UTC with a `Z`; pages show it in the viewer's own time zone. `free_until`: `YYYY-MM-DD`, the last free day; without it nobody is let in for free (payments on). The free period is the trial: two weeks by default on the Admin page, and the trial's model-cost ceiling applies (section 4).
- Empty strings and `null` clear a field.

201: `{"cohort": Cohort}`. Errors: 400 `{"error": "<field> …"}` (the sentence names the field), 400 `{"error": "slug can hold a-z, 0-9 and -."}`, 409 `{"error": "That slug is taken."}`.

### GET /api/admin/cohorts/&lt;id&gt;

200: `{"cohort": Cohort}`.

### PUT /api/admin/cohorts/&lt;id&gt;

Body: any of the POST fields except `slug`; only the fields present change. A changed `question` sets `question_set_at` to now. A changed `name` renames the members' group circles.

200: `{"cohort": Cohort}`. Errors: 400 as for POST.

### GET /api/admin/cohorts/&lt;id&gt;/invitations

200: `{"invitations": [AdminInvitation, …], "came_through": [CameThrough, …]}` (oldest first).

**CameThrough** (an account that came through one of this cohort's links without being the person invited):

```json
{"user_id": 40, "username": "zed", "x_handle": "zed", "came_at": "…Z",
 "invitation_for": "mara", "status": "waiting", "in_archive": true,
 "has_profile": false, "invited": false}
```

`status`: `"waiting"` | `"let_in"` | `"blocked"` (blocked by the admin, or held as spam: no action here). `in_archive`: whether the X handle is in the Community Archive, `null` when not known (no key, the lookup failed, or not looked up yet). `has_profile`: a profile with text exists for the account. `invited`: a live invitation of this cohort was made for the account since. No content.

### POST /api/admin/cohorts/&lt;id&gt;/came_through/&lt;user_id&gt;/activate

Activate for a row of `came_through`: an approval by hand, as the Users tab's Activate (never a toggle). Idempotent: an account let in already stays as it is. 200: `{"status": "let_in"}`. Errors: 404 for an account that did not come through this cohort's links; 409 `cohort_account_blocked` ("@zed's account is blocked. Unblock it in Users first."), also for an account held as spam; 409 `cohort_account_deleted`.

### POST /api/admin/cohorts/&lt;id&gt;/invitations

Body: `{"x_handle": "mara", "letter": "markdown", "x_lookup": false}`.

- `letter`: required, at most 20,000 characters.
- `x_handle`: required (with or without `@`), unless the server's `COHORT_ALLOW_OPEN_INVITATIONS` is on (for trying it locally; default off). The handle is approved through the admin whitelist's own function: an account with the handle's X id is made (or the existing one is used) and approved, so the person's X sign-in lands in it. Without a handle (setting on only), any signed-in account holding the link may accept.
- `x_lookup`: `true` only after the founder agreed to the paid X lookup (the same dialog as the whitelist; the price comes in the 404 below).

201: `{"invitation": AdminInvitation, "link": "/invitation/<code>"}`. Loore sends nothing: the founder sends the link himself.

Errors:
- 400 `{"error": "letter is required."}` / length.
- 400 `{"error": "An invitation needs the person's X handle.", "code": "cohort_handle_required"}` (no handle, setting off).
- 409 `{"error": "There is already an invitation for @mara in this group."}` (whatever its state: reopen a declined one instead).
- The whitelist's answers, with `"code": "cohort_handle"` added: 400 (bad or reserved handle, or a username taken by an account that is not this X account), 404 `{"error", "reason": "not-in-archive", "x_lookup_cost_usd": <price in USD>, "code"}` (offer the paid lookup), 404 `not-on-x`, 409 `ambiguous`, 502 `archive-error` / `x-error`, 409 (a concurrent request).
- 409 `cohort_account_blocked`: "@mara's account is blocked. Unblock it in Users first."
- 409 `cohort_account_deleted`: "@mara's account is being deleted."

### PUT /api/admin/cohorts/&lt;id&gt;/invitations/&lt;iid&gt;

Body: `{"letter": "markdown"}`. Only while nobody has accepted the invitation.

200: `{"invitation": AdminInvitation}`. Errors: 409 `cohort_not_open`, 409 `cohort_claimed` ("The letter can't be changed after the invitation was accepted."), 400 letter required / length.

### POST /api/admin/cohorts/&lt;id&gt;/invitations/&lt;iid&gt;/call_done

No body. Sets `call_done_at` (once). 200: `{"invitation": AdminInvitation}`.

Errors: 409 `cohort_not_open`; 409 `cohort_not_claimed` ("Nobody has accepted this invitation yet.").

### POST /api/admin/cohorts/&lt;id&gt;/invitations/&lt;iid&gt;/admit

No body. Sets `admitted_at` (once) and syncs the group's circle: the person is added to the one circle the group has, the founder's, named after the cohort (made at the first admit, with the founder in it too). The person added also reads what the group shared before, with one note for its newest entry. 200: `{"invitation": AdminInvitation}`.

Errors: as `call_done`.

### POST /api/admin/cohorts/&lt;id&gt;/invitations/&lt;iid&gt;/close

No body. Sets `closed_at` (once; a declined invitation stays declined). An admitted member leaves the group's circle; each entry of theirs that only the group read goes back to Only me (one also shared with someone else keeps that audience, without the group). Loore tells nobody. 200: `{"invitation": AdminInvitation}`.

### POST /api/admin/cohorts/&lt;id&gt;/invitations/&lt;iid&gt;/reopen

No body. Undoes a "Not for me" given before anyone accepted the invitation: clears `declined_at`, and the link shows the letter again. Loore tells nobody. 200: `{"invitation": AdminInvitation}`.

Errors: 409 `{"error": "Only an invitation declined before anyone accepted it can be reopened.", "code": "cohort_not_reopenable"}` (not declined, accepted once, or closed).

---

## 4. Changes to existing routes (COHORT_V1 only)

- `GET /api/dashboard/` → `user.cohort` (the key is there for every account while the flag is on, so `"cohort" in user` tells the web app the flag is on): `null`, or `{"name", "slug", "role": "invited" | "member" | "founder", "state": <invitation state or null for a founder>, "report_step_done": bool}`. Present for an account with a live invitation, or a founder. Use it for the NavBar link (named after the cohort) and for the once-per-session redirect from Home to `/cohort` while `role` is `"invited"` or `"member"` and `report_step_done` is `false`.
- `user.subscription.cohort_free_until` (payments on): the free period's last day, or `null` (also for an account with a subscription of its own, which keeps applying unchanged). During it `user.subscription.state` is `"set_by_hand"`, so `notLetIn` already lets the account in; no separate frontend rule is needed.
- `user.cohort_waitlist`: `null`, or `{"cohort": "First Eight", "founder": "Peter"}` for an account waiting because it came through an invitation's link (the waiting page says so).
- **The free period's model-cost ceiling** (the trial's, `SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD` in all, counted from the invitation's acceptance; an admin's per-user limit, or a plan set by hand, replaces it and lifts a block at once; an account whose plan was set by hand apart from the cohort has none). Its 402 is the usual `monthly_spend_limit_reached` with `"lifts_on": null`, `"lifts_with_founder": true` (never `lifts_with_payment`) and the message "You've reached the usage limit of your free period in First Eight. Write to Peter about it." A 2xx that skipped a reply for it carries `spend_capped`, `spend_cap_lifts_with_founder: true` and `spend_cap_message`; the current user carries `spend_blocked`, `spend_cap_lifts_with_founder` and `spend_cap_message`. The recording and upload warnings say "…because you've reached the usage limit of your free period."
- `user.circles_enabled` is `true` for a founder and for every account bound to a live invitation.
- `GET /api/updates`: a note about an entry shared through a group's circle with a member has `"group": "<cohort name>"` and the title "@mara shared an entry with First Eight."; the web app then offers "Read it" only (no "Don't show"). Other notes have `"group": null`.
- With `COHORT_V1` off, a group's circle is still marked `cohort` in its owner's `GET /api/circles`, still refuses hand edits (409 `cohort_circle`), and takes no new share (`circle_not_found`; an entry shared with it already keeps it).
- `GET /api/circles`: the caller's own circles, then the group's circle when the caller is in it without owning it. The group's circle has `"cohort": {"name", "slug"}`, and its `members` are everyone in it but the caller (the founder included, for a member). Renaming or deleting it, adding or removing its people (and the add preview) answer `409 {"error": "Loore keeps this circle for First Eight: its name and its people follow the group.", "code": "cohort_circle"}`, to its owner and to its members. Hide those controls.
- Sharing (`circle_ids` on `POST /api/nodes/`, `PUT /api/nodes/<id>`, `PUT /api/nodes/<id>/audience`, `POST /api/circles/audience-preview`): a person may name their own circles and the group's circle they are in. Any other circle id, someone else's ordinary circle included, answers `400 {"error": "That circle no longer exists.", "code": "circle_not_found"}`, as one that does not exist.
- `POST /api/circles/leave` and `/leave/preview`, for an entry read through the group's circle (whoever shared it): `409 {"error": "You read this as a member of First Eight. To stop seeing someone's entries, hide them. To leave the group, tell Peter.", "code": "cohort_circle"}`.
- `GET /api/prompts/` and `GET /api/prompts/<key>`: every prompt now has `"editable": bool`. The keys `cohort_interview` ("Interview"), `cohort_report` ("Interview report"), `cohort_intro` ("Group introduction") are listed for a founder and invited people only, with `"editable": false`; `PUT`, revert and acknowledge answer `403 {"error": "This prompt can't be changed."}`. A person's `cohort_interview` version (made when their interview starts) has `"generated_by": "cohort"` and holds their whole interview prompt.

## 5. Opening the interview in the existing Text and Voice pages

The interview is an ordinary agentic thread (prompt key `cohort_interview`, treated like `voice` / `textmode`: tools, mode notes). Use the `open` paths the API returns; they follow the existing pages:

- Just started, text: `/node/<opening_node_id>?awaitLlm=<opening_node_id>` (the thread page waits for the AI's first message, as Write does after `/textmode/start`).
- Just started, voice: `/voice?resume=<opening_node_id>` (Voice plays the first message, then the record button continues under it).
- Continuing (`GET /api/cohort/me` → `invitation.interview.open`), when the tip is finished: text `/node/<tip_node_id>` (reply from the thread page), voice `/voice?parent=<tip_node_id>`. When the tip is an AI reply still being written: `?awaitLlm=` / `?resume=` as above.
- Text replies from the thread page use the existing reply flow (`POST /api/nodes/` with `parent_id`, then the automatic reply). Voice turns use `POST /api/voice/from-node/<id>` through the Voice page. Neither attaches another prompt: the interview prompt above counts as the thread's agentic prompt.
- The thread page shows the root's prompt (the person's own prompt and the interview section). The thread is private; the person may share parts of it like any entry.

"I'm done: write the report" = `POST /api/cohort/report/draft`, then poll `GET /api/cohort/report`.

## 6. Reading, saving and taking back the report (existing node routes)

- Read: `GET /api/nodes/<report.node_id>` → `content` (markdown), plus the usual node fields (`privacy_level`, `audience` once shared).
- Save the person's edit: `PUT /api/nodes/<id>` with `{"content": "<new text>", "base_content": "<the text the editor loaded>"}`. `content` is required. With `base_content`, a text changed elsewhere meanwhile answers `409 {"code": "content_changed"}` and nothing is written. Earlier texts are kept as versions. The draft never overwrites an edit: a regenerated report is a new node.
- Blank a section or all of it: save the text without it. Sending an empty report is refused (use Send nothing).
- Take back after Send: `PUT /api/nodes/<id>` with `{"content": "<current text>", "privacy_level": "private"}`. The founder can no longer open it, and it leaves his Shared with you.
- The introduction is read and saved the same way, and shared through `POST /api/cohort/intro {"node_id", "share": true}` (or the normal share step with the member's `circle_id`, followed by `POST /api/cohort/intro {"node_id"}`).
- An introduction the member writes without a draft (no report, No AI, or by choice): `POST /api/nodes/` with `{"content", "privacy_level": "private", "ai_usage"}` (the account's default AI usage), then `POST /api/cohort/intro {"node_id", "share": true}`. `POST /api/nodes/` asks for no AI reply by itself.

## Changes after Peter's feedback, 30 November

- The group has one circle, the founder's, which every member is in and shares with (`circle_id` is the same for everyone; members list it in `GET /api/circles`). Sharing with any other circle one does not own is refused as a circle that does not exist.
- The page at the link answers `for` and `viewer` (the GET reads only); `POST .../waitlist`, sent by the page on load, puts a signed-in account that is not the invited one on the waiting list. X sign-in from it carries `cohort=<code>`; either way only for a live invitation. `POST .../decline` refuses a signed-in account the invitation is not for.
- Admin: `came_through` beside the invitations, `POST .../came_through/<user_id>/activate`, `free_days` on the cohort list.
- The free period's ceiling: `lifts_with_founder`, `spend_cap_lifts_with_founder`, `spend_cap_message`; `user.cohort_waitlist`.

## 7. Round 3 (Peter's notes of 1 December)

### The page at the link

`GET /api/invitation/<code>` while `state` is `"open"` also answers `"has_private": bool`: the letter has a private part. Never its text or its length. `cohort.about` is now the part of the letter everyone invited reads; `letter` the part written for the person. The private part comes only from `GET /api/cohort/me`, to the account that accepted the invitation. Sign in with X from the page with `GET /auth/login?next=/invitation/<code>&cohort=<code>`; back on the page, the invited account (after the terms) accepts with `POST /api/cohort/claim`.

### The invitation object (`GET /api/cohort/me`, `/claim`)

New fields:

```json
{
  "code": "Q2x…",
  "letter_private": "markdown or null",
  "has_question": true,
  "cohort": {"…": "…", "group_about": "text or null", "offers_group": true},
  "reflection": {"node_id": null, "started_at": null, "tip_node_id": null, "tip_is_ai": null,
                 "tip_status": null, "tip_error": null, "tip_is_opening": null, "open": null},
  "report": {"…": "…", "sent_node_id": 150, "redactions": 2}
}
```

- `code`: the person's own link's code (their letter page).
- `has_question`: a question was prepared for the private reflection. The question itself is never answered by any route; it is in the reflection thread's prompt only.
- `reflection`: as `interview`, for the private reflection's thread.
- `report.node_id`: the draft, private, never shared. `report.sent_node_id`: the node the founder reads (made by Send), or `null`. `report.shared_with_founder`: about `sent_node_id`. `report.redactions`: how many parts are blacked out now.
- `booking_url` is `null` where the cohort offers no group.

### POST /api/cohort/reflection/start

Body `{"mode": "text" | "voice"}`. As `POST /api/cohort/interview/start` (the same answers, with `reflection_node_id` in place of `interview_node_id`), under the prompt key `cohort_first_reflection`; open also where the cohort offers no group. Its first message asks the stored question word for word, or Peter's default. 403 `ai_usage_none`: "Your account is set to No AI, so Loore can't hold this conversation."

### Cohorts without a group

`Cohort.offers_group` false: `POST /interview/start`, `/report/*`, `/intro/*` and `GET /page` answer `409 {"error": "This invitation has no group to join.", "code": "cohort_no_group"}`, and so do the founder's `call_done` and `admit`. `user.cohort.report_step_done` is `true` for such an invitation.

### The report by redaction

- `GET /api/cohort/report/redaction` → `{"redaction": Redaction}`:

  ```json
  {"text": "the draft, or null", "ranges": [[12, 20]], "free_text": "",
   "version": "3.140:0.-", "draft_node_id": 140, "written_by_loore": true,
   "shared_with_founder": false, "cleared": false}
  ```

  `ranges` are `[start, end)` in code points of `text` (the web converts from UTF-16). `version` is the token a change or a Send must name. `cleared`: redactions made on an earlier version of the draft (edited elsewhere) were dropped now; say so once. A draft or free section that was deleted is forgotten here.
- `PUT /api/cohort/report/redaction` with `{"version"}` and any of `{"add": [start, end]}` (black out), `{"ranges": [[…]]}` (the whole list: Restore, Restore everything) and `{"free_text": "…"}` (at most 10,000 characters; empty removes it). Ranges are cut to what may be blacked out (never a line break or the markdown markers that open a line) and merged where they overlap or touch. → `{"redaction": Redaction}`. Errors: 409 `cohort_report_changed` ("Your report changed in another window. Check it again, then send.", with `redaction`: the state now), 400 `cohort_redaction_invalid` ("That part of the report is no longer there. Reload the page."), 409 `cohort_no_draft`, 400 `cohort_free_text`, 409 `cohort_report_sent` (sent already).
- `POST /api/cohort/report/send` with `{"version"}`: the server builds the text (every redacted character `█`, U+2588, line breaks kept; the free section word for word under `## Anything else`), writes it into a new node of the person's own and shares only that node with the founder. One-off: afterwards 409 `cohort_report_sent` ("The report has been sent. It can't be changed or sent again.") from Send, the redaction route, the draft route and `/skip`. Other errors: 409 `cohort_report_changed` (with `redaction`; also when the redactions no longer fit the draft), 409 `cohort_drafting` ("Loore is writing a new draft. Send it when it is ready."), 400 `cohort_report_empty` ("There is nothing to send yet. …"), 409 `cohort_no_report`, 409 `cohort_no_founder`, and the Circles share step's own answers.
- `POST /api/cohort/report/draft`: `{"regenerate": true}` over a draft with redactions needs `"discard_redactions": true` and the page's `"version"` (else 409 `cohort_redactions_exist` / `cohort_report_changed`); the redactions go when the new draft is saved. `{"blank": true}` makes no node: the free section is the report.
- There is no take-back route. The person's own entry menu (Edit → Only me, delete) on the sent node still works and takes the founder's access away; the page then says so and offers nothing to send again. The sent node's text can't be changed: `PUT /api/nodes/<id>` answers `409 {"error": "A sent report can't be changed.", "code": "cohort_report_sent"}` for a new text (COHORT_V1 on).
- A refusal that dropped the redactions (the draft was edited elsewhere) answers `409 cohort_report_changed` with "Your draft changed since you blacked parts of it out, so those parts are no longer marked. Check it again, then send." and `redaction.cleared: true`; the page shows that until the person blacks out again or dismisses it.
- "Share also the discussion" (`share_path`) from an interview or reflection thread never shares the thread's prompt.
- `POST /api/cohort/intro/draft` drafts from the report as sent, up to the length of the redacted draft kept at Send (`report_sent_body_chars`; the free section is left out), bars marked `[redacted]`, only while the founder reads it.

### The profile banner

`user.cohort` gains `profile_seen` (false while the profile page visit still counts) and `profile_banner` (show it now: after the first reflection or interview, for an account that accepted an invitation and has a prepared profile). `POST /api/cohort/profile-seen` ends it for good: `{"profile_seen": true, "profile_banner": false}`. `user.cohort.offers_group` says whether the group is offered.

### The founder's routes

`Cohort` gains `group_about` and `offers_group` (both settable by `POST`/`PUT`; `offers_group` must be `true` or `false`). `AdminInvitation` gains `letter_private`, `first_question` (his own words; these routes are his alone) and `reflection_started_at`; the state `reflection_started` ("Reflection begun"). `POST /invitations` and `PUT /invitations/<iid>` take `letter_private` (up to 20,000 characters) and `first_question` (up to 2,000); `PUT` changes only the fields present, and only before the invitation is accepted.

