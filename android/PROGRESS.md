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
- **Nothing has run on an emulator or a phone yet.** The Mac this was built on
  has no JDK or Android SDK; every build ran on GitHub's runners. The screens
  have not been looked at: their look follows the iPhone's code (tokens,
  sizes, paddings), not a comparison of screenshots. The device list is in
  `README.md` ("Only a real phone can test").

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
once; the Updates sheet keeps a typed poll answer; while signed out the
cookie jar refuses sign-in cookies; CI checks the Gradle that writes the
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
  screen and from `ON_STOP`; an edit draft older than the entry offered,
  never loaded over it (#761, #766), the edit's `base_content` and the
  newer-version refusal (#799). The send order: content required,
  Regenerate audio?, Apply to replies too?, the 100,000-character cap and
  Long entry, This reply will be public (with Don't show this again); Not
  public yet (409 `quotes_not_public`). Bodies of `POST /api/nodes/`,
  `PUT /api/nodes/<id>`, `POST /api/textmode/start` and the automatic reply
  request as the iPhone sends them (tested field by field).
- **Text mode (typed)** and **Write New Entry** (More, craft mode).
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

## M4 — Home (built, Text path)

- Home's greeting and cards: Reflect and Glean with the Voice / Text switch
  remembered per card, or Voice, Text and Share without Glean. Voice opens
  the placeholder until Voice mode is built.

## M8 — Account (partly built, ahead of the doc's order)

- Email changes (send, resend, cancel, remove with X, paste the confirmation
  link), the default model picker, External references and Public sharing,
  the Glean switch, "Start from your tweets".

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
| A cookie set by an answer that arrives after Logout | stored: the next launch can be signed in again (unchanged in this PR) | not stored until the next sign-in begins | review of PR 876, finding 3 |

## Shared with the iPhone (left as they are, from the review of PR 876)

Behaviours the iPhone app has too, kept the same on Android for now:

- A draft that arrives after the person started typing in a new form
  replaces the typing (B8).
- An inline reply set to AI usage None still asks for the automatic reply
  when auto-generate is on; the server refuses it and a toast says why,
  instead of "Turning off auto-generate" (B9).
- When a reply's stream ends by itself (five failed reconnects, too many
  streams, the server's close), a reload while the reply is still being
  written does not open the stream again; the final text still comes from
  `llm-status` (B10).
- A default model whose save failed stays shown in the picker; only the line
  under the settings says it failed (B11).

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
- **Home's cards default to Voice**, as on the iPhone, although Voice mode is
  not built yet: a card in Voice opens the placeholder.
- **The Account's default model** is saved when the person picks one and
  when the server replaces a preference it no longer offers, as on the
  iPhone.
- **The tab stacks are the app's own** (`Router`, a list per tab), not
  Navigation Compose: the router is the iPhone's, ported with its tests,
  and runs on the JVM. After the system ends the process the app starts at
  Home (the iPhone's behaviour, not §4 row 6 yet).

## Known gaps (later milestones)

- Sign in with X, Connect X, the Admin web view and the other signed-in web
  views (§3.5): need the cookie web views; Admin opens in the browser without
  the app's sign-in until then. Deferred until they can be tried on a device.
- **Need a device (not built):** recording and dictation (M1b, M5), Voice
  mode and the thread's "Voice Mode" button (M6), reply audio, the speaker
  and download in the focal footer, the thinking cue setting (M6), the lock
  screen, notifications and the foreground service (M7), audio file upload
  from the writing form (the picker and the copy to cache want a phone to
  check), recovered recordings in a draft, Sign in with X, Connect X,
  Disconnect X and the other cookie web views (§3.5).
- **CI-verifiable, not built yet (M3):** proposals (parser and card), the
  complete markdown
  (quote cards with `resolve-quotes`, node titles, images, the autolink
  scanner, checklist toggles from the rendered text, selection across
  paragraphs), the focal card's "Actions taken" and the system prompt's
  gleaning head.
- **CI-verifiable, not built yet (M4):** starting a glean (the Glean button and
  its picker, "Glean for this reflection"), the gleaning page and verdicts,
  References list and detail, the Glean card's source row.
- **M8 not built:** account deletion and restore from Account, the workspace
  (Profile, Todo, Artifacts, version history, Prompts), Import, Export,
  Share, Commons, Welcome, Confirm email as its own screen, the waiting page's
  email form, prefill consent and starting point; Download your data and
  account deletion on No subscription and Account not active.
- Restoring the tab stacks after the system ends the process (§4 row 6).
- Reveal animations (the iPhone's fade-ins) are not ported.
- The share of devices on Android 12 and later (§11 item 19) was not checked:
  it is read from Android Studio's distribution chart, which needs Studio.
