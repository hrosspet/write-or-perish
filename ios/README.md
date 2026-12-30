# Loore for iPhone

A native SwiftUI app with the same features as the desktop web app, against the
same backend. Why native: on a locked iPhone, Safari cannot start a reply's audio
by itself; the app keeps its audio session alive from the record tap to the end of
the reply. The design is in [`docs/IOS-APP-DESIGN.md`](../docs/IOS-APP-DESIGN.md);
the milestone log, the parity table, deviations from the web and known gaps are in
[`PROGRESS.md`](PROGRESS.md).

Contents: [Requirements](#requirements) · [Simulator](#build-and-run-in-the-simulator) ·
[Install on your iPhone](#install-on-your-iphone-free-apple-id) ·
[TestFlight](#shipping-a-testflight-build) · [Signing in](#signing-in) ·
[The share sheet](#the-share-sheet) · [Backends](#backends) · [Debug launch arguments](#debug-launch-arguments) · [Tests](#tests) ·
[Device checklist](#only-a-real-iphone-can-test) · [Staging checklist](#check-on-staging) · [Fonts](#fonts)

## Requirements

- macOS with **Xcode 26** (iOS 26 SDK; the app runs on iOS 17 and later).
- **XcodeGen**: `brew install xcodegen`. The Xcode project is generated from
  `ios/project.yml` and is not committed.

If `xcode-select` points at the Command Line Tools, prefix Xcode commands with
`export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer;` or run
`sudo xcode-select -s /Applications/Xcode.app` once.

## Build and run in the simulator

```sh
cd ios
xcodegen                 # after every pull that adds or removes files
open Loore.xcodeproj     # then pick an iPhone simulator and press Run
```

Command line:

```sh
cd ios && xcodegen
xcodebuild -project Loore.xcodeproj -scheme Loore \
  -destination 'platform=iOS Simulator,name=iPhone 17' build
```

In the simulator a Debug build talks to the local Docker backend (`make dev`:
`http://localhost:5010`). Sign in as the test user with the helpers under
[Backends](#backends).

## Install on your iPhone (free Apple ID)

A free Apple ID is enough. It gives a "Personal Team" whose builds run for 7 days
(then press Run again) and allows three such apps on a phone at a time. A paid
membership lifts the 7-day limit and adds TestFlight (see
[Shipping a TestFlight build](#shipping-a-testflight-build)) and push notifications.

1. **Add your Apple ID to Xcode.** Xcode → Settings → Accounts → **+** → Apple ID →
   sign in. A team named "<your name> (Personal Team)" appears.
2. **Find your team id.** `cd ios && xcodegen && open Loore.xcodeproj`, select the
   **Loore** target → **Signing & Capabilities** → Team: pick your Personal Team. Then
   **Build Settings** → search "Development Team": the 10-character value is your team
   id. (XcodeGen overwrites this choice the next time it runs; step 3 keeps it.)
3. **Save your signing settings** in `ios/Config/Signing.local.xcconfig` (git-ignored,
   survives `xcodegen`):
   ```
   DEVELOPMENT_TEAM = ABCDE12345
   // Only if Xcode says the bundle id is not available:
   // LOORE_BUNDLE_ID = org.loore.app.yourname
   ```
   Run `xcodegen` again and reopen the project.
4. **Connect the iPhone** by cable, unlock it and tap **Trust** on "Trust This
   Computer?". In Xcode pick the iPhone as the run destination (top bar).
5. **Turn on Developer Mode** (once): on the iPhone, Settings → Privacy & Security →
   **Developer Mode** → on, then restart and confirm. The switch appears only after
   Xcode has seen the phone.
6. **Choose the build.** For everyday use build **Release** (production backend, no
   debug tools): Product → Scheme → Edit Scheme… → Run → Build Configuration →
   **Release**. Keep **Debug** for the device checklist when you want the debug tools
   (on a phone it also starts on production; see [Backends](#backends)).
7. **Press Run.** The first launch stops at "Untrusted Developer": on the iPhone,
   Settings → General → **VPN & Device Management** → your Apple ID → **Trust**, then
   open Loore from the home screen.
8. **Allow the microphone** at the first recording and **notifications** when asked
   (they say "Recording paused — tap to resume" after an interruption). At the first
   voice recording the lock screen asks **"Allow Live Activities from Loore?"**: tap
   Allow, or the recording controls fall back to the Now Playing ones.

The app has two extensions signed with the same team: a widget extension
(`LooreLiveActivity`, the voice Live Activity; bundle id the app's plus `.LiveActivity`)
and a share extension (`LooreShare`, "Loore" in the share sheet; the app's plus
`.Share`). Xcode creates both ids on the first Run.

After 7 days the app stops opening: connect the phone and press Run again (nothing is
lost; your writing lives on the server). After the first cable install Xcode can also
reach the phone over the same Wi-Fi.

## Shipping a TestFlight build

For the alpha: the app reaches the testers' iPhones through **internal** TestFlight
testing, which needs no Beta App Review. Every internal tester is a user of your App
Store Connect account. Apple's pages for the steps below:
[enrolment](https://developer.apple.com/programs/enroll/),
[distributing from Xcode](https://developer.apple.com/documentation/xcode/distributing-your-app-for-beta-testing-and-releases),
[adding users](https://developer.apple.com/help/app-store-connect/manage-your-team/add-and-edit-users),
[internal testers](https://developer.apple.com/help/app-store-connect/test-a-beta-version/add-internal-testers).
Steps marked *(unverified)* could not be checked against Apple's documentation or
without a paid account.

### Once: membership and signing

1. **Enrol** in the Apple Developer Program as an **individual**. Apple asks for an
   Apple Account with two-factor authentication, your **legal name** in the first and
   last name fields (an alias, nickname or company name delays approval; the legal name
   is shown as the seller on the App Store), an email, a phone number and an address.
   **The enrolment address can't be a P.O. box.** A P.O. box is allowed only as the
   EU Digital Services Act trader address, which Apple displays for apps on the App
   Store in the EU; Apple says distributing only through TestFlight doesn't make you a
   trader, so that step can wait for the App Store release.
2. **Xcode → Settings → Accounts**: select your Apple Account. When the membership is
   active, the paid team is listed next to your Personal Team *(unverified: the exact
   label)*. Its team id: [developer.apple.com/account](https://developer.apple.com/account)
   → Membership details → Team ID (10 characters).
3. **Edit `ios/Config/Signing.local.xcconfig`**: set the paid team and delete the
   `LOORE_BUNDLE_ID = …` line, so the committed default from `Signing.xcconfig` applies
   (`org.loore.app`, `org.loore.app.LiveActivity` for the Live Activity extension and
   `org.loore.app.Share` for the share extension):
   ```
   DEVELOPMENT_TEAM = <paid team id>
   ```
   The bundle id is permanent: App Store Connect can't change it after the first build
   is uploaded. If Xcode says `org.loore.app` is not available to the paid team, stop
   before uploading anything, choose the permanent id and commit it as
   `LOORE_BUNDLE_ID` in `Signing.xcconfig` rather than in the local file.
4. **Regenerate the project**: `cd ios && xcodegen generate && open Loore.xcodeproj`.
   Signing & Capabilities of **Loore**, **LooreLiveActivity** and **LooreShare** should
   show the paid team with "Automatically manage signing".
5. **Accept the agreement**: sign in to [App Store Connect](https://appstoreconnect.apple.com)
   → **Business**, and accept any agreement waiting there. Apple: "You can't add an app to
   your account until the Account Holder signs the latest agreement in the Business
   section." A free app needs no Paid Applications Agreement.

### Each build

6. **Archive**: in Xcode's toolbar choose the **Loore** scheme and **Any iOS Device** as
   the destination, then Product → **Archive**. The scheme archives the **Release**
   configuration: production backend, no debug tools, launch arguments ignored. The
   Organizer opens with the archive when it finishes.
7. **Distribute**: optionally first select the archive → **Validate App**, which runs
   Apple's initial checks without uploading. Then select the archive → **Distribute App** →
   **TestFlight & App Store** → Distribute. Apple describes this option as updating the
   build number, signing automatically and uploading symbols. The same through **Custom**:
   App Store Connect → Upload, with **Manage Version and Build Number** checked. Keep the
   build number management on: `project.yml` fixes `CURRENT_PROJECT_VERSION` at 1, and
   every upload needs a new build number. (**TestFlight Internal Only** would also work
   for the alpha, but a build uploaded that way can never be submitted to the App
   Store.)
   - On the first upload Xcode asks for the details of the App Store Connect app record
     and creates it: name, primary language, SKU (letters, numbers, hyphens, periods and
     underscores; it can't be changed later). The name is the App Store name, 2–30
     characters, and must not be used by another app. If "Loore" is taken, use another
     name; the home-screen name stays Loore *(unverified: whether "Loore" is free)*.
   - If Xcode doesn't offer to create the record, create it first in App Store Connect:
     **Apps → + → New App** → iOS, the name, primary language, bundle id
     `org.loore.app`, SKU → Create. Then distribute again.
   - Export compliance: `Info.plist` sets `ITSAppUsesNonExemptEncryption` to NO (the app
     uses only HTTPS and the Keychain), so App Store Connect doesn't ask the encryption
     questions for each build.
8. **Wait for processing**: the build appears in the app's **TestFlight** tab after Apple
   processes it, and Apple emails you when that is done. You can do step 9 meanwhile,
   once the app record exists.

### Once: testers

9. **Users and Access → People → +** for each tester: first name, last name, email (any
   address; it needn't belong to an Apple Account yet). Role: **Marketing** only. Leave
   **Access to Reports** off: users with reports access see every app and can't be limited
   to one. Next → choose the **Loore** app → **Invite**.
   - Sales and Customer Support can't be internal testers. Only Account Holder, Admin,
     App Manager, Developer and Marketing can; of these, Marketing can't upload builds
     (that needs Account Holder, Admin, App Manager or Developer).
   - Invitations expire 3 days after they are sent and can be resent after that.
   - An individual membership can add up to 50 users.
10. **TestFlight → Internal Testing → +**: name the group **Alpha**, tick **Enable
    automatic distribution**, Create. In the group, **Invite Testers** → tick each tester
    → Add. A tester missing from that list hasn't got an eligible role, or may not have
    accepted the step 9 invitation yet *(unverified: whether pending users are listed)*.
    If the first build isn't in the group (it was uploaded before the group existed),
    add it with **Add Builds** in the group, then fill in **What to Test**. Testers can
    install each build for 90 days.

### What to send the testers

1. Accept the invitation email from App Store Connect: sign in with your Apple Account,
   or create one there.
2. Install **TestFlight** from the App Store on the iPhone.
3. Open the TestFlight invitation for Loore (a second email, which arrives once a build
   is in the Alpha group) on the iPhone, accept it in TestFlight and tap **Install**.
4. Loore needs **iOS 17** or later. The lock-screen recording controls (the Live
   Activity's pause, resume, stop and record buttons) need **iOS 18**; on iOS 17 the lock
   screen shows the standard Now Playing controls instead.
5. **Sign in with an email link**: Sign in with Email → your address → Send Sign-in Link.
   In Mail, touch and hold the sign-in button → **Copy Link**. Back in Loore, paste it
   (the paste button or the field) → Sign in. The link lasts 15 minutes.
6. **Signed up with X and no email on Loore?** Either add an email first: on loore.org,
   signed in, open **Account** → Email → enter the address → **Send confirmation link**,
   and open that link in the same browser (it confirms only inside your signed-in
   session); then sign in in the app with that email. Or use **Sign in with X** in the
   app: it signs in to the account your X is connected to. Sign in with X has not been
   tested end to end on a phone yet: Peter tries it before telling testers about it.

### The privacy manifest

App Store Connect rejects an upload whose code uses one of Apple's
[required reason APIs](https://developer.apple.com/documentation/bundleresources/describing-use-of-required-reason-api)
without a declared reason (ITMS-91053). `Loore/Resources/PrivacyInfo.xcprivacy` declares:

| Category | Reason | Used by |
|---|---|---|
| `NSPrivacyAccessedAPICategoryUserDefaults` | `CA92.1`: data only the app reads and writes | preferences (theme, auto-generate, last privacy level, thinking cue, the home cards' Voice / Text; the backend choice in Debug builds) |
| `NSPrivacyAccessedAPICategoryFileTimestamp` | `C617.1`: files inside the app container | ZIPFoundation, linked into the app binary: extracting a Claude or ChatGPT export sets each extracted file's modification date (`lstat`, `FileAttributeKey.modificationDate`) in the app's temporary directory |

No tracking, so `NSPrivacyTracking` is false and no tracking domains are listed.
`NSPrivacyCollectedDataTypes` is left out. The upload rejection (ITMS-91053) concerns the
required reason APIs; the collected-data list feeds Xcode's privacy report, which helps
answer App Store Connect's "App Privacy" questions, and those are required only for App
Store distribution. An empty list would say the app collects nothing, which is wrong
(the email address, writing and voice recordings go to loore.org), so the list waits
for those answers. The Live Activity and share extensions have no manifest because their
binaries use none of these APIs (the share extension keeps nothing in user defaults:
its only stored value is the token in the Keychain). ZIPFoundation ships its own
manifest; swift-markdown and swift-cmark use none of these APIs.

After adding code that uses user defaults, file timestamps (`stat`, `creationDate`,
`modificationDate`, `.contentModificationDateKey`, …), `systemUptime` /
`mach_absolute_time`, disk space (`volumeAvailableCapacity…`, `statfs`, …) or
`activeInputModes`, update the manifest. To see what a Release build or an archive
references (the app binary is `Loore.app/Loore`; the extensions' are
`Loore.app/PlugIns/LooreLiveActivity.appex/LooreLiveActivity` and
`Loore.app/PlugIns/LooreShare.appex/LooreShare`):

```sh
BIN=path/to/Loore.app/Loore
xcrun nm -u "$BIN" | grep -E \
  '^_(f?stat|lstat|fstatat|f?getattrlist(bulk|at)?|f?statv?fs|mach_absolute_time|NSFile(Creation|Modification)Date|NSFileSystem(Free)?Size|NSURL(ContentModification|Creation)DateKey|NSURLVolume(AvailableCapacity[A-Za-z]*|TotalCapacityKey)|OBJC_CLASS_\$_(NSUserDefaults|UITextInputMode))$'
strings -a "$BIN" | grep -xE 'systemUptime|activeInputModes|fileModificationDate'
```

On 2026-10-02 the app binary listed `_NSFileModificationDate`, `_lstat` (both from
ZIPFoundation) and `_OBJC_CLASS_$_NSUserDefaults`; the extension listed nothing.

## Signing in

The app signs in with cookies, as the web does (the share sheet has a token of its own:
[The share sheet](#the-share-sheet)), and email sign-in links open the web. So:

1. In the app: **Sign in with Email**, enter your address, **Send Sign-in Link**.
2. In Mail on the phone: touch and hold the sign-in button → **Copy Link**.
3. Back in the app: paste it (the paste button, or into the field) → **Sign in**.

A link that *creates* an account works once: if it was opened in Safari first,
send a new one. Links last 15 minutes. A link minted for another page (the Activate
& Welcome email's `/welcome`, an email confirmation) opens that page once you are
in. **Sign in with X** runs X's login inside the app, on Loore's and X's own
addresses; a link to any other site on those pages opens in Safari.

The sign-in lasts 30 days, as on the web, then you sign in again. After Logout the
app accepts no sign-in cookie until you sign in again.

## The share sheet

"Loore" in the share sheet of Safari and of any app that shares a link (A.171): Share →
Loore → a small sheet says "Saved to References" and closes by itself, or says in one
sentence why not, with Close. Nothing to type.

- **What it sends.** A link goes to `POST /api/external/save-link`, which opens the page
  on the server, as the References field does. From Safari, the page as the person sees it
  (signed in, past a paywall) goes to `POST /api/external/clip`, as the Chrome clipper
  sends it: Safari runs `LoorePage.js` in the page, which the build writes from the
  clipper's own reader in `extension/` and `LooreShare/SafariPage.js`. A page without text,
  or one Loore would not take as it is, is saved as its link. What the page's script
  returns is the page's word: the page is saved under the tab's own address (read from
  `location`, which a page cannot replace; Safari attaches no URL to the reader's results),
  the reader's own address only on the same site, and a tweet author's lock only on X.
- **How it signs in.** An extension cannot use the app's cookies. While the app is signed
  in and approved, it asks Loore for a token that can only save a reference
  (`POST /api/external/share-token`, session only; `ShareSignIn`) and keeps it, with the
  server and the account, in a Keychain group the app and the extension share,
  `<team id>.org.loore.app.share` (`ShareCommon/ShareCredential.swift`). The token is
  accepted by `/api/external/clip` and `/api/external/save-link` only; every other route
  answers it as a request with no sign-in. It ends when the app signs out (the app asks
  Loore to end it first, then forgets it; Loore also ends every token a sign-in asked for
  when that sign-in signs out, also one made a moment before), with Sign out everywhere,
  after 30 days, and when the account holds more than five. A sign-out while Loore is
  still answering a request for a token keeps nothing of the answer. A token Loore
  refuses is removed by the extension; the app asks for a new one the next time it is
  opened signed in.
- **Where it lives in the project.** Everything the extension adds is in
  `share-extension.yml`, included by `project.yml`: the `LooreShare` target, and for the
  app the extension embedded, the entitlements (`keychain-access-groups`: the app's own
  group first, so its sign-in stays where it was, then the shared one) and the Info.plist
  key `LooreShareKeychainGroup`.
  `ShareCommon/` (credential, input, requests, sentences) is compiled into both, so the
  unit tests reach it.
- **Signing.** The Keychain group needs nothing registered at Apple: every profile of the
  team allows the groups that start with the team id. The new bundle id
  `org.loore.app.Share` needs an App Store profile, which automatic signing
  (`-allowProvisioningUpdates`, as for builds 2–6) registers and makes on the first
  export, as it did for `.LiveActivity`. Check `LooreShare.appex` with the same
  `codesign --verify --strict` and designated-requirement check as the app before an
  upload.
- **Building without it.** Set `enable: false` on the `share-extension.yml` include in
  `project.yml` and run `xcodegen` again: the project is then the one from before the
  share sheet (no extension, no entitlements file), and the app never asks
  for a token. Use this when the extension's signing blocks a TestFlight build.
- **Simulator.** Debug builds signed in to a local backend get a token from it, so sharing
  from the simulator's Safari saves to that backend. The token goes to the server that
  issued it and nowhere else. In iOS 26's Safari, Share is under the "…" button; after
  `simctl install` (not only `xcodebuild test`) the extension is listed in the share sheet
  (`xcrun simctl spawn <udid> pluginkit -m -p com.apple.share-services` shows it). Running
  the unit tests launches the app as their host, and an app with no sign-in for its
  backend forgets the share sheet's token, so sign in again before sharing.

## Backends

| Build | Simulator | iPhone |
|---|---|---|
| Release | Production (`loore.org`) | Production |
| Debug | Local (`localhost:5010`) | Production |

In a Debug build, switch backends with More → Account → touch and hold the version
line (Local / Staging / Production; switching signs out). Release builds have no
switcher and ignore every launch argument.

**Local backend (development).** The simulator reaches the Mac's `localhost`.
Helpers for the **test user only** (user 5, `seowriter`; other local users hold real
data, so never sign in as them):

```sh
ios/scripts/local_backend.sh magic-link            # a fresh sign-in link to paste
ios/scripts/local_backend.sh magic-link /welcome   # … that lands on a page
ios/scripts/local_backend.sh session-cookie        # for -LooreSessionCookie
ios/scripts/local_backend.sh state terms_old       # see the script for test states
xcrun simctl pbcopy booted <<< "$(ios/scripts/local_backend.sh magic-link)"   # onto the simulator's clipboard
```

A phone on the same Wi-Fi can use the local backend too: launch a Debug build with
`-loore.debug.localBackendURL http://your-mac.local:5010 -loore.debug.localFrontendURL http://your-mac.local:3001`
(Edit Scheme → Run → Arguments), switch to Local, and allow Local Network access when
iOS asks. The local backend runs with streaming voice TTS off.

**Staging** (`staging.loore.org`): Debug build → switch to Staging → sign in with a
link mailed by staging. Staging's database is recreated on every deploy, so the
account has to exist (and be approved) there first.

## Debug launch arguments

Debug builds only (Edit Scheme → Run → Arguments, or `xcrun simctl launch`). In a
Release build they are compiled out.

| Argument | Effect |
|---|---|
| `-LooreEnvironment local\|staging\|production` | backend for this launch |
| `-LooreSessionCookie <value>` | inject a Flask `session` cookie (skips sign-in) |
| `-LooreRoute /node/123` | open a screen after sign-in (any web path) |
| `-LooreTheme light\|dark` | force the theme for this launch |
| `-LooreResetState YES` | forget stored cookies and preferences |
| `-LooreSkipUpdates YES` | don't show the Updates sheet |
| `-LooreDebugAudioFile <path>` | feed an audio file to the recorder instead of the mic (voice mode and dictation); the file's end acts as Stop |
| `-LooreDebugCallSound <folder>` | the microphone and loudspeaker of a recording that is a live conversation are files in this folder (`1.wav`, `2-over-25.wav`, …; what both said is written to `call.wav`), so a whole conversation runs in the simulator with no device |
| `-LooreDebugVoiceAutoStart YES` | with `-LooreDebugAudioFile` and `-LooreRoute /voice`: start recording at once |
| `-LooreDebugListenNode <id>` | play a node's audio in the global player at launch (the speaker icon's path; billed if the node has no audio yet) |
| `-LooreDebugImportFile <path>` + `-LooreDebugImportKind markdown\|claude\|chatgpt\|twitter` | Import page: a "Debug: import …" button that imports that file instead of opening the file picker |

## Tests

```sh
cd ios && xcodegen
xcodebuild -project Loore.xcodeproj -scheme Loore \
  -destination 'platform=iOS Simulator,name=iPhone 17' test      # 1,495 unit tests (2026-12-14, train)
python3 ios/scripts/check_terms_text.py                          # TermsText.swift == frontend/src/legal/terms.json
python3 ios/scripts/check_terms_text.py --write                  # regenerate TermsText.swift after editing terms.json
```

With `TEST_RUNNER_LOORE_SNAPSHOT_DIR=<folder>` some tests draw their screens there (light and dark) for a
look; `PlusButtonRenderingTests` (the Log's and References' "+") skips without it.

CI (`.github/workflows/ios.yml`) runs both on pull requests that touch `ios/**`.

### UI tests (local backend)

Not run in CI: they need the Docker backend and the test user. Inputs go through
`TEST_RUNNER_` environment variables; a test whose input is missing skips. Run one
class with `-only-testing:LooreUITests/<Class>`:

```sh
cd ios
TEST_RUNNER_LOORE_MAGIC_LINK="$(scripts/local_backend.sh magic-link)" \
TEST_RUNNER_LOORE_SESSION_COOKIE="$(scripts/local_backend.sh session-cookie)" \
TEST_RUNNER_LOORE_SCREENSHOT_DIR=/tmp/loore-shots \
xcodebuild -project Loore.xcodeproj -scheme LooreUITests \
  -destination 'platform=iOS Simulator,name=iPhone 17' test
```

| Class | What it walks | Extra inputs |
|---|---|---|
| `SmokeFlowsUITests` (M1) | pasted magic link → tabs; More, craft dialog, light mode, Account; Terms gate; Updates sheet | `LOORE_EXPECT=terms` / `updates` with `state terms_old` / `add_notification` first; then `state restore del_notifications` |
| `ThreadWritingUITests`, `WritingFlowUITests`, `M2ScreensUITests` (M2) | Log, threads, kebabs, writing, drafts, proposals, search | `LOORE_THREAD_IDS`, `LOORE_SHARE_NODE`, `LOORE_DRAFT_NODE`, `LOORE_REPLY_NODE`; billed steps only with `LOORE_ALLOW_BILLED=1` |
| `M4ScreensUITests` (M4) | Todo, Profile, artifacts, references, prompts, Account, Confirm email, import, Share, Welcome | `LOORE_IMPORT_DIR`, `LOORE_KEEP_SHARE_IDS`, `LOORE_PICKER_FILE` (a markdown zip in the simulator's Files → On My iPhone, for the real file picker); a test user with no todo or profile; afterwards `state m4_cleanup` |
| `M5ParityUITests` (M5) | signed-out About link, a sign-in link landing on Welcome, a permalink opening the native thread, a toast above the mini-player | `LOORE_WELCOME_LINK` (`magic-link /welcome`), `LOORE_PERMALINK` (a live `/@user/slug` of the test user), `LOORE_LISTEN_NODE` (a node whose audio already exists) |
| `VoiceUITests`, `VoiceWiringUITests` (M3) | a voice turn, Continue; speaker, download, dictation, Voice Mode from a thread | billed, see below |
| `VoiceThreadUITests` (#1002) | Voice opens where it was pressed: "Voice Mode" in another thread right after Stop and while the recording is still being sent, Voice on Home with a reply paused half-way; Voice on Home while a recording runs leads back to it. A recording finished with Stop is sent with the app in the background, after it is opened again, and offered as unfinished when the app was ended or the server refused | a played server, nothing billed, no Docker: `python3 -I scripts/voice_server.py 5098` running, `LOORE_BACKEND_URL=http://127.0.0.1:5098`, `LOORE_AUDIO_FILE` (a clip of 30 s or more) |
| `NodeOpeningUITests` (#447) | Text → Send (auto-generate off), then the same entry from the Log: each time the screen stays with the spinner and the thread opens with no "Loading node..." page | `LOORE_BACKEND_URL=http://localhost:5099` with `python3 scripts/delay_proxy.py 5099 0.8` running (node GETs held 0.8 s; without a delay the spinner is too short to see). The test user's sent entries stay in the Log |
| `HomeCardsUITests` (2026-10-13) | a user who gleans: a tap on a card's Voice / Text switch (middle, edge, end) opens nothing and changes what the card opens; the card opens Text mode or Voice; each card's choice survives a relaunch; the home in both modes, dark and light | a user with Glean (skips otherwise); no billed step |
| `ArtifactDeleteUITests` (#603) | a long press on each kind of bubble: Edit and Delete on custom artifacts, Edit only on built-ins, the digest, Profile and Todo, no menu on "+"; Edit from the menu opens each form; the delete dialog (Cancel, unsaved edits); deleting the open, a not-open and the last bubble; a link to a deleted artifact; dark and light | makes three custom artifacts (`landlord-case`, `loore-development-map`, `winter-solstice-gathering`) through the API and deletes them; skips when the user already has one of those names. `LOORE_BACKEND_URL` for a backend other than :5010 |
| `TextModeDraftUITests` (#425, #427) | Reflect home → Text → Send (auto-generate off) or Discard → back → Text again: the text must not come back as the draft | Send right after typing: `LOORE_BACKEND_URL=http://localhost:5099` with `python3 scripts/delay_proxy.py` running (production-like latency; without it the race cannot fail locally). Send or Discard next to a dead Voice session: `state clear_top_drafts dead_voice_session` before each test. The test user's sent entries stay in the Log |
| `SelectCopyUITests` (2026-11-10) | Selecting reading text: a long press on a word of a reply, the end handle dragged into the next paragraph, Copy, then Paste in the Log's search field shows exactly that part; no keyboard; a tap outside clears the selection; a link in the text still opens; a tap on an expanded reply card's text still opens the reply; a range of the profile | makes an entry and a markdown reply through the API and deletes them; the profile step skips without a profile. Coordinates assume an iPhone 17 at the default text size |
| `CallUITests` (2026-12-29) | recordings that are live conversations: Record, every state, speaking over Loore, Stop and Loore's closing words, live again; closing words that are only shown, none, and Record before they begin; Mute, the places, a phone call, a lost connection; a recording that goes on alone; a server that opens the recording late; "just listen"; refusals; the switch off, the old `/call` link; the lock screen; three minutes of silence | no backend, no model, no sound aloud: see "A live conversation in the simulator" |
| `CirclesUITests` (2026-11-11) | Circles with fake users: the add-person dialog, the rename form and the new-circle form; the picker's readers sentence and Share button; the "discussion leading up to this node" toggle in the edit form; the readers popover; the dialogs before a typed reply and before an AI reply (with and without the artifacts sentence); a shared AI reply and an "Only me" one; a shared prompt for a reader; the share note in Updates; the reply form under one's own Only-me AI reply | a scratch backend with stubbed model calls, never the Docker stack: `LOORE_E2E_DIR` (its `cookies.json` keyed `anna` / `ben` / `chidi` and `ids.json` with `entry`, `agentic_turn`, `prompt`, `bens_private_ai`, `bens_agentic_private_ai`, `bens_private_note`; a fourth user `dana` in "Close friends" added with "Only new entries" after the entry was shared), `LOORE_BACKEND_URL`, optionally `LOORE_FRONTEND_URL`. Skips without `LOORE_E2E_DIR`. Each run adds AI replies under ben's own Only-me nodes (`bens_private_ai`, `bens_agentic_private_ai`, `bens_private_note`); a reader has no LLM Response under `agentic_turn` (the public rule, 2026-11-12) |
| `ErrandUITests` (A.240) | An errand: the offer, the questions, the note (a change, a lost connection, a change of the last moment that goes out with "Send it"), the way, back, the entry in the session, "That's what I needed"; "Not now"; Stop, send it again, delete; a provider that fails; the Voice screen's offer; Home's line; errands off; reading a long entry to its end without a jump back; "Read all of it in your session", there and back, and straight after "Send it" | a server whose providers are played (nothing is billed) and its person: `LOORE_BACKEND_URL`, `LOORE_SESSION_COOKIE`, `LOORE_ERRAND_OFFER` (`/node/<id>` of a reply with an offer), `LOORE_ERRAND_ROUTE` (`/errands/<id>`), `LOORE_ERRAND_FLAGS`; the head of the file says which test needs which |

Notes: the M2 tests cancel every dialog and delete what they create; craft mode is
switched on through More and back off (if a run stops halfway, switch it off again).
The auto-generate path uses the test user's *preferred* model, as the web does, so
pick the cheapest one before a billed run. M4 imports run with AI usage None, so no
profile update starts; the backend has no delete for profiles or todos (an
artifact's delete keeps its rows for 30 days), which is what `state m4_cleanup` is for. M4's import test needs `LOORE_IMPORT_DIR`
holding `notes.zip` (two `.md` files containing "M4 import test"),
`chatgpt-renamed.zip` (a ChatGPT conversations array under another name) and
`notazip.zip`. No test opens the Commons tab locally: it lists other users' public
posts.

### A live conversation in the simulator

`scripts/call_server.js <folder> [port]` stands in for Loore's server and the transcription service.
The folder holds the person's sound files and `conversation.json` (the words in each file by second, and
what Loore answers; the format is at the top of the script). The transcription knows the files by their
samples, so it understands exactly the sound that arrived. Loore's voice is made by macOS `say` into files; the
reply after Stop is a silent file. What Loore's closing turn does is the server's `closing` (see its `mode`). For `testJustListen` one of the folder's answers is `[silent until stop]`, for
`testSilence` the folder has no sound files.

```sh
node scripts/call_server.js <folder> 5091 &
TEST_RUNNER_LOORE_CALL_SERVER=http://127.0.0.1:5091 TEST_RUNNER_LOORE_CALL_SOUND=<folder> \
TEST_RUNNER_LOORE_SCREENSHOT_DIR=/tmp/loore-shots \
xcodebuild -project Loore.xcodeproj -scheme LooreUITests \
  -destination 'platform=iOS Simulator,name=iPhone 17' -only-testing:LooreUITests/CallUITests/testWholeConversation test
```

`LOORE_THEME`, `LOORE_TEXT_SIZE` (`AccessibilityL`) and `LOORE_LANDSCAPE` give a run another look. What both
said is written to `<folder>/call.wav` (the person left, Loore right) at Stop. With files for sound there
is no audio session, so a phone call is played by a notification:
`xcrun simctl spawn booted notifyutil -p org.loore.debug.call.hold`, and `.over` when it has ended.

### Voice UI tests in the simulator (billed, run on purpose)

```sh
cd ios
say -o /tmp/clip.m4a --file-format=m4af --data-format=aac "A short test recording about the river."
TEST_RUNNER_LOORE_SESSION_COOKIE="$(scripts/local_backend.sh session-cookie)" \
TEST_RUNNER_LOORE_AUDIO_FILE=/tmp/clip.m4a \
TEST_RUNNER_LOORE_VOICE_ROUTE="/voice?parent=<a test-user node>" \
xcodebuild -project Loore.xcodeproj -scheme LooreUITests \
  -destination 'platform=iOS Simulator,name=iPhone 17' test -only-testing:LooreUITests/VoiceUITests
```

Use a `parent` while other agents or people use the same test user: a text entry
saved elsewhere deletes the user's top-level draft, which can be a live voice
recording (PROGRESS.md, "Backend findings"). Recording with the real microphone in
the simulator makes macOS ask for microphone access for Simulator.

## Only a real iPhone can test

The simulator cannot lock, has no Bluetooth or phone calls, never suspends the app
the way a phone does, and draws emoji as "?" boxes. Voice turns are billed
(transcription, reply, TTS): use short recordings. Before each item: the app on the
phone (Release, or Debug for the debug tools), signed in, voice mode enabled,
Account → Voice → "Sound while Loore thinks" on Soft.

**Voice and audio (the reason for the app)**
- [ ] **Locked phone, reply by itself.** Reflect → Voice → record ~10 s → press
      the side button to lock → stop with ■ on the Loore Live Activity. Expected: a
      soft low swell while it thinks (the activity says "Thinking…", Now Playing
      "Voice…"), then the reply plays without touching the phone; Now Playing shows
      "Voice" with play/pause and ±10 s, the activity "Loore is replying" with a mic button.
- [ ] **Locked phone, pause / resume / stop (#397).** Record, lock. The Live Activity
      shows "Recording m:ss" with ‖ and ■, and no Now Playing controls. ‖ → "Paused
      m:ss" with ▶ and ■; ▶ → the clock runs again and the transcript later holds both
      parts; ■ → the reply plays by itself. Repeat the pause a minute long.
- [ ] **Record a reply from the lock screen (#397).** While the reply plays (or after
      it ends, "Reply finished"), tap the mic on the Live Activity: the reply stops and a
      new recording starts without unlocking ("Starting…", then the clock); ■ sends it
      into the same thread. Then unlock and leave Voice: the activity goes away.
- [ ] **Lock-screen Record edge cases (#397).** (a) After two lock-screen turns,
      check the second transcript holds the whole recording (iOS requires a Live
      Activity while an intent records; the app reuses the conversation's one).
      (b) During a recording started from the lock screen, swipe the activity away:
      does recording continue (Now Playing controls appear) or does iOS stop the
      microphone? Note which. (c) Airplane mode, then Record on the activity: the
      reply keeps playing and a notification says you're offline. (d) Force-quit
      Loore while the activity shows "Reply finished", then tap its mic: the card
      goes and a notification says Loore was closed.
- [ ] **Thinking cue volumes.** Account → Voice → Very soft: quieter, same flow. Off
      (the warning appears): repeat the locked turn; silence while thinking, iOS may
      suspend the app and the reply may need a tap after unlocking (the app catches
      up when it comes back). Set it back to Soft.
- [ ] **AirPods.** Connect AirPods, record (mic over Bluetooth HFP), stop. The
      reply should play in good (A2DP) quality, not telephone quality, also while
      locked. If it does not play while locked, note it: the fallback is to stay in
      `.playAndRecord` after Stop (`AudioSessionController.switchToPlaybackAfterRecording`).
- [ ] **Phone call during a recording.** Record, call the phone from another one,
      decline or take the call. Expected: recording pauses, a chime (maybe only after
      the call), a notification "Recording paused — tap to resume", the red message on
      the Voice screen, and the Live Activity "Recording paused · a call or another app
      took the microphone"; Resume (on screen, or ▶ on the activity with the phone still
      locked) continues the same recording; the transcript contains both parts. If ▶ on
      the activity cannot restart the microphone, a notification says so.
- [ ] **Siri / another app takes the mic.** Same as the call: pause + notification.
- [ ] **Recordings that are live conversations (A.258; an account with live calls on the
      server).** (a) *Echo.* On the loudspeaker at a usual volume, say nothing while Loore
      speaks: it doesn't interrupt itself. Then speak over it: it gets quieter, and stops.
      (b) *Locked.* Record, lock, talk for a few minutes: Loore answers; Mute, Unmute and
      Stop on the Live Activity work, and Loore's closing words are said after Stop, also
      when the phone stays locked. (c) *Headphones.*
      Start with AirPods, take them out: the sound goes to the earpiece, not the
      loudspeaker; put them back. Is Loore's voice good enough over Bluetooth (HFP)?
      (d) *A phone call* of a few seconds, and one of more than three minutes: live goes on
      after the first; after the second "Continue" goes on with the same recording. (e)
      *No network* in the middle of a sentence, for a minute: the state says "Recording",
      and the reply after Stop knows everything that was said. (f) "Just listen": nothing is
      said until Stop, also after long pauses. (g) *Heat and battery* after 30 minutes.
      (h) *Stop as Loore begins*, within its first second: the orange dot goes off, and the
      answer goes on to its end. How long is the gap, and is it as loud as before? Stop
      once more: silence. (i) *No network from the start.* Airplane mode, Record, speak for
      five seconds: "What you said is kept" on the screen and aloud, and below Record.
      Airplane mode off, open Voice again: it is offered as unfinished.
- [ ] **Lock-screen controls in each phase.** Recording (Live Activity ‖ / ▶ and ■;
      with Live Activities off in Settings → Loore: Now Playing play/pause/⏭), thinking
      (Now Playing shows "Voice…" with every button greyed out; ideally the ±10 s
      layout rather than previous/next: note which), playback (play/pause,
      ±10 s, scrubbing, speed from the ⋯ menu where iOS offers it).
- [ ] **60-minute recording.** Record for 59 minutes (phone locked is fine): at
      59:00 a rising two-note chime, a notification and a toast; stop at ~60:00 and
      check the transcript has the whole hour.
- [ ] **Background upload after the app is killed.** Start recording online (the
      first 15 s chunk uploads), turn on airplane mode at ~20 s, record to ~45 s,
      stop. After ~30 s the app says the recording could not be sent and is kept.
      Force-quit Loore, turn airplane mode off, wait a minute (the background
      upload session finishes the queued chunks without the app), open Loore →
      Voice: "Unfinished Voice recording" → Continue → record a few seconds → stop.
      The reply's transcript contains all three parts.
- [ ] **A recording paused in the pocket (#752).** Record 20 s, pause, lock the phone for
      10 minutes. Meanwhile Voice on the web says "You have a recording open in another tab
      or on another device." Resume on the phone, record a few seconds, stop: the
      transcript has both parts.
- [ ] **A recording that goes on elsewhere (#769).** Record 20 s, airplane mode, record 20 s
      more. "Continue here" on the web, say a sentence, then turn airplane mode off on the
      phone: it stops and says so, and the entry made on the web has all three parts in the
      order they were said.
- [ ] **Headphones unplugged / AirPods removed during playback** pause the reply.
- [ ] **Bluetooth headphones on a walk (#423).** Record several voice turns of a few
      minutes with the phone locked in a pocket: the transcripts are complete, and
      the recording logs (below) show the input staying on `BluetoothHFP`. Then
      switch the headphones off mid-recording: the alert plays from the phone, the
      lock screen shows Paused, the notification says so, and Resume continues on
      the phone's mic; the transcript has both parts.

**Recording logs.** Each recording writes a plain-text log on the phone (route
changes, interruptions, microphone restarts, chunks, input level once a second; of a
live conversation also how long each turn waited for the server, when the transcription
broke, what the screen said in a word, and why the sound was closed; no audio or
words). Copy them from a build installed from Xcode, with the iPhone
connected (`xcrun devicectl list devices` gives the device id; the bundle id is
yours from `Signing.local.xcconfig`):

```sh
xcrun devicectl device copy from --device <device id> \
  --domain-type appDataContainer --domain-identifier <bundle id> \
  --source "Library/Application Support/RecordingLogs" --destination ./recording-logs
```
- [ ] **Dictation.** In a thread's reply box: Record, lock the phone for 30 s,
      unlock, stop: the transcript lands in the box; "Save audio" shares an `.m4a`.
- [ ] **Listen aloud.** A node's speaker icon plays in the mini-player above the tab
      bar; lock the phone: lock-screen controls work; the mini-player's Stop keeps
      it visible, ✕ closes it.

**Everything else**
- [ ] Sign in by pasting a link from Mail; quit and reopen: still signed in.
- [ ] Sign in with X (needs a real X account, with 2-step verification): X's login
      page, its checks and its authorisation stay in the sheet, and the spinner stops;
      Safari never opens. Connect X (Account) and the X bookmarks connect (References)
      the same. A help or terms link on X's page opens in the browser and the sign-in
      goes on in the sheet, with no notice.
- [ ] Sign in with X, Logout, Sign in with X again without closing the app: X asks
      for the login again and the second sign-in finishes.
- [ ] Account: Disconnect X, Connect X, twice in one run (without closing the app):
      each time X asks for the login again, the sheet closes and Account says
      "Connected as @…". With another X account the second time: connected as that one.
- [ ] References: connect X bookmarks twice in one run (Account → Disconnect X and
      stop bookmark sync in between): each time X asks again, and the card shows the
      connection.
- [ ] Logout, quit and reopen at once: the sign-in screen.
- [ ] **Send above the keyboard (A.190).** Craft mode on and off: Log → "+" → type many lines: Send and its row stay
      just above the keyboard and the line being typed stays in view, also after a pause; the same in a thread's reply
      form (scroll up by hand with the keyboard open: the thread stays where you left it), in Edit Text with the caret
      near the top of a long entry and in Text mode; drag the text down into the keyboard: it closes. Repeat at a large
      text size, in landscape, and with a dictation running (it goes on when the keyboard is closed).
- [ ] **Send on a weak connection (#1008).** Settings → Developer → Network Link Conditioner → "Very Bad Network" (or
      where the phone hardly has a signal): Log → "+", write, Send. When the form says that it did not work, press Send
      again: the thread opens, and the Log has the entry once, with one reply. The same with Text mode, a reply and a
      dictated entry.
- [ ] **Errands (A.240, where they are on).** In the note: dictate a sentence with the keyboard's microphone and press
      "Send it" while the last word is still underlined; "The note that went out" holds what stood on the sheet. Airplane
      mode while writing: "Your changes are not saved yet.", and "Saved." by itself after it is off. Type, and lock the
      phone within a second: the words are there on the web. While it is on its way: lock the phone, come back after some
      minutes: the page shows what was read meanwhile, or that it is back.
- [ ] **A draft's settings (A.245).** Craft mode on: Log → "+" → type a line, choose Private and None, close the sheet at
      once, open it again: the text and both choices are there; the same in a thread's reply form and in Edit Text (its
      text changed). "Discard draft" brings the defaults back. With such a draft waiting, turn craft mode off: the form
      shows the two selectors for it, and none for a draft without a choice. Record in the form and choose None while
      speaking: the recording goes on, Stop works and the text comes in; closed before that and opened again, the form
      shows None.
- [ ] Emoji in entries, replies and the Updates sheet render.
- [ ] VoiceOver: walk Home, Voice, a thread (open a Log card, reply, kebab), Log,
      Profile; every button says what it does.
- [ ] VoiceOver: send an entry in Text mode; while the reply is being written, open an entry above it, wait until the
      reply is there, go Back: the thread can still be used (2026-12-24; an iPhone SE's screen shows it best).
- [ ] Larger Text (Settings → Accessibility → Display & Text Size) at the largest
      size: Home, Voice, a thread, Log, Profile, Account have no clipped controls.
- [ ] A Release build reaches production and has no "touch and hold" switcher on
      Account's version line.
- [ ] **Share sheet (A.171).** Open Loore signed in once, then: Safari → "…" → Share →
      Loore → "Saved to References", closes by itself, the page is in References with its
      text; a page you read signed in or behind a paywall → the saved text is what you
      saw; a link shared from another app (X, YouTube, Messages) → saved; the same link
      again → "Already in your References"; text without a link → "There is no web
      link…"; airplane mode → "could not be reached". Logout in Loore, share → "isn't
      signed in for sharing", with Close only; open Loore, sign in, share → saved.

## Check on staging

Things the local test user has no data for, or that only staging and production
run. Debug build → switch to Staging (see [Backends](#backends)).

- [ ] **Streaming voice TTS** (`STREAMING_VOICE_TTS` is on in staging and production,
      off locally): a voice turn starts speaking while the reply is still being
      written; chapters appear with placeholder titles that are renamed when the reply
      completes; a locked turn still plays by itself.
- [ ] **Commons**: the tab lists public posts, "Load more..." pages, a card opens the
      thread; Share → publish a test draft → it appears in Commons and on My public
      page; a `/@user/slug` link in an entry opens the native thread; then revoke it.
- [ ] **A running profile build**: start one (an import with AI usage Chat or Train,
      or an admin "build profile"): the Profile page shows the progress line
      ("… · n%" or "Chunk n of ~N"), the toast arrives when it finishes, the new
      version is in history.
- [ ] **Read-reply picks** (admin account): Home → Read, and Read further in a read
      thread: the window line, the picks with their quote bubbles, read marks and
      Good/Bad verdicts, "Mark all as read", and the reply box under a read reply.
- [ ] **Real X OAuth**: Account → Connect X → X's login → back with "Connected as
      @…"; Disconnect X. Import → X Bookmarks: Connect X, then Sync bookmarks; the
      references count rises.
- [ ] **YouTube references**: a saved YouTube link shows the player on the
      reference page ("Show stored text" toggles the text).
- [ ] **Default-updated prompt banner** (after a deploy that changes a default
      prompt the user had edited): Prompts shows the dot; the prompt page offers View
      new default / Accept / Dismiss.
- [ ] **Updates sheet** with a real changelog entry (markdown body, internal links).
- [ ] **Spend cap** with a capped test account: the "LIMIT REACHED" banner on a 402,
      and recording refused up front with the toast.
- [ ] **Account's three parts (A.193)**, with a throwaway test account only:
      Background tasks: change the answer, leave Account and come back: it stays.
      Delete all my content: the dialog's Delete stays disabled until the username is
      typed; after it, the section says "Your content is deleted." with the date, the
      Log is empty, and every other page shows "CONTENT DELETED" with Restore; Restore
      on Account brings the Log back. Sign out everywhere, signed in on the web as the
      same account too: the phone shows the sign-in screen, and the web page is signed
      out at its next request.

## Fonts

Cormorant Garamond (variable TTFs from the Google Fonts repository) and Outfit
(static TTFs from the upstream Outfitio/Outfit-Fonts repository), both under the
SIL Open Font License 1.1; the licence files are in `Loore/Resources/Fonts/`.
