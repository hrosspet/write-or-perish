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
  only from the debugger (the marker file in README "Debug launch extras")
  and never from a launch out of Recents; the session cookie only for the
  local backend, never stored.

## M2 — Shell, gates and reading a thread (built)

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
- **The tab stacks are the app's own** (`Router`, a list per tab), not
  Navigation Compose: the router is the iPhone's, ported with its tests,
  and runs on the JVM. After the system ends the process the app starts at
  Home (the iPhone's behaviour, not §4 row 6 yet).

## Known gaps (later milestones)

- Sign in with X, Connect X, the Admin web view and the other signed-in web
  views (§3.5): need the cookie web views; Admin opens in the browser without
  the app's sign-in until then. Deferred until they can be tried on a device.
- The thread's writing and actions, the full markdown (quote cards, node
  titles, images, autolinks), Search (M3); Home's cards (M4); recording, Voice,
  the lock screen (M5–M7); the workspace, Import, Export, Share, Commons, the
  rest of Account and the Waitlist's email form and prefill consent (M8).
- On screens this build has: the Log's ⋯ menu (Rename thread, Delete thread)
  and its Search magnifier; the thread's header (Voice Mode, Auto-generate),
  the focal footer's pin, audio and download, and every action; Home's
  greeting and cards (a placeholder for now); Account's email change, Connect
  X, default model, Glean, the experimental switches, "Start from your
  tweets", the thinking cue and account deletion; the waiting page's email
  form, prefill consent and starting point (About and Logout are plain buttons
  there, not the ⋯ menu); Download your data and account deletion on No
  subscription and Account not active.
- Restoring the tab stacks after the system ends the process (§4 row 6).
- Reveal animations (the iPhone's fade-ins) are not ported.
- The share of devices on Android 12 and later (§11 item 19) was not checked:
  it is read from Android Studio's distribution chart, which needs Studio.
