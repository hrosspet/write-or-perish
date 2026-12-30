# Android app: progress and hand-off

The milestone log of the Android app (design: `docs/ANDROID-APP.md` §9), the
differences from the iPhone app, the decisions taken while building, and the
known gaps. Where this file and the code disagree, the code wins; where the
code and the iPhone app disagree on what the app does, the iPhone app wins
(the design's precedence rule).

## How it is checked

- Every change runs `.github/workflows/android.yml`: the Terms text check,
  the wrapper check, the JVM tests (`:core:test`), the Robolectric tests
  (`:app:testDebugUnitTest`), the debug build and lint.
- **Two emulator runs, no phone yet** (below; a live call has its own walk, "A
  live call"): the screens on 2026-12-10,
  recording, Voice and reply audio on 2026-12-11; and a short look at the
  Log's plus on 2026-12-11 ("The Log's plus"). The look follows the
  iPhone's code (tokens, sizes, paddings); the screens were looked at on the
  emulator, not compared with the iPhone's side by side. The device list is
  in `README.md` ("Only a real phone can test").

## First emulator run (2026-12-10)

A debug build on an Android 17 (API 37) Google APIs emulator, arm64, 1080 ×
2400, against the local Docker backend (`10.0.2.2:5010`), signed in as the
test user (user 5). Nothing that calls a model or speech was used (the local
backend has real provider keys): entries and replies were written with AI
usage None.

**Works:** sign-in with a pasted link; the stored sign-in across a
force-stop and an emulator reboot; Logout (the server's logout is called,
the stored record is deleted, a relaunch shows the sign-in screen). The Log,
opening a thread, Back. Write New Entry (craft mode) and an inline reply,
both Private / None: the stored rows (checked by id, metadata only) have the
privacy and AI usage the selectors showed, no model request was made, and
the reply's server draft is deleted after Send. A reply draft survives the
process being ended in the background (its text; the AI usage goes back to
the reply's default, as on the web and the iPhone: drafts keep text only).
Typed text survives rotation, dark mode, font size 200 % and tab switches
(the reply form, the Todo conflict question, Account's email field). Todo:
another client's change while the editor was open gives the three choices,
the question survives a rotation, "Show the newest list" shows the newest
text with "Your text, not saved" below. An artifact changed by another
client: Save is refused, the note and "Copy my text" show, the server keeps
the other client's text. Export: the chooser offers
`loore-export-<date>.txt`; `cacheDir/share/` is empty after the next launch.
Light and dark, and 200 % font, on every tab.

**Fixed (each with tests):**
- Android 17 reaches a local-network address only with the runtime
  permission `ACCESS_LOCAL_NETWORK`; without it every request of the debug
  build to `10.0.2.2` hung ("Signing in..." forever). Debug builds declare it
  (debug manifest only) and ask for it on the local backend. Release builds
  never ask.
- After Android ended the process in the background the app came back on
  Home, not on the screen the person left (design §3.1). The tabs' stacks
  now come back for the same account (not Voice, Glean screens, the confirm
  pages or web pages).
- At 200 % font the tab labels broke inside words ("Artifac / ts"). They now
  grow up to 1.3 times and stay on one line.

**Not checked on the emulator in this run:** anything that calls a model or
speech (the second run below did part of it); Account's confirmation-link
paste field (it shows only after a confirmation email is sent, and the
local backend sends real mail); the Terms and waiting-page gates (they need
the test user's state changed outside the app); Delete my account;
TalkBack; a real phone's Keystore, predictive back and gesture navigation.

## Recording, Voice and reply audio on the emulator (2026-12-11)

The same emulator, started headless with `-no-audio` and an AVD with
`hw.audioInput=no`: the Mac's microphone and speakers were never used and
nothing was played aloud. The app recorded from WAV files (made with
`say -o`, 48 kHz mono) through the debug extra `loore.audioFile`, or from
the emulator's virtual microphone, which gives silence; the microphone and
notification permissions were answered in the app's own prompts or with
`adb shell pm grant`/`revoke`.

**Against a stub of the streaming endpoints** (a Python server on
`127.0.0.1:5021`, reached as `10.0.2.2:5021`, passing everything else to the
local backend except the routes that would call a provider, which it
refused): the init fields (privacy, AI usage, label, device key); 15-second
chunks, chunk 0 with the init segment and the rest without; a 40 s file in
three chunks; the chunks joined with the server's own
`concat_fragmented_media` and probed with ffprobe (durations match);
Pause, Resume and Stop from the notification; chunk uploads refused with
503, retried, and sent later by WorkManager with the app in the background;
a recording left mid-way, then Discard and Continue in the recovery banner
(Continue claims the next numbers and starts a new init segment); leaving
mid-recording (queued, then released); a refused microphone (the toast); a
simulated call (`adb emu gsm call`: the recording held, the texts and the
notification, then Resume).

**Against the local backend, paid** (approved by Peter: at most 2 USD, small
models; the test user's model set to GPT-6 Luna in Account; the test user's
total in the local cost log went from 3.6326 to 3.7040 USD, so 0.07 USD):
- Voice: transcription, the reply, the thinking cue's state (no sound out),
  the reply's speech streamed into the player, a follow-up turn chained
  under the first, an interruption, a reply with a Todo proposal (the card
  under the player; a tick saved to the reply with `PUT`), the second
  conversation's notification buttons, a whole turn with notifications
  refused (the service still in the foreground, its notification hidden),
  Voice Mode from a thread (the reply and its card played again), a memory
  change (the model wrote it directly: no approval was asked, so the
  approval dialog in Voice was not reached).
- Writing: a typed entry with the automatic reply; LLM Response; dictation
  in Text mode (it stopped at the file's end, the transcript came into the
  form, Save audio offered `loore-dictation.m4a`, Send saved the entry
  through `save-as-node`); a dictation cut by ending the process came back
  in the Voice page's recovery banner and was discarded.
- Reply audio: a short reply's speaker (`POST …/tts`, the chunks streamed
  into the mini-player), its download (`node-<id>-tts.mp3` in the share
  sheet), Listen on the Profile (its speech and chapters) and on a saved
  reference (generated).
- Account → Voice: the cue level stored on the device.

**Fixed (each with tests):**
- Starting the foreground service with the microphone type without
  `RECORD_AUDIO` (the debug file) threw and ended the app: the type is now
  added only with the permission.
- A relative chunk-upload URL threw inside OkHttp and ended the app: uploads
  resolve paths on the backend, and an unexpected error gives the chunk up
  instead of ending the app.
- The notification stayed on "Thinking…": Android drops updates past five a
  second; updates are now merged (at most one per 300 ms) with a steady
  clock.
- A refused microphone said nothing: a toast says how to turn it on.
- The reply's speech did not play ("Network error loading audio"): the
  stream's chunk paths are now made absolute.
- The second conversation's notification buttons answered "Loore was closed
  in the meantime": a service stop cleared their receiver.
- A dictation test failed on CI only (the stream ended before finalize was
  answered).

**Not tried:** a change waiting for approval in Voice (not reached; the
tests cover it); Glean in Voice, imports that build a profile and profile
generation (not allowed in the paid round); the 59-minute warning and the
two-hour limit (unit tests only); a WebM recording's MP3 and a recording's
download (no such node); the 30-minute idle stop; Sign in with X (the local
callback). **Needs a real phone:** the list under "Only a real phone can
test" in `README.md` (locked screen, background, Bluetooth, calls, other
makes' battery rules, an hour-long recording).

**The fourth review's fixes, against the stub (no paid calls):** with a
chunk refused, More's Logout asked in its words and "Stay logged in" kept
the chunk; with the stub stopped, the unreachable screen's Sign out asked
in the every-account words. With the session folder made unwritable
mid-recording (`chmod 500` through `run-as`), the recording stopped with
the full-storage message and the two chunks the storage could not take
reached the stub from memory (all three joined, 30.4 s). A dictation's copy
grew in `no_backup/dictation-audio` as it was recorded, Save audio offered
it, and it was gone after Text mode closed. During a recording the
notification held three button intents, none after the conversation
ended. Admin left the web-flow marker; after the process was ended the
next launch removed it. The bookmarks JSON reached the stub as a multipart
file part. Not tried: a 401 mid-dictation (unit tests), and the unlock
before Record or Glean from the notification (it needs a reply, which the
stub refuses).

## M1 — Sign in and the Log (built)

- **Project:** two modules, `:core` (Kotlin on the JVM, no Android imports)
  and `:app` (Compose); AGP 9.5.3 with built-in Kotlin, Kotlin 2.5.0, Gradle
  9.9.4, compile and target SDK 37 (37.2), minSdk 31; package `org.loore.app`.
- **Networking** (`core/net`): `ApiPath` with the trailing-slash rule;
  `ApiError` with the iPhone's mapping and events (401 → sign out, 402 spend
  cap / subscription required / no subscription, 403 not approved or not
  active); `ApiClient` on OkHttp with an in-memory cookie jar, `Accept`,
  `X-Timezone`, `X-Loore-Client: android`, `User-Agent: Loore-Android/<v>
  (Android <release>)`, redirects followed only under `/api/`, polls with
  `Cache-Control: no-cache` and 10 s, 60 s otherwise.
- **Sign-in** (`core/auth`): `MagicLink` (paste parsing, the verify
  redirect, landing pages, the invite question #439), `CookieVault` (the
  sign-in record, 30 days or the `remember_token`'s expiry), `AuthService`
  (send, verify with redirects off, continue or cancel the invite, logout).
- **Session store** (`app/state`): the record is AES-256-GCM encrypted with
  a Keystore key per environment (`KeystoreKeyProvider`, usable while the
  phone is locked), in `noBackupFilesDir/auth/` (`EncryptedFileStore`).
- **State** (`core/state`): `AppState` with the iPhone's launch order
  (restore, `GET /api/dashboard/?profile=0`, choices kept per account,
  craft-mode mirror, spend cap, payments, time zone, landing page), the gates
  (`Gates.rootScreen`), sign-out, the API events; toasts; signals; the router.
- **Design system** (`app/designsystem`): the colour tokens (dark and light),
  Cormorant Garamond and Outfit with the iPhone's sizes in `sp`, spacing,
  radii, buttons, the page header, tags, toasts and banners, the logo, line
  glyphs drawn for the app.
- **Screens:** sign-in (email, sent, paste; About links), launch, unreachable,
  the tab bar (Home, Artifacts, Log, Commons with the flag, More) with one
  stack per tab and system Back, the Log (paging as the last card appears,
  pull to refresh, reload on `nodeCreated`/`logChanged`), More with Logout.
- **Debug:** `loore.environment`, `loore.sessionCookie`, `loore.theme`, read
  only from the debugger, once per marker (README "Debug launch extras"),
  never from a launch out of Recents or a re-created screen; the session
  cookie only for the local backend, never stored.

## M2 — Shell, gates and reading a thread (built; review fixes)

After the second review (PR 876): the debug launch options are accepted
only from the debugger and only for the local environment; the session
store deletes the sign-in only when its tag fails and replaces a broken key
once; the Updates sheet keeps a typed poll answer; after sign-out, Android
accepts no sign-in cookie until the next sign-in begins; CI checks the Gradle that writes the
wrapper jar; backups leave the web views' store out.

- **Thread, read-only:** `GET /api/nodes/<id>` parsed to a JSON tree and
  built without recursion (tested 3,000 levels deep); ancestors, the focal
  card with its system-prompt line, the reply tree flattened depth first
  with the iPhone's indents and separators; the scroll to the focal node after
  600 ms; "This entry isn't shared with you…" for 404/403.
- **NodePrefetch:** nodes open without a loading page (fetch while the screen
  stays, a spinner, open on arrival or after 2 s, cancelled by another open or
  by a changed screen; the page takes the fetched node once within 10 s).
- **Markdown basics:** commonmark-java (GFM tables, strikethrough, task
  lists), rendered in Compose: paragraphs with single newlines as line breaks,
  headings (the iPhone's sizes), emphasis, strong, strikethrough, inline
  code, links through the router, lists and task lists, block quotes, code
  blocks, rules, tables; selectable. The content split on `{quote:N}`,
  `{quote_ext:N}` and the `{user_*}` placeholders, the guidance markers.
- **Links:** `AppRoute` parsing and `Router.open` (tabs, tab roots, Voice
  bringing its thread to Home, Commons without the flag, public pages and
  outside links in Custom Tabs, `mailto:` to the mail app, other schemes
  ignored); permalinks `/@user/slug` resolved for signed-in members.
- **Gates:** Terms (the full text, version 2.0, checked against
  `TermsModal.js` by `scripts/check_terms_text.py`; "I Agree"), the waiting
  page, No subscription, Account not active, the restore question and the
  "deleted" page (#269), unreachable.
- **Updates sheet:** notifications, polls (no thanks, later, write my own,
  draft with AI with the 5 s poll, send), changelog with markdown; Later /
  Got it / Take a look as on the iPhone; once per launch, never over Terms.
- **More:** Import data, Admin (admins), Account, My public page, References,
  Light mode, Craft mode (with its dialog and toasts), Prompts (craft), About,
  Logout.
- **Account basics:** username (rules and save), email, X, subscription or
  plan (the state only), default privacy, default AI usage, craft mode, AI
  Preferences, the version line with the environment switcher (debug).
- **Debug:** `loore.route`, `loore.skipUpdates`; the switcher signs out,
  stores the choice and restarts the app.

## M3 — Threads and writing (partly built)

- **Writing form** (`NodeFormModel`, `DraftAutosaver`, `NodeForm`): initial
  privacy and AI usage as the iPhone (the edited node's; the remembered
  choice for new top-level entries; the parent's for replies, read when the
  form opens; a choice made before that answer arrives stays; someone else's
  public parent locks the reply to public); the selectors in craft mode with
  the iPhone's words, no Train for X posts (#689); Write New Entry's Agentic
  Reply and Auto-generate (locked off for public and circles entries).
  Server drafts: saved 1 s after typing and every 3 s, one save at a time, a
  delete waiting for a save on its way (#425), saved when the form leaves the
  screen and from `ON_STOP` (since A.246 more, below); an edit draft older than
  the entry offered, never loaded over it (#761, #766), the edit's
  `base_content` and the
  newer-version refusal (#799). The send order: content required,
  Regenerate audio?, Apply to replies too?, the 100,000-character cap and
  Long entry, This reply will be public (with Don't show this again); Not
  public yet (409 `quotes_not_public`). Bodies of `POST /api/nodes/`,
  `PUT /api/nodes/<id>`, `POST /api/textmode/start` and the automatic reply
  request as the iPhone sends them (tested field by field).
- **Text mode (typed)** and **Write New Entry** (the Log's plus since
  2026-12-11, below; More, craft mode, before).
- **Thread actions:** kebabs (Reply for everyone; Edit and Delete for the
  owner, an AI reply's owner being who asked for it), the Reply and Edit
  Text sheets, "Edit prompt for this thread only?", Delete with replies or
  not, the delete-impact question under a system-prompt root, the nearest
  live ancestor or Log/Commons afterwards, Pin (owner, not private),
  checklist ticks and "+" saved over the shown text (#795), "Only you see
  this reply", the Auto-generate switch (craft mode; locked in shared
  threads).
- **AI replies:** LLM Response with the model picker (only a picked model is
  sent, #791), the automatic reply after an entry (off in shared threads, off
  with the toast when AI usage is None on the chain), watching a pending
  reply (`llm-status` every 2 s, 15 s in a batch; the stream's text so far),
  continuations, failures back to the entry, long threads (#648: the notice,
  the limit with "Start a new thread").
- **The Log's menu** (Rename thread, Delete thread) and **Search** (debounce,
  Semantic / Keyword for admins, dates, "Show more", "Search needs AI").
- **Tool approvals:** "N changes wait for your approval · Review" and
  "Approve changes?" (opens by itself after the first load and after a reply
  finishes; Reject / Approve per call; Later decides nothing). The artifact
  diff shows every line; the iPhone folds unchanged runs (LineDiff, M8).
- **Proposals:** `ProposalParser` (ported with all its cases) and the card
  under an AI reply: Todo changes with ticks that move items, the priority
  order, the GitHub issue, feedback and shares, each accept button's request
  and its state kept in `tool_calls_meta`; "Apply again" when retryable.
- **Markdown:** quote cards (`resolve-quotes`, again only when the markers
  change), GFM autolinks (a port of `AutolinkScanner`), the owner's task
  boxes ticking in place (#795); bare node links show the node's title
  (`NodeTitleStore`: one request per frame, 50 ids, kept for the session);
  images through Coil on the app's OkHttp client (Loore's `/media` loads,
  any other image is a placeholder that loads when tapped); the clipper's
  linked images repaired; code blocks with Copy; `{user_*}` placeholders as
  the collapsed cards with what the model received. Selection: one
  selection container per document, so it crosses paragraphs; its copy
  format and the link menu need a phone to check.
- **Reference cards in a reply** (the owner's): the card opens the
  reference's page; opening the original marks it read; ⊕/⊖; Mark as read /
  unread; on a gleaning's pick the pick's verdict pair (#502) and the
  bookmark that saves it to the references. A proposal's Todo rows have the
  row "+" (the iPhone does not reorder the priority order).

## M4 — Home, Glean and References (built, Text path)

- Home's greeting and cards: Reflect and Glean with the Voice / Text switch
  remembered per card, or Voice, Text and Share without Glean. Voice opens
  the Voice screen.
- **Glean:** the Glean button and its source picker, "Glean for this
  reflection", the gleaning's head on the system prompt, picks read and
  marked, the empty day, the Glean card's sources on Home (with two or
  more), one gleaning per node at a time across the session.
- **References:** the list (paged, delete) and a reference's page (read
  mark, feedback); since 2026-12-11 the plus with Save a link and a PDF
  someone else wrote ("The References plus" below).

## M8 — Workspace and account pages (built, except Import)

- **Account:** email changes (send, resend, cancel, remove with X, paste
  the confirmation link), the default model picker, External references and
  Public sharing, the Glean switch, "Start from your tweets", and **Delete
  my account** (the section, the dialog with the typed username, the
  emailed link pasted or opened as `/confirm-account-deletion`, scheduled →
  the deleted page). The section shows on the waiting, no-subscription and
  not-active pages too.
- **Workspace** (the Artifacts tab): the bubble row (Profile, Intentions,
  Todo, built-in kinds, custom kinds by title, "+"), long press Edit and
  Delete (#603), the unsaved-changes question when leaving an edit.
  - **Todo:** sections, ticks and the row "+" saved on the shown version
    (#795, undone with the iPhone's toast when refused), quick add to Today
    (re-fetch, one retry on the newest list, #430), the editor's Save with
    the revision it opened on and "Save mine anyway / Show the newest list
    / Keep editing" (#476) with the person's text kept below; reloads on
    `todoChanged` and on return to the foreground.
  - **Artifacts:** built-in, custom and unknown kinds, Intentions as entries
    (`IntentionsParser` ported with its tests), the create form (kind slug,
    description required), Save with `base_content`: when the artifact
    changed since the form opened nothing is saved and the text stays with
    "Copy my text" (#799); delete; a deleted kind's link says so.
  - **Profile:** the meta line (source mix), Save on the version the edit
    started from, "A new version arrived" and "Regenerate audio?", and the
    app-wide generation watcher (`/api/export/profile-progress`, 60 s / 5 s,
    a late merge, the outcome toasts).
  - **Version history** for all of them: `LineDiff` (the web's diff and
    jsdiff's word diff, ported with their tests), Changes (n) / Full text,
    folds, Revert.
  - **Prompts** (craft mode): the list, a prompt's edit, the default banner,
    the file default as v0.
- **Welcome**, **Confirm email** (`/confirm-email`), the **prefill consent
  card** and the **starting point** (#698) on Welcome, the waiting page and
  No subscription.
- **Export:** Export data (More, craft) and Download your data (No
  subscription, Account not active) stream `GET /api/export/threads` into
  `cacheDir/share/` and open the system chooser through a `FileProvider`
  limited to that folder; the folder is emptied at launch and at sign-out.
- **Share** and **Commons** (approved accounts with sharing on).

## Import (built)

Port of the iPhone's `Features/Import/` (§3.31), opened by
`AppRoute.ImportData` (More → Import data, Welcome's "Import data", links to
`/import` and `/import#x-bookmarks`, which scrolls to the X card after 0.5 s).
Logic in `:core` (`feature/Import.kt`, `ImportFiles.kt`,
`ImportReferences.kt`), screens in `:app` (`feature/importdata/`). Tests:
`ImportTest` and `ImportReferencesTest` (48, the iPhone's `ImportTests`,
`ImportPrivacyTests` and `ClipperTokenCopyTests` cases plus the Android file
handling), `ImportScreensTest` (9, Robolectric).

- **Archives:** Claude, ChatGPT, Markdown, Tweets; the Storage Access
  Framework picker (`OpenDocument`) offers zips. The picked file is copied to
  `cacheDir/import/import-<uuid>/` in 1 MB chunks ("Reading…"); Claude and
  ChatGPT then extract `conversations.json` / `conversations-N.json` (ChatGPT
  also `sectioned_conversations.json` and `group_chats.json`), else the
  largest `.json` whose first byte is `[` and last `]`, with
  `java.util.zip.ZipFile` from the copy ("Extracting…"); Markdown and Tweets
  send the zip as `zip_file`, Claude and ChatGPT the extracted files as
  `conversations_file`, as `multipart/form-data` streamed from the files
  (OkHttp `MultipartBody` of `asRequestBody` parts, 300 s). Over 200 MB:
  "This file is larger than 200 MB, …" (ChatGPT: the iPhone's
  conversations.json message).
- **Confirm dialog:** the counts and notices, Include replies, separate
  entries or one thread, date ordering, the privacy line in place of the
  privacy choice (#677: always `private`), AI usage starting at the account's
  setting each time (#593) and sent as shown. `POST …/confirm` (90 s) with
  its JSON written to a file and uploaded from it (Markdown's files come back
  in it); 409 `deleted_content_matches` → Restore / Keep it deleted / Cancel
  import; 502, 504 or a timeout → the "check your Log" message; a `task_id`
  → `GET /api/import/status/<id>` every 1.5 s, "Lost track …" after 10 min
  without progress; Close while it is polled → "The import continues in the
  background …". Import Finished: the counts (messages for Claude and
  ChatGPT, with the archive's line), the notes (#638, #689, #677), the rebuild
  question (#625; Keep sends nothing); OK reads the user again, tells the Log
  and starts the profile watcher when a build was handed off.
- **Import References** (since #870, 2026-12-11, References' "Add from
  other sources", below; the counts line and "View references" went with
  the move): Community Archive
  (the trimmed handle, then the counts every 5 s, 12 times); the X card's
  four states, Sync bookmarks (status every 3 s, up to 20 times), Connect /
  Reconnect X; bookmarks JSON (craft mode, or without direct sync, review 4,
  finding 7): copied to the cache in pieces, at most 200 MB (the archives'
  limit; the route takes a request of up to `UPLOAD_MAX_BODY_BYTES`,
  201 MB), and sent from disk as the form's `file` part, which the server
  reads as the JSON body; a file that does not start as JSON is not sent;
  the Chrome
  clipper card (External references on): install steps with
  `chrome://extensions` copied on a tap, the tokens with Revoke, Create token
  and the one-time token dialog (no Back or outside close).

**Decisions:**
- The import's model is kept for the sign-in session (`rememberKept`): a
  rotation or a tab switch keeps the dialog, its choices and the progress; an
  upload or a poll goes on while the page is closed and shows its dialog when
  the page opens again. Sign-out cancels it. The work folders are deleted when
  each step ends, at launch and at sign-out.
- A Markdown or Tweets copy stops as soon as it passes 200 MB (the same
  message, without copying a larger file whole first). Claude's and ChatGPT's
  zips are copied whole (only what is extracted counts), and extraction stops
  as soon as everything extracted passes 200 MB; when the fallback's only
  array is too large, the message is "too large", not "not found".
- "Reading…" is a stage of its own while the copy runs (the iPhone reads the
  file in place and has none).
- The confirm dialog and the deleted-content question do not close with
  Back or a tap outside (the analysis would be lost; the iPhone's dialog has
  no backdrop close either). Import Finished closes with a tap outside, as OK.
- An OkHttp timeout (the transport error's text says "timeout" or "timed
  out") counts as the iPhone's `NSURLErrorTimedOut`.
- The picker offers `application/zip`, `application/x-zip-compressed` and
  `application/x-zip`; bookmarks `application/json`. The importer whose
  picker is open is also saved in the screen's state, so a pick that returns
  after Android ended the process still knows its importer.
- **Clipper token copy:** the clip is marked sensitive
  (`ClipDescription.EXTRA_IS_SENSITIVE`) and labelled; 5 minutes later it is
  taken off the clipboard if it is still the token (label and timestamp); a
  clip copied after it is left alone. Android lets an app read the clipboard
  only while it is in front, so when Loore is in the background then, the
  check runs when Loore comes back. The line after the tap says "Copied.
  Loore takes it off the clipboard after 5 minutes." (iPhone: "It stays on
  the clipboard for 5 minutes."; Android has no clip expiry and no
  Universal Clipboard).
- **Connect X** opens the X-bookmarks connect in the signed-in web view
  (`XBookmarksConnectSheet`, §3.5); its first frontend landing closes it and
  the card reads `GET /api/external/twitter/status` again. The card also
  reads it again when Disconnect X on Account posts `xBookmarksChanged` (#815).
- The result's `ask_both_providers` is not shown (the iPhone does not show it
  either).

**Needs an emulator or a phone:** the picker with a file in Downloads and
one in Drive (the copy), a real export of each kind against a stub or a test
account (see below), a large archive (time, memory, the cache's free space),
rotation and Back during an upload, a pick returning after the process was
ended, Close while a background import is polled, the clipboard preview
hiding the token (Android 13 and later), the 5-minute removal in front and
in the background, the anchor scroll from `/import#x-bookmarks`, TalkBack on
the dialogs, the largest font. Connect X waits for the cookie web view.
**What Analyze sends:** the analyze step uploads the picked archive before
the confirm dialog (the server keeps it under an `import_token`), as the web
does; nothing becomes an entry before Confirm.
**Paid calls** (read in the backend, nothing was sent to it): the analyze
routes parse and stash the upload and start no task. A confirm can start
profile work (`_profile_after_import`: the profile update or the Batch seed
for accounts that build profiles, when the import adds writing AI may read),
and "Rebuild my profile" starts a rebuild. Community Archive fetch and Sync
bookmarks start fetch tasks; new references are embedded by the periodic
sweep. All tests here run against a stub server on 127.0.0.1.

## Sign in with X and the signed-in web views (built)

Design §3.5 and §3.6; nothing of it was tried on an emulator or a phone yet.

- **Sign in with X** on the sign-in screen (start and email steps): the
  button with X's logo and the iPhone's note, the error line at the top of
  the card. The web view starts at `<backend>/auth/login?next=/profile` with
  an empty cookie store; the first navigation to the frontend origin whose
  path is not under `/auth` or `/api/` is cancelled and ends it.
  `/login?error=<code>` shows that code's message; otherwise the backend's
  `session` and `remember_token` are read with `CookieManager.getCookie` and
  become the app's sign-in (none → "Sign in with X did not finish. Please
  try again."), dated now + 30 days; `/account-restore` gives the restore
  question, any other page opens Home.
- **Connect X** (Account, when X is not connected): `<backend>/auth/x/connect`
  with the app's cookies copied in; the landing's `x_login=` (linked,
  cancelled, failed, wait, other_x, taken, taken_placeholder) or
  `/prepared-account` gives the iPhone's message under the X row, then the
  user is read again.
- **Disconnect X** (Account, X sign-in with an email): `GET /api/account/data`
  first; with an X bookmarks connection the question "Disconnect X?" (stop
  the sync too, keep it, Cancel), otherwise at once; `DELETE
  /api/dashboard/x`, with `{"end_bookmark_sync":true}` only for the first
  choice; the web's message; the user's X fields, the deletion notes' X flags
  and `AppSignals.xBookmarksChanged` (for Import's card) follow.
- **X bookmarks connect** for Import: `XBookmarksConnectSheet(app,
  onLanding: (String) -> Unit, onClose: () -> Unit)` in
  `app/feature/web/WebFlowSheet.kt` opens
  `<backend>/api/external/twitter/connect` with the app's cookies and ends on
  the first frontend page (`/import?x_connect=ok|failed`); the caller reads
  `GET /api/external/twitter/status` again in `onLanding`.
- **Admin** (`WebPresentation.Kind.AUTHENTICATED`) opens `<frontend>/admin`
  in the web view with "Done", no longer in Custom Tabs. It stays on the
  environment's hosts and the four flow hosts (Stripe checkout and billing,
  twitter.com, x.com, https only); any other site opens in Custom Tabs.
- **Where the X flows may go** (review of e87bbb2b, widened 2026-12-11):
  the environment's backend and frontend hosts, and over https x.com,
  twitter.com and any subdomain of either (`SessionWebFlowHosts.isX`; X's
  sign-in steps move between their subdomains and cannot be tried against
  X here). Not t.co. Any other site opens in Custom Tabs and the flow stays
  open, and when a step of the flow itself left that way (a main-frame
  navigation the rule sends out) the sheet says "This step opened in your
  browser. Come back and try again, or sign in by email link." (the connect
  flows say the first two sentences) until the next page starts loading in
  the sheet; the web view shows no address, so it never shows another
  site's page. Frames inside X's pages (a captcha) are not checked. The
  app's session cookie goes only to the environment's own host.
- **X accounts that sign in only with Apple or Google** cannot use Sign in
  with X in the app: X shows that step as a popup, which the web view does
  not host. They sign in with the email link.
- **Ported from a phone check of the iPhone's Sign in with X (PR 881,
  2026-12-11):**
  - A link that asks for a new window (`target=_blank`, `window.open`; X's
    help and terms links) opens in the browser, whatever its site, and the
    page stays in the sheet with no notice: multiple windows are on, and
    `onCreateWindow` reads the address through a web view made for that
    alone (its first request may start before it is stopped). A window a
    script opens without a tap is refused.
  - A web sign-in is taken only when the cookie header holds
    `remember_token`, which every sign-in sets; the restore landing
    (`/account-restore`) comes with `session` alone. Otherwise the sign-in
    screen says "Sign in with X did not finish. Please try again." On the
    landing the store is read every 150 ms for up to 3 s until
    `remember_token` is there (the restore landing up to 3 reads).
  - Every attempt starts from an empty store, emptied before the first
    load: `WebViewData.prepare` deletes web storage, then removes every
    cookie, and only the removal's answer (after the app's cookies are set,
    for the flows that carry them) starts the load; each flow's web view is
    new and starts with an empty cache. There is one cookie store for the
    whole process (`CookieManager`), never a new store per attempt: on the
    iPhone a new in-memory store per attempt made X's login loop back to its
    login page on the second attempt of one app run. Not tried against X
    here.
  - Connect X and the X bookmarks connect (Peter's iPhone, 2026-12-11:
    after Disconnect X, Connect X in the same run showed X's login again,
    each iPhone sheet having made its own store; "fix the android app as
    well"): on Android they already go through the same `WebFlowSession`
    and `WebViewData.prepare` as Sign in with X, so the process's one
    store is emptied before each attempt, the app's sign-in is set for
    the backend, and the store is emptied again when the flow lands or is
    cancelled. A test now runs each twice in one run, the first landing
    and a third after a cancel, and finds nothing of an earlier X login at
    the start (`WebFlowShellTest`). Needs a phone with X: the README's
    checks.
  - Tried on the emulator against a stub page standing in for X's (served
    at the backend's `/auth/login` by the test stub): the `target=_blank`
    link and the `window.open` button opened the browser and the page
    stayed, with no notice; a link to another site in the page showed the
    notice, which went when the next page loaded in the sheet; a finish that
    set only `session` gave "Sign in with X did not finish. Please try
    again." about 3 s after the landing.
- **Where it lives:** the rules in `:core` (`core/auth/WebFlow.kt`:
  `WebFlow.decide`, `WebLoginRouting`, `SessionWebView.leaves`,
  `SessionWebFlowHosts`; `AuthService.adoptWebLoginCookieHeader`;
  `SignInModel.xSignInLanded`; `AccountModel`'s X part); the shell in
  `:app` (`WebFlowSheet`, `WebFlowSession`, `WebViewData`).
- **The web view:** a full-screen dialog; JavaScript and DOM storage on, no
  JavaScript interface, no file or content access, no geolocation, no
  second windows. Before a flow the cookie store is emptied; Connect X, the
  bookmarks connect and Admin then get the app's `session` and
  `remember_token` for the backend URL, host-only (no `Domain`, so the web
  view sends them to the backend's host and to no other) and without an
  expiry (kept in memory only). The end is detected in `shouldOverrideUrlLoading` (main frame,
  server redirects included). Afterwards all cookies are removed (`flush()`
  once the removal is done), web storage is deleted, the cache and history
  cleared, and the web view destroyed. No URL is logged. Logout already
  cleared cookies and web storage (§3.6); it now flushes after the removal
  has finished instead of before.
- **Tests:** 39 JVM tests (`WebFlowTest.kt`: routing, the session page's
  hosts ported from `SessionWebViewTests`, the navigations and the X flows'
  hosts, the cookie header; `XAccountTest.kt`: the X row, Disconnect X and
  Connect X outcomes ported from `FeaturePagesTests`, and Sign in with X's
  outcomes) and 8 Robolectric tests (`WebFlowShellTest.kt`: the cookie store
  before, during and after each kind of flow, the sign-in sent to the
  backend's host only, the page's dialogs, the re-attached web view, the
  sign-in screen's button and sheet, the Account row and the Disconnect X
  question).

**Decided while building (differences from the iPhone):**
- A rotation keeps the page: the web view is kept for the sign-in session
  (`SessionModels.keep`) and re-attached to the new Activity through a
  `MutableContextWrapper`; whether a sheet shows is kept in `SignInModel`,
  `AccountModel` and the router. The iPhone's sheets survive rotation by
  themselves.
- System Back goes back in the page's history, then closes as Cancel or
  Done (the iPhone has the swipe back in Admin only).
- Links with an app's scheme (`intent:`, `twitter:`, `mailto:`) are not
  loaded: a web view cannot open them.
- A page's `alert`, `confirm` and `prompt` show nothing and `confirm()`
  answers false, as on the iPhone, whose web views have no UI delegate
  (decided in the review of e87bbb2b). So Admin's actions that ask
  with `confirm()` first do nothing in the app, on both phones.
- When the web view's page process ends (memory, a crash), the flow closes
  as Cancel would instead of the app ending with it.
- The web view may write the flow's cookies, the app's sign-in included, to
  its store on disk (review 4, finding 6). A flow leaves a marker in
  `noBackupFilesDir` while it is open, removed once its store is emptied; a
  launch that finds the marker (the process ended mid-flow) empties the
  store first. A launch without it does not load the web view. Sign-out
  empties the store as before.
- On Android the X sign-in pages stay on Loore's and X's own addresses;
  other links open in the browser (above).

**Trying it against the local Docker stack:** the backend gives X
`FRONTEND_URL` + `/auth/twitter/authorized` as the callback
(`backend/oauth.py`), `http://localhost:3001/…` in the local container, and
the bookmarks connect uses `X_REDIRECT_URI` on `localhost:5010`. On the
emulator `localhost` is the emulator itself, and a session cookie set for
`10.0.2.2` is not sent to `localhost`, so with the default local URLs no X
round trip can come back. Both work only after `adb reverse tcp:5010
tcp:5010` and `adb reverse tcp:3001 tcp:3001` with the local URLs set to
`http://localhost:5010` and `http://localhost:3001` (the environment
switcher), and only if X accepts that callback for the local key (registered
on X's side, not visible here). Opening either X sheet makes the backend ask
X for a request token. Admin needs no X: `--es loore.route /admin` opens the
web page for any signed-in account (the More row is for admins only).

## Voice turn (built and wired)

Ported from `ios/Loore/Audio/Voice/` and `Features/Voice/` (design §3.10,
§3.13, §3.15 controller part, §3.23, §7). The audio center
(`app/audio/AudioCenter.kt`, next section) constructs it, implements its
interfaces, and Home's Voice card, the thread's Voice Mode and the lock
screen's Record open it.

- **Core, `org.loore.core.voice`:** `VoiceTurnController` with the iPhone's
  states, flags, generation counter, timers and numbers (record, stop,
  finalize, transcript, the reply's poll with the TTS attach rule, stream
  chunks, chapters, chains, drains, reconcile, failures and the error sound
  after the queue, the thinking cue's budget per wait, the approval
  announcement and dialog, Glean in Voice, refusals said aloud,
  interruptions, the 59-minute and two-hour messages, continue recording
  with its claim, leaving mid-recording), `VoiceTiming`,
  `VoiceRouteParameters`; the interfaces `VoiceBackend`, `VoiceRecording`,
  `VoiceQueue`, `VoiceAudio`, `VoiceNotices` and `LocalNotice`;
  `LiveVoiceBackend` on `ApiClient` and `SseClient` (new routes in
  `VoicePaths`), with the refusal clip's request; `VoiceApproval`,
  `SpokenRefusal` with `RefusalVoice` (which sentence, clip or device speech;
  the sentences copied from `backend/utils/voice_refusals.py`), `VoiceAIBlock`
  with `VoiceAvailability`; the payloads (`VoiceModels.kt`); `VoiceApprovals`
  (the Voice dialog's model wired to the conversation, the iPhone's
  `AudioCenter.makeVoiceApprovals`; `ToolApprovalsModel` gained
  `onPendingChanged` and a movable `nodeId`); `VoiceScreenModel` (the screen's
  logic from `VoiceView.swift`) with `VoiceScreenHost` and
  `VoiceScreenChecks`. `LLMStatus` reads `tts_task_status` and
  `tts_streaming`.
- **App, `org.loore.app.feature.voice`:** `VoiceScreen` (the wrapper that
  observes the model) and `VoiceScreenContent` (drawing from a
  `VoiceScreenState`), `VoiceVisuals.kt` (ECG line, 24 bars, pulsing dot,
  round buttons). The approval dialog takes "Open the thread" in place of
  "Later" on Voice.
- **Threading and time:** the controller is used on the main thread and runs
  its jobs on a child supervisor of the scope it is given (the main
  dispatcher, not `Main.immediate`). Its clock is a `now()` function in
  seconds and every wait is a coroutine `delay`, so the tests drive every
  timer in virtual time (`kotlinx-coroutines-test`).
- **Tests (218):** core 203 — `VoiceTurnTest` 123 (121 of the 122 cases of
  `VoiceTurnTests`, the chapter titles being in `VoiceModelsTest`; plus a
  leave right after the tap, and the snapshot),
  `VoiceApprovalTurnTest` 11, `VoiceLimitAndApprovalTest` 3,
  `VoiceRefusalSpeechTest` 18, `SpokenRefusalTest` 7 (the sentences,
  `RefusalVoiceTests`, the waiting change's words), `VoiceAIBlockTest` 10,
  `VoiceModelsTest` 8 (payloads against the shared fixtures, chapter titles,
  `ResumedSessionTotalsTests`), `LiveVoiceBackendTest` 12 (every route's
  method, path and body against a local test server), `VoiceApprovalsTest` 2,
  `VoiceScreenModelTest` 9; app 15 — `VoiceScreenTest` (Robolectric: blank
  until checked, ready, offline, a waiting change, recording, paused by an
  interruption, processing, playback with chapters, the thread's limit, the
  Glean pill, both AI blocks, the recovery banner, the screen wired to its
  model).
- **iPhone tests not ported (19), and why:** `VoiceLiveActivityStateTests`
  (4) and `testTheLockScreenCardHasNoRecordWhileAChangeWaits`: the Live
  Activity's state, ported with the conversation notification
  (`VoiceActivity.kt`). The lock screen's Record
  (`AudioCenter.recordFromLockScreen`) in `VoiceApprovalAppTests`,
  `VoiceLimitAndApprovalAppTests` and `VoiceRefusalSpeechAppTests` (3): the
  audio center's, which has no JVM tests (it needs the device's audio). From
  `VoiceApprovalAppTests` also: a decision on the thread screen freeing Voice
  (`AudioCenter.toolApprovalsDecidedElsewhere`; ported since as the
  `approvalsDecided` signal, tested in `ToolApprovalTest`), the SwiftUI window snapshot
  of the Voice screen (replaced by `VoiceScreenTest`), the announcement in
  the shared player and on a reply's speaker (3, `AudioCenter` and
  `ChunkQueuePlayer.dropTrailing`), the Now Playing titles (5,
  `MPNowPlayingInfoCenter`).
- **Deviations:**
  - A Kotlin job cancelled before it starts never runs (a Swift task does).
    Leaving the screen right after Record therefore asks for no session at
    all (the iPhone's test of a discard waits until the request is out; a
    new test checks that nothing is asked); the Stop flow starts even when
    cancelled first (`CoroutineStart.ATOMIC`), and `recorder.stop()` runs
    non-cancellable, so the recorder always stops and its uploads finish.
  - The cue's budget treats less than 1 ms left as none (the clock's
    rounding).
  - A `glean()` whose caller goes away mid-request leaves no glean marked as
    starting.
  - While recording, the bars follow the microphone's level (0…1, the
    recorder's `onLevel`); the iPhone animates them. In playback they animate
    as on the iPhone.
  - The proposal card under the reply is a slot the app fills: the thread's
    card, hosted through `ProposalCardHost`, over the voice turn's copy of
    the reply (the compact layout; the iPhone's is "roomy").
  - The recording limits' texts live in `voice/RecordingLimits`.
  - Not ported: the debug audio file's auto-start (the file is used when
    Record is pressed, without the microphone prompt); Reduce Motion (the
    animations do not check it).

## Recording, the conversation notification and reply audio (built)

Ported from `ios/Loore/Audio/` (design §3.13–§3.20, §7; M1b, M6, M7).

- **Core, `org.loore.core.audio`:** `Fmp4Writer` and `SegmentPackager` (AAC
  in fragmented MP4: chunk 0 is `ftyp`+`moov`+`moof`+`mdat`, later chunks
  `moof`+`mdat`, a new writer after a pause or a claim starts with `ftyp`;
  48 kHz mono AAC-LC at 64 kbps, 15-second segments); `ChunkUploader` (the
  upload queue on disk with its manifest: retries at 2, 4, 8 and 16 s,
  chunk 0 never overtaken, the answer table, the account rules, numbering
  after a claim, the release once all is sent (A.247, below), the background
  pass); `VoiceRecorder` (the `VoiceRecording` the turn controller uses:
  start, hold and release of chunks, pause, resume, interrupt, stop, cancel,
  leave, the 2 s shortest kept recording); `ChunkQueue` and `ChunkQueueMath`
  (the shared player's queue: chapters, seek, skip, rates, a chunk appended
  while speech is generated, the server's paths made absolute);
  `ListenAloud` (speaker taps: a chunked recording, a WebM recording's MP3,
  the original or spoken file with its chapters, or `POST …/tts` with Voice
  mode on and the chunks as they stream; the failure toasts; a cache per
  content); `ToneSynth` with `ThinkingCueLevel`; `VoiceActivity` (the
  conversation notification's text, the Live Activity's counterpart);
  `Coalescer`; `MicrophoneAccess`.
- **App, `org.loore.app.audio`:** `MediaCodecAacEncoder`; `MicrophoneSource`
  (`AudioRecord`, with a watchdog) and `WavFileSource` (debug builds);
  `AudioRouting` (a Bluetooth headset as the communication device, a wired
  or USB headset microphone, else the phone's; the recording reported
  silenced by a call or another app; the headset's microphone lost); `RecordingUploads` (the
  queue in `noBackupFilesDir/voice-uploads`, the device key) and
  `UploadWorker` (WorkManager, network required, for chunks left when the
  app goes to the background); `AudioService` (the foreground service,
  types microphone and media playback, its notification with Pause, Resume,
  Stop, Record and Glean, a Media3 media session while a reply plays);
  `ExoQueueEngine` (Media3 ExoPlayer over OkHttp, with the session cookie);
  `Sounds`; `RecordingLog` (the newest 20 recordings' event logs, no
  content); `AudioFiles` (downloads); `AudioCenter` (the glue: Voice,
  dictation, listen-aloud, the notification, the lock screen's Record and
  Glean, the 30-minute idle stop, sign-out).
- **App, screens:** the mini-player above the tab bar (hidden on the Voice
  screen); the speaker and download buttons in the focal node's footer;
  the speaker on the Profile and on a saved reference; Account → Voice
  ("Sound while Loore thinks": Soft, Very soft, Off); the thread's Voice
  Mode.
- **Sign-out and unsent audio (#763, review 4, finding 1):** every sign-out
  button (More's Logout, the waiting page's Logout, Sign out on the
  no-subscription, not-active and unreachable screens, "Sign out and use the
  other account") asks first when this phone holds recorded audio that has
  not reached Loore; "Stay signed in" keeps it. With no user loaded (the
  unreachable screen) the question says that the audio of every account
  that recorded on this phone goes. A sign-out the person did not ask for
  keeps the audio for the account it was recorded under.
- **Full storage (review 4, finding 2):** a chunk the storage cannot take
  stays in memory and is sent from there, its write tried again before each
  attempt; the person is told once, and the recording stops with what it
  has, as at the recording's limit. A session folder whose manifest is
  missing or unreadable but still holds bodies is rebuilt from them at the
  next launch, never deleted.
- **Notification buttons (review 4, finding 5):** they act only for the
  conversation they belong to, and only while the notification offers
  them; a conversation's intents are cancelled when it ends. Starting a new
  turn or a gleaning from the notification asks for the phone to be
  unlocked; Pause, Resume and Stop work on a locked phone.
- **Recording length:** no stop at two hours. A warning comes at 59
  minutes, transcription ends at two hours, and the server's limit at
  about four hours stops the recording.
- **Permissions:** the microphone at the first Record (Voice or a form);
  notifications once, at the first Record in Voice. Refused notifications:
  recording and replies work, without the buttons in the shade. Refused
  microphone: a toast says where to turn it on.
- **Deviations:**
  - The conversation notification replaces the Live Activity and the lock
    screen's Now Playing card; a media-style notification while a reply
    plays.
  - Account → Voice shows no warning for Off: the iPhone needs the cue to
    keep iOS from pausing Loore while it thinks; on Android the foreground
    service keeps it running.
  - Downloads are offered from the share folder and deleted at the next
    launch or sign-out (Android does not say when the receiving app has read
    them).

## Dictation (built)

Ported from `ios/Loore/Audio/Dictation/DictationController.swift`,
`Features/Voice/StreamingMicButton.swift` and the dictation parts of
`Features/Write/NodeFormModel.swift` (design §3.13, §3.14). Tried on the
emulator in Text mode (the run of 2026-12-11 above); not on a phone, and
not in an inline reply, the Reply sheet or Write New Entry.

- **Core, `org.loore.core.audio.DictationController`:** the iPhone's
  states (idle, initializing, recording, finalizing, error), generation
  counter and texts. `init {parent_id, privacy_level, ai_usage,
  device_key}` with no label; the transcription stream
  (`/api/sse/drafts/<sid>/transcription-stream?device_key=`, 45 s stall,
  reconnect after 3 s, up to 20 times, `last_chunk` resume, again after
  the server's two-hour `close`; ends on `all_complete` and
  `session_taken_over`); `content_update` into the form; `chunk_error`
  with a code said once per code; the 59-minute sound, 10 s toast and
  notification; Stop: settle, the missing-chunks message or `finalize
  {total_chunks, device_key}` (120 s; "not in recording state" is success;
  taken over is fatal), then `/status` every 2 s up to 15 minutes or the
  stream's `all_complete`; interruptions with the iPhone's texts and the
  `recording-paused` notification, Resume; a lost headset microphone
  keeping capture; the recording's limit (stop and finalize); `leave()`
  (#753) with release or discard; `cancel()` at sign-out. Refused at the
  start: the usage limit (toast), a subscription refusal (the banner), a
  Voice turn under way ("Finish the voice conversation first."). The
  device's part is the `DictationPlatform` interface, the record tap's
  permissions `DictationPermissions`. New: `SaveAsNodeResponse`,
  `TranscriptionStreamEvent`, the paths `save-as-node`,
  `transcribe-remaining` and the transcription stream.
- **The form (`NodeFormModel`, `TextMode`):** the form's dictation (new
  entries and replies, not edits) and its hooks; Send waits while it
  records; `save-as-node` with the settings the form shows (`agentic` and
  `auto_generate` only for a top-level entry with AI); Text mode's
  dictated entry (AI usage None: a plain note); a recording that waits in the
  form's place (since A.247 the form asks first, below).
- **App:** `DictationButton.kt` (Record, the clock, Resume, "Stop & save",
  the spinner, Retry, "Save audio" through `ACTION_SEND` and the
  FileProvider; greyed out with AI usage None, while sending and offline
  while idle; the offline and interruption notices). `AudioCenter`:
  `dictationAudio` (the shared recorder with a chunk observer, Voice's
  route, the foreground service while recording), `activeDictation`
  (interruptions and the headset's loss go to it; sign-out cancels it; the
  30-minute idle stop spares it; a swipe from Recents leaves it),
  `dictationInProgress`. `SessionModels` makes each form's dictation on the
  session's scope; a dropped form leaves it, sign-out cancels it.
- **Tests (65):** core 60 — `DictationControllerTest` 36 (the flows above
  against a stubbed server, a fake recorder and a fake stream; with
  `RecordingLimitsTests`' `testPastTheLengthLimitTheDictationSaysItOnce`,
  `testAFailedChunkSaysNothingHere` and `testMessages`),
  `DictationLeaveTest` 5 (`DictationLeaveTests`, with the real recorder,
  upload queue and a fed source), `TranscriptionStreamTest` 2
  (`testChunkErrorCarriesTheCode`,
  `testTheDictationStreamContinuesAfterTheServersTwoHourClose`),
  `DictationFormTest` 17 (the recorded cases of `SharedThreadTests` (3) and
  `AutoReplyRefusalTests` (3), the hooks, Record to Send, the form left
  mid-recording); app 5 — `DictationButtonTest`
  (Robolectric: the button and when it is greyed out, none on an edit
  form, `testTheFormsDictationLeavesWhenTheFormsStateIsReleased` as a
  dropped form, Text mode's form, sign-out).
- **iPhone tests not ported, and why:**
  `SharedThreadTests.testARecordedReadReplyIsSavedWithTheFormsSettings` and
  `ThreadReplyModelTests.testARepliesTypedOrRecordedUnderAGleanReplyNameNoModel`:
  Android has no reply form under a gleaning (`submitReadReply`) yet.
  `SubscriptionTests.testARecordingInProgressKeepsItsScreenUntilItIsDone`:
  only its dictation half (the controller reports a recording in progress
  from its first chunk to its transcript); the root screen does not pass a
  recording in progress on Android yet, for Voice or dictation.
- **Deviations:**
  - The recording's draft starts with the privacy the form shows (a reply
    under someone else's public entry: public); the iPhone sends the
    selector's value there. Send saves with what the form shows on both.
  - A refused microphone shows Android's way to turn it on
    (`MicrophoneAccess.OFF_MESSAGE`) as the form's error.
  - The foreground service runs while a dictation records (Android silences
    a background app's microphone; the iPhone records in the background
    through its audio session): "Recording" / "Loore · Dictation" with the
    clock, no buttons.
  - Text mode's form outlives its screen on Android (it keeps its text for
    the next visit). Its recording is left once no Text mode is on a stack,
    and the recording's live text leaves the kept form with it; the iPhone's
    form is made again from its draft.
  - A recorded entry's result carries its privacy (the typed paths' rule
    for the thread page's automatic reply), and Text mode posts
    `nodeCreated` for a dictated entry as for a typed one.
  - The form itself refuses a Record press with AI usage None or offline
    (the iPhone relies on the disabled button). Once recording, Stop and
    Resume stay available whatever the AI usage (on the iPhone, None picked
    mid-recording greys out Stop as well).
  - A permission question left open when the form leaves the screen (a
    rotation) counts as refused: Retry asks again.
  - "Save audio" (review 4, finding 3): the dictation's copy is appended to
    a private file in `noBackupFilesDir` as it is recorded, never held in
    memory; Save audio copies it into the share folder in pieces. The copy
    goes at the next start, when the form leaves and at sign-out, and the
    folder is emptied at launch; the shared copy stays until the next
    launch, sign-out or the next save (Android does not say when the
    receiving app has read it).
  - A sign-out the person did not ask for (a 401) during a dictation keeps
    the segment not yet cut, queued for the same account, as a Voice
    recording does (review 4, finding 4).
  - A fatal upload also clears `activeDictation`.

## The Log's plus (2026-12-11)

Peter, 2026-12-11, about the web's References page, then extended: "I can
see the input link for adding new references. I don't like the visual.
There should be a plus instead, which would pop up a modal with the input
field and save button that is now at the top of the page. When Log is
opened instead of references, there should be the same looking plus icon,
which would do what the Write new entry in the kebab menu does now. It
should also not be in the kebab menu anymore". Who sees the Log's plus:
"everyone, but what opens should depend on whether craft mode is on, or
not. If yes, it's the same as now. If not, a simplified view without the
privacy, ai usage, agentic reply, and auto-generate should be shown. The
choices should be prefilled as they are prefilled now". Platforms: "all
three - web, iphone, android".

**Built (the Log):**
- A plus in the Log's header, right of Search, for everyone
  (`HeaderPlus`: the shape of Material's `Add`, drawn as a Loore glyph
  since the app has no icon library; muted like Search; 22 dp on a 40 dp
  button with Material's 48 dp touch target; content description "Write
  new entry", test tag `log.write`). The app has no top app bar: the page
  header's trailing slot, where Search already is, is its place for a
  page's actions.
- Craft mode on: the Write New Entry sheet that More opened before
  (privacy, AI usage, Agentic Reply, Auto-generate).
- Craft mode off: the same sheet and form without those four controls
  (`WriteNewEntry.config(craftMode = false)` sets `hidePowerFeatures`, the
  switch Text mode and the reply forms already use). What is sent is the
  form's own prefill, filled by the same `NodeFormModel` code as for the
  craft-mode form: the remembered privacy and AI usage of new entries, else
  the account's defaults; the stored Agentic Reply and Auto-generate
  choices, else on. The send reads that state, not whether the controls
  are on screen, so a public or circles entry still gets no automatic
  reply, and AI usage None still sends a plain entry. The simplified form
  changes no stored choice.
- The two variants are kept under separate form keys (`write-new-entry`,
  `write-new-entry/simple`), so a form made for one setting is never
  reused for the other.
- "Write new entry" is no longer in More (craft mode's rows there are
  Export data and Prompts). Welcome's "Write New Entry" button is
  unchanged: it opens the full form, as before.
- Tests: `WriteNewEntryTest` (core, 5: the four controls left out, the
  same prefill, eight stored combinations sent from both forms and
  compared request by request, the stored choices untouched) and
  `LogPlusTest` (app, 4: the plus and its label, the sheet with and
  without craft mode, More without the row, More's switch below).

**The References plus (built later the same day):** at first not built,
because the Android app had neither Save a link nor the PDF upload; then
Peter, 2026-12-11: "we want the phone apps to mirror the web apps". See
"The References plus" below.

**On the emulator (2026-12-11):** the debug build on the Android 17
emulator, signed in as the test user with `loore.sessionCookie`, against a
read-only stand-in for the local backend on `10.0.2.2:5021` (GET passed to
the local backend; every other method and the event streams refused), so
the app wrote nothing to the local stack and no model was called (the
first look, with craft mode on, went through the earlier stub instead;
nothing was typed or sent then either). Looked at
in light and dark: the plus right of Search; with craft mode on, the sheet
with the selectors and the toggles (the test user's stored Agentic Reply
and Auto-generate, both off); with craft mode off (turned off in More; the
account's write was refused, so only the app's copy changed), the sheet
with the editor, Send and the microphone only; More without Write new
entry. Nothing was sent from either sheet; what Send sends is covered by
the tests above.

**The public line and the review's three findings (2026-12-11):**
- Peter, 2026-12-11, to the question whether the form without the privacy
  control should say "This entry will be public" when the entry is not
  Private: "yes pls". The form without the privacy control (Write New
  Entry and Text mode with craft mode off; new entries only) shows "This
  entry will be public." in one line above Send when the entry will be
  public, and nothing when it will be private. No other level can be sent
  from there (next point), so there is no other sentence. TalkBack reads
  it as plain text (`nodeForm.privacyNotice`).
- A form without the controls stores no choice, on opening or on Send
  (`storesChoices` excludes `hidePowerFeatures`, also for Agentic Reply and
  Auto-generate), so a later change of the account's defaults reaches the
  next entry; a choice made in the full form is still read. (Before this,
  the Android form already stored only when a control was used; the rule
  now holds whatever calls the setters.)
- `/api/textmode/start` takes private, anonymous and public, not circles.
  A remembered privacy a new entry cannot be sent with (Circles, an unknown
  value) falls back to the account default, or Private when that is
  Circles too; an unknown remembered AI usage falls back to the account
  default. The selector lists Circles but it cannot be picked (as on the
  web and the iPhone); an entry already at Circles still shows it. The
  tests' stubs refuse what each route refuses.
- With AI usage None and no AI usage control, Record's reason (read by
  TalkBack) names a place the person can reach, in the iPhone's words:
  "Set Default AI usage to Chat or Train in Account to record or upload
  audio — transcription needs AI access." when the None is the account's
  default (always in Text mode), else "This entry's AI usage is None. Turn
  on craft mode in More to choose Chat or Train and record or upload audio
  — transcription needs AI access."
- Tests: `WriteNewEntryTest` +5 (no stored choice, then new account
  defaults Private / None reach the next entry, for Write New Entry and
  Text mode; a full-form choice read; Circles falling back and Send going
  through; the public line; Record's reasons), `LogPlusTest` +3 (the line
  shown and not shown, Circles not selectable). Looked at on the emulator
  in light and dark (the line in the sheet and in Text mode, Circles greyed
  out), against the read-only stand-in.

**Account:** External references' helper no longer ends with
"Experimental." (Peter, 2026-12-11: "It's no longer experimental, I've
been using it for months"); Public sharing's text is unchanged.

**Fixed on the way (with a test):** More's Craft mode switch stayed on,
with Export data and Prompts under it, after it was turned off, until More
was shown again: the screen read the user only inside one of its groups.
It now reads it at the top, so every group follows at once.

## The References plus (2026-12-11)

Peter, 2026-12-11: "we want the phone apps to mirror the web apps". Ported
from the web (`SaveReferenceModal`, `SaveLinkField`, `PdfReferenceUpload`
on `feat/plus-button-references-log`) and the iPhone (`SaveLink.swift`);
the logic in `:core` (`feature/SaveReference.kt`), the screens in `:app`
(`feature/references/`). **Save a link needs the server from
`train/2026-12-11-clipper-free-period`** (`POST /api/external/save-link`,
#856, not on `main` yet); the PDF part uses `/api/import/analyze` and
`/api/import/confirm` with `whose_writing` (#870, the same train).

- **The plus:** in the References header, the same `HeaderPlus` as the
  Log's in the same place, content description "Save a reference"
  (`references.add`); it works while the list loads or failed.
- **The sheet "Save a reference":** the link field ("Paste a link") with
  the filled Save first (the keyboard's Done saves too); a refusal (not a
  link, not a public address, the hour's or day's limit, a save still
  running) stays under the field in the server's words as a sentence until
  the link changes; no answer: "Loore could not be reached. Try again.";
  with X bookmarks connected, "For tweets, bookmarking on X also works:
  bookmarks come in every night." Under a hairline: "Or save a PDF someone
  else wrote, such as a paper or a book. A PDF you wrote belongs on the
  Import page." ("Import page" opens it) and the outlined "Choose a PDF".
- **After a link's save:** the sheet closes, the toast in the web's words
  ("Saved", "Saved the link. Loore could not read this page; open it to
  paste the text.", the tweet version, "Saved. The text is in now.",
  "Already in your references", "Already in your references. Loore still
  could not read this page; …"), a new card on top of the list (the list
  scrolls to it); saved before: its card takes the answer's copy and is
  scrolled to, or its page opens when it is not in the loaded pages.
- **A PDF:** the system picker (`OpenDocument`, `application/pdf`); a file
  whose name does not end in `.pdf`: "Choose a PDF file." and nothing is
  sent. The file is copied to `cacheDir/import` (as Import does; over
  200 MB: "This file is too big to upload.", the web's 413 sentence) and
  sent as the multipart `zip_file` with "Uploading… N %", then "Reading the
  PDF…"; the summary line "“Title” by Author, N pages, N chapters from its
  bookmarks." (and the truncation sentence) with "Save as a reference" and
  "Cancel". The confirm sends `files` [the entry], `import_type`
  `separate_nodes`, `date_ordering` `modified`, `privacy_level` `private`,
  `whose_writing` `someone_else`. Saved: "Saved" (or "Saved. The PDF was
  longer than a reference holds, so only its beginning was saved."), the
  sheet closes, the list reads its newest page; saved before: "Already in
  your references", then scrolled to or opened. The analyze errors are the
  web's `describeAnalyzeError` for a PDF (the server's text first).
- **Late answers:** every opening of the sheet has a number. An answer that
  arrives after its sheet was closed (or closed and opened again) still
  puts a new card on the list and shows its toast, but closes no sheet
  opened since and opens no page; a late refusal is a toast ("Could not
  save the link. …", "Could not save the PDF. …"). Closing the sheet drops
  a PDF read but not saved; a typed link stays for the next opening (as on
  the iPhone).
- **Empty list:** "Nothing saved yet. Save a link or a PDF, or add
  references from the sources on the Import page." ("Save a link or a PDF"
  opens the sheet, "Import page" the Import page: on Android the sources
  are still there, the web's "sources below" adapted).
- **Kept:** the list and the sheet's model are kept for the sign-in
  session (`references/list`, `references/save`), so a rotation keeps the
  typed link, a refusal and a PDF read, and an answer lands in the same
  list. A page loaded after a card was put on top leaves out what the list
  already shows.
- **Tests:** `SaveReferenceTest` (core, 13, against a stub that answers and
  refuses as the two routes do on the train: the link's outcomes and
  toasts, scrolled to or opened, refusals in the sheet, no answer, late
  answers, only a PDF sent, the multipart part, the confirm's body, the
  truncated PDF, analyze errors, a PDF refusal in the sheet and as a late
  toast, what closing keeps) and `ReferencesPlusTest` (app, 3: the plus
  and the sheet's parts, a refusal under the field, the empty list).
- **On the emulator (2026-12-11),** against the read-only stand-in, which
  answered the two save routes with canned replies (nothing fetched,
  nothing stored, no model): the plus in light and dark, the sheet, a
  refused link under the field (kept after closing and opening again),
  a saved link's toast and its card on top, a PDF picked from Downloads
  through the system picker with its summary, "Save as a reference"
  closing the sheet, the empty list with its two links (the first opens
  the sheet).
- **Differences:** the iPhone's sheet has a system Paste button and no PDF
  part yet; Android has no Paste button (the field's own paste) and has
  the PDF part, as the web.
- **Needs a phone:** a real save against the train's server (a page, a
  tweet, a page Loore cannot read, the limits), a PDF from Drive and a
  large one, TalkBack on the sheet, the largest font.

## Your tweets from the Community Archive (2026-12-11)

Mirrors the web and the iPhone (draft PR 890, A.184); Peter's rule, the
phone apps mirror the web. **Needs the server from
`feat/own-tweets-from-community-archive`** (the user's `own_tweets_handle`,
`POST /api/import/community-archive/analyze` and `/confirm`); it is not on
`main` or on the 2026-12-11 train. Logic in `:core`
(`feature/OwnTweets.kt`, the `COMMUNITY_ARCHIVE` importer in
`feature/Import.kt`, `ImportReferencesModel`), screens in `:app`
(`feature/importdata/OwnTweetsCard.kt`, `ImportScreen`, `ImportDialogs`).

- **Import, an account whose X account Loore knows** (`own_tweets_handle`
  set): above the file importers, "Your tweets from the Community
  Archive", the web's two sentences (the first's link adapted, below),
  and "Fetch my tweets". It posts the analyze with no body (the server
  reads the account's X account), then polls `/api/import/status/<task>`
  every 1.5 s: "Reading your tweets… N" while it runs, the file importers
  dimmed and refusing to open a picker; a failure's sentence (or the
  start's refusal: no X account, the day's limit, the queue) in accent
  under the button; five failed polls in a row, or 10 minutes with no
  change: "Lost track of the fetch. Please try again." A second press
  while one runs follows that fetch. A finished fetch never replaces a
  dialog already open.
- **Without a known X account:** in the card's place, the title and
  "Loore can bring in your tweets as entries once it knows your X account:
  connect X on your Account page." (the link opens Account; Android's
  Account does not scroll to its X row, which is near the top). Import
  screen only; Welcome's importers have neither.
- **The dialog:** "Confirm Twitter Import" (the X archive's), without its
  Include replies: replies are always imported (Peter, 2026-12-18, as the
  accounts Loore prepares from the archive), separate entries, private, AI
  usage at the account's default. Its lines for this source, in the web's
  words and order (since the second review of #890): the read line
  ("Found N tweets of @h in the Community Archive (…)", or "Read the N
  newest …" with "Older tweets are already in Loore, so the read stopped
  there." when it stopped at known tweets), "N of them would be imported
  now." with " M are already in Loore.", the tweets already in Loore that
  become part of this import and take its AI usage, the prepared tweets
  after a no to "Start from your tweets", the cap ("Loore reads up to
  your newest 10,000 tweets …", with "Retweets count toward it but are not
  imported." when some were skipped); no line about missing replies (the
  server stops only at a page with a held reply); then Skipped retweets, Estimated tokens (all
  tweets), Import Type, AI usage. Confirm posts the X archive confirm's
  body with `include_replies: true` to
  `/api/import/community-archive/confirm`; the job, "Import Finished" and
  the deleted-content question are the X archive's. An expired stash: the
  server's "These tweets are no longer waiting to be imported. Please
  fetch them again."
- **The Community Archive card** (References' "Add from other sources"
  since the move below; first built on the Import page): the new help sentence, and when the typed handle is the
  person's own (`own_tweets_handle`; one leading "@", case and spaces
  ignored), nothing is posted and "These are your own tweets" asks:
  "Save as references" (the fetch as before), "Import as entries" (opens
  Import at the own tweets card), Cancel, Back or a tap outside (nothing
  saved).
  Neither choice looks like the default. Any other handle is fetched at
  once.
- **The web's words throughout** since the sources moved to References
  (next section): the card's "References page" opens References at "Add
  from other sources"; the Community Archive help's "Import page" and
  "Import as entries" open Import at this card (`/import#own-tweets`).
  (For a few hours the same day, four of these sentences pointed within
  the Import page, where Android's Community Archive card then was.)
- **Tests:** `OwnTweetsImportTest` (core, 18: the user field, the card or
  the line, handle matching, the fetch with no body and the dialog it
  opens, the count while it runs and the importers held back, a failed
  fetch, the start's refusals, a fetch already running, five failed polls,
  the stall, the confirm's body and route, an expired stash, deleted
  tweets, every dialog line, the Community Archive question and an other
  handle) and `OwnTweetsScreenTest` (app, 3: the card, the line, the
  question), against stubs that answer and refuse as the branch's routes.
- **On the emulator (2026-12-11),** against the read-only stand-in, which
  added `own_tweets_handle` to the dashboard's answer and answered the
  fetch, its status and the confirm with canned replies (nothing read from
  the archive, nothing stored, no model): in dark and light, the card,
  "Reading your tweets… 400" with the file importers dimmed, the dialog
  with "Read the 1,240 newest tweets …", the new and already-in-Loore
  lines, and with Include replies ticked their reply counts and the older
  replies line; Confirm to "Import Finished"; the line to Connect X for an
  account without X; on the Community Archive card, "@seowriter" asked
  "These are your own tweets" and "Import as entries" scrolled to the top
  card with nothing posted.

## References' sources and links shared from other apps (2026-12-11)

Peter, 2026-12-11: "android gaps: yes" (the two gaps left between the
Android app and the web).

- **The sources moved to References** (web and iPhone in #870, the second
  train): References has the web's intro ("A reference is something
  written by someone else that you save here, such as a web page, a tweet
  or a PDF. You can read and search it next to your own writing (the
  search icon above), and it stays out of your profile. For your own
  writing, use the Import page."), a Search in its header (references
  only, as the web's "Search your references"), and "Add from other
  sources" with the Community Archive, X Bookmarks and the Chrome clipper
  cards in the web's words. The section is open when there are no
  references yet or when a link asks for a source (`/references#sources`,
  `#x-bookmarks`, `#clipper`; an old `/import#x-bookmarks` and an X
  connect landing on `/import?x_connect=…` open References' X card; the
  scroll to the card waits until the first page is in),
  else closed; then only the person opens or closes it. New references
  from a source read the list's newest page again. The empty list says
  the web's "Nothing saved yet. Save a link or a PDF, or add references
  from the sources below."
- **Import** takes the person's own writing only: the web's intro ("Bring
  in what you wrote elsewhere: … For things written by someone else, use
  References."), the own tweets card and the four importers.
  `/import#own-tweets` scrolls to the own tweets card.
- **The plus** on the Log and References is in the accent now, as on the
  web and the iPhone (Search beside it stays muted).
- **A link shared from another app** (`ACTION_SEND`, `text/plain`; the
  web's share target): Loore appears in the share sheet; the first link in
  the shared text, else in its subject (web `linkFromShare`: trailing
  punctuation dropped), opens References with "Save a reference" and the
  field filled. Nothing is saved before Save. Signed out, or behind a
  gate (Terms, the waiting page), it waits: after the sign-in References
  opens with the sheet. Text without a link opens nothing and says "There
  is no web link in what you shared. Loore saves pages and links." (the
  iPhone share extension's words; the web says nothing). A share while
  Loore runs comes through `onNewIntent`; a share is not read again when
  Android re-creates the Activity, nor when the person opens Loore from
  Recents (a task a share started keeps the share as its intent:
  `FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY`). A link still waiting at a
  sign-out is forgotten, so the next account does not get it. A second
  share while References is open puts another References screen on the
  More stack, so Back shows References again (left as it is: review of
  PR 876, finding 5).
- **Account:** External references' helper is the web's current text
  ("… When it is off, the Chrome clipper does not save pages, and Loore
  does not index your saved references or read them for its nightly
  digest; they stay on your References page. Add bookmarks or set up the
  Chrome clipper on the References page."); its last "References page"
  opens References with the sources open (web `/references#sources`).
- **Tests:** `SharedLinkTest` (core, 7: the link in the text or subject,
  a long text, signed in, no link, signed out then the sign-in, a sign-out
  forgets a waiting link and one not yet taken), `SharedTextTest` (app, 3:
  a share, a launch from Recents, other intents),
  `AccountReferencesLinkTest` (app: the helper's words and its link),
  `AccountTest` (the helper word for word), the route anchors in
  `AppRouteTest`, the web's exact own tweets sentences in
  `OwnTweetsImportTest`, `ImportScreensTest` (Import without the reference
  cards, with its intro; the sources' cards), `OwnTweetsScreenTest` (the
  question's web sub-lines on the sources), `ReferencesPlusTest` (the
  web's empty line).
- **On the emulator (2026-12-11),** against the read-only stand-in: a
  share at a cold start (signed in by the debug cookie while the share
  waited) opened References with the sheet and the link; text without a
  link gave the sentence; a second share while Loore ran filled the sheet
  again; "Add from other sources" opened with the three cards; "@seowriter"
  on the Community Archive card asked, with the web's sub-lines, and
  "Import as entries" opened Import at the own tweets card with nothing
  posted; `/import#x-bookmarks` opened References at the X card; light and
  dark. Not tried: a real share from Chrome or the X app on a phone, and
  the sign-in screen between a share and the sheet (unit tested).

## Import: Markdown, Word (.docx) or PDF (2026-12-11)

Mirrors the web and the iPhone (#889); Peter's rule, the phone apps
mirror the web. No server change.

- **What it takes.** The fourth button is the web's "Import Markdown,
  Word (.docx) or PDF"; its picker offers a zip, a .docx, a .doc and a
  PDF (`ImportKind.pickerTypes`; the other importers keep zips). A .doc
  is refused before anything is read or sent, in the server's own
  sentence: "Old Word (.doc) files can't be imported. Open it in Word or
  Google Docs, save it as .docx, and upload that."
- **Upload.** One file as it is, under its own name and type, as
  `zip_file` to `POST /api/import/analyze`: the copy in the cache (a copy
  that fails says the web's "Loore couldn't read this file from your
  phone. …"), a .docx without its `word/media/` pictures, which the
  server never reads (`ImportFiles.docxWithoutMedia`; no pictures, or not
  readable as a zip: the original, as the web's `stripDocxMedia`), the
  200 MB check. A failed upload says the web's `describeAnalyzeError`
  words for a PDF or a document, the server's sentence first.
- **Confirm Import.** "Found N document(s) (N bytes)", the estimated
  tokens, the files the server left out ("These files could not be
  imported and are left out:", one line per message: "a.pdf, c.pdf:
  …"), for a PDF its pages and chapters and the web's "Loore imports this
  PDF as your own writing. If someone else wrote it, save it on
  References instead." Its "References" closes the dialog, importing
  nothing, and opens References with Save a reference (`/references#pdf`,
  the sheet whose PDF part saves it as a reference). Import type, date
  ordering, AI usage from the account's default, privacy always Private,
  as before. The confirm sends `whose_writing: "mine"` for a PDF, also on
  the deleted-content question's retry.
- **Tests:** `ImportDocumentsTest` (core, 11: the button and the picker,
  a .doc refused unread, a PDF uploaded alone and confirmed as theirs,
  the 409 retry still "mine", a zip of Markdown without `whose_writing`,
  a .docx without its picture, a .docx without pictures or not a zip, an
  unreadable file, the upload errors, left-out files one line per
  message, the PDF sentence, References importing nothing), against a
  stub that refuses no `zip_file`, a .doc and a PDF without
  `whose_writing`; `ImportScreensTest` (the PDF's confirm dialog).
- **On the emulator (2026-12-11),** against the read-only stand-in (the
  analyze answered with a canned PDF, nothing confirmed): the new button,
  the system picker offering the .doc and the PDF in Downloads, the .doc
  refused with the sentence and nothing sent, the PDF's dialog with its
  pages, chapters and sentence (dark and light), and its "References"
  closing the dialog and opening Save a reference.

## Mirrored from the Beta walk (2026-12-12)

The changes the Beta walk as a new person brought to the web and the
iPhone (#896, #897, #899), on Android; Peter's rule, the phone apps mirror
the web. No server change. Every sentence is the web's or the iPhone's
unless said otherwise below.

- **Import, one Markdown or text file** (#897): the picker of "Import
  Markdown, Word (.docx) or PDF" also offers `.md` and `.txt`
  (`text/markdown`, `text/x-markdown`, `text/plain`). The file goes up as
  it is with `last_modified`, its modification time from its provider
  (`DocumentsContract.Document.COLUMN_LAST_MODIFIED`, in milliseconds),
  as the web sends `File.lastModified`; without one, no field (the
  server uses the upload's time). The server's refusal sentence shows as
  it comes. "Found 1 document (214 bytes)" had its space already.
- **Delete my account** (#897, #899): with an email address the dialog
  says "Once you confirm from the link Loore emails you, …" and "…for 30
  days after you confirm", and the sentence above the button (Account,
  the waiting page) "Deletes your account once you confirm from the
  link …"; without one, as before. Every deletion date reads "8 November
  2026" (it read "November 5, 2026"). The subscription line's "Renews on
  November 5, 2026" is unchanged, as on the iPhone.
- **"Loore"** (#897): a node the server marks `by_loore` (a first
  reflection's first message, made ahead) is labelled "Loore" in the
  thread's cards, the focal footer and the Log, where the model's name
  was. The stored model is read as before.
- **The free days** (#899, and #896's Welcome): the user's `free_period`
  (never its price) and `beta_wording` are read as the iPhone reads them.
  Account's Subscription row says the web's sentences (running, not
  started, ended) without a price or a place to buy. From `ending_soon`,
  one line at the top of each page but Voice and a thread ("Your free
  period ends on 14 December.", "Subscription" opening Account, ×
  keeping it away for that end date on this phone,
  `loore:free-period-notice-dismissed`). After the end the not-let-in
  screen says "Your free days have ended" and the web's line. Welcome
  says "… Loore is in Beta — still changing. …" when the server's
  BETA_WORDING is on. Account has no anchors on Android, so the link opens
  Account at its top; the Subscription row is the fourth.
- **References** (#899): in place of the Chrome clipper's install card
  (chrome://extensions, a computer's steps), "Save from Chrome or another
  app": the iPhone's card with Chrome for Safari, and a middle sentence
  for what Android's share does ("References opens with “Save a
  reference” and the link filled in; nothing is saved before you press
  Save."; the iPhone's share extension saves by itself). Clipper tokens
  made on a computer are listed with Revoke under "Chrome clipper
  tokens"; none is made here. Account's External references helper ends
  with the iPhone's "See how to save pages with the share sheet, or add
  bookmarks, on the References page." Its "Loore in the share sheet …
  do not save pages" is not taken: Android's share saves with the
  person's sign-in, which that switch does not stop.
- **Sign-in** (#899): "Terms & privacy" under the About links opens
  `/terms` in the About links' sheet; `/terms` and `/privacy` links open
  that page instead of Home.
- **Send above the keyboard** (#899's first defect). Looked at on the
  emulator first: a thread's inline reply form sat under the keyboard
  (field and Send, nothing below to scroll it up), and Text mode put the
  line being typed and Send under it once an entry was long; Write New
  Entry's sheet was fine. The app draws edge to edge, so nothing shrank
  for the keyboard. Now the thread's list and Text mode end at the
  keyboard (`imePadding` outside the scroll; the tab shell consumes the
  tab bar's space), and `SendInView` asks the scrolling container to
  show the text's last two lines down to the row with Send, 8 dp above
  the keyboard, when the keyboard opens or changes, the text gains focus
  or changes height, and only with the caret at the end of the text
  (never against the person's own scrolling; typing within a line asks
  nothing). The iPhone pins the row above the keyboard; here it stays in
  the form and is brought into view. With craft mode's selectors on a
  small screen the area can be taller than what is visible: the text's
  last lines win and Send is one scroll away, above the keyboard. (Later
  the same day the row was pinned above the keyboard as on the iPhone:
  next section.)
- **Not built (built on 13 December, below):** the dialog that starts the free period and its screen
  before the start (the iPhone's `FreePeriodView` from #849), so neither
  "Open your letter" nor the complete-reflection wording on it. Android
  shows an account before its start the not-let-in screen ("Your account
  has no active subscription yet."). The web-only changes of #897 (the
  reflection readable after the end, the prepared-account question,
  `/privacy`'s heading, the "Not now" note) have no Android screen.
- **Tests:** core `FreePeriodTest` (7), `ImportDocumentsTest` +2,
  `DeleteAccountTest` +2, `NodesTest` +1, `AppRouteTest`, `AccountTest`,
  `FeaturesTest`; app `BetaWalkScreensTest` (7: the label, the notice's
  link and ×, not over a thread, dismissed at the next launch, the ended
  screen, the share card, the area kept in view), `ImportScreensTest`,
  `ScreensTest` (Terms & privacy). 974 core and 99 app tests.
- **On the emulator (2026-12-12),** against a read-only stand-in on
  127.0.0.1 (canned user and one thread; every write refused; no model):
  the reply form and Text mode with the keyboard before and after the
  fix, an edit in the middle of a long text, the notice on Text mode, the
  Log and Account, Account's Subscription row, "Loore" on the prepared
  message, the sign-in screen's "Terms & privacy"; light and dark.

## Pinned Send and the free-period sentences (2026-12-12)

Two changes so that Android matches the iPhone and the web.

- **Send pinned above the keyboard** (the iPhone's `PinnedFormActions`,
  PR 899). With the caret in the middle of a long entry, Send was not
  brought into view. Now, while the form's text has focus and the keyboard
  is open, the form's action row (the notice above Send, a recording's
  notices, Send, Discard draft, the microphone) is drawn under the
  scrolling part of the screen, just above the keyboard, with a hairline
  over it; the selectors and toggles stay in the form. When the keyboard
  closes or the text loses focus, the row goes back into the form. Built
  the plain Compose way: each screen that holds a form (Text mode, the
  sheets Write New Entry, Reply and Edit Text, a thread) is a column that
  ends at the keyboard (`imePadding`) with the scrolling part and, under
  it, the pinned row (`PinnedFormActionsHost`); the form hands its row to
  it (`LocalPinnedFormActions`).
  - Not pinned while TalkBack (touch exploration) runs, as the iPhone
    does not pin under VoiceOver: the row would move in the reading order.
    Read from `AccessibilityManager` and followed while the form shows.
  - Not pinned when the whole form, row included, fits above the keyboard
    with 8 dp above and under it: the form is then brought wholly into
    view, so the row is visible in its place. On the emulator's
    phone-sized screen that was Text mode without craft mode, even with a
    long entry (the text scrolls inside itself after 18 lines); with craft
    mode's selectors, Write New Entry's toggles or a long reply in craft
    mode, the row was pinned.
  - Not pinned when the pinned row would leave fewer than two lines of the
    text in view (the iPhone's guard; landscape, the largest fonts).
  - The typed line stays visible: when the row is pinned or unpinned, the
    keyboard changes, the text gains focus or its height changes, the form
    asks to show its caret's line (with the caret at the end, the text's
    last two lines); when the text scrolls inside itself, the whole text if
    it fits. Moving the caret and the person's own scrolling ask nothing.
  - From the review: "Saving..." / "Draft saved …" keep one line whether
    or not they show. They come and go with each save (every 3 s while
    saves fail); before, the form's height changed with them, which undid
    the person's own scroll and, near the "fits" limit, moved the row in
    and out of the pin. The form's height no longer starts a scroll. In a
    thread the pinned row is as wide as the form on wide windows (784 dp:
    the focal column's 760 dp and the list's 12 dp on each side).
  - The record tap's questions and "Save audio" now belong to the form,
    not to the button, so a microphone question open while the keyboard
    closes (and the button moves back into the form) keeps its answer (the
    iPhone's `DictationSlot`).
- **The free period's sentence** (#901): Account's Subscription row while
  the free days run now says the iPhone's new words, "Your free period runs
  until 24 December. When it ends, Loore offers a subscription. Nothing is
  charged unless you choose it then." (it said "Before it ends, Loore tells
  you and offers a subscription"). The line before the end ("Your free
  period ends on 24 December.") was already the iPhone's. The dialog's
  "Before the days end, it tells you; when they end, …" has no Android
  screen yet (the start dialog is not built). No price anywhere.
- **Tests:** app `PinnedSendTest` (5: a long entry pins the row until the
  keyboard closes or the text loses focus, a short one does not; TalkBack
  keeps it in the form; the decision guard by guard; what is kept in view;
  "Saving..." coming and going moves neither the person's scroll nor the
  row, with a draft save held by the test's client), with the keyboard
  given to the screen as window insets; core `FreePeriodTest` updated. 974
  core and 104 app tests.
- **On the emulator (2026-12-12),** against the read-only stand-in on
  127.0.0.1: Text mode with a short entry (row in the form), a 26-line
  entry without craft mode (the form fits: the whole form in view, Send in
  place) and with craft mode (pinned), typing in the middle of it (the line
  stays in view), the keyboard closed (row back in the form); a thread's
  reply with craft mode at 8 lines (fits) and 14 lines (pinned); Write New
  Entry (pinned); dark and light.

## Start screen, recording at a gate, Account parts (2026-12-13)

Stated defaults are built at once (decided 2026-12-13). Every sentence is
the iPhone's (and the web's); no price anywhere.

- **The screen that starts the free period** (#849; the iPhone's
  `FreePeriodView`, `FreePeriodDialog`, `FreePeriodScreenModel` on #901).
  An approved account whose `free_period` is `not_started` gets it, before
  the not-let-in check (`Gates.rootScreen`). The dialog shows at once (the
  N marks from Today to "Ends 24 December", Start and Not now, the note);
  Not now or a tap beside it leaves the screen: where the first reflection
  continues or that it is complete (`GET /api/free-period`, read again when
  the app comes back), "Start the N days", "Open your letter" in the
  browser (only a `/invitation/<code>` path on this environment's site),
  Sign out, Download your data, Delete account. Start: `POST
  /api/free-period/start` with `{}`, then the user read again; 409 reads
  the user again; other failures say "Couldn't start your free period.
  Please try again." A 402 `free_period_not_started` from any route reads
  the user again. The Account sentence before the start, the line from
  three days before the end and the screen after the end were already
  built (12 December).
- **A recording in progress at a gate** (#438; mirrors the iPhone's
  `RootView.showsNoSubscription` with `AudioCenter.recordingInProgress`):
  the not-let-in screen (a lapsed subscription, the free days ended) waits
  while a Voice turn records, stops or transcribes, or a dictation runs
  from its first chunk to its transcript; then it shows. The iPhone does
  not do this for the waiting page, nor does Android. (The iPhone also
  counts a chunked file upload, which Android's form does not have.)
- **Account** (the iPhone's PR 904): "Signed-in devices" with "Sign out
  everywhere…" and its question, and "Background tasks" (the web's two
  choices and helper; nothing selected before an answer; the web asks no
  dialog before this choice on its Account page). "Delete all my content"
  followed the same day (next item).
- **Delete all my content** (#268; the iPhone's `DeleteContent.swift` on
  PR 904 at dc102547, the web's sentences): Account's section above Delete
  my account, read again when Account opens (restorable, waiting, being
  deleted, failed, done, available, with "Restore my content" and asking
  again for what was written since); the dialog as a sheet with every
  paragraph and "To confirm, type your username, …"; Delete stays disabled
  until the typed username matches (the web's trimmed, case-blind
  comparison; an empty username never matches). One `DELETE
  /api/account/data {"confirm"}` per confirmation; a failure shows the
  server's words, else "Could not delete your content. Please try again.",
  and changes nothing. Restore through `/api/account/data/restore`. While
  a deletion waits or runs, every page but Account shows the status bar
  ("CONTENT DELETED" / "DELETING YOUR CONTENT", its sentence, "Restore my
  content"). From the iPhone's review: past the deletion's date neither
  the bar nor Account offers restore; the state is read again when the
  bar shows a due or running deletion, when the app returns to the
  foreground with one pending, and after a refused restore (whose words
  are shown); after a delete or restore, thread and saved-reference pages
  open behind the page in front close (not while a recording runs). The
  bar sits above the page and shortens it, so the pinned Send row stays
  above the keyboard.
- **Tests:** core `FreePeriodStartTest` (6), `AccountPartsTest` (2),
  `DeleteContentTest` (4, requests answered inside the client: the
  deletion route reaches no server); app `BetaWalkScreensTest` +1 (the
  start dialog and screen), `PinnedSendTest` +1 (the status bar and the
  pinned row).

## Sign-in help card (2026-12-15)

Under Sign in with X the two notes (the new-account note and `X_PROVIDERS_NOTE`)
are now behind one line, `SignInModel.HELP_LINE` "Trouble signing in?" (Peter:
the notes were a wall of text). A tap opens them in a Compose `Popup` drawn as
the web letter's note card (`.loore-link-preview`: card surface, hairline
border, radius 8, shadow, the reading serif at 16 sp, placed below the line
or above it as `LinkPreviews` places it); a tap outside or Back closes it.
The same sentences as before, in the same order (`HELP_NOTES`). Tests:
`ScreensTest` (the line, then both notes after the tap, Back closes),
`WebFlowShellTest`, `SignInHelpRenderTest` (draws closed and open under
native graphics; images to `LOORE_SNAPSHOT_DIR` when set).

## First-visit fixes (2026-12-14)

The texts the web's draft PR 910 and the iPhone's draft PR 912 fixed
because they were false for the person's situation, mirrored where Android
has the screen. Every sentence is the web's and the iPhone's, word for word.
No server change: the app reads the `generated_by_name` field PR 910 adds to
a poll's response, and the spend-cap fields the server already sends.

- **Sign-in card** (`SignInModel.HEADING`, `SUBLINE`): "Sign in to Loore"
  and "With X, or with a link sent to your email." instead of "Welcome back"
  / "Sign in to continue your lore". Under Sign in with X, after the
  new-account note, a second small line (`X_PROVIDERS_NOTE`): "Signing in to
  X with Apple or Google does not work inside the app yet." It shows wherever
  the X button shows (the first step and the email step).
- **Dates** (`LooreDateFormat`, as changed on 14 December below): the X
  card's last sync and the clipper tokens' "created" / "last used" read "Dec
  14, 2026" in the person's own time (they were the raw UTC "2026-12-14").
  The month names are spelled out in the code (fixed English), so the
  phone's language, region and 12/24-hour setting change nothing; the hour
  is always 24-hour. Nothing parsed, sent or written into an entry uses
  these forms. "today" and "yesterday" stay.
- **Free-period dialog** (`FreePeriodText.INTRO_LEAD`): "You can read your
  letter and your first reflection either way." (the rest unchanged).
- **Poll draft**: "Drafted by" names `generated_by_name`, the model that
  wrote the draft, when the server sends it; otherwise the model a new draft
  would use, as before (`PollResponse.draftedBy`, `PollModel.draftedByNote`).
- **Usage limit** (`SpendCap.liftsOn`, `freePeriodMessage`, `paidCapMessage`):
  the day the limit resets is taken from the user's
  `spend_cap_lifts_on`, a 402's `lifts_on` and a saved entry's
  `spend_cap_lifts_on`, and cleared at sign-out. While payments are on, the
  banner the app raises itself (a press refused in the app, an entry saved
  with its reply skipped) names that day (its words as changed on 14
  December below); without a day, or with a day already past, "It resets at
  the start of next month." as before. The refused press's toast names the
  same day (its words as changed after the review, below). A free period's ceiling
  (`spend_cap_lifts_with_founder` + `spend_cap_message` on the user and a
  saved entry's answer, `lifts_with_founder` + `message` on a 402) shows the
  server's sentence in the banner, and the toasts say "You've reached the
  usage limit of your free period, so you can't start a new recording." (or
  upload audio, glean), never a month or a day; a 402 for another cap clears
  it. The free alpha's words (payments off) are unchanged.
- **Save a reference** with the account's External references switch off
  (only where it exists, `external_content_available`): "External references
  are off. What you save here is kept, and Loore searches and quotes it only
  after you turn them on in Account." once, under the link field and above
  the PDF part; "Account" closes the sheet and opens Account
  (`AppRoute.Account("references")`; Account does not scroll to an anchor
  yet, as for the other anchors).
- **After the free days end**, the not-let-in screen of a person with a
  letter adds "Your letter and your first reflection stay readable on the
  web, at the link you were sent." A sentence, no button or link: the web's
  letter shows Subscribe in this state. Whether there is a letter is known as
  on the start screen (the user's letter path, else `GET /api/free-period`).
- **Not changed:** Voice mode's spoken refusal for any usage limit ("You've
  reached your monthly usage limit, so Loore can't reply until it resets."),
  also in the free period: the server's clip, as on the web and the iPhone.
  Android has no "Tweets from … to …" line under a Glean, so nothing to change
  there.
- **Tests:** core `LooreDateFormatTest` (the forms, the default locale
  ignored), `SpendCapTest` (+7: the server's day, a missing or past day, the
  402, payments off, the free period's 402 and toasts, another cap clearing
  it, the sentence's condition), `AppStateTest` +1 (the banner of a saved
  entry and a later press, the user, sign-out), `ModelDecodingTest` +1 (a
  saved entry's day and sentence), `FreePeriodTest` +1 (the ended screen's
  sentence and its condition), `UpdatesTest` +1 (`generated_by_name` and the
  fallbacks), `ImportReferencesTest` (the X card's day in two zones), and the
  changed strings in `WritingTest`, `FreePeriodStartTest`, `FeaturesTest`;
  app `ScreensTest` (the sign-in card), `ReferencesPlusTest` +2 (the
  references-off line, its link, no line with the switch on or absent),
  `BetaWalkScreensTest` +1 (the letter sentence, not clickable). The tests of
  14 December are listed below.

### Changed on 14 December after Peter's listening

The web branch changed the same day (`fix/first-visit-from-stories`,
04a9ccfe to 19c59d3c, and PR 883's waiting-list words); Android follows it.

- **Dates as the web's.** Timestamps under entries (thread footers, Log
  cards, the notice above an older unsaved edit) read "2026/12/14 09:05"
  again, and dates in words are month first: "Dec 14, 2026" (version chips,
  search, Commons, artifacts, prompts, quotes, Updates, Profile's "Data
  through", the X card, the clipper tokens), "November 5, 2026" (Account's
  Subscription row), "October 1, 2026" (the limit's toast, after the
  review). The two forms that were day first before this PR follow: the
  deletion dates ("January 10, 2027", every deletion page and the restore
  offer, `AccountRestoreModel.formatDate`) and the free period's days
  ("December 24": the dialog's end, the Subscription row, the notice;
  `FreePeriodText.dayMonth`), as the web's (month first everywhere since
  its 0f7fdc2b).
- **No "Loore will reply to this entry."** in the simple writing form
  ("that Loore replies to your messages is a reasonable default. No info
  should be said about it"). Its model property and tests are gone; "This
  entry will be public." stays. Android's change had no behaviour fix to
  keep: Send's request was unchanged by it, and the app has no audio file
  upload in that form.
- **A new entry starts from the account's defaults**, with or without craft
  mode: Write New Entry and Text mode send the account's default privacy
  (Circles, which a new entry cannot be sent with, starts Private) and AI
  usage without craft mode, and their selectors start there with it.
  Nothing stores or reads the last-used values: `PrefKey.LAST_PRIVACY_LEVEL`
  and `LAST_AI_USAGE` are gone, and `DeviceChoices.clearRetired` removes
  `loore_last_privacy_level` and `loore_last_ai_usage` at each launch,
  before the user loads. `NodeFormConfig.aiUsageFromGlobalDefault` went with
  them. A reply follows its thread, an edit shows the entry's own settings,
  and the Agentic Reply and Auto-generate choices are still kept per account.
- **"Log | References"** (`RecordsHeader`, web `RecordsHeader.js`): the Log
  and References share one header with both names, always Log then
  References; the current one is the heading with the accent rule under it,
  the other one is muted and opens its page; Search and the plus stay at the
  right. Below 300 dp the names are 28 sp with a 20 dp gap. "References" on
  the Log opens References on the Log's own tab (Back returns to the Log);
  "Log" on References opens the Log tab at its root. More's References row
  and the other links to References stay.
- **The limit's words**: while payments are on, the banner the app writes
  itself says "You've reached your monthly limit on AI use. New AI requests
  are paused until February 20, 2027." (`SpendCap.paidCapMessage`; only new
  AI requests pause, not Loore). A 402's own message, which the banner shows
  as it came, and Voice mode's spoken refusal are the server's words.
- **The waiting list** (`WaitlistText`, the web's PR 883): "You are on the
  waiting list" and "Loore is open by invitation for now. We will write to
  you when a place opens."; for an account without an email address (none,
  empty, or only a pending one) the second sentence is "Sign in again later
  to see whether a place has opened." "You're part of this now." and the
  Beta's "Thank you for signing up…" sentence are gone; Android never had
  "It shouldn't be long." The screen's actions stay.
- **Tests:** core `LooreDateFormatTest` and `SpendCapTest` (the month-first
  forms and the limit's words), `WaitlistTest` +3, `AppStateTest` +2 (the
  retired keys go at launch, signed out and signed in without the user
  loading), `WriteNewEntryTest` (the account's defaults in both forms, no
  form stores them, a choice in the full form not carried over, an account
  default of Circles, Record's reasons; the reply-line test removed),
  `WritingTest` (a new entry from the defaults, not the last choice), and the
  month-first strings in `FreePeriodTest`, `FreePeriodStartTest`,
  `ModelDecodingTest`, `DeleteContentTest`, `DeleteAccountTest`,
  `FeaturesTest`, `ImportReferencesTest`; app `LogPlusTest` and
  `ReferencesPlusTest` +1 each (the header and its switching; the two
  reply-line tests removed), `BetaWalkScreensTest` +2 (the waiting list with
  and without an address).

### After the review of the round (14 December)

- **The limit's toast** says the banner's words and date, as the web's
  `spendCapToastMessage` (2dfb65e1): "You've reached your monthly limit on
  AI use, so you can't start a new recording. New AI requests are paused
  until February 20, 2027." (or upload audio, glean). `SpendCap.resetDateText`
  gives the year, as the web's `spendCapResetDate`: the server's day, else
  the first of next month (UTC).
- **An untouched new entry follows the account's defaults.** Text mode's
  form is kept until it is sent, and read the defaults only when it was
  made: a default changed in Account in the meantime did not reach it, and
  Record stayed off after Default AI usage left None.
  `NodeFormModel.followAccountDefaults` now reads them when the form
  appears and, while it is on screen, whenever the user changes. A value
  picked by hand in the selector stays; replies and edits are left alone.
- **Not changed:** "Log" in References' header opens the Log tab at its
  root, which closes a thread left open on that tab (the review's third,
  optional finding; left as it is).
- **Tests:** core `SpendCapTest` (the toast's words and the year),
  `WriteNewEntryTest` +4 (a kept form follows a change Public → Private and
  sends Private, also while on screen; Record opens again; a hand-picked
  value stays; replies and edits unaffected).

## Following the web and the iPhone of 14 December (2026-12-14)

Three changes the web and the iPhone got that day, mirrored with the
iPhone's states and sentences word for word. Nothing names a price or a
place to buy; dates in words are month first.

- **The free period before payments are possible** (PR 916). The user's
  `payments_open` (absent: as `payments_enabled`) and the period's
  `kept_open`. In the last three days the notice says "Your free days end on
  {date}. Subscriptions are not open yet, so Loore stays open for you after
  that until they are."; after the end, kept open, "Your free days have
  ended. Subscriptions are not open yet, so Loore stays open for you until
  they are. We will tell you before anything changes." Neither has the
  Subscription link; the line after the end has its own dismissal
  (`<end>:ended`), so dismissing the last days' line does not hide it.
  Account's Subscription row: "Your free period runs until {date}.
  Subscriptions are not open yet." while the days run, "Subscriptions are
  not open yet." after the end or without a subscription
  (`SubscriptionState.statusText(paymentsOpen =)`).
- **No invitation** (PR 883, which Android lacked): the period's `source`
  and `question`. The start dialog and its screen in words without a letter
  ("Your account is ready. Loore opens when you start your free period: …",
  "Your free period has not started."); the user is read again after the
  terms are accepted (the server offers the period only then). (Replaced on
  2026-12-22 by Home, "Home asks the first question" below:) Once the
  period runs and the server says the question is pending, the root screen
  is the first question's page (`RootScreen.FIRST_QUESTION`,
  `FirstQuestionScreen`, `FirstQuestionModel`): the server's question,
  "Listen to the question" when its one audio file exists (played from
  `/api/free-period/question.mp3`, never a speech request), "Answer by
  voice" (with Voice mode) and "Answer in text" (`POST
  /api/free-period/reflection`, then Voice under the question or the
  thread), "Not now" (`/question/dismiss`), a refusal in the server's words,
  Account (a page over the question, Back returns), Sign out and Download
  your data. Voice under the question shows the question over the record
  button; Welcome's first-entry card asks it too.
- **The question about the tweets** (PR 918). Asked only when the user's
  `prefill_offer` says "ask" (the old card asked every X sign-in that had
  not answered): "Your public tweets are in the Community Archive", one of
  the three bodies by what a Yes brings in, "Yes, fill my account" / "Not
  now", "You can change your answer later on your Account page." Before the
  first question it comes first, without a label, with Account and Sign
  out; while the server still looks, "Looking for your public tweets…"
  (the user read again every 2 s). After a Yes the page waits on
  "Preparing your starting point…" until the material is in or the
  server's limit passed (`starting_point.waited_out`), then reads the user
  again and shows the question with the line that fits ("Your profile is
  being drafted from your tweets. It will be ready later today.", "Your
  starting point is still being prepared. It will appear when it is
  ready.", the failure's sentences, or why a Yes brought nothing in). The
  tweets alone (`kind` "tweets") open no profile when ready. Account's row is
  "Fill your account from your tweets" with the new help, and says why a Yes
  brought nothing in. Home shows "Your Loore is new and empty. …" with
  Import and a close button to an account the server says is empty, once
  (marked on this phone per account, `POST /api/dashboard/empty-notice`).
  Before it shows, Home reads the user again while the one it holds says
  the account is empty, so an entry written since (the first answer, a
  reply, a Voice turn) keeps it away (review of PR 920; the iPhone and the
  web the same).
- **AI usage None** (PR 917, from `fix/none-plays-stored-speech`; correct
  before and after its server). Stored speech and recordings play and
  download in an entry or account set to None: the speaker is off only
  where no new speech may be made and nothing is stored (`has_tts`,
  `has_original_audio`, a reference's `has_tts`, now read), the download
  only where nothing is stored. A tap that would need new speech shows the
  row's or the account's sentence and sends nothing; a 403 to `/tts` shows
  the server's words. With the account at None: a new entry is None, the
  AI usage selector offers only None and the entry's own mark, with the
  sentence "Your account's AI usage is set to None, so nothing is sent to
  an AI. You can change this on your Account page."; Record, Agentic Reply,
  Auto-generate (form and thread), LLM Response, Glean (button and menu)
  are off; Record's reason names the Account page; Text mode saves a plain
  entry and says the sentence; a reply keeps its thread's setting. Voice
  follows the server's answer as before.
- **Tests:** core `FreePeriodWithoutPaymentsTest` (5), `FirstQuestionTest`
  (8), `AccountAIOffTest` (13), `OnboardingTest` (the old card's test
  replaced; +9), `AccountTest` +1, `AppStateTest` (the terms read the user
  again), `WriteNewEntryTest` (Record's reason with the account at None);
  app `NodeAudioButtonsTest` +5, `FirstVisitScreensTest` (5).

## Add from other sources in Save a reference; References' "?" (2026-12-16)

Peter, 2026-12-16, on the web's References: "Pls move this menu into the
dialog that opens after clicking the plus icon. The dialog should open with
the menu collapsed. The choose a pdf should be part of the collapsed menu";
the intro "into a popup displayed by clicking on the References title … Do it
as it's done usually"; "the explanation should show only when References are
open. When Log is open, References should behave as it behaves now". The
web, the iPhone and Android in the same PR, from one shared design. No server
change.

- **Save a reference** (`SaveReferenceSheet`): the title row with Close
  stays while the rest scrolls inside the sheet; the link part, its refusal,
  the X bookmarks note and the references-off line as before; then a
  hairline and one row "Add from other sources" with its chevron (the
  screen's old row, now the sheet's width and at least 48 dp high; TalkBack
  reads Collapsed / Expanded). Open, in this order: the PDF part ("Or save a
  PDF someone else wrote …", "Choose a PDF", the summary, Save as a
  reference, Cancel, as before), the Community Archive card, X Bookmarks and
  "Save from Chrome or another app" with the clipper tokens. The open state
  is in `SaveReferenceModel` (`sourcesOpen`, kept with the sheet): the plus
  and a shared link open it closed every time (`open`); an arrival opens it
  at a part (`openSources`, `sourcesTarget`), once, 0.5 s after it opened:
  a card is scrolled to the top, the row and the PDF part (near the top)
  only into view, so the link field stays visible.
- **Arrivals** (`ReferencesCopy.opensSources`): `/references#sources` (the
  row), `#x-bookmarks` (also `/import#x-bookmarks` and the X connect's
  `/import?x_connect=…`), `#clipper` and `#pdf` (the PDF part; a link
  from the web, since Android's Import has no PDF sentence any more) open
  the sheet with the sources open, once per arrival (a saveable flag:
  coming back to the screen, from a reference's page or another tab, does
  not open it again). Account's "References page" and Import's own tweets
  card's "References page" keep their routes (`#sources`).
- **The screen:** "Add from other sources" and the intro paragraph are gone;
  the first card follows the header. The empty list says "Nothing saved
  yet. Save a link or a PDF, or add references from other sources." with two
  links, both opening the sheet with the sources open (the first at the
  top, the second at the row).
- **"?" beside References** (`RecordsHeader`'s `info`, passed only by
  References; the Log's header is unchanged): a 20 dp ring with "?" (its
  size fixed at every font scale) in a 28 dp box, content description "What
  is a reference?"; Compose widens a target that small to 48 dp of touch
  (as the cards' ⋮), and 28 dp keeps "Log", "References", the "?", Search
  and the plus in one row on a 360 dp phone, where a 48 dp box would push
  them out. A tap opens the intro word for word in a menu anchored under it
  (Material `DropdownMenu`, card colour, at most 300 dp wide); Back or a tap
  outside closes it; "Import page" closes it and opens Import. Never on a
  long press or hover.
- **The cards' state is the screen's.** The model stays
  `ImportReferencesModel` under `import/references`, kept for the sign-in
  session, made by the screen (`rememberImportReferences`) and shown by the
  sheet (`ExternalImportCards`); the screen also holds the bookmarks JSON
  picker (`rememberBookmarksPicker`) and Connect X's state, so closing the
  sheet cancels no fetch, sync, poll or import, the typed handle and every
  line stay for the next opening, and a running sync shows "Syncing…"
  again. Connect X's web view, "Your clipper token" (no Back, no tap
  outside) and "These are your own tweets" are composed by the screen after
  the sheet (`ExternalImportOverlays`), so they show above it and stay when
  it closes; while the token dialog shows, the sheet does not close by a
  swipe or Back (`holdOpen`). The links in the cards that leave References
  ("Import page" in the Community Archive help, "Import as entries") close
  the sheet first. New references still read the list's newest page when
  the counts change.
- **A line while no card is shown is a toast too** (6 s): the cards tell the
  model while they are composed (`cardsShown` / `cardsHidden`); a line that
  arrives while none is (the sheet closed, its sources closed, or another
  screen) is also a toast, in the card's words, and stays in its card: the
  Community Archive's fetch line or refusal, the sync's result, refusal or
  revocation, the bookmarks file's answer, a token's refusal. The revoked
  line stays "X access was revoked — reconnect below." in the card; its
  toast says "X access was revoked. To reconnect, press the plus and open
  Add from other sources."
- **Texts changed:** the empty list (above); the Community Archive line
  "Fetching in the background. The tweets appear in your references below
  as they arrive." → "… in your references as they arrive."
  (`ImportReferencesModel.FETCHING`); the revoked toast (new). Checked and
  left, true as they are: Account's "… on the References page." (both),
  "Loore saves them on this page." in the own tweets question (it shows on
  References), "you can connect X again on the References page" (Delete
  my content), Import's "For things written by someone else, use
  References.", the share sheet card's "References opens with “Save a
  reference” …".
- **Tests:** core `SaveReferenceTest` +1 (closed at every plus and shared
  link, open at an arrival's part, the target taken once, which addresses
  open it), `ImportReferencesTest` +1 and changed (the line without
  "below"; a line shown in the card is no toast, the same line with no card
  shown is a toast too and stays in the state, for a sync, a fetch and a
  bookmarks file; the revoked toast's words; two places showing, one
  leaving); app `ReferencesPlusTest` (the plus opens the sources closed, the
  order inside, Close in view when scrolled, closed again at the next plus;
  `#pdf`, `#sources` and `#x-bookmarks` open them, not again after the
  saved state is restored; the empty line and its two links; the "?": its
  name, its place, a tap 8 dp beside it, the words, the link to Import; a
  line that arrives after the sheet closed is a toast and stays in its card,
  with the model kept in `SessionModels`), `LogPlusTest` (no "?" on the
  Log), `ImportScreensTest`, `OwnTweetsScreenTest` (the question above the
  sheet; "Import as entries" closes the sheet and opens Import's card) and
  `BetaWalkScreensTest` (the share sheet card from `#clipper`) through the
  sheet.
- **Not tried on the emulator or a phone:** the sheet's scrolling with the
  sources open and the keyboard up, the scroll to an arrival's card, the
  "?" menu's look in light and dark, TalkBack on the row and the "?", the
  largest font. The new-token dialog above the sheet cannot be reached from
  Android's UI (the phone has no Create token, #899); its place is unit
  tested only through the model.

## An older answer on an entry's page (A.252, 2026-12-25)

The entry's page no longer goes back to the state before an edit when an older
answer arrives late.

- The page asks for its entry whenever it is shown again. `ThreadModel.changes`
  counts what the page changes or saves: an edit (of a reply too), a tick or
  "+", a pin, a deleted reply, an accepted proposal, a decision on a waiting
  change, new speech, a finished reply.
- An answer asked for before the last of them, or one that arrives while a tick
  is being saved (`ContentEditQueue.isSaving`), can hold the entry as it was
  before. It isn't shown: the page waits for its saves and asks once more
  (`latestEntry`). When that fails the page stays as it is.
- Not covered: the marks on quoted items, which a request of their own brings
  (`resolve-quotes`).
- Tests: `LateAnswerTest` (8), with the answer held back.
- With it: the recording log (no audio, no words) is deleted at every sign-out,
  also when the server ends the sign-in or the account is deleted, as on the
  iPhone (`RecordingUploads.signedOutBySystem`; `RecordingLogTest`, 2).

## The Terms screen's ways out (A.250, 2026-12-25)

Below "I Agree" stands what a person can do without accepting the Terms
(their section 13), in the web's and the iPhone's words: "Export my data"
(More's export, whose file goes to the share sheet; a waitlisted account has
no such button, since the server refuses its export), "Sign out" (which asks
first when audio still waits on the phone, as everywhere) and the Account
page's "Delete my account", where the link of the email can be pasted too.
An app whose Terms are older than the server's says that the three still
work. TalkBack reads the screen part by part, and nothing of the page behind
it. After "I Agree" the user is read again although the screen has gone (the
session's scope): someone without an invitation is offered the free period
only once the Terms are accepted. Tests: `TermsWaysOutTest` (9),
`TermsTextTest`.

## Small repairs around the Terms and the deletions (A.251, 2026-12-25)

- The Terms screen of an account still waiting to be let in (not `approved`)
  says "Not ready to agree? You can delete your account or sign out, without
  agreeing.": it can't export and has no button for it
  (`TermsAcceptance.notReady`, and `outdatedMessage` for an app with older
  Terms). The same on the web and the iPhone.
- The sheets of "Delete my account" and "Delete all my content" stay open
  while their request runs (`rememberDeletionSheetState`), as on the iPhone. A
  swipe down or Back hid them, and a request that failed then said nothing.
  "Keep my account" and "Keep my content" are off for that time, as in the
  web's dialogs and on the iPhone.
- The emailed link's confirmation runs on the session's scope: closing its
  sheet or rotating the phone no longer cuts it off.
- The clearing of #777 (a deleted account's recordings that never reached
  Loore, once the account can't be restored) runs whenever the app comes to
  the front, its start included, as on the iPhone (`AppContainer`). The queue
  is told of a deleted account when the person deletes it here, when the
  server refuses its sign-in and says so, at the restore question
  (`AccountRestoreModel`), and by an answer that names it while nobody is
  signed in (`AppState.handle`). What the person wrote and Loore doesn't have
  (A.246) goes the same way at the same places (`AppState.accountDeleted`,
  `UnsentTexts.accountDeleted`).
- Tests: `DeletionSheetsTest`, `AppContainerTest`, `RestoreQuestionTest`,
  `TermsWaysOutTest`, `TermsTextTest`.

## A link to /pricing opens in the phone's browser (2026-12-22)

- `/pricing` was an unknown address, so its links (the Beta announcement, the
  Terms) opened Home. `AppRoute.BrowserPage`, as on the iPhone: the default
  browser opens the address (`ACTION_VIEW`, not a Custom Tab), and the
  changelog sheet or the Terms screen stays as it is.
- The hash of the About and legal pages is kept (`/vision#find-your-people`).
- **Fixed on the way:** an in-app link in the Updates sheet (a changelog link,
  "Take a look") closed the sheet and opened nothing: the opening waited 0.35 s
  in the sheet's own coroutine scope, which ends with the sheet. It now opens
  as the sheet closes.
- Tests: `AppRouteTest`, `ChangelogLinksTest` (the sheet in the app, the sheet
  over the Terms, the Terms screen).

## One way to speak (2026-12-29)

The web's (`docs/LIVE-CALL.md`, part "Android"; A.258): there is no call any more.
Record on the Voice screen starts the usual recording, and for an account with
`live_call` a live conversation listens to the same microphone. Without `live_call`
nothing is different from the released app.

- **Gone:** the call screen, "Start a call", `AppRoute.Call`, `CallService` and its
  notification. `/call?node=` opens Voice in that thread.
- **The turn** (`VoiceTurnController`) has a `VoiceLive`, which `CallController` is:
  press, open, mute, stop, reset, and `CallOver`, how it ended: answered, ended, or the
  recording goes on alone (`CallAlone` says why).
- **One microphone:** `CallMicrophone` gives the recorder what the conversation hears.
  `VoiceRecorder.cut()` closes a piece at an answered turn, `storeOnly` marks the pieces
  that live writes down.
- **The screen** is `LiveRecording`, with the words of `LiveWord`; the notification is
  the recording's own, with "Mute", "Unmute" or "Continue", and "Stop".
- **An answer that was spoken over** (`interrupted`): `SpokenOver` in the model,
  `SpokenOverAnswer` in the thread and in quotes.
- **Signing out** ends the requests of all conversations of the account, and a
  transcription key that arrives later is not kept (`CallSecrets.epoch`).
- **To look at it:** README, "The live conversation on the emulator"
  (`scripts/voice_walk.py`).

## Home asks the first question of a person without an invitation (2026-12-22)

For an account that signed up without an invitation (`free_period.source`
"signup"), as on the web and the iPhone:

- **One press starts the free days.** The start screen's "Start the 14 days"
  sends `POST /api/free-period/start` itself ("Starting…" and disabled
  meanwhile; a failure is said under it), without the dialog again. The
  dialog stays where it opens by itself. Under the button: "Started today,
  they end on January 5. Nothing is charged unless you choose it then."
  (`FreePeriodText.startNote`, web `accountStartNote`).
- **After the start the usual Home shows.** While the person has written
  nothing (`has_own_entries` false) its heading is the question's first
  sentence (`question.lead`, else `text`; `CurrentUser.homeQuestion`), and
  Voice and Text, or the Reflect card in the chosen way, open the thread that
  holds the question (`CurrentUser.firstQuestionWaits`,
  `FirstQuestionModel.reflect`, `AppState.openFirstQuestion`: `POST
  /api/free-period/reflection`, then the server's `open` path). The same when
  that thread was made and left unanswered; not with the account's AI usage
  at None. Glean and Share stay as they are. A failure is said under the
  cards. An entry sent from any form, or a Voice turn, ends it without reading
  the user again (`AppState.markHasOwnEntries`). `FirstQuestionScreen`, its
  Listen button and "Not now" are gone.
- **The step about the person's public tweets** and its wait stay before Home
  (`RootScreen.STEP_BEFORE_HOME`, `StepBeforeHomeScreen`), not for a person
  who has already written something. What the wait left to say stands above
  Home's greeting. The empty-account notice does not open over the Home right
  after the start, but at the next visit (`EmptyAccountNotice.decide`).
- **Voice says the question aloud**, as any completed reply
  (`/voice?resume=<id>&parent=<id>`; its speech is
  `/api/free-period/question.mp3`, which the player asks for through the app's
  own HTTP client, with the session's cookie), then waits at the record
  button. Nothing of the question is written there; without its audio, or on
  a route that does not play it, the text shows (`VoiceScreenModel.prompt`).
- **Continue asks for the microphone as Record does**
  (`VoiceScreenModel.afterMicrophone`), since on this route the first
  recording starts with Continue. Refused, the same toast says so and the
  question stays.
- **An unfinished recording is offered here too**, on every `/voice?resume=`
  route, as on the web: the reply starts only once `GET
  /api/drafts/interrupted` found nothing or the banner was answered
  (`VoiceRouteParameters.playReplyOnce`).
- Tests: core `FirstQuestionTest`, `FreePeriodStartTest`, `OnboardingTest`,
  `VoiceTurnTest`, `VoiceScreenModelTest`; app `FirstVisitScreensTest`,
  `BetaWalkScreensTest`.

## The account's defaults are read again (A.254, 2026-12-25)

- Default privacy and Default AI usage can be set on another device.
  `AppState.refreshOnReturn` reads them again whenever the app is in front again
  or its connection is back; `refreshAccountDefaults` when a new entry's form
  opens and when Voice opens without a thread, at most once in 30 seconds after
  the last reading that succeeded. Nothing waits for it. Only the two are taken
  from the answer. A failure changes nothing. The same on the web and the
  iPhone.
- With payments on every return reads the whole user, as before.
- Only the answer to the newest request counts, and only if nothing of the user
  was changed here since it was asked for; otherwise the account is read once
  more (`askForUser`, `readUserAgain`).
- An answer that sets the user or a part of it counts only for the sign-in that
  asked for it (`forThisSignIn`). So does a refusal: one for an ended sign-in no
  longer signs out the one that follows (`AppState.handle`, `asked`).
- An open form follows them where nothing was picked (`followAccountDefaults`).
  A form that holds text or a recording takes only what is stricter; where it
  then differs from the account's default, the form without craft mode shows its
  two selectors until "Discard draft" or Send.
- What a text was written under stays with it on this phone, in every form that
  takes it, also after a restart (`Writing.under`; `UnsavedDrafts.note` and
  `noted`, in `UnsentTexts` by the draft's version; docs/DRAFTS.md, "A new entry
  keeps the stricter defaults"). Nothing is saved at the server for it.
- Tests: `AccountDefaultsTest`, `HeldDefaultsTest`, `AccountDefaultsScreenTest`.

## Glean asks its own question (2026-12-22)

A fresh Text or Voice screen opened from Home's Glean card asks "What are you
up to today?", also of a person whose first question still waits, with a quiet
line under it: "Loore looks through today's tweets for what could help. After
Loore replies, press Glean." ("today's news" for News, "the latest world
risks" for World risks; `GleanSources.QUESTION`, `GleanSources.line`,
`GleanLine`). In Voice both stand until the thread has a message. Reflect and
Home are unchanged. Tests: core `VoiceScreenModelTest`.

Voice's Glean button chooses its source (the same day; web `GleanSourceCell`
on the Voice page): with more than one source an arrow at the button's right
end opens the list of them with what is waiting in each (`GleanSourceArrow`,
`AppState.gleanWaiting`). A choice is saved with `AppState.setGleanSource` and
starts nothing; the name gleans. The two parts are off together while Loore's
reply is awaited, a glean runs or the phone is offline. With one source:
"Glean", no arrow. The Glean button of a thread has the same arrow
(`ThreadGleanButton`): it starts on the thread's own source, and a choice goes
through `ThreadModel.chooseGleanSource`. Tests: core `VoiceScreenModelTest`,
app `VoiceScreenTest`, `ThreadGleanSourceTest`.

## A weak or lost connection (2026-12-24, #1000, #1004)

- **A connection that breaks in the middle of an answer no longer ends the
  app.** `ApiClient` turned an `IOException` into an `ApiError` only until the
  headers were in; the body was read outside the `try`, no `catch (e:
  ApiError)` stopped the exception, and the app closed. `Call.answer` now
  sends the call and reads its body, and every reader goes through it:
  `execute`, `download` (the file and a refusal's words), the chunk upload
  (still an `IOException`, which the uploader answers with another try) and
  Voice's two sound files. The event stream (`SseClient`) already did. There
  is no handler for all exceptions: the error reaches the place where the
  person pressed something.
- A connection closed before the answer's end counts as "offline" in the
  messages, as on the iPhone (`NSURLErrorNetworkConnectionLost`).
- Cancelling in the middle of a body ends the request at once with a
  cancellation. It used to wait for the rest of the body, up to a minute on a
  silent connection, so the time limits of Voice's sound files did not hold.
- **The app knows when it is offline.** Nothing set `AppState.online`, so
  "You're offline" never showed and Record, Continue, Glean and Send stayed
  on. `NetworkStatus` follows the system's default network from
  `AppContainer.start`.
- **Decided: a network without validation counts as online** (a sign-in page,
  a network that blocks Google's check, a router without a line). Android
  repeats a failed check after 1 s, 2 s, 4 s … up to ten minutes, and a found
  sign-in page only every ten minutes, so "validated" would keep Record and
  Send off for minutes after Loore can be reached, and for ever where only
  the check is blocked. The iPhone's `NWPathMonitor` does not ask for it
  either. What this costs: behind a sign-in page the app does not say
  "You're offline"; the request fails with its message.
- Send of an edit follows the connection too (without a microphone in the row
  nothing redrew it, so it stayed off after the connection came back).
- As on the iPhone: Voice opened without a connection does not look again for
  an unfinished recording when the connection is back (the next visit does),
  and the start screen "Couldn't reach Loore" waits for "Try again".
- Tests: `LostConnectionTest`, `NetworkStatusTest`, `DictationButtonTest`.
- On the emulator, against a played server (nothing paid), airplane mode
  switched by `adb`: the start without a connection; Voice between two turns,
  while recording, at Stop and beside a reply; Record in the notification;
  Text mode; a dictation. Then a server that closes the connection in the
  middle of an answer: opening the Log ended the app as it was before this
  change, and says "Error loading log." with it. Then a network the system
  marked as having a sign-in page while the server could be reached: Record
  stays on and records.

## Send pressed again after a lost answer (2026-12-24, #1008, `docs/SEND-ONCE.md`)

- On a weak connection an entry can be saved while its answer is lost. Send
  pressed again now gets the entry that is there, with its thread and its one
  reply; before, it was saved a second time. (A recorded entry was not: its
  second press said "Streaming session not found", at every press.)
- `SendKeys` (core) makes a random key at the first press. The form keeps it;
  the phone's preferences keep a copy per place, as for drafts, because the
  draft comes back too when the app was ended. `NodeFormModel` sends it with
  every new entry: Write New Entry, Text mode (also from Glean), a reply, and
  a recorded entry of each (`save-as-node`, for a recorded reply with
  `parent_id`). It is forgotten when the entry is saved, when the box is
  emptied by hand and when the draft is discarded.
- After a saved entry the draft is deleted first and the key forgotten after
  it. An app that is ended before the server has deleted the draft finds both
  again. Ended after that, it finds no draft, and a form that opens where the
  server has none (404) forgets the key, so the same words written later are a
  new entry. A draft that could not be read keeps the key.
- Another form at the same place (Write New Entry beside Text mode, a reply
  open in two tabs) that is sent or discarded takes only the phone's copy
  away: a text still waiting for its second press keeps its key. While another
  form's Send is on the way, the phone's copy stays (A.246).
- A form that opens with the server's draft takes the phone's key with it (not
  an edit). Without that, Send on a slow connection, the thread page left (or
  Write New Entry closed) and opened again during the press saved the entry
  twice: the answer took the draft and the key away, and the new form kept the
  text.
- Two forms can get the same entry this way. Where the app asks for the
  automatic reply itself (Write New Entry with Auto-generate on and Agentic
  Reply off, and a thread page's inline reply), both asked, and two replies
  were requested. `AskOnce` (core) asks once per press: the second form waits
  for the first one's reply. A request that failed can be made again.
- What is left: the app ended after the server deleted the draft and before
  the key was forgotten, and the draft can't be read at the next opening
  either. Then the same words and settings at that place open the earlier
  entry.
- 503 `still_saving` shows the server's words and keeps text and key. 409
  `recording_closed` shows its words and lets go of the recording; the next
  Send saves the text as a typed entry.
- As on the web, the key is not bound to an account: the server looks keys up
  among the account's own entries only.
- No key: an edit (the same body again), and Voice's turns.
- A recorded entry's draft goes with the entry on the server: an app ended
  after the lost answer opens with an empty form, and the entry is in the Log.
- Tests: `SendOnceTest`, with a server that saves an entry and cuts its answer.
  On the emulator the same against this branch's server, for each form, with
  the app ended and opened again (Text mode) and the screen turned (a reply)
  between the two presses.

## A live call (2026-12-23)

*The call screen, "Start a call" and `CallService` below are gone since "One way to
speak"; the rules, the sound and the phone's side are in use there.*

The web's and the iPhone's live call (`docs/LIVE-CALL.md`, part "Android"):
"Start a call" on the Voice screen, only where the server says `live_call`
(`LIVE_CALL_V1`, off by default). `AppRoute.Call`, `/call?node=`.

- **The rules are the web's**, in Kotlin (`core/.../call/`), without Android:
  `CallConformanceTest` replays the web's recorded cases
  (`frontend/src/call/conformance/`) and `CallSimulationTest` whole calls, with
  no difference. `CallSession`, `CallController` and `PhoneCallSound` run on
  the JVM too, with a pretended clock, phone, sound and network.
- **Android's side** (`app/.../call/`): `AndroidCallEngine` (`AudioRecord` with
  `VOICE_COMMUNICATION` and the phone's echo canceller, `AudioTrack`),
  `AndroidCallPhone` (mode, focus, places, the screen at the ear, the network),
  `CallService` (the foreground service and the notification "Call with
  Loore"), `CallSpeech` (Loore's parts decoded in memory). They are in use only
  between a call's start and its end: a recording on the Voice screen finds the
  phone as before (`AudioRouting` is unchanged).
- **The call follows its route**, not the Activity: rotation and an Activity
  made anew don't end it; leaving the screen does (its last words are tried on,
  and the next call hears nothing of it), and so does swiping the app away. A restored stack never brings a call back (`RouterSnapshot`).
- **Different from the iPhone:** muted, the microphone is really off; the
  notification has "Mute", "End" and "Continue" in place of a Live Activity and
  stays with "Ending" until the last words are sent; a tablet without an
  earpiece waits when its headphones go; Back does nothing during a call.
- **Taken over from the web's and the iPhone's reviews (2026-12-23):** whatever
  may be a word is sent, and only a voice that is surely one makes Loore quieter
  or wait; "Thinking" stands there only when the turn is over; a call that waits
  for three minutes ends, also in the middle of an answer; opening the
  microphone again has a limit; nothing that was still loading begins to play in
  a call (`ChunkQueue.mayPlay`, `rest`); `/call` opens Voice without
  `live_call`.
- **After the second review of Android's own (2026-12-23):** a swipe from
  Recents is an ordinary end (`CallController.appCloses`; the web's end without
  waiting, `closeNow`, is not in the app any more); a microphone that is silent
  before the call is on is said (`CallSound.isLost`); "End" and "Mute" on the
  notification work while the call starts; a headset that goes during a phone
  call never makes Loore go on aloud by itself.
- The walk of this version was `scripts/call_walk.py`; its follower is
  `scripts/voice_walk.py`.

## Errands (2026-12-23)

The web's errands (A.240; `docs/ERRANDS.md`, "Android"): the offer under a
reply and in Voice, the errand's page `/errands/<id>` in all its states, Loore's
words directly under the answer in the session, the judgement, the line on
Home. `core/.../model/Errand.kt`, `feature/Errands.kt`, `feature/ErrandModel.kt`;
`app/.../feature/errand/`. The server is as the web has it.

- `ErrandModel` is kept for the session under the errand's id, so a note that
  couldn't be saved stays on its sheet through a tab switch, a rotation and a
  lost connection. It is not kept when Android ends the app.
- `ErrandOffers` holds what was pressed under a reply until the server's own
  record of that reply is read again.
- A field is described to TalkBack by its question only while it is empty: a
  description is read in place of the text, and nobody could hear the note
  before sending it.
- The models run on `Dispatchers.Main.immediate`: what is launched begins
  within the launch. A job that clears the variable it is about to be kept in
  leaves itself there; a change was then never saved after the phone was
  turned without a connection. `ErrandModel.saveAfter` keeps the job first,
  and `ErrandsTest` runs the models on a dispatcher that behaves the same.
- The sheet: `written` says that the person wrote since the last save that
  reached the server; only without it does the server's text come onto the
  sheet, and only when it is another one than before (`kept`, as the server
  has it, without the spaces at the ends of lines). `epoch` grows when a save
  begins and when it ends, so an answer to an earlier question is dropped, and
  a question waits for the save under way.
- **Changed for Voice as a whole:** the Voice screen is made anew after a page
  over it, another tab or a turned phone, and began its conversation again each
  time: the reply that was being heard was gone, and the next recording went
  under the entry the page was opened from. Now it goes on, but only when all
  of this holds (`VoicePage`, `SessionModels.voicePage`): no other Voice page
  was opened since, nor the same one again (`Router.voiceOpenings`); the
  conversation is the one this page began (`VoiceTurnController.conversation`
  grows when one begins or ends); and a recording, the wait for a reply or a
  reply stands on the screen. In every other case the page begins as it was
  opened, as before. A conversation that was ended under an open page (half an
  hour in the background) no longer makes the next recording a new thread: it
  goes where the page was opened.
- Tests: `ErrandsTest`, `ErrandScreensTest`; for Voice `VoiceScreenTest`
  (which thread each recording goes into) and `VoiceScreenModelTest`.
- On the emulator, against a server with played providers (nothing was
  paid): one errand from the offer to the judgement and a second one that is
  stopped and deleted; every state in dark and light, on a small phone, with
  the largest text and on a wide screen; the note changed without a
  connection, also with the phone turned meanwhile; the offer in Voice; the
  whole thing switched off. TalkBack and a real keyboard were not tried.

## A form opened again keeps the settings chosen with its draft (2026-12-25)

- The privacy and AI usage chosen by hand belong to the draft (A.245), as on
  the web. Every save of the draft (`POST /api/drafts/`) carries the chosen
  ones (`privacy_level`, `ai_usage`); one not chosen is left out.
- A choice is saved at once with the draft's text, also when no letter
  follows it, and also over an emptied form, whose draft still has its text
  (`NodeFormModel.saveChoice`). A save that fails is tried again every 3 s,
  when the form leaves the screen and at `ON_STOP`, as for the text. While
  there is no draft (no text yet, or an edit whose text is still the entry's)
  nothing is saved: the first text takes the choice along.
- While the form dictates, and until the text is in it, a choice is also saved
  at once with the recording's own draft (`RecordingSettings`, `POST
  …/streaming/<id>/settings`): each choice once, one request at a time, as
  soon as the recording has its id. What the server has answered does not go
  again with the next choice, because something else can have been chosen for
  the recording on another device since. Without an answer or with a 5xx it
  goes again after 3 s, also when the form is gone; a refusal (4xx: an
  entry already, or discarded) is final, and the choice stays in the form. The
  same while a recording that waited is turned into text. After a failure the
  recording waits in this place, so a later choice still reaches it, but never
  makes it more open: the form may hold another text by then. Once it
  continues on another device, or was discarded or sent, the next choice is
  for the next text. What was chosen before still goes to the recording, also
  when the form was closed meanwhile. "Discard draft" while its text is still
  to come takes the typed text alone. Text typed before the
  dictation has its own draft, which takes the choice too. None chosen
  meanwhile is for the text: the recording goes on to its end. AI usage None
  locks only the start: Stop, Resume, "Stop & save" and Retry always work.
- What a form could not save when it left the screen, without a connection,
  stays with its settings (A.246, below).
- Opened again, the form takes over what the server answers with the draft
  (`NodeFormModel.takeSettings`), as if it had been chosen in it; null leaves
  the form's own start. What is chosen in the form before the draft arrives was
  meant for an empty box: it counts where it is stricter than the draft's, or
  where the draft has none, and is saved with the draft's text. An older edit
  brings its settings when it is used ("Use my edit").
- Discard draft returns both selectors to the form's start, and what is
  written next is a typed text, also where a recording's was. After Send the
  next entry starts from the account's defaults.
- Without craft mode the form shows its two selectors for a draft that brings
  one of the two, until Discard draft or Send, so that the person sees what
  will be used and can change it (`NodeFormModel.showsSelectors`; a heuristic,
  the same on the web and the iPhone). For any other draft it shows none.
- A reply's AI usage follows the entry above it, as its privacy does: the
  page gives the form what replies there start with (`reply_ai_usage`), when
  it is opened and after an edit on the same page. What the page has said since
  the form asked for the entry itself goes before that answer, for the privacy
  too, and the same value again is no change. A value chosen by hand for
  the reply stays. When the answer to a saved edit does not name it (an older
  server), the page is loaded again, and until that has answered the entry's
  own value counts. Tests: core `NodeFormModelTest`, `ThreadPageTest`; app
  `ReplyFollowsEntryTest`.
- **Tests:** core `DraftSettingsTest`; app `DraftSettingsScreenTest` (the
  sheet with its two selectors and Discard draft, with and without craft
  mode, and without a connection), `DictationButtonTest` (the buttons with
  None chosen while it records).

## What a person writes stays until they send or discard it (2026-12-25, A.246)

Android's half of #1014, #1024 and #1029; the rules are in `docs/DRAFTS.md`.

- **A form's text and what it knows of its draft** are one object (`Writing`):
  the form's name (`form_key`), the number of its last change (`revision`), the
  stored draft it goes on with (`version`, sent as `continues`), the settings,
  an edit's `base_content`, a recording's `session_id` and the account. A
  deletion names what was sent (`Sent`) or shown, never more.
- **The answer to Send is for what was sent.** The box stays open while it is
  awaited. A form at the place that holds something else by then, this one or
  one opened since, stays open with it and says so just above Send, also over
  the keyboard ("What you sent is saved as an entry. Send saves this text as a
  new one."); the page does what doesn't leave it (`onSavedMeanwhile`). The
  others let go of the same text (`NodeFormModel.succeed`, `OpenForm`). The
  deletion names the new entry
  (`entry_id`): the server then takes an earlier state of its text along. After
  an edit's Save the edit on offer goes only if it was written on an older
  version of the entry, and a form that stays open goes on from the entry's text
  as the server answers it: it doesn't store a change of the spaces around one.
- **A draft that comes in late** never takes the place of what was begun here: a
  typed text, a dictation, a Send that waits (`hasBegun`). It is offered below
  the box, like any other draft that lies under the one shown, and the line
  above it names the settings chosen for it that are stricter than the form's
  (`olderDraftNotice`), because a copied text gets the form's. When the server
  doesn't say whether there is a draft, the form says so and asks again after 3,
  6, 12, 24 and then every 30 s, and at once when the connection is back
  (`DraftAutosaver.askUntilAnswered`).
- **What the server doesn't have yet** stays when the form closes
  (`UnsavedDrafts`): saved at once, tried again every 3 s and when the
  connection is back, and the next form at the place goes on with it. It is on
  the phone, too (`UnsentTexts`, in `noBackupFilesDir`, a file for each text in
  its account's folder), because Android can end the app without a word: at the
  next launch it is saved, or stands in the form. It goes once the server has it
  or it is sent or discarded, and with the person's own sign-out, which asks
  first as it does for recorded audio (`SignOutQuestion`, `UnsentHere`).
- **Forms at one place that show the same** follow each other
  (`UnsavedDrafts.together`): Text mode's stays open behind Write New Entry, and
  a setting chosen in the one counts in the other before it sends. Also while
  the text isn't saved yet: the form that changes or discards it takes over what
  is to be saved from the one it was written in (`UnsavedDrafts.takeOver`).
- **A text stays under what it was written under:** two pages can have different
  copies of one entry, and without a connection nobody knows which one is older.
  A reply or an edit that another form goes on with starts there with the
  stricter one of what was shown when it was written and of what this page has
  (`Writing.under`, on the phone too), unless something was chosen by hand. A
  form that couldn't read the entry when it opened does so once the server
  answers about its draft, and takes the settings where they are stricter.
- **An older server** names no `version` and keeps one draft for a new entry and
  for each reply. A draft that comes in late goes before what was typed there,
  because the next save would replace it (`showBefore`); each deletion names
  the draft's `draft_id` for it.
- Heuristics (the web's): the pauses above, and a form waits at most 5 s for
  what is on its way before it asks for its draft.
- What is left: what the server or the form said about a recording (its note)
  is not kept over an ended app.
- **Tests:** core `ChangedAfterSendTest`, `DraftNotLoadedTest`,
  `LeavingFormsTest` (all three against `DraftServer`, the server's rules in
  small), `SignOutQuestionTest`; app `ChangedAfterSendScreenTest`.

## Recorded audio stays on the phone until the server has it (2026-12-25, A.247)

Android's half of #769, #752 and #987; the server's is
`backend/utils/recording_pieces.py`.

- Every chunk goes with its SHA-256 and the account it was recorded under. It
  leaves the phone when an answer names that very digest, or says that the
  person discarded the recording on this phone (`session_discarded`). A server
  that names no digest is an older one: its 2xx counts as before. Every other
  answer keeps the chunk (`ChunkUploader.classify`).
- What waits is tried again at the next launch, when the app is back on the
  screen, when the phone has a connection (`UploadWorker`), and as soon as the
  server answers anything after a failure (`tryAgain`). Stop's pass over the
  queue ends at the first chunk that gets no answer at all.
- `RecordingState` says what a recording is for this phone. `full`: it stops
  and is finalized. `continued_elsewhere` and `ended`: it stops, what is left
  is sent, nothing is finalized (`onElsewhere`). A chunk that has no place in
  it any more lies in a recording of its own (`ChunkRecord.movedTo`), which is
  released once all of it is there. The server's sentence is shown once per
  recording, as a toast that stays; when a recorder stopped, with the error
  sound and a notification. An older server's refusal gets "What you recorded
  is kept on this phone, and Loore tries again later."
- A recording nobody on this phone records or finishes is released once all
  of it is sent, however old it is (`letGo`). It replaces the release within
  the server's 45 s after a relaunch. Leaving Voice after Stop, while the last
  chunks go, still sends the recording.
- `SignsOfLife` tells the server that a recording is still this phone's while
  it is paused, or while audio waits here and none was confirmed for 60 s;
  once at Resume; once when the app leaves the screen, since the phone may
  suspend it (`…/alive`). An older server does not know the request: nothing
  changes there.
- A folder whose manifest is missing or can't be read belongs to the account
  its chunks name. Chunks that name nobody, or two accounts, are neither sent
  nor deleted, whoever signs in or out; only when the server lets an account
  continue that recording on this phone do they go along.
- Voice offers the unfinished recordings one after the other, also one that
  another device holds ("Continue here", "Leave it there"; not a browser's
  WebM), and with it the server's note (`RecordingOffer`). A Discard waits for
  the answer; one that is refused or fails is said in the banner, and the
  offer stays.
- A Voice recording that doesn't start, or can't be continued, because Loore
  gives no answer or can't answer now is said aloud too, by the device's own
  speech (`SpokenRefusal.NOT_REACHED`, #1032). A refusal in the server's words
  and a missing microphone are shown as before.
- A writing form asks before a recording's text comes into its box, as the
  web's does (#389): `NodeFormModel.offer`, `takeRecording`,
  `dismissRecording`; `LeftRecording` makes the requests. It sends first what
  this phone still has of the recording. "Continue here" stops it on the other
  device. While its text comes the box can't be written in, as on the web and
  the iPhone: its words are the person's own once all of them are here, with
  its settings. If the text does not come, the box is as before and the
  recording is offered again. After each answer the form asks once more: there
  may be another recording. Text mode's form, which stays for the next visit,
  offers there what it left behind.
- A typed text and a recording in one place (#1027): whichever is newer, the
  text stands in the box and the recording is offered (`older_draft`,
  `interrupted`). "Discard" at the offer leaves the text.
- A recording's words never stand in the form, or in its draft, with more open
  settings than the recording has (`docs/DRAFTS.md`, "The words of a recording
  keep its settings"; `NodeFormModel.takeRecorded`, `recorded`). In a dictation
  that is from its first words on, after "Recover" once the text is whole: the
  form shows the stricter of the two, without craft mode too, each save names
  both, and it stays so when the entry above becomes more open. A choice made
  after the recording began, or after "Recover", counts for the whole and goes
  to the recording at once; one from before only where it is stricter, which the
  request says (`only_stricter`), because something stricter can have been
  chosen for the recording elsewhere. The recording's settings are those the
  server names beside it (`recorded`), after "Recover" the ones that come with
  its text: what a new text starts with here can be older than what the server
  has. An older server names only a chosen setting that is stricter than that;
  one it leaves out stays as the offer had it. A choice that is still on its way
  to the recording counts in the next form, too (`RecordingChoices.newest`). A
  text that doesn't come, or is discarded, leaves the form with its own
  settings, and so does a dictation that is left with Text mode's form, unless
  words of it are in what the person wrote.
- The box can be changed while a dictation becomes text, and what was changed
  stays (`SpokenText`, the web's `utils/lateWords.js`): only paragraphs that are
  new are added, at their place in the recording, or at the end where the person
  changed that place, which the form says. The caret stays at its letter
  (`caretIn`), and a letter typed in the moment in which words come in is kept
  with them (`typedInto`).
- A form that loads the text of a finished recording keeps its session, so the
  entry gets the audio. When that session is gone at Send, the form says so
  and the next Send saves the text as a typed one. "Discard draft" ends it,
  too: what is written after it is a typed text.
- Heuristics: a form gives up on a text when the server has answered for 5 min
  without anything new (the web's); Voice and Text mode's form wait at most 5 s
  for what is left to be sent and released (`RecordingUploads.awaitReleases`).
- **Tests:** core `RecordingsKeptTest` (against `KeepingServer`, the server's
  rules in small), `SignsOfLifeTest`, `LeftRecordingTest`,
  `RecordedSettingsTest`, `SpokenTextTest`, `UploadBytesTest`; app
  `RecordingUploadsTest`, `LeftRecordingScreenTest`;
  changed: `ChunkUploaderTest`, `VoiceRecorderTest`, `DictationTest`,
  `VoiceTurnTest`, `VoiceScreenModelTest`, `VoiceRefusalSpeechTest`,
  `DraftSettingsTest`, `DictationFormTest`, `VoiceScreenTest`.

## The thread's heading on a narrow screen (2026-12-25)

- On a thread's page the title keeps its line; where Voice Mode or
  Auto-generate has no room beside it (a phone 360 dp wide, large text), it
  stands below, at the right. Test: `ThreadHeaderTest`.

## Differences from the iPhone app

| Area | iPhone | Android | Why |
|---|---|---|---|
| Back | swipe from the edge | system Back: pops the tab's stack, at another tab's root selects Home, at Home's root leaves | platform (§3.1) |
| Re-tapping the selected tab | (SwiftUI default) | returns that tab to its root | Android navigation convention |
| Sign-in screen footnote on one-time links | shown | left out | no longer matches the server since #703 (§3.4) |
| Paste instruction | "choose Copy Link" | "choose Copy link" | Android's menus say "Copy link" |
| Paste | the system Paste button | a Paste button that reads the clipboard when tapped | platform (§3.4) |
| First launch after an install | clears a Keychain record an earlier install left | nothing to clear | Android deletes the app's files with the app |
| Dialogs (Logout, craft mode, invite question) | confirmation dialogs and the dialog card | Material alert dialogs in Loore's colours | platform |
| Account deletion's paste instruction | "touch and hold Review and confirm in the email, choose Copy Link" | "… in the email, copy the link" | mail apps on Android name the item differently |
| Shared files (the export) | deleted when the share sheet closes | deleted at the next launch, at sign-out, or by a newer export | Android does not say when the receiving app has read the file (§3.31) |
| Workspace bubble menu | context menu on a long press | a dropdown on a long press; Edit and Delete also as accessibility actions | platform |
| References' card for saving pages | "Save from Safari or another app"; the share extension saves by itself | "Save from Chrome or another app"; the share opens Save a reference with the link filled in | Android's share target opens the app (2026-12-12) |
| Send while typing | the row pinned above the keyboard whenever the text has focus | pinned the same way, except when the whole form fits above the keyboard: then the form is brought into view and the row stays in place | asked for on 2026-12-12: no pinning when the row is visible anyway |
| An inline reply in a Chat thread with the account at None and Auto-generate on | asks for a reply; the server refuses it (PR 917) and the refusal's sentence shows | asks for nothing and shows the same sentence (`AccountAI.OFF_MESSAGE`) | "in an account set to None no control starts a new AI request" (2026-12-14) |

## Shared with the iPhone (left as they are, from the review of PR 876)

Behaviours the iPhone app has too, kept the same on Android for now:

- An inline reply set to AI usage None still asks for the automatic reply
  when auto-generate is on; the server refuses it and a toast says why,
  instead of "Turning off auto-generate" (B9).
- When a reply's stream ends by itself (five failed reconnects, too many
  streams, the server's close), a reload while the reply is still being
  written does not open the stream again; the final text still comes from
  `llm-status` (B10).
- A default model whose save failed stays shown in the picker; only the line
  under the settings says it failed (B11).
- From the third review (raised with Peter): a revert made from the history
  while the Todo or a prompt's editor is open replaces the typed text, which
  is not set aside ("Accept new default" too) (finding 2); "Revert to this
  version" and "Accept new default" post without asking first (finding 3);
  a new artifact made under a kind that already exists sends no
  `base_content` and becomes its newest version, and "Create Todo" after a
  failed first load saves without `base_revision` (finding 6). The history
  keeps the earlier version in each case.

## Input kept across a tab switch and a configuration change (review 3, finding 1)

Only the selected tab's top screen is composed, and a rotation, a dark-mode
switch, a font-size change or a split-screen resize recreates the activity.
Every editor's text, base version and open question therefore lives in a
model kept for the sign-in session (`SessionModels.keep`, `rememberKept`,
`rememberKeptState`), as the writing forms already did; small flags use
`rememberSaveable`. Checked, screen by screen:

| Screen | What is kept |
|---|---|
| Writing forms (reply, edit, new entry, Text mode) | session (unchanged) |
| Todo | the editor's text, the version it opened on, the conflict question, the texts set aside, quick add, the row "+" |
| Artifacts and the new-artifact form | the form's text, description, kind, base, the "Unsaved changes" and delete questions (the new-artifact form is dropped after Save or Cancel) |
| Profile | the edit, its base version, the two questions, the history sheet |
| Prompts | the edit (a reload keeps it), the history sheet |
| Share | the form's text and type, which share is edited, the publish and delete questions, a refusal |
| Account | username, new address, the pasted confirmation link, the craft-mode question |
| Delete my account | the typed username, "link sent", the dialog and paste sheets, the pasted link |
| Confirm email, Confirm deletion | the model (a rotation does not post the token again) |
| Updates sheet | a poll's typed or drafted answer (a draft being written is watched again) |
| Log | the search's query and results, the rename and delete dialogs and the typed name, the plus's Write New Entry sheet |
| Welcome, waiting page | the prefill card's answer, the Write New Entry sheet |
| More | the Logout and craft-mode questions |
| Proposal card | the row "+" text |
| Sign-in | session (unchanged) |

## The Profile page says when an edit waits (2026-12-25, #619, A.248)

While an edit the person saved is not in the profile yet, the page says
between the meta line and the divider, over the text and over the editor:
"Some of your edits are not in this version yet. The next update adds
them." The same words, place and look as on the web and the iPhone
(`DocStatusLine`; TalkBack reads it when it appears). It reads
`edits_waiting` of the dashboard's `latest_profile`; a server that doesn't
send the field means no line. The version history shows single versions and
has no line. Tests: `ProfileWaitingEditTest` (core), `ProfileScreenTest`
(app, with a server of its own; draws the page to `LOORE_SNAPSHOT_DIR`).

## Decisions taken while building

- **Tolerant JSON by hand, not `@Serializable`:** payloads are parsed to
  kotlinx.serialization's `JsonElement` and read field by field. Generated
  decoders fail a whole object on one mistyped field; the iPhone's convention
  is that only ids are required. The tree needs `JsonElement` anyway (§3.21).
  Lists are all or nothing, as the iPhone's `tolerant(.x, default: [])`: one
  element without its id empties the list.
- **Deep reply trees: the iPhone's scan, not `JsonElement`** (§3.21 said to
  parse to `JsonElement`, "whose parser handles deep nesting"; it does not:
  kotlinx.serialization refuses a 3,000-level thread as "too nested").
  `NodeTreeDecoding` is a port of the iPhone's: one pass cuts each node's
  `children` array out of the text, each node is parsed shallow, the tree is
  rebuilt from the last node back. Same behaviour, the design's mechanism
  changed.
- **Robolectric runs the Compose tests on Android 14 (SDK 34):** its Android
  16 sandbox needs Java 21, and the build stays on JDK 17 (§6).
- **Open string values as value classes** (`AIUsage("none")`,
  `NodeType("brand_new_type")`): unknown values keep their raw string.
- **The shared files are read in place:** the JSON fixtures by the tests and
  the fonts and their licences by a build task, from `ios/` (as the design
  decided for the fixtures).
- **Screens' models live per sign-in session** (`SessionModels`), not in
  AndroidX ViewModels: they survive configuration changes and end at sign-out,
  so another account starts with empty screens.
- **Prefs:** DataStore, loaded once at launch into memory; writes go through
  in order.
- **Screen models run on the main thread, tests on one thread:** the writing,
  draft and thread models expect their calls on one thread, as the iPhone's
  main-actor classes; the JVM tests run them on a single-thread dispatcher
  (`StubbedAppTest`), the counterpart of the iPhone's `StubURLProtocol`
  setup.
- **Writing forms live in `SessionModels`** under a key (the inline reply per
  thread page, the sheets per target): a rotation keeps the text, and a Send
  or a save on its way runs in the session's scope, not the screen's.
- **The SSE stall timeout is OkHttp's read timeout** (45 s without a byte
  reconnects), in place of the iPhone's separate stall watcher.
- **Home's cards default to Voice**, as on the iPhone.
- **The Account's default model** is saved when the person picks one and
  when the server replaces a preference it no longer offers, as on the
  iPhone.
- **The tab stacks are the app's own** (`Router`, a list per tab), not
  Navigation Compose: the router is the iPhone's, ported with its tests,
  and runs on the JVM. After the system ends the process, the Activity's
  saved state brings the stacks back as web paths (`RouterSnapshot`, §4 row
  6), for the same account only, without Voice, Glean screens, the confirm
  pages or web pages.

## "Revert to this version" asks first (2026-12-23, #893)

As on the web and the iPhone: `VersionHistorySheet` asks in a `LooreDialog` with two `ChoiceButton`s and the
same words (`RevertQuestion` in `:core`) before any revert. "Cancel", Back and a tap outside leave the history
as it was. `LooreDialog` takes a title style: this title uses lining figures. Tests: `RevertQuestionTest`,
`RevertQuestionScreenTest`.

## Known gaps (later milestones)

- **Not built:** audio file upload from the writing form (craft mode; the
  picker and the copy to cache); a reply form under a gleaning
  (`submitReadReply`, with its recorded case); a news gleaning's article
  cards ("What Loore read", "Discussion ↗"); Selection's "•\t" copy format
  and the link's long-press menu (Open Link / Copy Link); the waiting page's
  "Get notified" email form; the web's header that names the Log and
  References side by side (#855; on Android References is under More, as
  on the iPhone).
- **Open questions from the dictation port:**
  - The root screen does not pass a recording in progress (Voice's or
    `dictationInProgress`) to `Gates.rootScreen`, so a gate (the waiting
    page, a lapsed subscription) can replace the screen of a recording; the
    iPhone keeps it until the recording is done.
  - Voice does not refuse Record while a dictation records (nor does the
    iPhone); the two would share the microphone.
  - After the 15-minute status poll gives up, the form stays "Finalizing"
    with Send disabled, as on the iPhone.
- **Built but tried only on the emulator:** everything under "Recording,
  Voice and reply audio"; the README's device list says what a phone must
  check.
- Reveal animations (the iPhone's fade-ins) are not ported.
- The share of devices on Android 12 and later (§11 item 19) was not checked:
  it is read from Android Studio's distribution chart, which needs Studio.
