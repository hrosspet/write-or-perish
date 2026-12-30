# Loore for Android

A native Kotlin and Jetpack Compose app that behaves as the iPhone app, with
Android's own conventions where they differ. The design is in
[`docs/ANDROID-APP.md`](../docs/ANDROID-APP.md); what is built, the
differences from the iPhone app and the known gaps are in
[`PROGRESS.md`](PROGRESS.md).

Contents: [Requirements](#requirements) · [Gradle wrapper](#gradle-wrapper) ·
[Build and test](#build-and-test) · [Run on an emulator](#run-on-an-emulator) ·
[Install on a phone](#install-on-a-phone) · [Backends](#backends) ·
[Debug launch extras](#debug-launch-extras) · [CI](#ci) ·
[Only a real phone can test](#only-a-real-phone-can-test) · [Fonts](#fonts)

## Requirements

- JDK 17 or later and the Android SDK (Android Studio brings both; its
  bundled JDK 25 builds the project: `JAVA_HOME="/Applications/Android
  Studio.app/Contents/jbr/Contents/Home"`). The project compiles against API
  37.2 and runs on Android 12 (API 31) and later.
- Gradle 9.9.4, pinned in `gradle/wrapper/gradle-wrapper.properties`.

## Gradle wrapper

`gradlew` and `gradlew.bat` are in the repository; `gradle-wrapper.jar` is not
yet (it was not made where the project was started). Android Studio opens the
project without it: it reads the pinned version from
`gradle-wrapper.properties`. For the command line, make the jar once with any
installed Gradle:

```sh
cd android
gradle wrapper --gradle-version 9.9.4 \
  --gradle-distribution-sha256-sum b2e9488498a2495d12f499d55c9a16fc48b1961ef051d384e13276e333de9f9b \
  --distribution-type bin
```

This rewrites the scripts and properties identically (CI checks that they are
exactly what Gradle writes) and adds the jar, which can then be committed.
CI makes the jar the same way, with the pinned distribution it downloads and
checks against `distributionSha256Sum` before running it. Once a jar is
committed, CI should validate it (`gradle/actions/wrapper-validation`) instead
of writing a new one over it.

## Build and test

```sh
cd android
./gradlew :core:test                 # the JVM tests (seconds, no emulator)
./gradlew :app:testDebugUnitTest     # Android-bound tests under Robolectric
./gradlew :app:assembleDebug         # app/build/outputs/apk/debug/app-debug.apk
./gradlew :app:lintDebug
python3 scripts/check_terms_text.py  # from the repo root: TermsText.kt == frontend/src/legal/terms.json
python3 scripts/check_terms_text.py --write  # regenerate TermsText.kt after editing terms.json
```

The JSON fixtures are the iPhone app's, read in place from
`ios/LooreTests/Fixtures/`; the fonts and their licences come from
`ios/Loore/Resources/Fonts/` at build time.

## Run on an emulator

Start the local backend (`make dev` in the repo root), then run the `app`
configuration in Android Studio on an emulator with Android 12 or later. A
debug build on the emulator talks to the local backend, which the emulator
reaches as `10.0.2.2` (`http://10.0.2.2:5010`, frontend `:3001`).

Sign in as the test user only (user 5, `seowriter`): paste a link from

```sh
ios/scripts/local_backend.sh magic-link
```

or start the app already signed in (once per install, allow the launch
extras first: [Debug launch extras](#debug-launch-extras)):

```sh
adb shell am start -n org.loore.app/.MainActivity \
  --es loore.environment local \
  --es loore.sessionCookie "$(ios/scripts/local_backend.sh session-cookie)"
```

`ios/scripts/local_backend.sh state …` switches the test user's state for the
gates (terms out of date, unapproved, an unread notification).

On Android 17 the first launch on the local backend asks to "find, connect
to, and determine the relative position of nearby devices": that is the
local-network permission the debug build needs to reach `10.0.2.2`. Allow it,
or every request waits until it times out. Release builds never ask.

**Recording on the emulator without the Mac's microphone.** Start the
emulator with `-no-audio` (and `hw.audioInput=no` in the AVD's
`config.ini`): its virtual microphone then gives silence and nothing plays
on the Mac. For speech, make a WAV and record from it:

```sh
say -o clip.aiff "Please add buy tomato seeds to my todo list."   # -o writes a file, plays nothing
ffmpeg -i clip.aiff -ar 48000 -ac 1 -c:a pcm_s16le clip.wav
adb push clip.wav /data/local/tmp/ && \
  adb shell run-as org.loore.app sh -c 'mkdir -p files/debug-audio && cp /data/local/tmp/clip.wav files/debug-audio/'
# then launch with --es loore.audioFile clip.wav (Debug launch extras)
```

The recording stops at the file's end. A Voice turn or a dictation on the
local backend is billed (transcription, the reply, speech): it has real
provider keys. `adb emu gsm call 5551234` and `adb emu gsm cancel 5551234`
simulate a call during a recording.

### The live conversation on the emulator

`scripts/voice_server.js <folder> [port]` stands in for Loore's server and the
transcription service (`docs/LIVE-CALL.md`): no model, no microphone, no sound
aloud, no payment. It starts `ios/scripts/call_server.js` on the next port, which
describes the folder, and adds the recording that runs along. `scripts/voice_walk.py`
starts the debug build with the same folder as the person's voice, goes through
whole Voice turns, and saves a picture of each state:

```sh
node android/scripts/voice_server.js <folder> 5092 &
android/scripts/voice_walk.py --folder <folder> --shots <folder for the pictures> \
  whole stop-sends without-live connection-gone bad-connection-at-stop just-listen \
  states left left-offline swiped-away refusals switched-off link lock-screen \
  blocked-microphone real-sound long-phone-call
```

The recordings, as the server would join them, are in `<folder>/recordings/`.
`silence` wants a folder without clips. `--theme light`, `--font 2.0` and `--side`
change the look of a run. The emulator needs `-no-audio`; the script reaches the
server through `adb reverse` and shuts the emulator's way to the computer's own local
backend. `real-sound` and `blocked-microphone` use the phone's own microphone and
player instead of files (both silent on that emulator); `real-sound` answers Android's
questions.

## Install on a phone

```sh
cd android && ./gradlew :app:installDebug   # phone connected with USB debugging on
```

A debug build on a phone talks to production unless the environment is
switched: touch and hold the version line at the bottom of Account. For the
local backend from a phone on the same Wi-Fi, set the local URLs there to the
Mac's address (for example `http://192.168.1.20:5010`).

## Backends

| Environment | Backend | Frontend |
|---|---|---|
| production | `https://loore.org` | same |
| staging | `https://staging.loore.org` | same |
| local | `http://10.0.2.2:5010` | `http://10.0.2.2:3001` |

Release builds use production only. Plain HTTP is allowed only in debug
builds (`src/debug/res/xml/network_security_config.xml`).

## Debug launch extras

Debug builds read these intent extras (release builds read none), and only
from the debugger: once per marker file that only `adb` can create. The app
removes the marker when it reads the extras, so create it before each launch
that should use them (with the app's process stopped):

```sh
adb shell am force-stop org.loore.app
adb shell run-as org.loore.app sh -c 'mkdir -p no_backup && touch no_backup/debug-launch-options'
adb shell am start -n org.loore.app/.MainActivity --es loore.route /node/123
```

Without the marker, when the app is opened again from Recents, and when the
system re-creates the screen after ending the process, the extras are
ignored.

| Extra | Effect |
|---|---|
| `loore.environment` `local\|staging\|production` | backend for this launch |
| `loore.sessionCookie <value>` | local backend only: a Flask `session` cookie signed in the backend container; this sign-in lasts until the app's process ends and is never stored |
| `loore.route /node/123` | open a screen once the user can see the app |
| `loore.theme light\|dark` | force the theme for this launch |
| `loore.skipUpdates true` | do not fetch the Updates at launch (screenshots) |
| `loore.localBackend <url>` | local backend only: its address for this launch, never stored (`http://127.0.0.1:5092` with `adb reverse`) |
| `loore.callSound <folder>` | the live conversation's microphone and loudspeaker are files in `files/debug-audio/<folder>` (`1.wav`, `2-over-25.wav`, …, 24 kHz mono 16-bit; what both said is written to `call.wav` there), without the microphone prompt; a plain folder name only |
| `loore.audioFile <name>` | record from `files/debug-audio/<name>` (a WAV, 48 kHz mono 16-bit) instead of the microphone, without the microphone prompt; a plain file name only |

The extras are ignored when the system brings back a screen it had saved,
for example right after `adb install -r` with Loore in Recents: stop the app
(`am force-stop`) before the launch that should use them.

## CI

`.github/workflows/android.yml` runs on pull requests that touch `android/**`,
the workflow, the shared fixtures or fonts, the web's Terms text or its recorded
rules of the live conversation: the
Terms check, the wrapper check, `:core:test`, `:app:testDebugUnitTest`,
`:app:assembleDebug` and `:app:lintDebug`. No emulator in CI. A push that only
changes `android/**` does not deploy production (`deploy.yml` `paths-ignore`).

## Only a real phone can test

The live conversation (nothing of this can be heard on an emulator; the account needs
the server's `LIVE_CALL_V1`):

- On the loudspeaker in a quiet room, middle volume: Loore answers in the pauses,
  and does not hear itself (it never stops by itself, no words of its own appear as
  yours). Then loud. Then at the ear: the screen goes dark. The three places in the
  menu.
- Speak over Loore: it is silent within a moment. Say "mhm": it goes on. In the thread
  the answer ends where you spoke, and the rest stands below it.
- Stop in the middle of a sentence: Loore answers all of it, and its voice sounds as
  after an ordinary recording. Then Record again: live, in the same thread.
- "Just listen until I press Stop", in your own words: silence, also in long pauses.
- The entry's own recording (Play on your entry): whole, clear, and not much quieter
  than an ordinary one. It comes from the microphone with echo cancellation.
- A Bluetooth headset connected in the middle takes over; switched off, the phone goes
  on at the ear, never aloud. The same with a cable.
- Lock the phone and go on for five minutes; Mute and Stop on the lock screen.
- Get a phone call: decline it, then take one. The conversation goes on by itself
  after it.
- Leave the Wi-Fi in the middle of a sentence; then flight mode for a minute. The
  recording goes on, and nothing said is lost.
- Muted: Android's microphone sign is out. After Stop: music that played before goes on.
- On a Samsung as well as on a Pixel: the phone's own echo cancellation differs most
  between makers.

Everything else:

None of this was checked on a phone yet; what the emulator runs covered is
in `PROGRESS.md` ("First emulator run", "Recording, Voice and reply audio on
the emulator"). The list for the first device run (the iPhone's list in
`ios/README.md` adapted, §7 of the design):

- Sign in with a pasted email link; close and reopen the app (still signed
  in); Logout; sign in again after a restart of the phone (the Keystore key
  and the encrypted sign-in record).
- The Log: paging to the end, pull to refresh, opening a thread from a card
  (the spinner, then the thread without a loading page), Back to the Log.
- The thread page: ancestors, the focal card, replies with their indents,
  the scroll to the focal node, links in the text, selecting and copying text.
- Light and dark: Light mode in More, and the system setting before any
  choice; the status bar icons readable in both.
- Each gate: Terms (`state terms_old`; below "I Agree" the export, Sign out
  and the account's deletion), the waiting page (`state unapproved`), the
  Updates sheet (`state add_notification`).
- The largest font size and TalkBack on Sign in, the Log, a thread and More.
- Writing (user 5 on the local backend): a reply from the inline form opens
  its page with the reply pending and the text streaming in; type, leave the
  thread, come back (the draft is there, "Draft saved …"); type, switch to
  another app, kill Loore from Recents, reopen (the draft is there); rotate
  the phone while typing (the text stays); Discard draft; Edit Text on an
  entry with replies after changing its AI usage (the question); a public
  reply (the question, then public); an entry over 100,000 characters (Long
  entry).
- Send and airplane mode at once; the form says that it did not work. Airplane
  mode off, Send again: the Log has the entry once, with one reply. The same
  with a dictated entry and a reply.
- Craft mode: the privacy and AI usage selectors on a new entry and a reply,
  their choices sent as shown (check the entry's settings on the web
  afterwards); type, then choose Private and None, close the form and open it
  again (the text and both choices are there; Discard draft brings the
  defaults back); the same in airplane mode, switched off before the form is
  opened again; choose None while dictating, then Stop (the text comes, None
  stays); Write New Entry from the Log's plus with Agentic Reply and
  Auto-generate; LLM Response with a model picked in the picker.
- Without craft mode: the Log's plus opens Write New Entry with no privacy,
  AI usage, Agentic Reply or Auto-generate controls (the first two show for a
  draft that a setting was chosen for with craft mode on, until Discard
  draft); the entry's settings on the web afterwards are the ones the
  craft-mode form would have shown.
  With Public remembered (picked in the craft-mode form), "This entry will
  be public." above Send, there and in Text mode, read by TalkBack. The
  plus with TalkBack ("Write new entry") and at the largest font.
- Thread actions: Reply, Edit, Delete (with replies, and under a system
  prompt), Pin on a public entry, ticking a checklist item, the thread-length
  notice (`state` helpers permitting).
- Text mode from Home's Text card; Home's Voice / Text switch remembered after
  a restart.
- The Log's Rename thread and Delete thread; Search (typing, dates, opening a
  result, ctrl+K with a keyboard); Search for an account set to None.
- Account: a new email (the pending notice, Resend, Cancel, pasting the link),
  the default model, the experimental switches, Glean, "Fill your account
  from your tweets".
- A proposal card under an AI reply (accept a Todo change, then the merged
  list on the Todo page); a quote card opening its entry; Glean from Home's
  card and from a thread; a reference's page.
- The Artifacts tab: switching bubbles; long press Edit and Delete on a
  custom artifact; leaving an edit with unsaved text (the question). Todo:
  tick, the row "+", quick add, the editor's Save after changing the list on
  the web meanwhile (the three choices; "Show the newest list" keeps your
  text below). An artifact edited on the web while its form is open here
  (the note and Copy my text). Profile: Save while a version is generated
  (the question). History and Revert on each. Prompts with craft mode.
- Delete my account on a test account without email (the deleted page, then
  signing in again within the grace period gives the restore question); with
  email: the link pasted into the app.
- Export data (craft mode): the chooser opens with
  `loore-export-<date>.txt`; save it to Files and open it; after a restart
  of the app `cacheDir/share/` is empty again.
- Welcome (`state` helpers or `/welcome`), the question about the tweets
  when Loore knows them, Confirm email from a pasted link, Share (draft, publish, revoke)
  and the Commons with pull to refresh.
- Rotation and tab switches: type in the Todo editor, an artifact's form,
  the new-artifact form, Profile's editor, a prompt, Share's form, Account's
  username and email fields, Delete my account's username, a poll answer and
  the Log's search; rotate the phone, switch dark mode, change the font size,
  and switch tabs and back: the text is still there.
- Markdown: a bare `https://loore.org/node/<id>` link shows the node's
  title; an image under `/media/` loads; an outside image shows "Image from
  <host>" and loads only when tapped; a code block's Copy; selecting across
  two paragraphs and copying.
- References' plus, "Save a reference" (needs the server from
  `train/2026-12-11-clipper-free-period`): a page, a tweet, a page Loore
  cannot read (the toast, then the card's page offers the paste), a link
  saved before (scrolled to), a private address (the refusal under the
  field); "Add from other sources" closed at every plus, then opened: a PDF
  from Downloads and one from Drive, Save as a reference and Cancel; close
  the sheet while a save runs (the toast, no sheet closed later); with the
  sources open, the sheet scrolls inside itself, with the keyboard up too,
  and Close stays in view; TalkBack (the row's Collapsed / Expanded) and the
  largest font on the sheet. References' "?" beside the name: the menu with
  the words and its Import page link, Back and a tap outside close it; the
  Log has none.
- With the sources open, Fetch tweets on the Community Archive card or Sync
  bookmarks, then close the sheet at once: the toast with the card's line
  arrives, the new references come into the list, and the line (or
  "Syncing…") is in the card when the sheet is opened again.
- Import's "Your tweets from the Community Archive" (needs the server from
  `feat/own-tweets-from-community-archive`): signed in with X, Fetch my
  tweets (the count while it reads, the file importers held back), the
  dialog's lines with Include replies on and off, Confirm, then the
  entries in the Log; an account without X sees the line to Connect X;
  your own handle on the Community Archive card asks first (both
  choices and Cancel). TalkBack on the card and the dialog.
- Share a page from Chrome and a post from the X app to Loore: References
  opens with "Save a reference" and the link filled in; signed out, the
  sign-in comes first, then the sheet; text without a link gives the
  sentence. Back out of Loore after the share, then open it from Recents:
  the sheet does not open again. A link to `/references#x-bookmarks`
  from Account's notice (at a cold start too): "Save a reference" opens
  with "Add from other sources" open and scrolled to the X card, once
  (not again after Back from a reference's page). Account's External
  references: "References page" opens the sheet with the sources open.
  The empty list's two links open it with the sources open.
- A reference card in a reply (owner): ⊕/⊖, Mark as read, Twitter ↗ marks
  it read, the card opens the reference page; on a gleaning's pick the
  verdict pair opening into two and the bookmark.
- Import Markdown, Word (.docx) or PDF: a PDF and a .docx with pictures
  from Downloads and from Drive (the dialog's pages and chapters, Confirm,
  the entries in the Log); a .doc (the sentence, nothing sent).
  One .md and one .txt from Downloads and from Drive: the picker offers
  them, "Found 1 document", and the entry in the Log dated by the file's
  own time (a provider that gives no time: the upload's).
- The free days (a test account in its free period, payments and letters
  on): Account's Subscription row while they run, the line at the top of
  Home, the Log and Account from three days before the end (not on Voice
  or a thread), its "Subscription" link and ×, gone after a restart;
  after the end, "Your free days have ended" on the not-let-in screen.
  Welcome with the server's BETA_WORDING on and off.
- The free days before payments are possible (the server's
  `FREE_PERIODS_ENABLED` on, payments off): the last days' line and the line
  after the end without a Subscription link, each dismissed on its own;
  Account's "Subscriptions are not open yet."
- Signing up without an invitation (`UNINVITED_FREE_PERIOD` on): the terms,
  the dialog in its words without a letter, "Not now" and Start on the screen
  (one press), then Home with the question's first sentence; Voice (Loore
  says the question, then the record button, nothing of it written), back
  without an answer and Voice again (the same thread), Text and an answer
  (Home asks "What's on your mind?" again); with the account set to None the
  cards open as always. With tweets Loore knows: the question about them
  first, Yes (the wait, then the line on Home) and Not now;
  "Looking for your public tweets…" while the server looks. The empty
  account's notice on Home, once, Import and ×.
- An account set to None: stored speech and a recording play and download,
  a speaker with nothing stored says the sentence and sends nothing; the
  selector offers only None (an older entry keeps its mark); Record,
  Agentic Reply, Auto-generate, LLM Response and Glean off; Text mode saves
  a plain entry with the sentence; an inline reply in a Chat thread asks
  for no reply.
- A first reflection's first message labelled "Loore" in the thread and
  the Log; "Terms & privacy" on the sign-in screen; Delete my account on
  an account with email (no "at once") and the date "8 November 2026".
- Send above the keyboard: a thread's reply form and Text mode with a
  long entry, Write New Entry with craft mode on, on a small phone and at
  the largest font; Gboard and Samsung's keyboard; landscape. The pinned
  row: it appears when the form is taller than the space above the
  keyboard, goes back when the keyboard closes, stays in the form with
  TalkBack on; a dictation started from the pinned row goes on when the
  keyboard closes.
- Errands (the server's `ERRANDS_V1` on for the account; every errand that is
  sent costs money): the offer under a reply and in Voice (a spoken yes, then
  the row under the reply in the thread); the note with a real keyboard
  (dictating into it, pasting a long text, the cursor kept in view while a
  line is written at its end), "Send it" at the largest font; the train
  tunnel: change the note without a connection, close Loore, come back;
  leave Loore for half an hour while the errand is away and return; the
  phone turned while the note is changed; a page of the findings opened in
  the browser and Back. TalkBack on the whole way: the note's text is read
  before "Send it", what is being looked for is said when it changes and not
  more often, "Expanded" and "Collapsed" on the closed parts.
- Import: pick an archive from the Files app and from Google Drive; a large
  one (over 100 MB) uploads without the app running out of memory; the
  per-batch privacy and AI usage choices. Analyze uploads the picked archive
  before the confirm dialog, as the web does (nothing becomes an entry
  before Confirm). A bookmarks JSON file over 200 MB is refused with a
  message.
- Sign in with X, Connect X and Disconnect on staging (the local callback
  is not registered); the X pages (x.com, twitter.com and their
  subdomains) stay in the sheet; a link to another site opens in the
  browser and the sheet says so. A help or terms link on X's page opens in
  the browser and the sign-in goes on in the sheet, with no notice. An X
  account that signs in only with Apple or Google cannot use Sign in with X
  in the app (X shows that step as a popup); it uses the email link.
- Sign in with X, Logout, Sign in with X again without closing the app: X
  asks for the login again and the second sign-in finishes.
- Account: Disconnect X, then Connect X, twice in one run (X asks for the
  login each time and the connect finishes); References' X bookmarks connect
  twice in one run, once cancelled half-way.
- Airplane mode in Voice, in Text mode and during a dictation: "You're
  offline" within a second or two, Record and Send off (a recording goes on),
  everything on again with the connection. The same between Wi-Fi and mobile
  data (no "You're offline" in between), and on a Wi-Fi with a sign-in page
  (Record stays on; the press fails with a message until you signed in).
- Sign out with a recording kept on the phone (airplane mode at Stop): every
  sign-out button asks first; "Stay signed in" keeps it and it uploads when
  the phone is back online.

**Voice and audio.** Voice turns are billed (transcription, reply, speech):
use short recordings. Before each item: signed in, Voice mode on, Account →
Voice → "Sound while Loore thinks" on Soft, notifications allowed.
- Locked phone, reply by itself: Voice → record ~10 s → lock → Stop in the
  notification. A soft swell while it thinks ("Thinking…"), then the reply
  plays without touching the phone, with play/pause in the media
  notification.
- Locked phone, Pause / Resume / Stop in the notification, a pause a minute
  long; the transcript holds both parts.
- Record a reply from the notification while the reply plays and after it
  ended ("Reply finished"), with a screen lock set: the phone asks to be
  unlocked first, then a new recording starts; Stop sends it into the same
  thread. Glean from the notification asks the same; Pause, Resume and Stop
  work without unlocking. Swipe Loore away from Recents during a
  recording; force-stop it after a reply, then tap Record in the
  notification (a notification says Loore was closed).
- The app in the background (another app in front, screen off) during a
  recording of a few minutes: the recording goes on, the chunks upload.
- Bluetooth headphones: record (the microphone over the headset), stop; the
  reply plays in good quality, also locked. Switch the headphones off
  mid-recording: the alert, Paused, Resume continues on the phone's
  microphone; the transcript has both parts. Headphones unplugged during
  playback pause the reply. The recording logs show the input
  (`no_backup/recording-logs`, `adb shell run-as org.loore.app ls …`).
- A phone call during a recording (declined and taken), and another app
  taking the microphone: Paused, the notification, Resume; both parts in
  the transcript.
- The thinking cue at Very soft and Off (with Off the reply should still
  play by itself, the service keeping Loore running).
- Upload after the app was killed: record online, airplane mode at ~20 s,
  stop at ~45 s, force-stop Loore, airplane mode off, wait (WorkManager
  sends the chunks), open Voice: "Unfinished Voice recording" → Continue →
  a few seconds → Stop; the transcript has all parts.
- A recording paused in the pocket (#752): record 20 s, pause, lock the phone
  for 10 minutes. Meanwhile Voice on the web says "You have a recording open
  in another tab or on another device." Resume on the phone, record a few
  seconds, Stop: the transcript has both parts.
- A recording that goes on elsewhere (#769): record 20 s, airplane mode,
  record 20 s more. "Continue here" on the web, say a sentence, then airplane
  mode off on the phone: it stops and says so, and the entry made on the web
  has all three parts in the order they were said.
- A 60-minute recording (locked): the warning at 59:00 (sound, notification,
  toast), the whole hour in the transcript. There is no stop at two hours:
  transcription ends at two hours, and the server's limit at about four
  hours stops the recording.
- Full storage while recording (fill the phone first): the recording stops
  with a message, and what was recorded reaches Loore.
- Makes that stop background work (Samsung, Xiaomi, OnePlus): a locked
  turn and a 10-minute recording with the screen off.
- The microphone and notification prompts on first use; refusing each
  (recording still works without notifications; a refused microphone says
  where to turn it on).
- Dictation in an inline reply, the Reply sheet and Write New Entry, locked
  and in the background; Save audio to Files.
- The speaker and download on a recording (a WebM one plays from the MP3),
  on a reply, on the Profile and a saved reference; the mini-player's
  controls and rates.

## Fonts

Cormorant Garamond (variable) and Outfit (static faces), SIL Open Font
License; the licence texts ship in the app's assets (`licenses/`). The
reading text uses the system serif, as the iPhone uses its own.
