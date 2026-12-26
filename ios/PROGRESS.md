# iOS app: progress and hand-off

The spec is [`docs/IOS-APP-DESIGN.md`](../docs/IOS-APP-DESIGN.md) (§13 milestones).
The web app's behaviour is mapped in `ios/docs/web-app-map/A–E`. Precedence: for
how the web behaves, the web code wins; for what the app should do, the design doc.
Build, install and the device / staging checklists are in [`README.md`](README.md).

| Milestone | Branch | Status |
|---|---|---|
| M1 Foundation | `ios-app` | **done** (2026-10-01) |
| M2 Thread and writing | `ios-app` | **done** (2026-10-01) |
| M3 Voice and audio | `ios-app-voice`, merged into `ios-app` (`d69bd0b`) | **done** in the simulator (2026-10-01); locked-phone behaviour needs the device checklist |
| M4 Feature pages | `ios-app` (built after M3 was merged) | **done** (2026-10-01) |
| M5 Integration and parity | `ios-app` | **done** in the simulator (2026-10-01); PR ready for review |

Not yet done anywhere: a run on a real iPhone (README "Only a real iPhone can test") and a
pass on staging (README "Check on staging").

---

## How to work on this (read first)

**Environment**
- Worktree `.claude/worktrees/ios-app`, branch `ios-app`. PR #384 "Native iPhone app (SwiftUI)".
- Xcode 26.3 is at `/Applications/Xcode.app` but `xcode-select` points at the CLT and sudo
  is unavailable: prefix every Xcode command with
  `export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer;`.
- `simctl` commands that boot or install need the sandbox disabled in the agent shell.
- If `xcrun simctl list runtimes` is empty although `xcrun simctl runtime list` shows the
  iOS 26.3 disk image "Ready", run `xcrun simctl runtime scan-and-mount` (sandbox off) once.
- Simulators used: M1 and M4 "Loore iPhone 17" (`CDAD3013-…`), M2 "Loore M2 iPhone 17"
  (`0A4086FA-…`), M3 "Loore Voice iPhone 17" (`F23E45D8-…`), M5 "Loore M5 iPhone 17"
  (`AB8027B7-…`). Use your own; create one with
  `xcrun simctl create "<name>" com.apple.CoreSimulator.SimDeviceType.iPhone-17 com.apple.CoreSimulator.SimRuntime.iOS-26-3`.
- This simulator runtime draws **every emoji as a "?" box**, even in the system font (checked with
  an `ImageRenderer` test); it is the runtime, not the app. Check emoji on a device.
- User 5 is shared with other agents: its `preferred_model` and `craft_mode` can change
  under you. Check `GET /api/dashboard/` before a billed step (the auto-generate path sends the
  preferred model, as on the web); restore anything you switch. For voice runs M3 set
  `preferred_model` to `gpt-6-luna` (the cheapest) and back to `claude-opus-5.5` afterwards.

**Build and test**
```sh
cd ios && xcodegen          # always after adding/removing files
xcodebuild -project Loore.xcodeproj -scheme Loore -destination 'platform=iOS Simulator,id=<UDID>' \
  -derivedDataPath build/DerivedData test          # unit tests (one skipped: the format-probe helper)
python3 ios/scripts/check_terms_text.py            # from the repo root
```
`build/` is git-ignored. Install + launch for screenshots:
`xcrun simctl install <UDID> build/DerivedData/Build/Products/Debug-iphonesimulator/Loore.app`,
`xcrun simctl launch <UDID> org.loore.app -LooreEnvironment local -LooreResetState YES -LooreSessionCookie "$(ios/scripts/local_backend.sh session-cookie)" -LooreTheme dark -LooreSkipUpdates YES`,
`xcrun simctl io <UDID> screenshot <scratch>/x.png`. UI test classes and their inputs: README "UI tests".

**Signing in on the simulator (test user 5 `seowriter` only)**
- Fastest: `-LooreSessionCookie "$(ios/scripts/local_backend.sh session-cookie)"`.
- The real flow: `ios/scripts/local_backend.sh magic-link` → paste in the app
  (Sign in → "I already have a sign-in link"), or run the UI smoke test
  `testSignInWithPastedMagicLink`.
- Test states (terms out of date, unapproved, an unread notification):
  `ios/scripts/local_backend.sh state …`; always finish with `state restore del_notifications`.
- User 5 has an email address, is approved, plan alpha, `share_v1_enabled` true, not admin, no X
  login. Its content is test text (rivers, glaciers).
- Web reference screenshots: headless Chrome with a throwaway profile and the same session
  cookie on `localhost:3001` (driven over CDP with a small Node script, kept out of the repo).

**A voice turn without a microphone**
- `-LooreDebugAudioFile <clip>` (make one with
  `say -o clip.m4a --file-format=m4af --data-format=aac "…"`) plays the file into the recorder at
  real time; its end acts as Stop. Debug-file recordings use a `.playback` session, because in the
  simulator a `.playAndRecord` session opens the Mac's microphone and blocks on macOS's consent
  prompt.
- Every voice turn is billed (transcription + reply + TTS). Use a `parent` node: a text entry saved
  elsewhere as the same user deletes the user's top-level draft, which can be a live voice recording
  (see "Backend findings").

**Where things are**
```
ios/project.yml                 XcodeGen spec (packages: swift-markdown 0.7.3, ZIPFoundation 0.9.20)
ios/Config/Signing.xcconfig     team id / bundle id (+ git-ignored Signing.local.xcconfig)
ios/Loore/App/                  LooreApp, AppState, RootView (gating), MainTabView (tabs, RouteDestination),
                                Router, AppRoute (web path → route), AppEnvironment, LaunchOptions
ios/Loore/Core/Networking/      APIClient (+APIRequest, MultipartFormData), AppCookieJar, APIError, APIPaths, SSE, Poller
ios/Loore/Core/Auth/            AuthService, CookieVault, KeychainStore, MagicLink, WebLoginView (X)
ios/Loore/Core/Models/          LooreDate, JSONValue, OpenEnum (+enums), User, Nodes, Replies, Drafts,
                                Updates, StreamEvents, DecodingHelpers, Workspace, References, ShareCommons,
                                GleanSources (NEWS_GLEAN_V1 sources, `loore_read`, the bookmark answer)
ios/Loore/Core/Util/            DateFormatting (date.js port), SpendCap (spendCap.js port), LineDiff
                                (+VersionDiff; diff.js port), VersionLabels
ios/Loore/DesignSystem/         Tokens (colours, spacing, radii, motion, FadeIn), Typography, Theme,
                                Components/ (Buttons, Surfaces, Feedback [dialogs, toasts, pill switch,
                                spend banner], Glyphs [SVG paths, logo, craft icon, X logo])
ios/Loore/Markdown/             the one markdown renderer — MarkdownView (+MarkdownStyle presets,
                                ChecklistActions), MarkdownModel (swift-markdown → render tree, GFM autolinks,
                                HTML as code, list tightness), MarkdownEdits (utils/markdown.js port), JSRegex,
                                ContentSegments + QuotedContentView (quote/artifact markers, quote bubbles),
                                NodeLinks (+NodeTitleStore on AppState.nodeTitles), SelectableText
                                (+ReadingText; selectable reading text) and MarkdownFlow (text runs)
ios/Loore/Audio/                M3: Recording/ (SegmentPackager + MP4Boxes, FMP4SegmentWriter + AACEncoder +
                                PCMConverter, AudioSources [mic, Debug file], VoiceRecorder, ChunkUploader),
                                Voice/ (VoiceTurnController, VoiceTurnDependencies + LiveVoiceBackend),
                                Playback/ (ChunkQueuePlayer + ChunkQueueMath, Sounds [cue, chimes],
                                ListenAloud [+AudioDownloader]), Session/ (AudioSessionController,
                                NowPlayingController), Dictation/ (DictationController), AudioCenter
                                (owns all of it as AppState.audio; LooreAppDelegate for background sessions)
ios/Loore/Features/Home/        HomeView (+Reflect / Glean cards, #475), PlaceholderScreen (only routes that never push)
ios/Loore/Features/Onboarding/  SignIn, Terms + TermsText, Waitlist + PrefillConsentCard, WelcomeView,
                                ConfirmEmailView (+model, paste sheet)
ios/Loore/Features/Updates/     UpdatesSheet
ios/Loore/Features/More/        MoreView (the ⋮ menu), CraftModeDialog, ShareSheet
ios/Loore/Features/Thread/      ThreadView/ThreadModel/ThreadSheets (+NodeAudioControls), Bubble (BubbleView,
                                BubbleData, BubblePreview, KebabMenu, NodeFooterView), ModelPicker (+ModelCatalog)
ios/Loore/Features/Write/       NodeFormView/NodeFormModel, Writing (a place's text), Writings (all of them),
                                UnsavedText (on the phone), SpokenText, LeftRecording, PrivacySelector (+SelectField,
                                FieldLabel, LabeledPillToggle), WritingDialogs, TextModeView (+WriteNewEntrySheet)
ios/Loore/Features/Proposals/   ProposalParser (ProposalInline.js port), ProposalCard (compact in threads, roomy on Voice)
ios/Loore/Features/Log/         LogView
ios/Loore/Features/Search/      SearchView (+SearchSnippet, SearchResult, SearchResponse), KeywordSearchModel
ios/Loore/Features/Voice/       M3: VoiceView (+VoiceVisuals), MiniPlayerView, VoiceSettingsSection,
                                NodeAudioButtons (SpeakerButton, DownloadAudioButton), StreamingMicButton
ios/Loore/Features/Workspace/   WorkspaceView (Artifacts tab root; document switched in place), ArtifactsNavRow,
                                doc header pieces, VersionHistorySheet (+DiffRowsView), WorkspaceStores
                                (ArtifactsStore, ProfileGenerationWatcher)
ios/Loore/Features/{Profile,Todo,Artifacts}/  ProfilePage (+SourceMix), TodoPage + TodoModel (+TodoSections),
                                ArtifactsPage + IntentionsView (+IntentionsParser, ArtifactKinds)
ios/Loore/Features/References/  ReferencesView, ReferenceDetailView (+edit sheet), Embeds (tweet, YouTube),
                                ReadReplyViews (FeedPicks, ReadWindowLine, ReadReplyTail, News/WorldRisksWindowLine),
                                GleanPickViews (LooreReadLine, PickSaveBookmark), ReferenceUtils
ios/Loore/Features/Prompts/     PromptsView, PromptDetailView
ios/Loore/Features/Account/     AccountView, AccountModel (Debug environment switcher, Voice section)
ios/Loore/Features/Import/      ImportView (+ExternalImportSection, NewTokenDialog), ImportDataSection,
                                ImportModel, ImportFiles (ZIPFoundation streaming, multipart files)
ios/Loore/Features/{Share,Commons}/  ShareView, CommonsView (+CommonsModel)
ios/Loore/Features/Web/         SafariView, AuthenticatedWebView, CookieWebFlowSheet (Connect X, X bookmarks),
                                WebFlow (where each web view may go; the cookies it gets)
ios/LooreTests/                 unit tests + Fixtures/ (captured from user 5, trimmed, email scrubbed)
ios/LooreUITests/               flows against the local backend (not in CI)
ios/scripts/                    check_terms_text.py, local_backend.sh
```

**Conventions**
- Paths: add every endpoint to `APIPath` (it owns the trailing-slash rule; `APIPath.canonical`).
- Calls: `try await app.api.get/post/put/patch/delete(path, json:)` returning a `Decodable`;
  `EmptyResponse` when the answer is ignored; `api.fireAndForget` for the web's `.catch(() => {})`.
  Status polls: `get(..., poll: true)` (no-cache, 10 s timeout) inside `Poller.run/runStatus`.
  Large uploads: `api.upload(_:fromFile:)` with a body written by `ImportFiles.multipartBody`.
- Errors: catch `APIError`; `.userMessage(fallback:)` gives the server's words. 401/402/403-not-approved
  are handled globally (sign-out, spend banner, re-gate) — call sites just stop.
- SSE: `app.sse.subscribe(path:resumeQuery:)` → `SSEMessage`; decode events with
  `LLMStreamEvent(e)`, `TTSStreamEvent(e)`, `TranscriptionStreamEvent(e)`; `LastChunkTracker` for `?last_chunk=`.
  A `.response(status, body)` message means the endpoint answered JSON instead of streaming.
- Models: explicit `CodingKeys`, `c.tolerant(...)` for every non-id field, open enums
  (`AIUsage.off` is the wire value "none"). Never use `.convertFromSnakeCase` (it rewrites
  dictionary keys such as artifact kinds and source names).
- Navigation: routes are `AppRoute`; `app.open(route)` / `app.openLink(link)`. A route's screen is its case
  in `RouteDestination` (MainTabView.swift). `app.open(.profile / .todo / .artifacts(kind:) / .newArtifact)`
  selects `router.workspace` and pops the Artifacts tab (web `ArtifactsNav`); a workspace route pushed
  elsewhere shows a standalone workspace (`WorkspaceView(pinned:)`).
- UI: tokens only (`LooreColor`, `LooreFont`, `LooreSpacing`, `LooreRadius`, `LooreMotion`);
  cards `.looreCard()`, page titles `PageHeader`, dialogs `.looreDialog(isPresented:)` +
  `LooreDialogCard` + `ChoiceButton`, toasts `app.toasts.show(text, duration:)`,
  `app.notifySpendBlocked()` before refusing a cost action, pills `LoorePill`, tags `LooreTag`.
  Shared building blocks: `RenameThreadDialog`, `NodeFormSheet`, `FieldLabel`/`SelectField`,
  `NetworkStatus`, `NodeTitleStore`, `InlineArtifactSection.formatTokens`, `JSRegex`.
- Chained dialogs: present them through **one** `.looreDialog` whose content switches (two
  full-screen covers cannot dismiss and present in the same update; the second one is dropped).
- Work a view starts on appear that must not be cancelled by a re-render goes in its own `Task`,
  not `.task(id:)` (a cancelled `URLSession` call is a silent failure).
- Markdown anywhere: `MarkdownView(markdown:style:checklist:onLink:)`; node content with quote and
  artifact markers: `QuotedContentView`. Pick or derive a `MarkdownStyle` preset (`.focal`, `.bubble`,
  `.quote`, `.proposal`, `.changelog`); `flowText` makes soft breaks spaces (authored docs only).
  Its text is selectable (`SelectableText`); inside a card whose tap opens something, pass the card's
  action with `.readingTextTap(...)` too, or taps on the text open nothing. Plain reading text:
  `ReadingText`.
  Checklists: `ChecklistActions` + `MarkdownEdits.toggleCheckbox / insertItemAfter / appendItemToSection`.
- Text matching for list edits: `MarkdownEdits` (same strings as the web). Port JS regexes with `JSRegex`
  (UTF-16, ASCII `\w`), lengths with `.jsLength`, cuts with `.jsPrefix`.
- Italics in Outfit: `LooreFont.sansOblique` (Outfit has no italic face; `.italic()` does nothing).
- Cross-screen signals: `app.signals.post(.todoChanged)` etc. (`artifactsChanged`, `profileGenerationStarted`,
  `nodeCreated`, `logChanged`, `referencesChanged`); observe the counters with `.onChange`.
  Stores on `AppState`: `audio`, `nodeTitles`, `artifacts`, `profileWatcher`.
- Any versioned document: a `VersionHistorySource` (title, versions, content, revert) and `VersionHistorySheet`.
- Audio: everything goes through `app.audio` (`AudioCenter`). Listen-aloud: `SpeakerButton(target: .node /
  .profile / .item, content:, onTtsGenerated:)` + `DownloadAudioButton`; dictation: `StreamingMicButton`
  driving `NodeFormModel.dictationStarted/Transcript/Finished/Failed`.
- Signed-in web flows that end on a frontend page: `CookieWebFlowSheet(startURL:onLanding:)`.
- A container with `.accessibilityIdentifier` needs `.accessibilityElement(children: .contain)` first, or
  SwiftUI copies the identifier onto every child and UI tests cannot find the buttons inside.
- Test identifiers: `thread.focal`, `thread.focalKebab`, `thread.llmResponse`, `nodeForm.text.<new|inline|edit>`,
  `nodeForm.send.<…>`, `search.field`, `log.writeNew` / `references.add` (the "+"), `home.reflect` / `home.glean` (the cards), `home.reflect.mode` (a card's switch), `voice.glean`,
  `thread.glean`, `tab.reflect` (the Home tab), `more.*`.
- Per-device preferences use the web's localStorage names (`DefaultsKey`).
- No content in logs (ids, statuses, byte counts only).

---

## Done in M1 (foundation)

- XcodeGen project; Swift 5 mode, iOS 17+, iPhone; Info.plist (audio background mode,
  microphone text, local networking, fonts); app icon from `loore-logo.png`; launch colour.
- CI: `.github/workflows/ios.yml` (XcodeGen → build-for-testing → unit tests on the newest
  available iPhone simulator; also the Terms text check). Independent of `ci.yml`/deploy.
- Environments Local / Staging / Production; Debug-only switcher (Account → hold the version line).
- Design system: tokens for dark and light, bundled fonts with Dynamic Type, reusable components.
- Networking: `APIClient`, `APIError`, tolerant dates, canonical slashes, SSE client, poller.
- Models for the user/dashboard, nodes (3 shapes), log, LLM/TTS/transcription status,
  drafts and recording sessions, voice/text-mode starts, updates, SSE payloads.
- Auth: magic link sent from the app and pasted back; Sign in with X in a web view;
  `CookieVault` in the Keychain honouring the 30-day expiry; logout clears Keychain,
  cookie jar, web-view data and caches.
- Gating: waitlist (AlphaThankYou: email form, pending state, resend, prefill consent card,
  "What happens next", About/Logout menu); blocking Terms (verbatim, checked by script);
  Updates sheet once per launch (notifications, polls with the two-step opt-in, changelog);
  spend-cap flag from `spend_blocked`; time-zone PATCH for approved users.
- Tab shell with Home (greeting, Voice/Text/Share cards).
- More: References · Import · Admin (web view, admins) · Account · My public page (flag) ·
  Light mode · Craft mode (+ dialog, toast, glow, persistence) · Write new entry · Export
  data (share sheet) · Prompts · About (Safari views) · Logout.
- Debug launch arguments (`LaunchOptions`), `ios/README.md`, this file.

**Verified in M1** (iPhone 17, iOS 26.3, local Docker backend, user 5)
- Unit tests: 106 pass (dates, date.js/spendCap.js ports, error mapping, paths, API client
  headers/bodies/events, SSE parser and client incl. reconnect/stall/JSON answers, poller,
  model decoding against fixtures, cookie vault, magic-link parsing, web-login routing,
  routes, launch options, fonts, colours, SVG parser, theme, Terms structure).
- UI smoke tests (all pass): pasted magic link → Reflect, then every tab; `-LooreSessionCookie`
  launch → More → craft dialog on/off → light mode → Account; Terms gate shown and accepted
  (DB back at 2.0); Updates sheet "Take a look" (skip + navigate) then "Got it" (read);
  "Open on the web" shows the signed-in web Log (cookie injection); Logout → sign-in, and a
  relaunch stays signed out.
- Manually via `simctl`: waitlist for an unapproved user 5 (no timezone PATCH while
  unapproved), timezone PATCH UTC → Europe/Prague once approved, `-LooreRoute /node/…`.
- Side-by-side with headless-Chrome screenshots of the web: login, Home, ⋮ menu vs More,
  craft dialog, alpha-thank-you.
- The backend accepted the app's cookies everywhere (magic-link 302 cookies, injected session).
- No billed calls.

## Done in M2 (thread and writing)

- **Markdown renderer** (design §8, map D §3): swift-markdown parse (no smart punctuation) → render
  tree → SwiftUI. GFM tables (horizontal scroll, column alignment), strikethrough, task lists,
  autolink literals (swift-markdown does not attach cmark's autolink extension: `https://`, `www.`,
  emails, GFM trailing-punctuation rules), raw HTML as code / comments dropped, headings with the
  web's sizes and collapsing margins, blockquotes, nested lists with tight/loose detection, code
  blocks (Menlo, horizontal scroll), rules, images. Single newlines break lines (web `pre-wrap`);
  in tight list items they are spaces (web `white-space: normal` li). Marker pre-split exactly as
  `QuotedContent` (`{quote:N}`, `{quote_ext:N}`, `{user_*}`, guidance markers). Node links show the
  node's title (`GET /nodes/titles`, coalesced per run-loop turn, cached, failures not cached).
  Owner checklists: round boxes, toggle by the web's stripped-text matching, "+" insert below.
  Used in the thread, expanded bubbles, quote cards, artifact sections, proposal cards, the
  Updates sheet and every M4 page.
- **Home**: admin-only Read card (`POST /api/read/start`).
- **Log**: cursor paging (auto-load at the end, "Load more...", retry), dedupe, Rename thread,
  Delete thread, search button (⌘K), pull to refresh; refreshes after creates/deletes.
- **Thread**: header with Voice Mode (→ `/voice`) and Auto-generate (craft); admin Read /
  Read further; ancestors; focal card (system-prompt header, pending "Thinking"/"Processing" with
  pulsing dots, streamed text, proposals, "Actions taken" with every tool label); footer with pin
  rules and titles; LLM Response + model picker (craft / public threads); in-progress line;
  inline reply form (read-reply override); reply tree with sibling indentation; kebabs
  (Reply/Edit/Delete); prompt-edit confirm; Edit Text and Reply sheets; delete with the
  orphaned-prompt follow-up and the web's landing rules; scroll to the focal node once.
- **Replies**: `POST /nodes/<id>/llm`, `?awaitLlm=` hand-off (entry → reply, consumed so back does
  not repeat it), `llm-stream` SSE text, `llm-status` polling every 2 s (15 s batch), in-place
  completion, continuation chains, failure toast + back to the entry, cancelled reads, request
  errors (402 silent), auto-generate rules (chain check turns it off with the toast; public threads
  force it off; editing a user node starts a new branch).
- **Writing** (`NodeForm`): server drafts (1 s debounce, 3 s flush, "Saving..." / "Draft saved …",
  Discard draft, restore on reopen, recovered-audio transcription), craft privacy / AI-usage
  selects (public parent locks privacy), remembered choices, Write New Entry toggles, the submit
  decision tree (content required → regenerate audio → apply to replies → 100,000-character cap with
  split dialog or error → public reply consent) and every send path (custom submit, agentic
  `/textmode/start`, recorded `save-as-node`, edit `PUT`, audio upload ≤10 MB and chunked, plain
  `POST /nodes/` + Write New Entry auto-generate), paste over the cap, offline state, ⌘↩.
- **Text mode** (`/textmode`) and **Write New Entry** (More → craft) with the web's routing.
- **Proposals**: parser ported with all jest cases; compact card (todo rows with tick/untick and "+",
  priority, note, GitHub issue, feedback, shares with copy and per-block save, preferences line),
  the four accepts (todo apply + polling, issue, feedback, share save), state from `tool_calls_meta`.
- **Search** sheet: 300 ms debounce, semantic (admins: keyword + paging), date range, `<mark>`
  highlights, node and reference rows.

**Verified in M2** (simulator "Loore M2 iPhone 17", local Docker backend, user 5)
- Unit tests: 197 pass (M1's 106 + 91): `ProposalParserTests` (ProposalInline.test.js one-to-one),
  `MarkdownEditsTests` (markdown.test.js), `MarkdownParserTests` (MarkdownBody.test.js and
  MarkdownBody.stable.test.js #321 equivalents, autolinks, tables, tightness), `BubblePreviewTests`
  (Bubble.test.js), `NodeLinksTests` (nodeLinks.test.js), `ModelPickerTests` (ModelSelector.test.js
  `pickerOptions` + default rules), `ContentSegmenterTests`, `NodeFormModelTests` (decision tree on
  a stubbed backend), `ThreadModelTests` (reply rules, hand-off, completion, continuation, failure),
  `SearchSnippetTests`.
- UI flows (screenshots in the session scratch dir, compared with headless-Chrome shots of the web at
  402×874): Log (cards, kebab, rename and delete dialogs), search (empty, dates, a "rivers" query and
  opening a result), threads with a system prompt and artifact chips, proposal cards (tick/untick
  saved; Apply on a superseded proposal shows the server's 404 text), ancestors, reply tree,
  tombstone; kebab/Edit/Reply/Delete; a Text-mode entry with a checklist (tick and "+" saved), edit,
  delete with "Delete the system prompt too?"; craft mode on/off (selectors, Upload, LLM Response
  bar, model picker with "More models…", Write New Entry); draft saved, restored after relaunch,
  discarded; light theme; a temporary entry with every markdown construct and a node link; quote
  bubbles (`{quote:N}` and an inaccessible one); a `:::share` block saved as a private draft.
- Billed calls: **3 LLM replies** (two on GPT-6 Luna; one auto-generate reply went to Opus 5.5 because
  the shared user's preferred model had been switched back during the run) plus one semantic search
  embedding. Test entries, the share draft and craft mode were cleaned up / restored.
- Bugs found and fixed by these runs: chained dialogs dropped the follow-up (one presenter now);
  the inline form's draft load was cancelled by a re-render (draft not restored); forms kept their
  craft-off controls after craft mode was switched on; bubble footers squeezed the author away
  next to wide tags; italics had no effect in Outfit.

## Done in M3 (voice and audio)

Spec: design doc §9, map C (§8 is the native design).

**Recording format, proven first.** `AVAudioConverter` (AAC-LC 64 kbps, 48 kHz mono) →
`AVAssetWriter(contentType: .mpeg4Movie)`, `outputFileTypeProfile = .mpeg4AppleHLS`, segment interval
`.indefinite` in passthrough, `flushSegment()` every 15 s of audio and on pause/interruption.
Chunk 0 = initialization segment + first media segment. Evidence (local backend, 2026-10-01): chunk 0
was 41 829 bytes with top-level boxes `ftyp`(28) `moov`(584) `moof` `mdat`, and the server's own
`extract_mp4_init_segment` returned a 612-byte init; chunks 1–2 were bare `moof`+`mdat`. The server's
`concat_fragmented_media` remux gave one AAC 48 kHz mono file (14.9 s of the 15.0 s clip); a batch
starting at chunk 1 with the persisted init decoded too. Upload: three chunks `202 stored`, a duplicate
`200 Chunk already uploaded`; finalize `202`; `/status` → `completed`, 3/3 chunks, transcript word for word.

`ios/Loore/Audio/`
- `Recording/SegmentPackager.swift`: chunk contract; `MP4Boxes` (box walker, the server's chunk-0 rule,
  the `ftyp` subsession test). `Recording/FMP4SegmentWriter.swift`: `AACEncoder` + passthrough fMP4
  writer + `PCMConverter` (any input → 48 kHz mono Int16). `Recording/AudioSources.swift`:
  `MicrophoneSource` (AVAudioEngine tap, restarts after a configuration change), Debug `AudioFileSource`.
- `Recording/VoiceRecorder.swift`: source → converter → writer → upload queue; pause keeps capture
  running (drops samples); interruption flushes and holds; a failed writer is replaced on resume (its
  first chunk opens a server subsession).
- `Recording/ChunkUploader.swift`: persisted queue in Application Support
  (`completeUntilFirstUserAuthentication`), chunk 0 first, the web's 2/4/8/16 s retries, background
  `URLSession` copy on give-up and on backgrounding, resumed after a relaunch (`AppState.didLoad` →
  `audio.didSignIn()`), `init_parse_failed` fatal, `total_chunks` = stored count when chunks were
  given up (plus the chunks a resumed session already had).
- `Voice/VoiceTurnController.swift`: the turn state machine (C §8.5): init (402 → toast), record, stop
  (cue first, then mic), finalize (400 "not in recording state" = success), `/status` every 1 s (never
  the draft SSE, never before finalize), empty transcript / warning / legacy `POST /api/voice`,
  llm-status every 1.5 s, the TTS attach rule, `POST /tts` once on completion, JSON stream answers,
  chains into one queue with chapters (placeholder `…` renamed from `all_complete.preview`), drains
  (cue), REST recovery (#242: trigger watchdog 20 s, reconcile 7 s + foreground, 3 s catch-up, 60 s
  net), `cancelled` terminal, cancel/continue, 59-minute warning, interruptions (chime, 24 h toast,
  local notification), timing marks (`VoiceTiming` sends them with the clock offset).
- `Playback/ChunkQueuePlayer.swift` + `ChunkQueueMath.swift`: `AVQueuePlayer` queue, cumulative time,
  seek across chunks, chapters, rates 1/1.25/1.5/2 (time-domain pitch), duration correction, dedupe by
  URL, cookies on every media request (`AVURLAssetHTTPCookiesKey`), `.mp4` MIME override.
- `Playback/Sounds.swift`: the thinking cue (G3+D4 swell, 4 s loop, −24 dBFS file; Soft ≈ −30,
  Very soft ≈ −38 dBFS) and the web's chimes, generated in code, played on a private queue; the cue
  player is prepared at the record tap.
- `Playback/ListenAloud.swift`: the SpeakerIcon logic (recording first, chunked recordings as a queue,
  TTS + chapters, else `POST /tts` + stream) and `AudioDownloader` (DownloadAudioIcon logic, web file names).
- `Session/AudioSessionController.swift`: `.playAndRecord` at the record tap, `.playback`/`.spokenAudio`
  after Stop and for listening, `setPrefersNoInterruptionsFromSystemAlerts` while recording,
  interruption / route / media-reset events. `Session/NowPlayingController.swift`: lock screen per phase
  (recording, thinking, playback) with remote commands.
- `Dictation/DictationController.swift`: recording into a writing form (no label, draft SSE for live
  text, finalize, `/status` after finalize).

`ios/Loore/Features/Voice/`: `VoiceView` (VoicePage parity: ready/recording/Thinking/playback, ECG and
waveform, recording timer, interruption text, error dot, offline notice, player with ±10 s, progress bar
with chapter ticks, chapter list with Roman numerals, proposal card, Continue, Text Mode, recovery
banner), `MiniPlayerView` (global player above the tab bar, hidden on Voice), `VoiceSettingsSection`
(Account → Voice), `NodeAudioButtons` (`SpeakerButton`, `DownloadAudioButton`), `StreamingMicButton`
(dictation button with the web's states). M2's hooks were filled: `NodeAudioControls` (thread footer)
and `DictationButton` (writing form).

**Verified in M3** (simulator "Loore Voice iPhone 17", local backend, user 5)
- Unit tests: 240 with M2's (one skipped). New: fMP4 packaging and a real encode (chunk 0 = init + first
  segment, later chunks without `ftyp`, durations, flush on pause); the turn state machine against a
  fake API (19 cases: happy path incl. cue-before-mic order and timing marks, continue, chains, drains,
  JSON stream answer, POST /tts 200, empty transcript, warning, spend cap, mic failure, reply failure,
  fatal upload, given-up chunks, retried finalize, cancel ignores late events, interruption, 59-minute
  warning, resumed draft, WebM draft); queue maths; uploader (order, cookies, retries, offline degrade,
  fatal, duplicate, relaunch); sounds; lock-screen command mapping.
- Turn 1 (`VoiceUITests`, reply under a test-user node): recording → Thinking → the reply played without
  a tap (`Pause`, 0:08 after 8 s) → end 0:13/0:13 → Continue. Turns 2 and 3 (Continue): the app log
  shows `thinking cue on` at Stop and `thinking cue off` when the first chunk played (6.3 s and 8.4 s
  later); both replies started by themselves. Server timing (Stop → playing): 9.7 s, 6.3 s, 8.4 s;
  transcription 1.7–2.8 s; first chunk ready → playing 0.05–0.27 s.
- `VoiceWiringUITests`: thread footer speaker → mini-player plays the reply; download → share sheet
  with `node-<id>-tts.mp3`; "Voice Mode" on a thread reply → Voice screen plays it; dictation from the
  debug file into a reply form (279-character transcript in the editor; draft discarded).
- Recovery banner ("Unfinished Voice recording", Continue / Discard) for a real interrupted draft;
  Account → Voice with the Off warning.
- Billed calls: 3 full voice turns (transcription + `gpt-6-luna` reply + TTS) and 2 transcription-only
  calls (the format probe, the dictation test). One TTS was replayed from the existing file.

## Done in M4 (feature pages)

Every route classed CORE or SECONDARY in map A §1 now has a native screen; `PlaceholderScreen` is only
reached by routes that never push (admin, waitlist, web pages).
- **Workspace** (Artifacts tab): ArtifactsNav bubbles (store refreshed on `artifactsChanged`), Profile (meta line
  with source mix, empty state, edit with the regenerate-audio question, `PUT` in place / `POST` first, history
  with revert, generation indicator fed by the app-wide `ProfileGenerationWatcher`, listen-aloud speaker), Todo
  (sections, nested items collapsed, tick, row "+", quick-add to Today, raw edit, history, revert; every in-place
  save re-fetches first), Artifacts (built-in and custom kinds, synthetic unknown kind, create form with the slug
  sanitiser and validation, description required, unsaved-changes guard, `viewed` ping, Intentions view, history).
- **Version history**: list → detail sheet; line diff with word refinement, folded unchanged runs, Changes/Full
  text (heavy rewrites open in Full), "Initial version", revert; prompts' file default as v0.
- **Save a link** (A.162, 2026-12-09): a "Paste a link" field with the system Paste control and Save, the web's
  toasts and refusal line, the X bookmarks note when X is connected; at the top of References (also when empty)
  until 2026-12-11, since then in the sheet of References' "+" (see "The "+" on the Log and References"); a
  reference saved without text says "Loore could not read this page." with "Paste the text" (opens the Edit sheet).
- **References**: list (cards with reference footer and tags, page paging, Open source, Delete), detail (title
  with speaker, tweet embed via widgets.js, YouTube nocookie embed, stored text toggle, footer and tags,
  surfacing line, Good/Bad verdict, read toggle, Edit sheet with the cap and regenerate-audio question, Delete).
  In the thread: legacy FeedPicks, ReadWindowLine and the ReadReplyTail.
- **Prompts** (craft): list with the "default updated" dot, detail with edit (monospace), the default-updated
  banner (view / accept / dismiss), history.
- **Account**: username (validation), email (one request in flight, pending notice, resend / new link, cancel,
  remove with X, "Paste the link" for the confirmation), X (Connect in a signed-in web view with the outcome
  messages, Disconnect; since #815 it asks, as the web does, whether an X bookmarks connection ends too, sends
  `end_bookmark_sync`, says what the server did and refreshes Import's X Bookmarks card), plan, settings that save on change (model, privacy, external references, public sharing,
  AI usage, craft mode), AI Preferences link, M3's Voice section, version line with the Debug switcher, anchors.
- **Confirm email** (pasted link, from Account or the waitlist) with every outcome; **Welcome** (hero, first
  entry → Write New Entry, prefill consent card, import sheet, How-to link, closing lines).
- **Import**: the four archive importers (file picker; Claude/ChatGPT `conversations.json` streamed out of the
  zip with ZIPFoundation, the largest JSON array as fallback; Markdown/Twitter zips streamed into the multipart
  body), analyze → confirm dialogs (privacy Private, AI None), 409 restore-or-skip, Twitter task polling with
  progress, Import Finished (then the user is reloaded and the profile watcher starts when a build was handed
  off), the web's errors; Import References (Community Archive fetch + count polling, X bookmarks sync / connect /
  reconnect, bookmarks JSON, Chrome clipper tokens with the one-time token dialog).
- **Share** (drafts, publish with the inline "Where should this go?" confirmation, revoke, edit, delete) and
  **Commons** (feed, click-to-load paging, cards open the thread), both behind `share_v1_enabled`.
- Ports: `diff.js`, `intentions.js`, `references.js`, `artifactKinds.js`, `parseTodoSections`,
  `formatSourceMix`, the version labels (with their jest cases; 2,491 extra checks against the JS outputs were
  run once in a scratch harness).
- Fixes to earlier screens found on the way: collapsed card bodies collapse whitespace like the web (Log too);
  dialog cards keep narrow content left-aligned.

**Verified in M4** (simulator "Loore iPhone 17", local Docker backend, user 5)
- Unit tests: 332 pass (M3's 240 + 92): LineDiff/Intentions/ReferenceUtils/WorkspaceUtils (jest ports), Account
  (AccountPage.test.js), ConfirmEmail (ConfirmEmailPage.test.js), ProfileGenerationWatcher (its test.js +
  outcome rules), ReadReply + FeedPicks (their test.js), TodoModel (re-fetch before PATCH keeps the AI's item,
  quick-add, revert + toast), Import (zip reading, multipart, confirm bodies, 409 retry, ChatGPT errors,
  results), payload decoding and workspace routes, fixture renders of Commons cards and the Intentions view.
- Side by side with headless-Chrome shots of the web at 402×874 (scratch dir): Profile and Todo (empty and
  filled), Memory, Intentions (empty), new artifact form, References list and a tweet reference, Prompts and a
  prompt, Account, Import, Share, Welcome, Confirm email, Todo history drawer vs sheet.
- `M4ScreensUITests` (all pass): Todo create → tick → expand → quick-add → row add → edit (v2) → history diff →
  revert (v3); Profile write → edit → history; artifact create (slug sanitised) → edit → unsaved-changes dialog
  → diff / full text; reference embed → read toggle on/off → edit and delete dialogs (cancelled); prompt history
  vs the file default; Account username validation, Connect X round trip (local backend lands on
  `x_login=cancelled` at once); stale confirmation token → "Not confirmed"; markdown import (2 imported), the same
  archive again (0 imported, 2 skipped, note), a ChatGPT zip without a `conversations.json` name (1
  conversation found), not-a-zip error; Share draft → publish → revoke → delete; Welcome import sheet.
- Light theme checked on Account, Intentions and a reference (the tweet embed follows the theme).
- No billed calls (imports ran with AI usage None, which starts no profile update; no speaker taps). User 5
  restored: shares, reference marks, settings unchanged; test todo/profile/artifact/notes removed with
  `local_backend.sh state m4_cleanup`.

## Done in M5 (integration and parity)

- Folded the voice hand-off (`PROGRESS-voice.md`) into this file.
- **Parity walk** (table below) and the gaps it closed:
  - `/@user/slug` permalinks open the native thread for a signed-in member (`GET /api/commons/permalink/…`,
    web `PermalinkRoute`); anything that does not resolve opens the public web page as before.
  - A pasted sign-in link opens its landing page (the link's `next_url`: `/welcome` from the Activate & Welcome
    email, `/confirm-email?token=…`, …) once the user is in, as the web lands there.
  - The sign-in screen has the web NavBar's signed-out About links (Why Loore, Vision, How To).
  - Toasts and the spend-cap banner sit above the mini-player while it shows (web `--floating-player-offset`).
  - Audio generated from a thread's speaker marks the node as having audio, so a later edit asks whether to
    regenerate it (web `onTtsGenerated`).
  - `SmokeFlowsUITests` no longer opens the Commons tab (locally it lists other users' public posts).
- **Publish scan**: the web-app maps and the design doc no longer describe server-side gaps found while mapping;
  personal names removed from the README and the signing example.
- **Docs**: `ios/README.md` finished (install on an iPhone with a free Apple ID step by step, backends, every UI
  test class and its inputs, the device checklist and a staging checklist); `docs/IOS-APP-DESIGN.md` marked built
  with an "As built" section (§16); the app added to `docs/FOUR-FEATURE-ECOSYSTEM.md`, `docs/TECHNICAL-ROADMAP.md`
  and `docs/ACCELERATED-DEVELOPMENT-ROADMAP.md` (A.37) as in progress, awaiting device testing.
- **Release safety**: a Release build compiles for the simulator and for devices (`CODE_SIGNING_ALLOWED=NO`).
  `LaunchOptions` has no fields and no parser outside `#if DEBUG`, so every launch argument
  (`-LooreSessionCookie`, `-LooreRoute`, `-LooreEnvironment`, `-LooreTheme`, `-LooreResetState`,
  `-LooreSkipUpdates`, `-LooreDebugAudioFile`, `-LooreDebugListenNode`, `-LooreDebugVoiceAutoStart`,
  `-LooreDebugImportFile`), the session-cookie injection, the environment switcher (and `switchEnvironment`),
  the local-backend URL overrides, the debug audio-file source and the test hooks (`useForTesting`) are compiled
  out; `strings` on both Release binaries finds none of the argument names. Release always resolves to
  Production; the Local and Staging cases remain as unreachable enum values (their hosts are also needed to
  recognise loore.org links). A Release build launched with `-LooreSessionCookie … -LooreRoute /log` stays on
  the sign-in screen.
- **Accessibility pass** (an audit of every view, then fixes):
  - VoiceOver: every icon-only control already had a label (about 40); added the missing ones: the search
    date fields ("From date" / "To date"), the editors (Profile, Todo, artifact, prompt, share, reference text),
    the username field, the dictation button ("Record" / "Stop recording" with the elapsed time / "Resume
    recording"), the Voice screen's error dot ("Something went wrong."), "audio still generating" on both
    players' time labels, the current chapter in the mini-player, "Actions taken" with expanded/collapsed,
    ✓/✗ tool results as "Succeeded"/"Failed", quick-add's open/close state, checkbox rows as toggles. Hidden:
    decorative glyphs and symbols inside labelled buttons (search magnifier, chevrons, keyboard/mic/book icons,
    "→" arrows). Actions: external quote cards ("Open original post") and published share cards ("Open public
    thread"). Toasts and "Copied" are announced.
  - Dynamic Type: `FlowLayout` wraps a child wider than its row instead of letting it run off-screen (the
    ArtifactsNav bubbles, title rows); `AdaptiveStack` (HStack that becomes a VStack at accessibility sizes)
    for the thread header, LLM Response / Read rows, Account's username and email rows and the spend-cap banner;
    the node footer puts the author above a wrapping row of date, replies and icons; the mini-player puts time
    and progress under its buttons; the writing form's buttons wrap; Voice's "Text Mode" scrolls with the page,
    its recovery buttons stack, chapter titles get three lines; Voice Mode / Auto-generate buttons grow instead
    of clipping; monospaced text (`LooreFont.mono`) and the navigation-bar fonts scale (bars capped).
  - Reduce Motion: the pulsing dot stays steady; toasts, the spend-cap banner and the mini-player fade without
    sliding; the thread's scroll to the focal node and Account/Import anchor scrolls jump instead of animating.
    (`FadeIn`, the dialog scale-in, ECG, waveform, pulsing dots/text and the craft glow already respected it.)

**Verified in M5** (simulator "Loore M5 iPhone 17", local Docker backend, user 5)
- Unit tests: 334 pass, one skipped (M4's 332 + the landing path, the speaker's audio flag; permalink parsing
  joined the route tests).
- `M5ParityUITests` (all pass): signed-out "Vision" opens the web page; a sign-in link minted with `/welcome`
  lands on Welcome; `/@seowriter/<slug>` opens the native thread; a toast sits above the playing mini-player
  (craft mode switched on for the toast and back off).
- Large text: Home, Voice, Thread, Log, Profile, Account and the mini-player screenshotted at Accessibility XL
  and XXXL (scratch dir): no clipped controls or horizontal overflow after the fixes (Account overflowed before).
- UI tests re-run after the accessibility changes (all pass): `M5ParityUITests`, `SmokeFlowsUITests`
  (session-cookie launch + More), `ThreadWritingUITests` (Log, threads render, kebabs), `M2ScreensUITests`
  (craft forms, light theme), `M4ScreensUITests` (Todo, Profile, Account, prompt history, references; the
  reference card is now tapped on its title, since its centre can land on the footer's source link),
  `VoiceWiringUITests` (speaker + download on a reply with stored audio). Afterwards `state m4_cleanup`; user 5's
  settings unchanged. No billed calls in M5.
- Web-view routes opened with `-LooreRoute`: `/admin` (authenticated web view, signed in; the server refuses the
  data to a non-admin), `/vision`, `/@seowriter` (Safari views), a permalink whose node is gone (falls back to the
  web page).

### Parity walk

Every route of map A §1, every global UI piece of A §4 and every NavBar / ⋮ item of A §2.1, against design
doc §6. **parity** = same behaviour (a web view where §6 says so); **deviation** = intentional difference
(listed under "Deviations"); **gap** = missing. "Unseen" items are built but need data the local test user lacks
(see "Known gaps").

**Routes (map A §1)**

| # | Web route | App screen | Status | Note |
|---|---|---|---|---|
| 1 | `/` Home | Home tab, `HomeView` | parity | with Glean (#475): Reflect and Glean cards, each with a Voice / Text switch that only picks the mode (remembered per card on the device, `home.reflectMode` / `home.gleanMode`, Voice by default) while the card opens it (2026-10-13); Share (flag) below; without: Voice, Text, Share (flag); cards stack on a phone; with two or more Glean sources (NEWS_GLEAN_V1) a row of sources under the Glean card's switch (2026-12-03) |
| 2 | `/landing` | signed out: native sign-in; links: Safari view | deviation | no marketing page before sign-in (design §6: web view when linked) |
| 3 | `/login` | `SignInView` | deviation | link pasted back (design §4); default landing is Reflect, not `/profile`; a link's `next_url` is followed (M5) |
| 4–6 | `/vision`, `/why-loore`, `/how-to` | Safari view (More → About, sign-in screen, waitlist ⋯) | parity | checked M5 |
| 7 | `/alpha-thank-you` | `WaitlistView` (gate for unapproved users) | parity | in-app links to it are ignored; email form not exercised |
| 8 | `/confirm-email` | `ConfirmEmailView` | deviation | the link is pasted (Account, waitlist) or followed from a sign-in link |
| 9 | `/welcome` | `WelcomeView` pushed on Reflect | parity | reached from the Activate & Welcome link since M5 |
| 10 | `/voice` | `VoiceView` | deviation | thinking cue, mic permission first, `cancelled` ends the turn (Deviations, M3); device checklist |
| 11 | `/textmode` | `TextModeView` | parity | |
| 12 | `/profile` | Artifacts tab → Profile | parity | running-build indicator unseen (staging) |
| 13 | `/todo` | Artifacts tab → Todo | deviation | re-fetch before every save (design §10) |
| 14 | `/log` | Log tab | deviation | refreshes on change and pull-to-refresh, not per visit |
| 15–17 | `/feed`, `/dashboard`, `/dashboard/:u` | Log, Profile, `/@u` web view | parity | legacy redirects |
| 18–19 | `/prompts`, `/prompts/:key` | `PromptsView`, `PromptDetailView` (More, craft) | parity | default-updated banner unseen (staging) |
| 20 | `/import` | `ImportView` | deviation | native file picker, 200 MB pre-check, 504 wording (Deviations, M4); Markdown, Word (.docx) or PDF since 2026-12-11 |
| 21–22 | `/references`, `/references/:id` | `ReferencesView` (More), `ReferenceDetailView` | deviation | first in More, as in the web's ⋮ menu since 2026-12-09; no Log / References header (web `RecordsHeader`); embeds in small web views; YouTube unseen |
| 23–25 | `/ai-preferences`, `/artifacts`, `/artifacts/:kind`, `?create=1` | Artifacts tab documents | parity | documents switch in place (Deviations, M4) |
| 26 | `/share` | `ShareView` | parity | "Not available." without the flag |
| 27 | `/commons` | Commons tab (flag) | deviation | cards open the thread by id; never opened locally (staging) |
| 28 | `/account` | `AccountView` | deviation | Connect X in a cookie web view; paste the confirmation link; real X OAuth unseen |
| 28a | `/confirm-account-deletion` | `ConfirmAccountDeletionView` (paste sheet on Account) | deviation | the link is pasted, as for `/confirm-email` (#269) |
| 28b | `/account-restore`, `/account-deleted` | `AccountRestoreView`, `AccountDeletedView` (root screens) | parity | the restore question follows a sign-in by link or X (#269) |
| 29 | `/node/:id` (member) | `ThreadView` | deviation | iOS menus, narrower indents (Deviations, M2); visitors sign in first |
| 29a | `/node/:id` admin extras | — | **gap** | read rerun controls not built (admin only); the web's `SemanticNeighbors` rail was removed 2026-12-15 (A.209) |
| 30 | `/admin` | authenticated web view (More, admins) | parity | opened M5 as a non-admin (signed in, data refused); unseen as an admin |
| 31 | `/@username` | Safari view (More → My public page) | parity | the page is public; Safari has no session |
| 32 | `/@user/:slug` | member: `ThreadView` (M5); else Safari view | parity | checked M5 |
| 33 | `*` | Reflect | parity | |
| — | Connect X, X bookmarks connect | `CookieWebFlowSheet` | parity | design §6 web views; local landing checked M4, real OAuth on staging |

**Global UI (map A §4)**

| Piece | App | Status | Note |
|---|---|---|---|
| Terms modal | `TermsView` over everything | parity | text checked by `check_terms_text.py` |
| Updates modal | `UpdatesSheet` | deviation | bottom sheet; poll "Draft with AI" not exercised (billed) |
| Search modal | `SearchView` sheet | deviation | from the Log and References magnifiers (⌘K there); no app-wide ⌘K |
| NodeFormModal (Write New Entry, Edit, Reply, Edit Reference) | sheets | deviation | swipe down closes; the draft keeps the text; Write New Entry from the Log's "+" (2026-12-11) |
| References "+" modal (2026-12-11) | `SaveReferenceSheet` | deviation | the link and a PDF someone else wrote; no upload percentage ("Reading the PDF…" throughout) |
| Craft mode dialog | `CraftModeDialog` | deviation | copy says "in More" |
| New token dialog | `NewTokenDialog` | deviation | "Tap" for "Click" |
| Delete, Rename, Regenerate audio, Apply to replies, Public reply, Split content, Unsaved changes, Not public yet (2026-11-12) dialogs | `.looreDialog` cards | parity | one presenter per dialog chain |
| Version history drawer | `VersionHistorySheet` | deviation | sheet with list → detail |
| Admin refusal, X lookup dialogs | admin web view | parity | |
| Toasts | `ToastStack` | parity | above the mini-player (M5); announced to VoiceOver (M5) |
| Spend-cap banner | `SpendCapBanner` | parity | unseen live (no capped user); unit-tested |
| Offline banner | Voice screen, writing form | parity | |
| Recovery banner | Voice screen | parity | Continue unit-tested only |
| Global audio player | `MiniPlayerView` above the tab bar | deviation | the phone card, plus the chapter menu |
| Profile generation watcher | `ProfileGenerationWatcher` on `AppState` | parity | unit-tested; a real build on staging |
| ProtectedRoute | `RootView` gating | parity | |
| User / Theme / Toast / Audio contexts | `AppState`, `ThemeManager`, `ToastCenter`, `AudioCenter` | parity | theme follows the system until chosen |
| Cross-screen signals, CSS offsets, module caches | `AppSignals`, measured mini-player height, stores | parity | offset added M5 |
| Per-device preferences | `DefaultsKey` (web names) | parity | |

**NavBar and ⋮ menu (map A §2.1)**

| Item | App | Status | Note |
|---|---|---|---|
| Brand, Reflect, Artifacts, Log, Commons | bottom tab bar | deviation | design §5; Commons only with the flag; no counts |
| About ▾ (signed out) | links under the sign-in card | parity | M5 |
| Login | sign-in screen | parity | |
| ⋮ | More tab | deviation | design §5 |
| References, Import data, Admin, Account, My public page | More rows | parity | References first, as on the web since 2026-12-09 |
| Light mode, Craft mode (+ dialog, toast, glow) | More rows | parity | |
| Write new entry | the Log's "+" (everyone; craft form or simplified) | parity | left the ⋮ menu on both (Peter, 2026-12-11) |
| Export data, Prompts (craft) | More rows | parity | export via the share sheet |
| About: Why Loore, Vision, How To | More rows | parity | |
| Logout | More row | deviation | asks for confirmation |

Totals (a range of routes counts as one row): routes 15 parity · 11 deviation · 1 gap; global UI 12 parity ·
8 deviation; NavBar/⋮ 7 parity · 3 deviation. Overall **34 parity, 22 deviation, 1 gap** (57 rows; the
References "+" modal and the split of the craft row added 2026-12-11).

---

## Review fixes (audio)

PR #384 review, voice/audio findings (branch `ios-fix-audio`, merged into `ios-app`). Each commit adds the unit
test that would have caught it; 355 unit tests pass (one skipped). No billed calls.

| Finding | Fix | Commit |
|---|---|---|
| B1 chunk left out at finalize; chunk 0 lost = no transcript | chunk 0 never given up while recording, nothing sent before it; one more attempt per missing chunk at Stop; still missing → no finalize, chunks stay queued, the user is told | `2e21622` |
| M9 `POST /tts` while the stream is attached | skipped for streamed replies; a 200 after chunks reconnects the stream; errors non-fatal while attached | `c2886c2` |
| M13 60 s net abandoned the reply | net removed (deviation listed) | `0be0430` |
| M12 cue loops indefinitely | turn ends at the llm-status deadline or after 2 min without an answer; cue capped at 10 min per wait (Stop → first chunk, or a drain), not per turn; pause in a drain stops the cue, play restarts it | `36ffb28`, per-wait cap in the commit after `7cf99cd` |
| M11 "next" during Stop cancelled before finalize | next is a no-op in `.stopping`; `switchToPlayback()` after the generation guard | `568220c` |
| M10 route re-applied on return to Voice | `VoiceRouteParameters` applies `parent`/`resume` once per screen | `d343192` |
| M15 failed mic restart was silent | one retry after 0.5 s, then an interruption (Resume, chime, toast, notification) in voice and dictation | `77f18cc` |
| M14 WebM did not play; failures silent | WebM recordings play the server's MP3 (seen on a local WebM node); failed items toast once and are skipped | `1bb8128` |
| M2 private files stayed on disk | dictation audio in memory until "Save audio"; share files deleted on dismiss; `tmp/` swept at launch and sign-out; sign-out deletes the upload queue and cancels its background tasks; fatal sessions keep no audio; Discard forgets local chunks | `9b3f426` |

**New heuristics (flagged):** `Timings.llmErrorGiveUp` = 2 min without an llm-status answer ends the turn;
`Timings.cueCap` = 10 min of thinking cue per wait (a per-turn total would silence the cue on long turns and let iOS suspend a locked app mid-reply); `MicrophoneSource.restartRetryDelay` = 0.5 s.

**Not changed, related:** the Minor "Resume numbering" finding (resumed chunks start at `chunk_count`) matters
more now, because B1 sends a recording with missing chunks to the recovery banner instead of finalizing it.
Sign-out does not warn about unsent chunks (the review's optional logout warning was not built).

---

## Deviations from the web

**Sign-in, shell and global UI (M1)**
- **Magic link is pasted into the app** (design §4): extra "I already have a sign-in link"
  step and paste field, plus a note that sign-up links work once. After sign-in the app opens Reflect (the
  web's default target is `/profile`); a link minted with another landing page (`/welcome`, `/confirm-email`)
  opens that page (M5).
- **More is a tab/screen**, not a dropdown.
  Menu rows use `text-secondary` instead of the dropdown's `text-muted` for legibility on a full screen.
- **Logout asks for confirmation** (the web logs out on click): re-signing in on a phone
  means fetching a new email link.
- **Craft dialog copy** says "in More" where the web says "in the ⋮ menu" (no ⋮ menu in the app).
- **Terms screen**: same text; the card scrolls inside a dimmed backdrop like the web modal.
  Bold runs are Outfit 400 in `text-primary` (the web's `<strong>` on a 300 body).
- **Updates sheet** is a bottom sheet (half height for a single notification) instead of a
  centred card; external links open in Safari.
- **Home**: cards stack vertically on a phone (as the web does at that width).
- **Tab icons**: the Reflect tab uses the Loore mark; others are outline SF Symbols. No counts or badges.
- **Debug builds on a device default to Production** (simulator: Local); the design says Debug → Local.
- **Colours are code-defined dynamic `UIColor`s** (`Tokens.swift`) instead of asset-catalog colour
  sets (the launch colour and AccentColor are in the catalog).
- **Fonts**: Outfit comes from the upstream project's static TTFs, not the Google Fonts variable
  file (its named instances have no PostScript names, so iOS cannot select weights).

**Markdown, thread and writing (M2)**
- **Markdown**: `{quote:N}` markers show a "Loading quote…" chip until quotes load (the web shows
  the raw marker); because content is always split at markers, markdown never spans a marker
  (the web's final rendering, without its stateful-regex quirk). Footnotes are not parsed
  (swift-markdown has no footnote extension). Images sit on their own rows inside a paragraph;
  only Loore's own media (`/media/…`) loads by itself, any other image is an "Image from <host>"
  placeholder that loads in place when tapped (the web opens it in a new tab, #441).
  Links to deleted or inaccessible nodes are muted, non-tappable text ("[Node deleted]" /
  "[Node inaccessible]"; the web keeps them as links). External links open in an in-app Safari
  view and `mailto:` in Mail; links with any other scheme are plain text (`Router.externalHandling`,
  #442). The checklist "+" is always shown at 55 % opacity (the web shows it on hover).
- **Thread**: kebabs are iOS menus (Delete in the system's destructive red); the focal section is
  indented 8 pt (web 20 px) and each reply-tree level 24 pt (web 32 px) to fit a phone; the
  navigation title is the web's tab title but hidden (the page has its "Thread" heading; the title
  shows in the back button's menu); the delete dialog stays up while the orphaned-prompt check runs
  and swaps to the follow-up in place; the edit form opens 0.45 s after the prompt-edit confirm
  closes. Kept web quirks (D §10.9): expanded bubbles show raw quote markers; `llm-status.warnings`
  are not shown; auto-generate sends `preferred_model` when no picker is visible; the auto-generate
  check ignores the new reply's own AI usage; a split entry's reply goes under the head; clearing
  the text does not clear the server draft; a pin error replaces the page.
- **LLM Response in circles threads** (2026-11-12): shown to the owner without craft mode, as in public
  threads; auto-generate is off there and this is the only way to a reply (the web: public threads only).
- **Model picker**: a popover list (the web's custom listbox): featured models, "More models…"
  expanding in place to the grouped list.
- **Writing**: selects are iOS menus; the text field grows with its content (3–12 lines inline,
  at least 40 % of the screen in Text mode). Paste over the cap is detected as a jump of more than
  one character past 100,000 (SwiftUI has no paste event). Write New Entry, Reply and Edit Text are
  sheets (swipe down closes; the draft keeps the text). Forms are rebuilt when craft mode changes.
- **Log**: refreshes after entries are created or deleted and on pull-to-refresh, not on every
  visit (the tab stays alive); "Delete thread" is a destructive menu item.
- **Search**: a sheet from the Log's magnifier (⌘K with a hardware keyboard); dates are optional
  date pickers ("yyyy-mm-dd" until set).

**Voice and audio (M3)**
- **Encoding**: AVFoundation refuses to encode with `.indefinite` segments (-11875 "only supports
  passthrough", HLS and CMAF profiles alike), so the app encodes AAC itself and the writer runs in
  passthrough. Same output format.
- **Pause**: timestamps stay continuous and the writer is kept, so a native pause does not open a server
  subsession (the web's resume does). After a system interruption the same writer continues; only a
  media-services reset starts a new one (ftyp chunk → subsession).
- **Lock-screen recording controls** are a Live Activity (Pause/Resume, Stop), not the Media Session
  mapping (play / pause / next = stop); see "Field test fixes" below. The Now Playing mapping remains the
  fallback without a Live Activity.
- **Thinking cue**: audible cue between Stop and the first chunk and whenever the queue drains while TTS
  is generating (design §9.4; no web counterpart), with Account → Voice → Soft / Very soft / Off.
- **Mic permission** is asked before `init` (the web asks after init and discards the draft on denial):
  no orphan drafts. Notification permission is asked at the first record tap, before recording starts.
- **`cancelled`** reply status ends the turn (the web stays on "Thinking...").
- **No 60 s safety net**: the web switches to its player 60 s after completion when no chunk came (for its
  autoplay block); the app keeps "Thinking…", the stream, reconcile and the cue until audio arrives.
- **A WebM draft** (started in desktop Chrome) cannot be continued natively: a toast says so instead of
  the web's `mime_mismatch` failure.
- **Offline stop**: after one chunk used up its retries, later chunks get one attempt each and go to the
  background session (the web retries each in full). Chunk 0 is never given up while recording and nothing
  is sent before it. At Stop every missing chunk gets one more attempt, up to the first that gets no answer
  (A.247); if any is still missing the
  recording is not finalized (the web finalizes with what arrived): the chunks stay queued on the phone and
  the draft stays on the server for the recovery banner.
- **Dictation "Save audio"** appears once the first 15 s chunk exists (the web keeps an in-memory partial
  from the start) and is named `.m4a` (the web names MP4 audio `.webm`).
- **Proposal card** on the Voice screen is M2's compact card (the web uses `roomy`).
- **Leaving Voice**: popping the screen ends the conversation (web unmount); switching tabs keeps it running.
- **59-minute warning** in voice mode too (the web has it only in text mode, #243).
- Speaker icon title falls back to "Node N" (parity) because nodes pass no heading.

**Feature pages (M4)**
- **Workspace**: Profile, Todo and artifacts switch in place under the bubbles (no back step between
  documents, as with tabs); the version drawer is a sheet with a list and a detail page; revert failures toast
  "Couldn't revert." (web: console only); an artifact kind is validated against the backend's slug rule before
  Save and a save error shows the server's reason (web: console only); the todo row "+" is always shown at 55 %.
- **Todo saves** (design §10): tick / row add / quick-add re-fetch the todo and apply the same text-keyed
  edit to the fresh content before `PATCH`; the list re-fetches after "todo changed" and on return to the app.
  Edit-mode Save (`PUT`) writes a new version as typed (the replaced version stays in history).
- **References**: embeds run in small web views (widgets.js with a 15 s give-up → stored text; YouTube
  nocookie iframe with the frontend origin as referrer); the verdict/read row sits under the surfacing line, as
  the web wraps it at phone width; Edit is a sheet.
- **Account**: Connect X and X bookmarks connect run in a cookie-seeded web view that closes on the frontend
  landing; then the user reloads (Account) or the card refreshes (Import). "Paste the link" for an email
  confirmation is added to the pending-email notice and the waitlist (design §4.6); the confirmation shows in a
  sheet. "Sign out and use the other account" signs out (the link is pasted again after signing in). The default
  privacy menu has no disabled "Circles (coming soon)" row. The model picker is M2's full-width control. Sign out
  everywhere's row says "Logout in More signs out only this phone." (web: "…in the menu… only this browser."), and
  it keeps the phone's unsent recorded audio for the account's next sign-in (A.193). "Delete all my content"'s
  dialog is a sheet, as "Delete my account"'s is.
- **Import**: native file picker; a JSON candidate counts as an array when its first non-blank byte is `[`
  and its last `]` (not parsed whole); files above 200 MB are refused before upload ("This file is larger than
  200 MB, the most Loore accepts in one upload."; ChatGPT keeps the web's 413 text); a confirm that hits nginx's
  60 s (504/502/timeout) says the import may still finish and to check the Log before importing again; a lost
  Twitter task says "check your Log" instead of "reload the page"; after "Import Finished" the app reloads the
  user and starts the profile watcher when the confirm handed a build off (the web reloads the page). "Click"
  copy became "Tap" in the token dialog.
- **Commons**: cards open the thread by node id (map E §8.2 iOS note), not the permalink.

---

## Known gaps

**Needs a real iPhone** (README "Only a real iPhone can test")
- Locked-phone voice turns, lock-screen controls, interruptions (calls, Siri), background uploads after the
  app is killed, AirPods (HFP → A2DP switch), the 59-minute mark, cue volumes.
- Emoji (this simulator runtime draws every emoji as a "?" box).
- A VoiceOver walk-through: labels were checked in code and through XCUITest queries only. In particular, Log /
  thread / reference cards are containers whose children VoiceOver reads; opening one relies on a double-tap
  reaching the card's tap gesture.
- Sign in with X is built but untested (needs X credentials and a real X account); it runs in a
  non-persistent `WKWebView` and ends when the web view reaches the frontend origin.

**Needs staging or data the local test user lacks** (README "Check on staging")
- Commons was never opened as the test user locally (it lists other users' public posts): checked with a
  fixture render and decoding tests only.
- Streaming voice TTS: the local backend runs with `STREAMING_VOICE_TTS` off, so turns used batch TTS
  (attach while `pending`, chunks after completion). The streaming path (`tts_streaming: true`, placeholder
  chapters) is unit-tested only; the flag is on in staging and production.
- No data for: read replies (FeedPicks, ReadWindowLine, ReadReplyTail are unit-tested only), a YouTube clip,
  an updated default prompt (banner), a running profile build (indicator; the watcher is unit-tested), filled
  intentions (fixture render only), `{quote_ext:N}` bubbles in a thread.
- Real X OAuth (Connect X; only the immediate local landing was seen), X bookmarks connect and sync.
- Admin: the web view is built but unseen as an admin (user 5 is not one; admin pages show other users'
  data). Not built: the admin rerun controls.
- Glean (#475): built against #473/#474's API and seen in the simulator against canned answers only (the
  local backend runs `main`); the Voice glean, the Live Activity's Glean button and the ⋯ menu entry need
  the device and staging checklists.
- Glean's sources (A.146): unit tests and simulator renders against stubbed answers only; never run against a
  backend with `NEWS_GLEAN_V1` on (an admin account), and not on a phone.

**Not run against the backend** (billed, or would send mail / file issues)
- Audio file upload and chunked upload, recovered-audio drafts, the todo apply *success* path (a billed merge),
  Create issue and Send feedback, continuation chains and within-turn voice chains (unit-tested only), the
  recovery banner's Continue against the server (unit-tested), spend-cap and offline states (the 402 mapping and
  event are unit-tested), poll items in the Updates sheet ("Draft with AI" is billed).
- Sending / resending / cancelling an email change (would mail a link), the waitlist email form, Community
  Archive fetch and bookmarks JSON import (they rebuild the billed references digest), Claude and Twitter
  archive confirms, clipper token create/revoke, prompt edit / accept default, reference edit save,
  listen-aloud on profiles and references (billed TTS).

**Behaviour gaps**
- Listen-aloud has none of the Voice page's REST recovery (parity with the web).
- A dictation form that goes away mid-recording stops capture but leaves the audio session active until the
  next audio action.
- Big archives: the zip is read in a streaming way, but the analyze answer (all conversations) is held in
  memory to post it back, as the web does; a 200 MB `conversations.json` needs several hundred MB of RAM.
- The Updates sheet has no persistent "What's new" entry (map E §9 suggestion; not built).
- A long thread's accessibility tree makes XCUITest queries slow; on one long proposal thread a tap on
  "Apply changes to my Todo" did not register in the UI test (the same steps work on a shorter proposal).
- The Updates sheet's changelog bodies go through `MarkdownView` (`flowText`); not seen on screen with a real
  unread changelog entry.

---

## Backend findings (no backend changes made)

1. **`DELETE /api/drafts/` without `parent_id` deletes the user's first top-level draft, which can be a live
   voice recording.** Seen twice in M3 testing: another client (the M2 agent testing the writing form as the
   same user) saved and discarded a top-level text draft 8 s after this app's voice `init`; the voice draft was
   deleted, chunk uploads got 404 and finalize 404. In production this is a web tab or a second device
   submitting a new entry while a top-level voice recording runs (related to #320). Suggested fix: exclude
   drafts with a `session_id` in `delete_draft` (and in `save_draft`'s lookup).
2. Proposed follow-ups that would help the app (universal links, sliding sign-in, `.mp4` content type, push,
   numeric sign-in code): design doc §14.

## Record-keeping

- XCUITest flows need the local backend and are not in CI.
- `M4ScreensUITests` assume a test user with no todo/profile; clean up with `state m4_cleanup`.
- The first two M1 commits carry their `Co-Authored-By`/`Claude-Session` lines mid-message, and the M3 merge
  commit `73e60d7` (made with `--no-edit`) has none: not rewritten, per the no-amend rule.

## Review fixes (app)

Findings from the PR #384 review (comment 5924901081) outside `Audio/` and `Features/Voice/`
(the audio findings are fixed on a separate branch). One commit per finding; unit tests 334 → 351.

| Finding | Commit | Fix | Tests |
|---|---|---|---|
| B2 todo edits overwrite each other | `34f670c` | `TodoModel` chains each edit's re-fetch + `PATCH` after the previous one; shown = server's latest + edits in flight; a failure reverts only itself | two quick ticks, quick-add + tick, failed tick + good tick |
| M1 `remember_token` in a backed-up cookie file | `d3bb5ed` | `APIClient` on an ephemeral config with an in-memory jar; `CookieVault` is the only persistence; Set-Cookie answers notify `AuthService` (`APIClient.cookiesChanged`); `HTTPCookieStorage.shared` emptied at launch and sign-out and set to refuse cookies; the uploader's `cookieHeader` is set from `AppState` to read the app jar | jar not shared, shared jar cleared, uploader header, vault follows Set-Cookie; magic-link UI test + relaunch in the simulator, no token in `Library/Cookies` |
| M3 import never starts from the real picker | `6790333` | importer kind kept in `ImportModel.picking`, picker driven by `showingPicker` | SwiftUI order replayed; UI test `testImportThroughTheSystemFilePicker` (`LOORE_PICKER_FILE`) |
| M4 profile save overwrites a generated version | `69cae62` | edit records its base version; a newer latest at Save asks: save as new version (`POST /profile`) / discard / keep editing | `ProfilePage.saveTarget`; profile + todo UI flows |
| M5 draft autosave stops off screen | `dd82e30` | `onDisappear` saves what is pending, `onAppear` restarts the interval, `.background` saves inside a background task; `flush()` waits for a save in flight | three `DraftAutosaverTests`; UI test `testDraftTypedRightBeforeATabSwitchIsSaved` |
| M6 threads 256+ levels deep fail to decode | `78f0e8a` | `NodeTreeDecoding`: iterative scan cuts each node's `children` out, decodes one flat array, rebuilds bottom-up; used by `ThreadModel` and the Reply form (`APIClient.nodeDetail`) | 300-level chain, flat = nested on fixtures, deep `ThreadModel` load |
| M7 picked file size read before access | `830c424` | size read inside security-scoped access (`NodeFormModel.pickedFileSize`) | call order with fakes; real temp file. Needs a device check |
| M8 stuck Twitter import traps the user | `e94ba1e` | "Close" while polling (import continues on the server); stop with the check-your-Log message after **10 min without progress (new heuristic, `ImportModel.twitterStallLimit`)** | stall stop; close stops polling |
| M16 non-http(s) link crashes | `79fdae2` | `Router.externalHandling`: http(s) → Safari view, `mailto:` → system, anything else ignored | handling table; schemeless `.external` |

Notes:
- M1: the background upload session still names `HTTPCookieStorage.shared` (`ChunkUploader`, under `Audio/`); the
  jar is empty and refuses cookies, so nothing is written. Setting `httpShouldSetCookies = false` and
  `httpCookieAcceptPolicy = .never` there is left to the audio branch.
- M6: the Reply form keeps the web's fallback (account defaults) when the parent fetch fails for another reason. The
  server builds the nested answer recursively too (`serialize_node_recursive`); its depth limit was not checked.

## AI usage "none": no Voice mode, no speech (companion to the backend PR)

The backend change "Never generate AI replies for content marked 'none'; Voice mode explains instead" (branch
`fix/no-replies-for-none`) refuses a reply wherever the node replied to, or a node above it, is not chat/train.
The app follows it. 390 unit tests pass (one skipped), 17 of them new (`VoiceAIBlockTests`,
`SpeakerAIUsageTests`, five in `VoiceTurnTests`). No billed calls.

- **Voice screen block** (`Audio/Voice/VoiceAIBlock.swift`, `VoiceView`): instead of the record button, "Voice mode
  needs AI" and why, when a fresh conversation's account Default AI usage is None (read from the user), or when
  the thread the route continues (`parent`, else `resume`) is not AI-readable (`GET /api/voice/availability?parent=`).
  No answer from that route (an older server, offline) is not a block. The route's `parent` / `resume` are applied
  only once Voice mode is open, so a blocked thread's reply is not resumed. Buttons: "Account settings" (Account
  scrolled to the new `ai-usage` anchor on the Default AI usage row) and, for a thread, "Back to the thread" (pops
  when a thread is under Voice, else the thread replaces Voice). The check runs again on every return while
  blocked. The copy is the web's, word for word (`testCopyMatchesTheWeb`).
- **`ai_usage_none` from the server** (403, `code`, `scope` account/thread): `streaming/init` refused → the turn
  goes back to ready with the block (no draft, the mic never opens, no toast or red dot); the legacy `POST
  /api/voice` refused → the same; the thread's Voice Mode button refused by `voice/from-node` → opens the Voice
  screen on that thread, which shows the block (the web navigates to `/voice?parent=<id>`).
- **Voice Mode button** shows on every owned, non-public thread, also on 'none' nodes (the block lives on the
  Voice screen); Read and Auto-generate keep the AI-usage rule.
- **Finalize of a Voice draft with no reply allowed** (setting changed mid-recording): the server saves the
  transcript as an entry and answers `warning`; the app already toasts it and returns to ready.
- **Speaker icon** (`SpeakerButton.speechOff`): off for any node whose AI usage is not chat/train, model replies
  included (the server dropped the reply exemption in `speech_allowed`), and for a profile version whose
  `ai_usage` the server sends. The dashboard's `latest_profile` does not send `ai_usage` today, so the profile
  icon stays on there (parity with the web, whose icon gates nodes only).

## Field test fixes (#397, #398; 2026-10-02)

From Peter's first run on his iPhone. 395 unit tests pass (one skipped), 5 of them new.

**#397 Lock screen while recording and replying**
- **Live Activity** (`ios/LooreLiveActivity/`, a widget extension; state and intents in `ios/Shared/`
  compiled into both targets; app side `Audio/Session/VoiceLiveActivity.swift`). One activity per
  conversation: requested at a record tap, updated on phase changes from `AudioCenter.refreshNowPlaying`,
  ended by `VoiceTurnController.tearDown` (Voice screen closed, sign-out) and at launch (leftovers).
  Recording: "Recording" + a clock that runs by itself, ‖ and ■. Paused / interrupted: ▶ and ■. Thinking:
  no buttons. Replying and finished: a mic button = Record a reply (the Voice screen's Continue; stops the
  reply). Between turns (a cancelled or failed one): Record.
- **Why not Now Playing**: its slots are previous / play-pause / next, so Stop could only be "next track"
  beside a greyed-out "previous", and its commands cannot start the microphone from the background. The
  activity's Resume and Record buttons are `AudioRecordingIntent`s (iOS 18), which may start it; Pause and
  Stop are `LiveActivityIntent`s. All run in the app's process (`VoiceActivityCommands`).
- While the activity shows a recording, Now Playing is cleared; it returns for thinking and playback, where
  play/pause and ±10 s stay. Without an activity (iOS 17, Live Activities off, swiped away) the old Now
  Playing recording controls stand in. AirPods presses no longer pause a recording while the activity shows
  (they were Now Playing commands).
- **Resume**: `MicrophoneSource.resume()` does nothing when the engine still runs (a user pause only drops
  samples). Before, it called `prepare()` and `start()` on the running engine; the likely reason the lock
  screen's play did not resume (unconfirmed: the device log was not available). A failed resume now also
  posts a notification ("The recording could not resume"), withdrawn when a resume works; the error is logged.
- **Checked in the simulator** (iPhone 11 size, debug audio file, phone locked through XCUITest): record →
  lock → ‖ → ▶ → ■ → the reply plays with the activity's mic → mic → a second recording → ■ → second reply →
  leave Voice → the activity is gone. The simulator never suspends the app and cannot take the microphone
  away, so the background-microphone rules, calls and the 59-minute mark need the device checklist (the
  interruption and 59-minute paths are unit-tested: `testInterruptionPausesAlertsAndNotifies`,
  `testLongRecordingWarningAt59Minutes`).
- **Known**: after a reply played, iOS keeps an empty "Not Playing" platter above the activity during the
  next recording (the last audio app's platter; clearing the info and removing the command handlers did not
  remove it in the simulator). Dictation in the writing form has no lock-screen controls (unchanged).

- **Review fixes** (review comment on #384, M1, M2, m1): a lock-screen Record that cannot run now
  notifies instead of failing unseen: offline (checked before the reply is stopped), spending limit, AI
  usage None, a start that fails (the notification repeats its toast), and a tap on an activity left
  after iOS ended the app. For that last case, iOS launches the app in the background and runs the intent
  before SwiftUI creates `AppState`, so `VoiceActivityCommands.run` handles it with no handler set (seen in
  the simulator: app killed, Pause on the leftover card → the card goes and the notification request is
  added; this simulator never granted notifications, so the banner itself was not seen). The card shows "Starting…" (no clock, no buttons) until the microphone is on,
  so its clock no longer runs ahead. The wait for the microphone is `AudioCenter.lockScreenStartWait`
  (15 s, a heuristic). Open from that review: m2 (the "could not resume" notification stays after Stop),
  m3 (a `startSession` slower than the wait), m4 (device checks, in the README checklist), m5 (the trash
  icon sits next to Send and discards without confirmation, as on the web).

- **Second device round (2026-10-02)**: the card's buttons ask for the passcode on a locked phone, then
  run (Now Playing's do not). The intents already compile to "always allowed"; marking them
  `AudioPlaybackIntent` as well changed nothing (reverted). Not reproducible in the simulator, which has
  no passcode. With Face ID it is a glance. Thinking: no lock-screen command (the web's next = cancel
  read as "next track"); "next track" has a handler only for the fallback recording row. Also fixed: a new
  Voice screen is a new conversation (it had replied to the last, since deleted, thread and ignored
  `resume` after a finished turn); a cancel unloads the last reply (the lock screen had replayed it);
  Voice Mode on a thread and Text Mode open in the current tab above the thread (Voice always went to
  Reflect's stack, so Back led into Reflect's history).

**#398 Writing form and model picker on a narrow phone**
- Send keeps its words; Discard draft (trash), Record (mic), Save audio, Upload (paperclip), Resume and
  Stop & save are icons with spoken labels (`ButtonIcon`, `.looreIcon`); the recording clock and "Retry"
  stay words. The row is a `FlowLayout`, so it wraps instead of squeezing labels.
- The model picker next to LLM Response / Read is as wide as the model's name (the web's inline button),
  not 200 pt.

**#269 Account deletion (merges after the backend PR #464)**
- Account → "Delete my account" (shown when the server sends `account_deletion`): the web's dialog text in a
  sheet, the username typed, "Delete my account" / "Email me the confirmation link" and "Keep my account".
  An X-only account is scheduled at once and lands on "Your account is scheduled for deletion". An email
  account gets the link; the section then explains how to copy it from the email and offers "Paste the link"
  ("I already have a confirmation link" stays available). The pasted link opens the web's confirm question
  in the app's session (`POST /api/account/delete/confirm`). The waitlist screen shows the same section
  (#464 lets an unapproved account through to the deletion and restore routes).
- A sign-in into an account in its grace period (magic link landing, or the X web view landing on
  `/account-restore`) shows the native restore question instead of loading the user: "Restore my account"
  signs in as after any sign-in (Reflect, the server's `next` is not followed); "Keep it deleted" and
  "Back to Loore" return to sign-in. 401s from the signed-out session change nothing on these screens.
- Checked in the simulator against #464's backend on sqlite: X-only deletion, email deletion through the
  pasted link, restore after a magic-link sign-in, keep it deleted, a waitlisted X account deleting itself
  from the waitlist screen. Not seen: the X sign-in landing on the
  restore question (needs real X), and a sign-in surviving a relaunch (the unsigned simulator build keeps
  nothing in the Keychain, for any sign-in).

## Reference page card (option A, Peter 2026-10-13)

- Every reference kind sits in one card like the gleaning's tweet card: a full `borderHover` hairline, radius
  12, no accent rail. Top to bottom: the source in a sentence with an SF Symbol ("Tweet from the Community
  Archive", "Page from example.com", "Video from YouTube") and the kebab, the byline (name and @handle
  opening the account, or a page's byline, then the date), a page's title, the stored text, then Listen,
  the link out ("Twitter ↗", "Open page ↗", "YouTube ↗"; it marks the reference read, as on the gleaning
  card), ⊕/⊖ and a text "Mark as read". The surfacing line sits under the card; the "Read" and source tags
  are gone.
- No tweet embed: `TweetEmbedView` and the web view's message channel are removed; the YouTube player stays,
  with its description behind "Show stored text".
- The stored text is in the system serif, New York (`LooreFont.reading`, `MarkdownStyle.Face.readingSerif`),
  where the web uses Newsreader: the app bundles no Newsreader. 17 pt, line height 1.62.
- Checked in the simulator against a mocked `/api` (tweet, page, video; dark and light).

## Delete an artifact (#603, Peter 2026-11-06)

- A long press on a bubble of the artifacts row opens a SwiftUI `.contextMenu` (Peter chose it from the
  preview: "the iPhone delete via long press is awesome"). Custom artifacts: Edit (pencil) and Delete
  (trash, destructive). Built-in kinds, the Saved References Digest, Profile and Todo: Edit only (Peter:
  Profile and Todo behave like Predictions). "+": no menu. Delete follows the list's `deletable`
  (`WorkspaceMenu.items`), so the rule stays on the server; a list without the field offers no Delete.
  No ⋮ button in the header. VoiceOver gets the same commands as named actions.
- Edit selects the bubble (through the artifact page's unsaved-changes guard) and opens the form its
  version chip opens, or the empty state's "Write …" / "Write Profile" / "Create Todo" form. The request
  goes through `WorkspaceActions` (one per `WorkspaceView`, in the environment), and each page takes it
  once it has loaded, so the form never opens on a profile or todo that has not arrived yet.
- Delete asks with `DeleteConfirmDialog(.artifact)`: "Delete artifact?", the title in bold
  (`DialogBodyText(attributed:)` + `.strong`), "… and its version history will be removed. The AI will no
  longer see it.", plus "Your unsaved edits go with it." when that artifact's page is being edited with
  changes (from the preview). Nothing about the 30 days. The dialog opens straight from the menu action:
  in the simulator (iOS 26.3) the cover presents while the menu closes, no extra run-loop turn needed.
- After `DELETE /api/artifacts/<kind>`: the bubble leaves the row and, when it was open, the next bubble
  opens (the previous one when it was the last; "+" does not count) in the same update, then a toast
  "<title> deleted". A bubble that was not open leaves the open one as it is. A 404 with `deleted: true`
  (deleted on another device) counts as done; any other error toasts the server's words (or "Could not
  delete the artifact.") and removes nothing. A list fetched while the delete landed is fetched again.
- A link to a deleted artifact (the list's `deleted_kinds`) shows "Artifacts" and "This artifact was
  deleted." instead of an empty editable artifact, and sends no view ping (the ping now waits for the list).
- Unselected bubbles are filled with the page colour instead of clear (the same in the row), and
  `.contentShape(.contextMenuPreview, Capsule())` makes the lifted preview a capsule.
- Tests: `ArtifactDeletionTests` (menu items per kind, row order, selection after a delete, the edit
  request, the dialog text, the store's delete and its errors, the deleted link); `ArtifactDeleteUITests`
  walks it all in the simulator against a native Flask on sqlite.

## Select and copy text (Peter, 2026-11-10)

Peter: "currently it's not possible to select text in the app and copy it. Could we enable it?"

- Reading text is selectable the way it is in Safari and Notes: a long press selects a word, the handles
  widen the selection (also across paragraphs), and the menu offers Copy, Look Up, Translate, Share.
  SwiftUI's `.textSelection(.enabled)` was not enough: on iOS (checked on iOS 26.3) a long press only
  offers Copy and Share for a whole `Text`, with no handles.
- How: `SelectableText` (`Markdown/SelectableText.swift`) is a non-editable, selectable `UITextView` with
  no scrolling of its own, sized to its width (`sizeThatFits`, cached per width). In `MarkdownView`, each
  run of paragraphs, headings and lists is one such text view (`MarkdownFlow`, `MarkdownFlowBuilder`), so
  a selection can run from one paragraph into the next; code blocks, block quotes, tables, rules, task
  lists and paragraphs with images keep their own views, and the text inside them is selectable on its
  own (table cells and code blocks offer Copy for the whole cell or block, as SwiftUI does). Plain
  reading text uses `ReadingText`: a version in Version history, the text kept beside the todo list,
  and the new default prompt.
- Short rows in long, non-lazy lists keep SwiftUI `Text` with `.textSelection(.enabled)` (Copy for the
  whole row, no handles): todo items and the intentions' lines (`MarkdownView` with
  `.environment(\.readingTextSelectable, false)`). The workspace pages are a `ScrollView` with a plain
  `VStack`, so every row is built when the page opens; a `UITextView` per row made 100 todo items and
  60 intentions open several times slower and use tens of MB more (#624 review; numbers in the PR).
- The text looks as before: the same faces, sizes, colours (dynamic, so both themes), Dynamic Type
  scaling, line spacing, paragraph margins, list markers and indents. TextKit puts a paragraph's line
  spacing under its last line too, so the builder takes it off the next paragraph's gap; where the gap
  is smaller than the line spacing (tight list items in the profile, bubble and reference styles), items
  now sit one line spacing apart instead of 2 pt (a few points more, closer to the web's line-height).
  Words wrap as `Text` wraps them (`lineBreakStrategy = .standard`).
- Copy puts plain text on the pasteboard (no theme colours carried into other apps); a line break
  inside a paragraph copies as a newline, list items as "•", tab, text.
- Links: a tap opens them through the router as before (`openURL` from the environment). A long press on
  a link shows Open Link and Copy Link, with no preview (the system preview would load the page outside
  the router, #442).
- Cards whose tap opens something (an expanded reply card, a quote card, a gleaning's tweet card for its
  owner, a Commons card, a published share): the text view takes the touches, so the card's
  `onTapGesture` never saw a tap on its text. `.readingTextTap(action)` passes the card's action to the
  text: a short tap on the text opens the card, a tap on a link opens the link, and a tap that clears a
  selection only clears it. The tap recognizer fails after 0.45 s (`QuickTapRecognizer`), because the
  text view's long press waits for it to fail; a `UITapGestureRecognizer` would make the long press take
  about twice as long. 0.45 s sits just under the long press's own delay (about 0.5 s): with 0.3 s, a
  press of 0.3–0.5 s on a card's text did nothing (#624 review).
- A tap anywhere outside the text clears the selection (`OutsideTapClearer`, a tap recognizer on the
  window that does not take the tap); a selection in one text view clears the one in another.
- Not selectable, as before: collapsed reply cards (a preview; a tap opens the full text), titles,
  buttons, labels, footers, the Terms screen, editors (they already allowed selection).
- VoiceOver: the text views read their text; headings keep their level (`accessibilityTextHeadingLevel`).
  `.accessibilityElement(children: .combine)` rows (an intention, a tweet card) still read the text, as
  the combined element's value.
- `.environment(\.readingTextSelectable, false)` renders a `MarkdownView` with SwiftUI `Text` as before.
- Tests: `SelectableTextTests` (which blocks share a text view, the text and its attributes, Copy, link
  hit-testing, height, a 13,000-word reply, the hosted view is selectable and not editable);
  `SelectCopyUITests` (local backend): a selection across two paragraphs copied and pasted back, no
  keyboard, a tap outside clears it, a link still opens, in an expanded reply card a 0.7 s press
  selects and a 0.4 s press opens the reply, the profile.

## AI replies in shared threads, quotes in public nodes (Peter, 2026-11-12)

Peter: "all AI replies in a public thread are private by default, autogenerate is off in public threads and
circles and can't be turned on, and only the user can change an AI reply to that circle/public". And: a
public node never quotes a node that isn't public; publishing one shows a dialog instead.

- One test of a shared thread: `PrivacyLevel.isSharedWithOthers` (anything but private;
  `Core/Models/SharedThread.swift`, the server's `shared_with_others`). `ThreadModel.isSharedThread` and
  `NodeFormModel.autoGenerateLocked` use it; neither writes `loore_auto_generate`.
- Thread: auto-generate is off in public and circles threads. Public keeps its hidden header; in a circles
  thread the craft-mode Auto-generate switch shows off, dimmed and inert, hint "Auto-generate is off in public
  threads.". The automatic request after an entry (`tryAutoGenerate`) sends `auto_generate: true`, is skipped
  when the new entry is public or circles (`NodeFormResult.privacy`, the created node's privacy), and a 409
  `auto_generate_off` means no reply, no toast. LLM Response sends no flag.
- Write New Entry: with public or circles selected (or under a public parent) the Auto-generate toggle shows
  off, dimmed and inert, with the web's locked line; `/textmode/start`, `save-as-node` and the plain entry's
  `/llm` request ask for no reply. Text mode and read replies send `auto_generate: false` for a shared entry.
- An AI reply's privacy: its owner's kebab → Edit already offered the privacy select (parity with the web,
  `PUT` with the unchanged text); nothing to fix. A 409 `reply_in_progress` shows the server's words in the
  form.
- 409 `quotes_not_public` (`QuotesNotPublic`): the form keeps its text and settings and shows "Not public
  yet" (`QuotesNotPublicDialog`): the server's words, one row per quoted entry (its preview opens it; "An
  entry you can't open (#N). Remove its quote to publish."), OK. A form in a sheet closes its sheet before
  the entry opens (`NodeFormConfig.leaveForNode`). The Share page's Publish shows the same dialog.
- Simulator-check fixes: a reply form follows its parent's current privacy (`NodeFormConfig.parentPrivacy`,
  `NodeFormModel.parentPrivacyChanged`): made public above an open form, the reply is pinned to public and the
  public-reply question comes back; made private, the form returns to private; the typed text stays. A private
  AI reply under a public or circles node shows its owner a lock and "No other user sees this reply" under its
  footer (focal, ancestors, replies; `SharedThread.showsPrivateReplyNote`, `PrivateReplyNote`). The locked
  switch's words are "Auto-generate is off in public and shared threads." and, in a circles thread, show as a
  caption under the dimmed switch.
- Deviation: the LLM Response bar shows to the owner in circles threads too, not only public ones
  (`showCraftBar`), as it is the only way to a reply there without craft mode.
- Tests: `SharedThreadTests.swift` (`SharedPrivacyTests`, `SharedEntryFormTests`, `SharedThreadModelTests`).
  Unit tests only; not walked in the simulator.

## Write tool calls wait for approval (Peter, 2026-11-12)

Peter: in a thread whose history holds text the user didn't write, a write tool call (an artifact change,
an apply) is kept by the server and "raised to the user" in a dialog with the proposed diff; every call is
approved one by one; one reply's calls share one dialog. Dismissing it decides nothing.

- Models: `Core/Models/ToolApprovals.swift` (`ToolApproval` in its two shapes, `ToolApprovalList`,
  `ToolApprovalDecision`, `ToolApprovalGroup` with the grouping and the why-sentence,
  `ToolCallMeta.approvalLabel`). `NodeDetail.pendingApprovals` reads `pending_approvals`.
- Thread: `ToolApprovalsModel` and the views in `Features/Thread/ToolApprovalDialog.swift`, owned by
  `ThreadModel.approvals`. The dialog opens by itself (0.6 s after the data, so the page's push ends first) on
  the screen's first load with calls waiting, and after a reply on the screen finishes
  (`GET /api/tool-approvals?node=`); later loads don't reopen it. "N changes wait for your approval · Review"
  under the focal divider while any wait. One dialog per reply, the oldest reply (lowest turn node id) first.
- Dialog: "Approve changes?", the kinds sentence, per call its title, "Based on vN" (artifact changes), and
  right under them Reject / Approve (off while its request runs), so the first call's buttons are on screen
  when the dialog opens whatever its diff (an iPhone SE included; checked in renders at 375×667 and 440×956,
  `ToolApprovalDialogRenderingTests`). Below the buttons: "Title: <from> → <to>" / "Description: …" when the
  call changes them (`title_change`, `description_change`; just "Title: <to>" without a previous one), and
  the server's lines in `DiffRowsView` (`VersionDiff(lines:)`, word-refined), 22 % of the screen high
  (120–240 pt); an apply shows the proposal text, 20 % (100–180 pt); stale calls say why and Approve is off.
  The list of calls takes at most half the screen and flashes its scroll indicator on open. Each answer's
  `pending` replaces the reply's calls; `failed`
  shows its error on the call, which still waits; 404 drops it silently and refreshes the list; any other
  error shows the server's words (or "Loore couldn't make this change…"). When the reply has none left the
  dialog closes and the thread reloads; an approved artifact change posts `artifactsChanged`, a todo apply
  `todoChanged`. "Later" closes it with nothing sent.
- Actions taken: `pending_approval` rows read "<action> — Waiting for your approval" ("Waiting for approval"
  for others), `rejected` rows "<action> — Declined"; an approved call is a normal success row.
- Tests: `ToolApprovalTests.swift` (`ToolApprovalDecodingTests`, `ToolApprovalsModelTests`). Unit tests
  only; the dialog was not seen on screen.

## Circles (2026-11-10, rebuilt 2026-11-11 after the voice review; run in the simulator, not yet on a phone)

Everything shows only with `circles_enabled` in the current user (`UserCapabilities.circlesEnabled`,
default off, absent on an older server). Off: today's app, except that the Circles option of the
privacy select is greyed out (`SelectField.unavailable`), as on the web.

- **Models** `Core/Models/Circles.swift`: `PeopleCircle` (not `Circle`: that is SwiftUI's shape),
  `CircleMember`, `CircleMemberPreview`, `AudiencePreview`, `NodeAudience` (also `NodeDetail.audience`),
  `NodeAudienceAnswer`, `SharedWithMe`. `UpdateNotification` gained `nodeId` / `actorUsername`
  (`isCircleShare`), `NodeCreateResponse` `audienceSet`.
- **Wording** `Core/Util/CirclesWording.swift`: the port of `frontend/src/utils/circles.js` plus the
  dialogs' sentences, so the copy is tested (`CirclesWordingTests`) and stays the web's.
- **Picker** `PrivacySelectorView`: "Who can read this" Only me / Circles / Everyone;
  `CircleAudiencePicker` + `CircleAudienceState` (circle chips, "Edit circles" as a sheet over the form,
  names "for this entry only" looked up when a separator is typed or the field is left, the readers
  sentence). Imports pass `allowCircles: false`.
- **Form** `NodeFormModel`: `sharesEntry` (own entry) sends `circle_ids` / `circle_usernames` on
  `POST /nodes/` and `PUT /nodes/<id>`; the other creation paths (Text-mode start, a recording, an upload,
  a custom submit) share in a second step, `PUT /nodes/<id>/audience`, and toast when it fails (the entry
  then stays readable by its author only). The readers are checked before saving. A reply in a shared
  thread (`threadAudience`, from the parent's `audience`) is sent as `circles` after `CircleReplyDialog`;
  "Don't ask again in this thread" is `DefaultsKey.circleReplyAck(entryId:userId:)`.
- **Thread**: `SharedEntryBanner` for a reader, `CircleReadersButton` (a tap opens a popover) in the focal
  footer for author and readers. In someone else's shared thread: no Voice Mode or auto-generate
  switch. Auto-generate is off in every circle thread, for the author too (Peter, 2026-11-12; main's
  `isSharedThread`, privacy-based); the circles audience test is `ThreadModel.isCircleThread`.
- **AI replies in a shared thread** (2026-11-11; "Ask my AI" and `circle_ask` are gone): every member has
  the normal LLM Response control under their own nodes of the thread (`ThreadModel.showCraftBar`; a
  reader without Craft mode too, then without the model picker; the author as well, since auto-generate
  is off there). Since 2026-11-12 evening it follows the public rule (Peter: "public rule"): none under
  someone else's node, where the note says to write a reply first (`CirclesWording.foreignSharedNoteOthers`).
  The request is the normal `POST /nodes/<id>/llm {model, source_mode}`. Since 2026-11-12
  every AI reply is created private (Peter): "AI reply: Shared with this thread / Only me" is gone, the
  reply carries "Only you see this reply" (`SharedThread.showsPrivateReplyNote`, by
  `human_owner_username` in the tree too), and its requester shares it with the thread through Edit.
  The `CircleReplyDialog` AI variant ("Only you will see it. Your AI reads your ...") comes only when the
  server sends a key: a prompt someone else wrote, edited or from scratch, reads the requester's data or
  turns tools on; Loore's current default prompt unedited sends none (Peter, 2026-11-12, decided on the
  server). For an older version of Loore's default the server marks the key (`ai_reads_older_default`,
  `NodeAudience.aiReadsOlderDefault`) and the dialog says so ("This thread uses an older version of
  Loore's own prompt. Only you will see the reply. Your AI reads your ... for it.",
  `CirclesWording.aiReplyOlderDefaultDialogBody`) (`confirmAIReply`; `DefaultsKey.circleAiReplyAck`).
  Off states: `CirclesWording.aiReplyOffReason`. An AI reply shows
  `llm_label` in place of the model id (`NodeFooterText.author`) and belongs to
  `human_owner_username` (`ThreadModel.ownedByMe`); its edit form offers Only me and Circles
  (`NodeFormModel.hidePublic`).
- **Sharing the discussion above an entry**: `GET /nodes/<id>/audience` `thread_path {count, shared}`
  (edit) or a new entry under the user's own node offers "Share also the discussion leading up to this
  node?" in the picker (`CircleAudienceState.offerSharePath`); `share_path` goes with `circle_ids` /
  `circle_usernames` (true when on; false only when it was shared and is turned off).
- **A shared prompt, for a reader**: placeholders are filled from the `context_artifacts` the server
  sends (the reader's own); a missing one shows as its own text, e.g. `{user_memory}`
  (`InlineArtifactSection.missingText`); no version line without `version_number`.
- **Names** are printed with "@" (`CirclesWording.at`, `joinNames`).
- **Adding a person**: the emphasized "Add @name" is for new entries only; "Also show earlier entries"
  sends `include_existing: true` and is offered when the circle has shared entries.
- **Screens** `Features/Circles/`: `CirclesView` ("Your circles", route `.circles`, `/circles`) and
  `SharedWithYouView` (`.sharedWithYou`, `/shared`); linked from Account ("Circles" row), More ("Shared
  with you") and each other. **Updates**: `CircleShareItemView` ("Read it" / "Don't show <name>'s entries").
- **The agreement before an AI reply**: `audience.ai_reads` names what the thread's prompts fill from
  the requester's own data, `ai_reads_key` identifies the shared prompts as they are. The request
  sends `ai_reads_ack: private:<key>` (only a key the user was shown; a bare key stored by an earlier
  build counts too); "Don't ask again in this thread" stores it (`DefaultsKey.circleAiReplyAck`), so it
  stops applying when a prompt changes. On 409 `circle_ai_reads_changed` the dialog opens again with
  the response's list and Generate retries with the new key. Without a key, no dialog.
- **A quote the circle cannot read** (2026-11-12): the check before sharing sends the text with
  `/circles/audience-preview`; 409 `quotes_not_shared` opens `QuotesNotPublicDialog` titled "Not
  shared yet" (`QuotesNotPublic.shared`) and saves nothing.
- **The discussion above an entry**: `thread_path` from `GET /nodes/<id>/audience`, the toggle "Share
  also the discussion leading up to this node?" (off by default), `share_path` in the requests.
- **A shared prompt** is shown to a reader with the `context_artifacts` the server sends (the reader's
  own); a placeholder without one shows as its own text.
- The footer of a labelled AI reply ("GPT-6 Luna via @ben") puts the label on its own line: in one row
  with the date and the icons it was cut to "GPT-6 Luna…" (found in the simulator run).
- **A reply under one's own Only-me node in someone else's shared thread** (2026-11-11, third review):
  `NodeDetail.replyOnlyPrivate` (`reply_only_private`, sent by `GET /nodes/<id>` for such a node);
  `NodeFormModel.onlyMe` then sends `private`, offers no discussion share, and `PrivacySelectorView(onlyMe:)`
  shows "Only you. You are replying under a node only you can read, in a thread someone else shared."
  instead of the three choices (the server refuses Everyone and another audience there).
- A shared prompt for a reader also carries the reader's own `recent` summary and `recent_raw` window
  (server side; the views already show both).
- **Second review of the fixes (2026-11-11)**: `NodeDetail.threadAIReads` (`thread_ai_reads`: entry,
  what an AI reply reads, its key) on the user's own Only-me node in a shared thread. `ThreadModel`
  (`threadReads`, `aiReplyReads`) then asks in the dialog's private variant and sends `private:<key>`;
  `requestConfirmedLLM` repeats a refused request once at most (`retried`), then the error toast shows.
  An AI reply in one's Only-me branch (a note under one's private AI reply) works the same way.
  `CircleAudienceState.refusalBeforeSaving` stops a save whose readers differ from the ones the
  sentence named (`readersChangedMessage`) and updates the sentence; `entryId` (set by the edit form)
  goes to `audience-preview` as `node_id`, so an edited entry's sentence leaves out a person added to
  its circle since with "Only new entries". `ThreadModel.artifactsForOwner` keeps main's
  "[… not available]" for placeholders of someone else's prompt outside shared threads.
- `-LooreResetState YES` also forgets the per-thread Circles choices (keys starting `loore_circle_`).
- Tests: `CirclesTests.swift` (48: decoding from hand-written fixtures, wording, routes, the form's
  submit paths, the thread's rules, the agreement key, the Only-me reply form, the agreement under one's
  own Only-me node, one retry, the placeholders outside shared threads). `CirclesUITests` (13 methods) walks the screens
  against a scratch backend (native Flask on sqlite on its own port, fake users, the model call
  stubbed): the add-person dialog, rename, new circle, the picker's readers sentence and Share button,
  the discussion toggle in the edit form, the readers popover, the reply dialog, the AI dialog with
  and without the artifacts sentence, a generated reply with its label, "Only me", a shared prompt
  with the reader's own profile and bare placeholders, the Updates note, the reply form under one's own
  Only-me AI reply, an AI reply under one's own Only-me AI reply and in one's Only-me branch, the edit
  sentence without a person added with "Only new entries", a share stopped for a name not yet looked
  up. Inputs: `TEST_RUNNER_LOORE_E2E_DIR`
  (folder with `cookies.json` and `ids.json`, which also needs `bens_private_ai`,
  `bens_agentic_private_ai` and `bens_private_note`; a fourth user `dana` in "Close friends" added with
  "Only new entries" after the entry was shared), `TEST_RUNNER_LOORE_BACKEND_URL`,
  `TEST_RUNNER_LOORE_FRONTEND_URL`, `TEST_RUNNER_LOORE_SCREENSHOT_DIR`. Run 2026-11-11 on the
  "Loore Circles iPhone 17" simulator: 8 of 8 pass; after the third review 9 of 9 (a fresh scratch
  backend on its own port, three fake users, the model call stubbed).
- Not checked: a phone; light theme; Dynamic Type at accessibility sizes on the Circles screens.
- **Leaving (Peter, 2026-11-23)**: `SharedEntryBanner(onLeave:)` shows a quiet "Leave" under the
  reader's banner (`thread.leave`). `ThreadModel.beginLeave` asks `POST /circles/leave/preview`
  (`{"entry_id"}`) for `CircleLeavePlan` (author, `closes`, `circles`), the dialog
  (`CirclesWording.leaveThreadBody`, `leaveNote`) says what closes, and `confirmLeave` posts
  `/circles/leave`, then goes back to Shared with you (pops when the thread was opened from it). In
  "People you have hidden", a person in `hidden_leavable` gets "Leave" (`shared.leave.<name>`,
  `SharedWithYouModel.leave`, `{"username"}` in the body). `CircleConfirmDialog` takes an optional
  small-print `note`.
- **The recording line (Peter, 2026-11-23: "keep & say so")**: the picker shows
  `CirclesWording.recordingNote` ("They can also play its original recording, even after you edit
  the text.") when the edited entry has `has_recording` (`GET /nodes/<id>/audience`) or a new entry
  holds a recording or an audio upload (`CircleAudienceState.showsRecordingNote`).
- **"Loore reads only this thread" (2026-12-23)**: a second tick in the picker (`circles.threadOnly`,
  `CircleAudienceState.readsOnlyThread`), seeded from `audience.reads_only_thread` when editing. Sent as
  `circle_reads_only_thread` with the other audience fields, only while it is on or was saved on; the tick
  alone asks nothing about the readers or the replies. The reader's banner and the readers list end with "Loore reads
  only this thread.".
- **What an AI reply was written with (2026-12-23)**: editing an AI reply, "Who can read this" shows the
  server's sentence (`written_with` of `GET /nodes/<id>/audience`, `NodeFormModel.writtenWith`) while Circles
  or Everyone is chosen. A statement, nothing to confirm.
- **A thread Loore opened for two people (2026-12-23)**: `audience` with `author: null`, `by_loore`, `other`.
  `author` and a person's `username` decode as "" then. Banner `CirclesWording.threadOfTwoText`, no author in
  the readers list, the leave dialog from `CircleLeavePlan` (`byLoore`, `other`, `last`); in Shared with you
  the entry stands under the other person ("Loore" once that account is gone) with "Opened by Loore, <date>",
  and "Stop showing …" only beside an entry of the person's own. The entry's footer says "Loore" and links to
  nobody's page (`NodeFooterText.linksToAuthor`).
- **The line on Home (2026-12-23)**: "@matis wrote to you." and "Open" above the greeting
  (`HomeThreadLine`, `home.threadLine.text` / `.open`) when the other person wrote in a thread Loore opened,
  until that thread was opened. `GET /circles/line-on-home`, asked while `circles_enabled` when Home comes on
  the screen and when the app comes back; an error changes nothing. The server marks the thread as opened when
  the node is fetched. The banner has the switch (`ThreadTellsSwitch`, `thread.tells`) while both read the
  thread: `audience.tells`, `PUT /circles/threads/<id>/tells`. Tests: `HomeThreadLineTests`, `CirclesTests`.

## Long threads: a notice, then no AI reply (#648, Peter 2026-11-12)

Peter: "a notice at 90% of the hard limit, and a hard limit"; "Users shouldn't be shown price in this case".
The server measures the next reply's prompt (`backend/utils/thread_size.py`); the app shows the result. No
price, token counts or percentages anywhere; the copy is the web's (`Core/Models/ThreadLength.swift`).

- Models: `NodeDetail.threadLength` (`thread_length`: notice / limit, owner only), `LLMStatus.errorCode`,
  `StreamingSessionStatus.warningCode`, `llm_error_code` on `TextmodeStartResponse` / `SaveAsNodeResponse`
  (and `NodeFormResult.llmErrorCode`), `VoiceAvailability.threadLength`, `APIError.isThreadTooLong` (409
  `thread_too_long`).
- Thread: above the reply form, `ThreadLengthNotice`: at "notice" the calm line with a "Start a new thread"
  link; at "limit" the server's text (fallback `ThreadLength.limitText`) with a "Start a new thread" button
  (the Write screen). At the limit LLM Response and Glean are not offered and no automatic reply is asked
  for; writing still works. A 409 on LLM Response switches the form to the limit (no toast); an entry whose
  automatic reply or Text-mode reply came back `thread_too_long` opens quietly (its page shows the limit); a
  reply refused by the server (llm-status `error_code`) goes back to its entry without the failure toast.
- Voice: `VoiceAIBlock` has a reason (`.aiUsage`, `.threadTooLong`): "This thread is too long", the server's
  text, "Start a new thread" (a fresh Voice conversation) and "Back to the thread". It comes from
  availability, a refused `streaming/init`, a recording whose reply was skipped (`warning_code`, also
  toasted as before), a reply the server refused (`error_code`) and the legacy turn's 409. Those refusals
  (not the screen merely opening on a blocked thread) say "This thread is too long for another reply. Start
  a new thread to keep talking." on the device (`SentenceSpeaker`, `AVSpeechSynthesizer`, an English voice;
  no request) instead of the error sound, then the session ends; the lock screen's Record says it again.
  Other refusals (the monthly limit, AI usage) are unchanged: a toast, no sound. A notice line sits above the
  record / Continue button while the screen's availability, or the last reply's llm-status, says "notice".
- Tests: `ThreadLengthTests.swift` (`ThreadLengthDecodingTests`, `ThreadLengthModelTests`,
  `ThreadLengthFormTests`) and six in `VoiceTurnTests`. Unit tests only; not walked in the simulator, and the
  spoken sentence not heard on a phone.
- Review fixes (PR #650): only the latest sentence ends the session (a second refusal's sentence is not cut
  off by the first one's end); a new recording stops the sentence before the session turns to recording;
  the lock screen's Record waits until the sentence has been said (`announceBlock` / `untilSpoken` are
  awaited), and a press while the reply plays at the limit stops it first; a completed reply's llm-status
  `thread_length` sets the Voice notice line or, at the limit, the block (shown under the reply in place of
  Continue, not said), and the thread page's notice or limit on the turn it is reached. Nine more tests.
  At the limit the form and Voice show the server's reason (`thread_length_message`: the thread is long, or
  an entry or what it quotes is too large) after a refused request's own words; two more tests.

## Every refusal of a Voice turn said aloud (#651, Peter 2026-11-12)

Peter agreed that the refusals other than the thread's length be spoken too; his rule for the approval
announcement ("TTSed as a separate chunk ... when it's not pending, it's not voiced out anymore") sets how.

- `Audio/Voice/SpokenRefusal.swift`: one sentence per refusal code (`monthly_spend_limit_reached`,
  `ai_usage_none`, `approval_pending`, `thread_too_long`), the server's words (`backend/utils/
  voice_refusals.py`). `RefusalVoice` asks for the clip (`GET /api/voice/refusal/<code>.mp3`, at most
  `SpokenRefusal.clipWait` = 4 s, kept for the app run), plays it on its own (`ClipSpeaker`, an
  `AVAudioPlayer` on a private queue, never the reply queue), and falls back to `SentenceSpeaker` when
  there is no clip. `AudioCenter.speak(_:)` holds a background task while it fetches, so a locked phone
  is not suspended before the sentence.
- `VoiceTurnController`: a refused start (402, 403 `ai_usage_none`, 409 `approval_pending`, 409
  `thread_too_long`), a recording saved without a reply (`warning_code`; a waiting change also lists the
  changes and opens the dialog) and the legacy request's refusals are said, without the error sound or
  the red dot. `announceUsageLimit()` (Voice screen Record and Continue, lock screen Record while capped)
  stops a playing reply first, as `announceBlock()` does; `announceApprovalWaiting()` (a stale lock-screen
  card) speaks only when nothing plays. `VoiceAudio.speak` takes a `SpokenRefusal`.
- Tests: `VoiceRefusalSpeechTests.swift` (`VoiceRefusalSpeechTurnTests`, `RefusalVoiceTests`,
  `VoiceRefusalSpeechAppTests`); the lock-screen test of the waiting change now expects its sentence. Unit
  tests only: no clip heard on a phone, and the lock screen not tried on a device.
- Review fix (PR #675): a finished reply being replayed leaves the turn `.done`, so `announce` (the usage
  limit, and the length said from the lock screen) now stops a queue that plays whatever the state; the
  reply stays loaded. Three tests.

## A Voice turn whose access ends while it is recorded (#438, Peter 2026-11-13)

Peter: "Voice mode shouldn't start with a subscription expired. I was talking about the edge case when
subscription expires during user's voice recording." A turn refused at its start stays as it was (the
banner, nothing said). A turn that started with access and loses it before its reply is kept and
transcribed by the server, which skips only the reply.

- `SpokenRefusal`: four more codes, one per reason (`subscription_required_ended`, `_past_due`,
  `_free_month`, `_none`), whose sentence is the server's on-screen text ("Your subscription has ended, so
  Loore doesn't reply. Your recording is saved."): it names the state, never where or how to pay.
  `isAccessEnded`, and `init?(keptRecordingMessage:)` for a 402 whose message is one of them.
- `VoiceTurnController`: the recording's `warning_code` is said as the other refusals are; the legacy
  request's 402 for a kept turn marks the entry saved and says its sentence (any other 402
  `subscription_required` there ends the turn quietly instead of with the error sound); a queued reply the
  server refused for the same reason (`error_code`) is said instead of the error sound.
- Tests: four more in `VoiceRefusalSpeechTurnTests`, and the sentences test. Unit tests only: nothing
  heard on a phone.
- An account that stops being let in during a recording (a trial whose first payment fails): the server
  still takes that recording's chunks, finalize and status (`finishes_recording_in_progress`).
  `AudioCenter.recordingInProgress` (a Voice turn recording, stopping or transcribing; a dictation
  recording or finalizing, through `DictationController.state`; a chunked upload between its init and its
  finalize, `beginUpload`/`endUpload` in `NodeFormModel.uploadInChunks`) keeps `RootView` on the app
  until it is done (`RootView.showsNoSubscription`); then NoSubscriptionView shows.
- NoSubscriptionView: "Download your data" (Peter, 2026-11-13: "yes, Ben should be able to export"), the
  More menu's export, now `DataExport.download`, then the share sheet.
- Tests: `SubscriptionTests.testARecordingInProgressKeepsItsScreenUntilItIsDone`; the nothing-to-buy test
  covers the new label. Not tried on a device.
- Review of #682: a Voice pause longer than 45 s sends nothing (no chunk, no transcription stream), so the
  server's liveness check refused the chunks after it for an account no longer let in, and Stop then
  finalized nothing. The server no longer asks for liveness there; `VoiceTurnTests.
  testALongPauseThenStopFinalizesTheWholeRecording` pins that the app finalizes the whole recording after
  a pause.

## Glean's sources (NEWS_GLEAN_V1, experimental; the iPhone side of #817, 2026-12-03, A.146)

On the web (#817) Glean reads one of three sources inside the experiment (server switch `NEWS_GLEAN_V1`,
admins only): People (the Community Archive's tweets, Glean as before), News (the last day of news articles)
and World risks (the Sentinel monitor's digest). The app does the same. Everything keys off the user's
`glean_sources` / `glean_source` / `glean_source_choices`, which the server sends only inside the experiment:
without them the app is as before (People on `/api/read/from-node/<id>`, plain "Glean", no row, no list, no
Account section). One change is for every Glean user, as on the web since #817: the bookmark on every pick card,
tweet picks included. No server change.

- Models: `Core/Models/GleanSources.swift` (`GleanSourceRow`, `GleanSourceChoice`, `GleanSourcesAnswer` for
  `GET /api/read/sources`, `LooreRead` for `loore_read`, `PickSaveAnswer`; `GleanSources` holds the names, the
  one-line "about" texts, the web's `GLEAN_TITLES` and Voice hints, the routes, the prompt keys' sources and the
  News / World risks refusal codes). `CurrentUser` decodes the three fields; `UserCapabilities` derives
  `gleanSources` (a key the app has no route for is left out), `gleanSource` (the user's while it is offered,
  else the first), `gleanEnabled` (at least one enabled source; without the fields `glean_enabled` as before),
  `choosesGleanSource` (two or more). `NodeDetail`: `glean_source`, `news_window`,
  `world_risks_window` (`NewsWindow`); `QuotedExternal`: `saved`, `loore_read`; `ExternalItem`: `loore_read`.
- Choosing: `AppState.setGleanSource` changes `user.glean_source` at once (every screen follows) and saves it
  (`PUT /api/dashboard/user {glean_source}`); an answer that comes back after a later choice is dropped.
  `AppState.gleanWaiting` keeps the last `/read/sources` answer ("635 articles, last day") for every Glean
  control; `refreshGleanWaiting()` asks again (one request at a time, a failure keeps the last answer) when a
  thread page with a choice opens and when the list opens. No list waits for it.
- Home: with two or more sources the Glean card has `HomeSourceRow` under Voice / Text: small words (11.8 pt,
  muted, the chosen one in the accent), stacked when they do not fit. A tap only chooses; the card still opens
  Voice or Text. The card gives most of its bottom padding to the row (30.4 → 8 pt): 13 pt taller (197 → 210 pt).
- Thread: Glean in the action row is `GleanSourceCell`: "Glean" with one source; "Glean: News" and a small
  arrow with two or more, the arrow opening `GleanSourceList` (the model picker's list look: name, the waiting
  line, a check). Its source (`ThreadModel.groupSource`): one picked on this page, else the reply's
  (`glean_source`) or the entry's (by its prompt key) so "Glean again" repeats it, else the user's. Each source
  posts to its route (`GleanSources.path`). The ⋯ menu's "Glean for this reflection" gleans the user's source;
  with two or more it is a submenu, one entry per source with its waiting line and a check on the user's, and
  an entry gleans that source and makes it the user's choice (`BubbleAction.children`, `subtitle`, `checked`).
  A `read_news` / `read_world_risks` prompt is a Glean entry only while its source is one of the user's.
- Replies: `NewsWindowLine` and `WorldRisksWindowLine` ("via Sentinel" linked to its site) under the head;
  the head's line names the picks by their source ("2 articles from today, …", "1 item from today, …").
  Article pick cards (`recommendation_kind` "news" / "risk"; sources `news_pick` / `world_risk_pick`): the title,
  the outlet (`author_name`, else the site), the date, `LooreReadLine` ("What Loore read · 4,812 characters",
  "… the outlet's description only: <why>.", "Summary by Sentinel · via Sentinel"), the text, "Open original ↗",
  "Discussion ↗" where Sentinel has one, the read toggle, `PickSaveBookmark`, and `PickVerdictView` naming "The
  article" / "The item". The bookmark (`POST` / `DELETE /api/external/items/<id>/save`, owner only) is on every
  gleaning's pick, tweet picks included, for every Glean user, as on the web (Peter asked for the bookmark on
  pick cards; #817 put it outside the switch). The reference page shows `LooreReadLine` and "Discussion ↗", and names an unsaved pick "Article from
  <site>" / "Item of Sentinel's digest". Prompt tags: "Glean: News", "Glean: World risks".
- Account: "What Glean reads" (inside the experiment, while Glean is on): a pill switch per source
  (`LoorePillToggleStyle`) with its one-line "about", the server's note under one Loore cannot offer (dimmed,
  inert), and the last available source on locked, with "At least one source stays on while Glean is on. To stop
  gleaning, turn Glean off in Settings on the Loore website." A refused save shows the server's words.
- Voice: `VoiceBackend.startGlean(nodeId:source:)` posts to the chosen source's route
  (`VoiceTurnController.gleanSource`, from `AudioCenter`); the button reads "Glean: News" with two or more
  sources, and its hint names what it finds. A News / World risks refusal (`news_glean_empty`, `news_glean_done`,
  `world_risks_empty`, `world_risks_done`) shows the server's words ("Nothing new to glean there yet." without
  them) and the Voice screen stays, as the web's Voice page does; it is not said aloud (the web says nothing).
  The lock screen's Glean button keeps the label "Glean" and gleans the chosen source; a News / World risks
  refusal there (the app in the background) also comes as a notification, "Nothing new to glean" with the
  server's sentence (`LocalNotice.gleanNothingNew`), since a toast is not seen on a locked phone.
- Deviations: the thread page has no Glean group at its top (the web's), so the ⋯ menu entry is where a
  Reflect thread chooses the source; the "about" lines (the web's tooltips on the home card) are under the
  Account switches and in VoiceOver hints; the head's "N articles" / "N items" (the web still says tweets).
- Test identifiers: `home.glean.sources`, `home.glean.source.<key>`, `thread.gleanSource`,
  `thread.gleanSource.<key>`, `thread.newsWindow`, `thread.worldRisksWindow`, `pick.looreRead`, `pick.save`,
  `quote.openDiscussion`, `reference.openDiscussion`, `account.gleanSource.<key>`.
- Tests: `GleanSourcesTests.swift` (`GleanSourcesModelTests`, `GleanSourcesReplyTests`, `GleanArticleCardTests`,
  `GleanSourcesThreadTests`, `GleanSourcesAccountTests`), `GleanSourcesRenderingTests.swift` (the card at most
  16 pt taller; the pieces drawn in light and dark), five in `VoiceTurnTests`. Seen in simulator renders of the
  card, the list, the window lines, both article cards, a news gleaning's thread page and Account (stubbed
  answers); not run against a backend with the switch on, and not on a phone.
- Review of #823: the lock-screen refusal's notification (above); the checked row of the list beside Glean
  saves nothing (`ThreadModel.gleanSourceListChose`; under an older People gleaning, tapping People no longer
  makes People the user's source); an Account save sends every ticked source the server listed, those the app
  does not know included, and the last-source lock counts them (`AccountModel.isLastGleanSource`); the bookmark
  on tweet picks for every Glean user. Four more tests.

## Glean's own switch in Account (Peter, 2026-12-04, A.147)

Peter: "add the switch to iPhone pls". Until now the app had no Glean on/off switch, so the line under the last
source in "What Glean reads" sent the user to the website. The app now has the web Account page's Glean row. No
server change.

- Who sees it: the web's rule, accounts inside Glean's rollout (`glean_available`, `AccountModel.showsGlean`). Its
  value is `glean_enabled` (`gleanOn`): the user's choice, else the server's default from their X data.
- Account: `AccountView.gleanRow`, after Default privacy as on the web: the pill switch of the source switches
  (`LoorePillToggleStyle`), the label "Glean" beside it (the web has a label above an Off/On select), and the web's
  helper text unchanged. "What Glean reads" sits under it and shows only while Glean is on. The last-source line is
  the web's: "At least one source stays on while Glean is on. To stop gleaning, turn Glean off."
- Saving: `saveGlean(on:)` sends `PUT /api/dashboard/user {glean_enabled}` and the answer replaces the user, as for
  the source switches: the switch is disabled while it saves and shows the saved value; a refusal shows the
  server's words ("Couldn't save your choice. Please try again." without them) under it. The web's save is silent;
  the app does as its source switches do. While the Glean switch or a source switch saves, the others wait
  (`gleanSaving`), so an earlier answer arriving last cannot undo a later change.
- Every Glean control follows at once, without a restart. The home cards, the thread's Glean (and its model picker
  and source list) and "Glean for this reflection" already read `app.capabilities`. New:
  - Voice: a conversation started from the Glean card kept its Glean button whatever the switch said.
    `VoiceTurnController.userGleans` (set by `AudioCenter` from the user) now gates `showsGleanButton`, so the Voice
    screen's button and the lock screen's go when Glean is turned off and come back when it is turned on; a glean
    already running keeps its "Gleaning" until the gleaning is in. A new thread recorded with Glean off is not sent
    as a Glean thread (`entry`), as the server would not mark it either.
  - Lock screen: it is not a view, so `AppState.replaceUser` / `didLoad` call `AudioCenter.gleanSettingChanged()`
    when `capabilities.gleanEnabled` changes, which refreshes a Glean conversation's Live Activity.
  - Text mode opened from the Glean card reads Glean when the entry is sent (`TextModeView.submit`), not when the
    screen opened.
- Test identifier: `account.glean`.
- Tests: `GleanSwitchTests.swift` (`GleanSwitchAccountTests`: who sees it, the save and every control following it
  on screens already open, a refused save, the switches waiting for each other, the lines, Text mode;
  `GleanSwitchRenderingTests`: the Account screen drawn with Glean on and off, light and dark), four in
  `VoiceTurnTests`. Seen in simulator renders of the Account screen (stubbed user); not run against a backend and not
  on a phone.

## One on/off control: the pill switch everywhere (Peter, 2026-12-04, A.149)

Peter: "you added the glean on/off switch to iphone, it uses the toggle design. Now the UI is inconsistent, could you
change the old on/off switches also to this toggle? Both iPhone and web". This is the iPhone half. No server change.

- Changed (Account): External references, Public sharing and Craft mode were `SelectField`s with Off / On ("On
  (experimental)" for the first two). They are now pill switches like Glean's: `AccountView.SettingSwitch`, one view for
  Glean and the three (`LoorePillToggleStyle`; the name in the row-label style on the left, the switch on the right, the
  name wraps at large text sizes and the switch keeps its size; VoiceOver reads the name and On / Off).
- Kept for each: the field and request (`PUT /api/dashboard/user {external_content_enabled | public_sharing_enabled |
  craft_mode}`, `AccountModel.saveSwitch`), who sees it (`external_content_available`, `share_v1_available`, everyone;
  `AccountModel.shows`), disabled while saving, no confirmation (none of the selects asked; the More menu's craft
  dialog stays in More), the web's helper texts unchanged ("Experimental." stays in the helpers of the first two; the
  web words it there too, so "On (experimental)" has no other place). Craft mode shows `capabilities.craftMode`, as the
  More menu does, and the device mirror follows the server's answer as before.
- New, as the Glean switch does: a refused save shows a line under its switch (the server's words, else "Couldn't save
  your choice. Please try again."; `AccountModel.switchErrors`) and the switch shows the saved value. The selects failed
  silently, as the web's still do.
- Glean and its sources (Peter, after seeing the web's version: "great"): while "What Glean reads" shows (Glean on,
  inside the sources experiment), the Glean row, its failed-save line, its helper, a hairline with the caption "What
  Glean reads" at its left end, the source rows with their notes and last-source line, and the sources' failed-save line
  stand in one panel with the input boxes' look (`bgInput`, 1 pt `border`, `LooreRadius.control`, 14 × 12 pt inside;
  `AccountForm.gleanPanel`). Otherwise Glean is a plain row like the other switches. Every switch outside the panel
  keeps the panel's 14 pt inset on its right (`AccountLayout.panelInset`, the select fields' inner padding), so all the
  switches stand in one column, under the selects' chevrons.
- Already the pill switch, left as they are: the More menu's Light mode and Craft mode, the thread's Auto-generate, the
  writing form's Agentic Reply and Auto-generate (`LabeledPillToggle`).
- Left as they are, not on/off settings: the Voice section's "Sound while Loore thinks" (Soft / Very soft / Off),
  Default privacy (Private / Public: two values, not on and off), Default AI usage, the home card's Voice / Text,
  Search's Semantic / Keyword and Dates chips, "Show stored text", "Mark as read". "Start from your tweets" stays a
  select: it has a third state, "Not answered yet", which a switch would show as No (the web keeps the select too). The
  check boxes "Don't show this again" (public-reply dialog) and "Include replies" (Twitter import dialog) stay: each is
  an option of its dialog, applied when its button is pressed, not a setting that saves on change.
- `AccountView(anchor:model:)`: a test can draw a given model (the refused saves). `AccountRow` lost `labelView`, which
  only the craft select used.
- Test identifiers: `account.externalReferences`, `account.publicSharing`, `account.craftMode`, `account.gleanSources`
  (the caption).
- Tests: `AccountSwitchesTests.swift` (`AccountSwitchesTests`: who sees each switch, the value shown, the field and
  request, nothing sent for no change or while saving, craft mode everywhere at once, a refused save's line and the
  saved value, the panel's condition, the words; `AccountSwitchesRenderingTests`: the Account screen light and dark
  with the panel, without it (Glean off; Glean on outside the experiment), with a refused Glean, source and External
  references save, and at accessibility size 3). Seen in those renders; not run against a backend and not on a phone.

## Ticks and the row "+" in an artifact (Peter, 2026-12-09, A.164)

Peter: "Checklists on artifacts don't inherit the functionality of easy adding new items from node checklist on
iPhone." The app's artifacts page drew an artifact's checklist without the tick and without the row "+" (A.137 noted
"the iPhone artifacts page has no ticking"); an entry in the thread has both, and so does the web artifacts page (A.39),
at desktop and phone width. No server change; on `fix/tick-one-of-equal-lines` (A.160), whose line naming it uses.

- The page gives its `MarkdownView` the `ChecklistActions` the thread gives an entry
  (`ArtifactsPage.checklist(for:store:api:notify:)`), so `TaskItemView` draws the same round tick and "+" (VoiceOver
  "Add an item below"; the input "New item…"; Return adds below the row and its sub-items; an empty input closes when it
  loses focus). Only for an artifact with a version (the web's `active.created_at`): an empty one shows its "Write …"
  form. Intentions' structured view stays read-only, as on the web.
- Saving (`ArtifactsStore.toggleCheckbox` / `insertTask`, the thread's `ContentEditQueue`, one per kind): the change is
  shown at once and sent as `PATCH /api/artifacts/<kind> {content, base_content}`, one request per tap or Return (none
  while typing), one after the other. The server edits the user's own unpinned latest version in place, or starts a
  new user version when the AI (or a revert) wrote the latest one or a session pinned it, as for a web tick. The
  answer's row (`ArtifactSaveResponse`: id, `generated_by`, `created_at`) replaces the listed one, the text stays the one
  on the page; the version chip is fetched again when the row id changes, and the meta line says "edited manually".
- Refusals: an artifact changed elsewhere (409 `content_changed`) undoes every waiting tap and toasts "There's a newer
  version of this artifact, so your change wasn't saved. Leave this artifact and open it again before continuing."
  (`ArtifactsStore.newerArtifactMessage`; the web says to reload, the app's page fetches the list when it opens). Any
  other failure undoes that tap: "Couldn't save change — reverted (…)" / "Couldn't add task — reverted (…)", 8 s, as in
  the thread.
- A later visit shows the cached list at once while `ArtifactsStore.refresh` fetches it again (the server decrypts every
  artifact, so it takes a moment). A tap made before that list arrives is saved, but the list may have been read before
  the save: `refresh` keeps the text and version row of a kind ticked or added to after the list was requested
  (`localEdits`, a count per kind like `deletes`) or with a save still out (`ContentEditQueue.isSaving`); title,
  description and the rest come from the list. Before, the list put the older text back and the next tap got a 409 and
  the "newer version" toast (review of #858). The controls are not held back while the list loads.
- Tests: `ArtifactChecklistTests.swift` — `ArtifactChecklistTests` (which artifacts get the actions; "+" adds below the
  row, trimmed, one save over the shown text; "+" under the second of two "Review" rows; a tick on the second "Done.";
  an add on the AI's version takes the new row and keeps the text; an add and a tick in quick succession; a refusal; a
  404), `ArtifactChecklistPageTests` (the artifact page and an entry with the same checklist drawn, images with
  `TEST_RUNNER_LOORE_SNAPSHOT_DIR`; an add that starts a new version fetches the version count again),
  `ArtifactChecklistRefreshTests` (the list answer delayed 0.5 s: a tick, then an add, made before it arrives stays on
  the page and the next one is saved without a 409; a later refresh with no tap shows the server's text),
  `EntryChecklistAddTests` (an entry's "+" under the second of two equal rows still
  adds below it). Seen in those renders (each row ends in the same "+" on both); not run against a backend and not on a
  phone.

## Loore in the share sheet (Peter, 2026-12-10, A.171)

Peter wants it for the Beta. The web has no counterpart: Android's installed web app fills the References field
from its share target (A.162); the Chrome clipper is the desktop's. A new target, `LooreShare`
(`ios/share-extension.yml`, included by `project.yml`), and server routes for its sign-in.

- Share → Loore in Safari and in any app that shares a link (or text with a link in it). A sheet in Loore's colours
  says "Saving to Loore…" with the site, then "Saved to References" (or "Already in your References") and closes by
  itself after 1.4 s; Done closes it at once. A failure is "Not saved" with one sentence; signed out (no token, or
  Loore refused it) and no subscription also offer **Open Loore**. Text without a link: "There is no web link in
  what you shared." The system presents a share extension as a sheet of its own; the view fills it (a smaller card
  inside it sat on the system's grey: tried and dropped).
- A link goes to Save a link (`/api/external/save-link`). From Safari, `LoorePage.js` (the Chrome clipper's reader
  from `extension/`, written into the extension at build time, and `LooreShare/SafariPage.js`) reads the page as the
  person sees it, and it goes to `/api/external/clip` as the clipper sends it; no text, a 400, 413 or 5xx: its link
  through Save a link. The page is saved under the tab's own address (Safari hands over the reader's results alone,
  with no URL attachment: checked in the simulator; the script reads the address from `location`, which a page cannot
  replace); the reader's own address counts only on the same site, a tweet author's lock only on X (a page may
  replace the built-ins the reader uses).
- Sign-in (`ShareSignIn`, `ShareCommon/ShareCredential.swift`): while signed in and approved (not blocked, let in),
  the app asks `POST /api/external/share-token` after a sign-in, at launch and on returning to the foreground, when
  it holds no token for this account and server or the one it holds ends within a day, and keeps it with the
  server, the account and its end in the Keychain group `<team>.org.loore.app.share`. Logout ends it on the server
  first (`DELETE`, waiting for a request still under way), then forgets it; a refused sign-in, a deletion and no
  sign-in at launch forget it. A sign-out while Loore answers keeps nothing (a generation counter, and the app must
  still be signed in as the same account on the same server). The extension removes a token Loore refuses.
- Deviation from the request: no App Group. The Keychain group is enough to share the token (and the server it
  belongs to), and needs nothing registered at Apple; an App Group would.
- Checked in the iPhone 17 simulator (iOS 26.3) against a stand-in backend on 127.0.0.1: the app asked for the token
  with its session cookie and kept it in the shared group (the cookie vault stayed in the app's own group); Safari →
  "…" → Share showed Loore in the row of apps; the sheet in light and dark; the extension sent the page's Markdown,
  title and author to `/clip` with the token and no cookie, under the tab's address; a refused token gave the
  signed-out sentence, was removed, and **Open Loore** brought the app forward on its sign-in screen. Not on a phone
  and not against the real backend (its routes are covered by `test_share_sheet_token.py`).
- Tests: `ShareExtensionTests.swift` (the share sheet's items, the request, each sentence, the credential, one share
  end to end, the app's side: asking, keeping, renewing, ending, forgetting, a sign-out or another account while
  Loore answers) and `ShareSafariPageTests.swift` (Safari's page, its fallbacks, a page that lies about its address,
  `SafariPage.js` in JavaScriptCore on a page that replaced the built-ins first).

## Your own tweets from the Community Archive (Peter, 2026-12-11, A.184)

The web's feature, mirrored ("we want the phone apps to mirror the web apps").

- Import: above the four file importers, the card "Your tweets from the Community Archive" (`OwnTweetsCard.swift`) when
  `user.own_tweets_handle` is set (new `CurrentUser.ownTweetsHandle`), on the Import screen only (not the Welcome sheet,
  as the web shows it only inline). Its two paragraphs and the button are the web's words (`OwnTweetsText`); the
  References link opens References at "Add from other sources".
- **Fetch my tweets** (`ImportModel.fetchOwnTweets`): `POST /api/import/community-archive/analyze` with no body, then
  `GET /api/import/status/<task>` every 1.5 s ("Reading your tweets… N" on the button); the result opens the X
  archive's confirm dialog as a new `ImportKind.communityArchive` (not among the file pickers: `ImportKind.fileKinds`),
  with "Found N tweets of @h in the Community Archive (…)", "k of them are not in Loore yet." (follows Include replies)
  or "All of them are already in Loore.", and the cap line past 10,000. A failure shows the server's sentence under
  the button. Confirm posts the Twitter body to `/api/import/community-archive/confirm`; polling, 409 and "Import
  Finished" are the Twitter import's. Nothing new had to be built for the kind of import: the Twitter import already ran
  as analyze → confirm → task polling.
- References: the Community Archive card's sentence now ends "use the Import page."; typing the person's own handle
  (no "@", any case) opens the question "These are your own tweets" with **Save as references**, **Import as
  entries** (opens Import) and **Cancel**, before anything is saved.
- Tests: `OwnTweetsImportTests.swift` (the user field, the file kinds, the words against the web's, the handle
  comparison, the dialog lines, the fetch with no body and its dialog, a failed and a refused fetch, the confirm's
  route and body). Not run on a device.
- Without a known X account (Peter, 2026-12-11: "yes pls"): `OwnTweetsHint` in the card's place, the same title and
  "Loore can bring in your tweets as entries once it knows your X account: connect X on your Account page.", whose
  link opens Account at its X row (`OwnTweetsText.offer` decides card, line or nothing).
- After the review of #890: the dialog's lines for how far the read went, tweets already in Loore, a no to "Start
  from your tweets" and older replies (`ImportAnalysis.readLine`, `inLooreLine`, `withheldLine`, `repliesLine`, the
  web's words); the file importers are disabled while the fetch runs (`fileImportersEnabled`, `openPicker` refuses)
  and a finished fetch never replaces an open dialog.
- Replies always included (Peter, 2026-12-18: "could we just always include replies instead?" — yes, as the
  accounts Loore prepares from the Community Archive): the dialog for these tweets has no Include replies
  (`ConfirmImportDialog` shows it for `.twitter` only), its lines and "Estimated tokens" count every tweet
  (`newLine`, `inLooreLine` take no replies answer), and the confirm sends `include_replies: true`
  (`ImportModel.repliesIncluded`). The server imports replies for this route whatever the body says. The X archive
  file keeps its checkbox, off by default. After the second review of #890 the older-replies line (`repliesLine`) is
  gone: the server's read stops at tweets already in Loore only on a page with a held reply, so replies older than
  the stop are held. Not run on a device or simulator; CI runs the unit tests.

## Web views on Loore's and X's addresses; no sign-in cookie after sign-out (2026-12-11, A.181)

Found while porting the app to Android: the Android app's `WebFlow.kt` and `AuthService.kt` (branch
`feat/android-m1`) have these rules, and the iPhone now has them, with X's hosts counted as X's sites (the review
of PR #881; the Android app needs the same widening). No server change.

- Every navigation of Sign in with X (`WebLoginView`), Connect X and the X bookmarks connect (`CookieWebFlowSheet`)
  and the signed-in page (Admin, `WebPresentationView`) is decided by `WebFlow.decide`
  (`Loore/Features/Web/WebFlow.swift`): load it, block it, finish the flow on it, or leave (open it in the browser).
  An X flow ends on its first frontend page (`WebLoginRouting.isFrontendLanding`, now with the host compared
  case-insensitively) and otherwise stays on the environment's backend and frontend hosts (`sessionHosts`) and X's
  sites over https (`SessionWebFlowHosts.isX`): `x.com`, `twitter.com` and any subdomain of either, the test X's own
  web client uses for its hosts. The flows go through `api.twitter.com` (flask-dance's OAuth 1 page for Sign in with
  X and Connect X, `make_twitter_blueprint`), `api.x.com` (where X moves that page), `twitter.com` (the bookmarks'
  `X_AUTHORIZE_URL`) and `x.com` (where X signs the person in, with its 2-step and other checks, and continues); the
  subdomain rule keeps any further step of X's in the sheet. `t.co` is not one of X's sites here. The signed-in page
  stays on `sessionHosts` and the exact `SessionWebFlowHosts.all` (Stripe's checkout and billing pages, twitter.com,
  x.com), as before. A frame inside the page is left alone; about:, data: and blob: load; any other scheme (an app's
  own, mailto:, file:) is not loaded.
- When a step of Sign in with X leaves those sites, it opens in Safari and the sheet says "This step opened in
  your browser. Come back and try again, or sign in by email link." (`WebLoginSheet.leftForSafariNotice`); the spinner
  stops (`didFailProvisionalNavigation`). X's "Sign in with Apple / Google" is a popup window
  (`window.open`), which the sheet does not show: an X account that signs in only that way cannot use Sign in with X
  in the app and signs in with the email link. Hosting X's popup would be separate work.
- Those web views get the app's cookies as cookies of the backend's host only, without an expiry
  (`WebFlow.webViewCookies`): a cookie the server set for a whole domain is narrowed to the host, so the session
  cookie never goes to another host. Sign in with X starts with none of the app's cookies, as before.
- The app's jar is `AppCookieJar` (`Loore/Core/Networking/AppCookieJar.swift`): an `HTTPCookieStorage` subclass
  around the in-memory ephemeral jar, set as the session's `httpCookieStorage`. URLSession stores an answer's cookies
  through its `storeCookies(_:for:)` (a test checks it against a server on 127.0.0.1 in the simulator). From a
  sign-out (`clearLocalSession`) until the next sign-in begins, `AuthService.acceptsSignIn` is false: the jar refuses
  `session` and `remember_token` for the backend on every way in, and `captureCookies` writes nothing to the Keychain.
  So an answer to a request made before the sign-out cannot sign the next launch in.
- A sign-in attempt (a pasted link, the invite choice, Sign in with X) begins with `beginSignIn`: a pasted link and
  Sign in with X start from an empty jar; the attempt's cookies reach the Keychain only when it succeeds. A refused
  link, a failed or cancelled invite choice remove the sign-in cookies they collected and go back to refusing them;
  a failure undoes only its own attempt. The held sign-in of an invite choice stays in the jar for the choice and is
  not written to the Keychain until the person continues. The share sheet's token flow runs while signed in and is
  unchanged.
- Tests: `WebFlowTests.swift` (`WebFlowTests`: the flows' start addresses, a flow through the backend and X to its
  landing, 11 addresses that stay and 16 that leave, X's sites, locally, frames and schemes, the signed-in page;
  `WebLoginRoutingTests`; `WebViewCookiesTests`: the seeded cookies and that they are sent to the backend's host
  only; `WebLoginCoordinatorTests`: the sheet's web view on a step that leaves, X's pages, an app's scheme, a page
  that never started, back from X without a sign-in) and `SignInCookieTests.swift` (`SignInCookieTests`: a late
  answer after sign-out, then the next sign-in stored; an empty jar at a sign-in; a refused link; the invite choice
  kept, cancelled, failed and continued; a stored record left alone by a failed attempt; Sign in with X after a
  sign-out and without a sign-in cookie; sign-out; `AppCookieJarTests`: each way into the jar, the client's session
  using it, and URLSession's own handling of real answers from `LoopbackHTTPServer` on 127.0.0.1: storing through the
  jar, and sending the jar's cookies, which the server echoes).
- Before a TestFlight build carries this: one real Sign in with X on a phone (Debug build, `-LooreEnvironment
  staging`, an X account with a password and 2-step verification), as listed in PR #881.

### Found on a phone, 2026-12-11 (PR 881)

- A link on X's page that asks for a new window (help, terms) opens in the browser; the sign-in goes on in the
  sheet and no notice shows. The notice is for a step of the sign-in itself that left, and it goes when the
  sign-in goes on.
- The sheet's web views share one in-memory store for the run of the app, emptied before each attempt
  (first `WebLoginView.store`, now `WebSheetStore.shared`). With a new store per attempt, X's own login did not
  finish on the second attempt of a run: X showed its login page again and never came back to Loore.
- Connect X (Account) and the X bookmarks connect (References) failed the same way (Peter, 2026-12-11:
  "disconnect X -> connect X fails the same way. Pls fix"). They and the signed-in pages (Admin, "Open on the
  web", whose web pages can start Connect X) now use the same store as Sign in with X (`WebSheetStore`,
  `Loore/Features/Web/WebSheetStore.swift`): emptied before each sheet's first page, then given the app's
  cookies (`WebFlow.webViewCookies`, as before), so a second Connect X shows X's login again and can take
  another X account. A sign-out empties it, as before. One store for all of them, not one per kind of sheet: a
  store of its own for Connect X would be a second store in the run after a Sign in with X, which is what
  failed; and one is enough because only one of these sheets shows at a time (Sign in with X only while signed
  out, the others only while signed in, each as a sheet over the whole screen). The YouTube player on a
  reference page keeps its own store: it carries no sign-in and does not go to X.
- Tests: `WebSheetStoreTests` (5): every web sheet's web view is on the one store; Sign in with X starts from an
  empty store; a signed-in sheet starts from an empty store with the app's sign-in only; Connect X again uses
  the same store without the first X login; a sign-out empties it. Real WebKit, the web views load about:blank.
- Still for the phone: Account: Disconnect X, Connect X, twice in one run; References: connect X bookmarks
  twice (README device checks).
- A web sign-in is taken only with the remember cookie every sign-in sets; the sheet reads its store for up to
  three seconds until that cookie is there. A sign-in that ends without one says "Sign in with X did not
  finish. Please try again."

## The "+" on the Log and References (Peter, 2026-12-11)

Peter, about the web References page: "I can see the input link for adding new references. I don't like the
visual. There should be a plus instead, which would pop up a modal with the input field and save button that is now
at the top of the page. When Log is opened instead of references, there should be the same looking plus icon, which
would do what the Write new entry in the kebab menu does now. It should also not be in the kebab menu anymore." Who
sees the Log's "+": "everyone, but what opens should depend on whether craft mode is on, or not. If yes, it's the
same as now. If not, a simplified view without the privacy, ai usage, agentic reply, and auto-generate should be
shown. The choices should be prefilled as they are prefilled now." Platforms: "all three - web, iphone, android".
No server change.

- **Where the "+" is.** In the page title's row, right of the search icon (search, then "+"), on both screens, as on
  the web and Android: the Log hides the navigation bar and both pages already keep their search there.
  `PageHeaderIconButton` (Buttons.swift) draws both icons: a light SF Symbol (`magnifyingglass` muted, `plus` in
  `LooreColor.accent`, as the web draws it) that grows with Dynamic Type (the search icon was a fixed 18 pt), in a tap
  area of at least 44 pt.
- **References.** The "Paste a link" field left the page. The "+" (VoiceOver "Save a reference") opens the "Save a
  reference" sheet (`SaveReferenceSheet`, SaveLink.swift; medium and large detents): the same field, Paste and Save,
  the refusal under the field, the X bookmarks note. The field does not take the keyboard by itself: a focused field
  pulls a medium sheet up to full height, and Paste needs no keyboard. A save (new,
  already saved, text filled in, still without text) closes the sheet; its toast shows on References after the sheet
  has gone (toasts are drawn under a sheet), so "Already in your references" is seen. A new card goes on top and is
  scrolled into view only when something above pushed it out of sight (the open sources section); a card saved
  before is centred, or its page opens when the loaded pages do not hold it, as before. A refusal keeps the sheet
  open with the link and its sentence. A sheet swiped away (or closed with ×) before Loore answered shows the
  answer's toast and list step when it comes. A link typed and not saved is still there when the sheet opens again. The
  sheet keeps its ways of adding one under the other: the link, then (since the next section) a PDF someone else
  wrote.
- At accessibility text sizes the sheet puts Paste and Save under the field (`AdaptiveStack`); side by side they
  squeezed the field to a few letters (seen at accessibility size 3; the field on the page did the same before).
- **An empty References screen** says, under the intro: "Nothing saved yet. Tap + at the top to save a link, or add
  from other sources below." ("Add from other sources" opens by itself when the list is empty, as before.) Since the
  PDF part: the web's "Nothing saved yet. Save a link or a PDF, or add references from the sources below.", where
  "Save a link or a PDF" opens the sheet.
- **No link arrives pre-filled on the iPhone**: the share sheet (A.171) saves without opening the app and no route
  carries a link. The web's share target (Android's installed web app, A.162) fills its field.
- **Log.** The same "+" (VoiceOver "Write new entry"), for everyone, opens Write New Entry (`WriteNewEntrySheet`).
  Craft mode on: the form More opened. Off: the same form with `hidePowerFeatures`, which hides Privacy, AI usage,
  Agentic Reply and Auto-generate; the entry goes out with the values they would show, set by the same
  `NodeFormModel.init`: the last privacy and AI usage of a new entry on this device, else the account's defaults;
  Agentic Reply and Auto-generate as last set, else on. So a public or circles entry still gets no automatic reply,
  and an account whose Default AI usage is None saves a plain entry with no reply. The paperclip (upload audio or
  video) stays in both: Peter named four controls.
- **Hidden controls only read** (the web review's three findings, 2026-12-11). (1) The simplified form stores no
  choice when it opens or sends (the stored values change only through the selectors and toggles), so a later
  change of Account's defaults reaches the next entry. (2) With AI usage None, Record and Upload are off; their
  VoiceOver hint (`audioDisabledReason`) in a form with hidden selectors now names Account's Default AI usage when
  the form took it from there, else craft mode (a None remembered from the craft form, a reply's thread); it named
  the hidden selector before, in Text mode and replies too. (3) A stored privacy a new entry cannot be sent with
  falls back to the account's default (Private when that cannot be sent either), in every new-entry form; so does an
  unknown stored AI usage. That includes "circles": `/textmode/start` (an agentic entry, Text mode) takes only
  private, anonymous and public (backend textmode.py); `/nodes/` and `save-as-node` take circles. The first version
  of this PR said every route took it (its test's stub took any body); the second review found it.
- **"This entry will be public."** (Peter, 2026-12-11, "yes pls" to one line "This entry will be public" when it is
  not Private): a new top-level entry in a form with hidden selectors that will be sent public says so in one
  secondary line just above Send (`NodeFormModel.hiddenPrivacyNotice`, `nodeForm.privacyNotice`): the Log's
  simplified Write New Entry and Text mode without craft mode, which is the same form for a new entry. No line when
  Private, none in the craft form (its selector shows the level), none for replies; nothing about AI usage. Only
  Private and Public can be sent from these forms (`newEntryPrivacy`), so there is no other sentence.
- **Circles is shown and not selectable** in the privacy selector (`PrivacySelectorView.unselectablePrivacy`,
  `SelectField(unselectable:)`), as on the web (PR 885) and Account: a remembered Circles otherwise left the
  simplified form, which has no selector, refused by `/textmode/start` with no way out there. An entry already at
  Circles still shows it as its level.
- **A refusal after the sheet was closed** (swiped away or × while Loore was answering) shows as a toast on
  References: "Could not save the link. " and the server's sentence, 6 s (web `linkNotSavedMessage`).
- **The References header at the largest text sizes**: when the title row is wider than the page (accessibility
  sizes 4–5 on a 375 pt phone), search and "+" go under the title, at the right (`ViewThatFits`); the row pushed the
  whole page past its left margin before. At ordinary sizes nothing changes.
- **More.** "Write new entry" left the craft items (Export data and Prompts stay). Welcome's first-entry prompt still
  opens the craft form, as before (`WriteNewEntrySheet`'s default).
- `SheetTitleBar` (ThreadSheets.swift): `NodeFormSheet`'s serif title and ×, shared with the new sheet.
- Test identifiers: `log.writeNew`, `references.add`, `references.empty`; `more.writeNew` is gone
  (`M2ScreensUITests.testCraftModeForms` opens Write New Entry from the Log, craft on and off).
- Tests: `PlusButtonTests.swift`. `SaveReferenceSheetTests` (the sheet opens with an unsaved link kept; a save
  closes it, the outcome is handed over once, the new card goes on top; "already saved" closes it and is scrolled to
  or opened; a refusal and "could not be reached" keep it open; a sheet swiped away before Loore answered still
  shows what the save came to, once, a refusal included; nothing to save sends nothing; each outcome's list
  step; the empty screen's words). `WriteNewEntryPlusTests` (the craft form is the one More opened; craft off hides
  the four controls and changes nothing else; the Log follows the account's craft mode; the hidden values equal the
  craft form's prefilled ones on a fresh device, with remembered choices and for Default AI usage None; opening the
  simplified form stores nothing; both forms send the same requests for an agentic entry, an entry with a reply asked
  after it, a remembered Public and Default AI usage None; account defaults Public/Chat, a send, then Private/None:
  the next entry goes out private with None and nothing was stored; the AI-usage-None reason per form; a remembered
  Circles or unknown value falls back to the account default, or Private, and is sent, against a stub that refuses
  what each real route refuses; Circles is not selectable). `PlusButtonRenderingTests` draws the Log and References,
  each sheet, the empty References screen and both pages at accessibility sizes 3 to 5, light and dark, at the
  simulator's screen size, into `TEST_RUNNER_LOORE_SNAPSHOT_DIR`; it skips without it (the size-5 headers were
  checked on an iPhone SE, 375 pt).
- Seen in those renders (each sheet presented with SwiftUI's `.sheet` over its page; a sheet presented through UIKit
  in a test window drew no system Paste control); not run against a backend and not on a phone.

## A PDF someone else wrote, from the "+" sheet (Peter, 2026-12-11)

Peter, on the default "not built now" for the iPhone: "that's a bad default … we want the phone apps to mirror the
web apps". The web's `PdfReferenceUpload` (PR 885) on the iPhone; no server change.

- **Where.** In the "Save a reference" sheet, under the link field and a hairline: "Or save a PDF someone else wrote,
  such as a paper or a book. A PDF you wrote belongs on the Import page." ("Import page" closes the sheet and opens
  it), and an outlined "Choose a PDF" (`PdfReferencePart`, PdfReference.swift). It opens the system document picker
  for PDFs only.
- **Reading.** The picked file is copied into the app first (`ImportFiles.copyPicked`: a file from Files or iCloud
  is readable only while its security-scoped access is open), checked against the 200 MB upload limit, and sent as
  the Import page sends a file: a multipart body written to a temporary file (`ImportFiles.multipartBody`, field
  `zip_file`, `application/pdf`) and `APIClient.upload` to `POST /api/import/analyze`. The button says "Reading the
  PDF…" meanwhile; the web shows the upload's percentage first, which the app's upload call does not report. A
  signed-out answer or the usage limit go through the app's usual handling.
- **What was read.** "“Title” by Author, N pages, M chapters from its bookmarks." (and, for a PDF longer than a
  reference holds, "This PDF is longer than a reference holds: only the first N characters are saved."), with
  "Save as a reference" (filled) and Cancel. Save posts the analyzed entry back to `POST /api/import/confirm` with
  `import_type: separate_nodes`, `date_ordering: modified`, `privacy_level: private`, `whose_writing:
  someone_else` (no AI usage, as the web), from a file as the Import page's confirm.
- **After a save** the sheet closes, as for a link: "Saved" (or "Saved. The PDF was longer than a reference holds,
  so only its beginning was saved.", 6 s), and the first page is fetched again with the new card on top; the same
  PDF saved before: "Already in your references", its card is scrolled to or its page opens. A refusal stays under
  the part; one that arrives after the sheet was closed is a toast: "Could not save the PDF. " and the server's
  sentence (`SaveLinkOutcome.pdfSaved / pdfAlreadySaved / pdfRefused`, `SaveLinkModel.sheetAnswered`).
- **Messages, as the web:** "Choose a PDF file." (not a .pdf), "Loore could not read a PDF from this file." (no PDF
  in the answer), the server's sentence, else the web's words for 413, 504, 502/503, 5xx, a timeout and no
  connection; the app's "This file is larger than 200 MB, the most Loore accepts in one upload." before sending;
  the web's sentence when the file cannot be copied.
- **Gap, closed in the same merge train:** the sentence sends a PDF the person wrote to the Import page, which took
  only .zip archives on the iPhone; since #889 it also takes a .pdf and a .docx, as the web's (next section).
- The note in ReferenceSources.swift that the app has no PDF upload is gone; no card sends people to the web for it.
- Tests: `PdfReferenceTests.swift` (the multipart request and the summary, one page / no author / a long PDF, not a
  PDF, no PDF in the answer, the server's sentence, too large before sending, the web's upload messages, the confirm
  body, a truncated save, saved before, a refused save keeps what was read, a save without the server's words, Cancel,
  the sheet's close and a late refusal, the empty screen and the sentence), against a stub that refuses what the
  routes refuse (confirm without `whose_writing` for a PDF, more than one PDF as a reference, no `zip_file`).
  `PlusButtonRenderingTests.testThePDFPartOfTheSheet` draws nothing chosen, a PDF read, saving and an error.

## Import: Markdown, Word (.docx) or PDF (Peter, 2026-12-11)

The standing rule of 2026-12-11, "we want the phone apps to mirror the web apps": the Import page's fourth way is the
web's "Import Markdown, Word (.docx) or PDF" (it took only a .zip of Markdown on the iPhone). No server change.

- **What it takes.** The system file picker offers a .zip, a .docx, a .doc and a .pdf, as the web's `accept`
  (`ImportKind.pickerTypes`; the other importers keep .zip). A .doc is refused before any upload with the server's
  own sentence: "Old Word (.doc) files can't be imported. Open it in Word or Google Docs, save it as .docx, and upload
  that." One file is uploaded, as it is: a .zip of Markdown, a Word document or a PDF.
- **Upload.** The Import page's machinery: the picked file is copied into the app inside its security-scoped access
  (`ImportFiles.copyPicked`; a file from Files or iCloud), a .docx without its `word/media/` pictures, which the
  server never reads (`ImportFiles.docxWithoutMedia`, ZIPFoundation; any trouble sends the original, as the web's
  `stripDocxMedia`), checked against 200 MB, then `POST /api/import/analyze` with the multipart body written to a
  temporary file (field `zip_file`, the file's own name and type). A copy that fails says the web's "Loore couldn't
  read this file from your phone. …"; a failed upload the web's `describeAnalyzeError` words for a PDF or a document
  (`ImportFiles.documentAnalyzeMessage`), the server's sentence first.
- **Confirm Import.** "Found N document(s) (bytes)", the estimated tokens, the files the server left out (one line
  per message: "a.pdf, c.pdf: …"), for a PDF its pages and chapters and the web's sentence "Loore imports this PDF as
  your own writing. If someone else wrote it, save it on References instead." ("References" closes the dialog,
  importing nothing, and Welcome's Import sheet too (`ImportDataSection(close:)`, review of #889), then opens
  References, `ImportModel.leaveForReferences`; once the "+" sheet's PDF part, #888, is in, it can open that part as the
  web's `/references#pdf` does). Import type, date ordering and AI usage (from the account's default) as before;
  privacy is always Private. The confirm sends `whose_writing: "mine"` for a PDF. Import Finished, the profile watcher
  and the rebuild question as for every import.
- Tests: `ImportDocumentsTests.swift` (the button and the picker's types, a PDF uploaded alone and confirmed as the
  person's own, a .docx without its picture, a .docx without pictures or not a zip goes as it is, a .doc refused
  before uploading, the server's sentence, the web's upload words, files left out one line per message, the PDF
  sentence, no `whose_writing` for a zip of Markdown), against a stub that refuses what the routes refuse (no
  `zip_file`, a .doc, a PDF without `whose_writing`). `ImportDocumentsRenderingTests` draws the Import page, the
  confirm dialog for a PDF and the .doc refusal, light and dark, into `TEST_RUNNER_LOORE_SNAPSHOT_DIR`.
  `ImportDataSection(model:)`: a test can draw a given model.

## The Beta walk as a new person, iPhone (2026-12-12, A.190)

An agent tapped through the app on a simulator as a new person (Loore node 202561); branch `fix/beta-walk-ios`, on
PR 897. The standing rules: the phone mirrors the web, with the web's sentences; no price, amount or link to pricing in
the app; nothing changes for people outside the free-period flows. No server change: what the app needed was sent
already.

- **Send above the keyboard** (`Features/Write/PinnedFormActions.swift`). In Write New Entry and a thread's reply form
  the keyboard covered the Send / discard / record / attach row. The rule (review of PR 899): the caret's line stays
  visible; the form scrolls by itself only when the keyboard appears or changes, the text gains focus or changes height;
  the person's own scrolling is never undone; Send is visible.
  - While the text has focus the row is pinned under the scroll view that holds the form (`NodeFormSheet`, Text mode,
    `ThreadView`: `.pinsNodeFormActions(host, proxy:…)`), so it sits just above the keyboard; the selects and toggles
    stay in the scrolling content; without focus the row is back in the form. Below the scroll view, not in a
    safe-area inset over it: the text view keeps its caret inside the scroll view's frame, and with an inset the line
    being typed sat behind the row (seen in the simulator).
  - While it has focus the text is never taller than the visible part of the scroll view (`focusedBoxMaxHeight`,
    `boxMinHeight`, `textMaxHeight`); beyond that it scrolls inside itself and keeps its own caret in view. The scroll
    view around a vertical `TextField` does not follow a caret that moves below its frame (seen in the simulator:
    unbounded, the 22nd line was typed under the keyboard).
  - 2026-12-17 (A.216, the owner's report "There's an unnecessary cutoff of text on the iPhone app"): in Text mode on
    a phone the size of an iPhone 11 a long text stopped about one and a half lines above the end of its box, cut
    through a line, and the box's bottom ran under the pinned row. SwiftUI gives a vertical `TextField` at its upper
    line limit the height of its lines without their line spacing (9 lines: 193 points where they take 233), so the
    text's greatest height is a height in points (`textMaxHeight`), never less than the box's least height inside its
    padding, and only the least lines stay a line limit. In Text mode and the form sheets the box ends a margin above
    the pinned row from where it stood when the text got focus (`NodeFormBody.boxTop`), so the question or the
    title stays in view, when the usual 6 least lines fit there; otherwise (Text mode on an iPhone SE's screen with
    the keyboard up), and in a thread's reply form, it takes the visible part less its margins. When the form scrolls
    the box into view itself, the box is measured from where that scroll puts it (`boxTopAfterScroll`): CI's run on
    an iPhone SE read the box's top again while that scroll still moved it, and the box's height differed per run. The
    scroll target is the box with an 8-point margin above and below it, so a scroll leaves its border clear of the top
    bar and the pinned row. `ComposerLayoutTests` draws the four forms with a long text and finds the box's bottom
    border in the pixels.
  - 2026-12-22: that greatest height is a frame, and it centred a text shorter than the box: since A.216 the hint and
    the first lines stood about 90 points too low in Text mode and the form sheets (seen on the running app). It is
    aligned to the top now; `ComposerLayoutTests` also checks an empty and a two-line text.
  - When the visible part changes (the keyboard; never a scroll of the content), the text gains focus or changes
    height, and the text is not wholly in view, the scroll view brings it in (`editorScroll`, `scrollTo` the text's id,
    no animation under Reduce Motion). The text's frame is kept outside SwiftUI's state (`EditorGeometry`), so a scroll
    of the content redraws nothing and asks for nothing; since A.216 it is written also before focus, so the box's top
    is known when the text gains focus.
  - The dictation is the form's (`DictationSlot`: controller, its `DictationLifetime`, "Save audio"'s file and sheet),
    not the Record button's, so the button moves between the form and the pinned row without ending a recording; the
    form's release still ends it (#753).
  - Second review: the row is not pinned while VoiceOver runs (it would come after every reply in a thread's reading
    order, and focus would jump when it moves), nor when pinning it would leave fewer than two lines of the text in
    view (`NodeFormActionPlacement.pinned`: the height above the keyboard for the scroll view and the row, less the
    row with its notices, as measured where it is drawn, its 17-point chrome, the margins and the text's padding;
    large text sizes, "Recording paused…" in landscape): then it stays in the form, as before. When the scroll view
    goes away its pinned row goes too (`containerDisappeared`): the row's actions hold the form and its dictation.
  - The visible part (`MeasuredFrame.visible`) takes off only the part of the bottom safe-area inset that overlaps
    the frame: a view laid out above the keyboard still reported the keyboard's height as its bottom inset (seen in the
    simulator: 142 points left instead of 477), and the keyboard's notifications arrive after SwiftUI's layout. The
    same for the top inset since 2026-12-17 (A.216): Text mode's and a thread's scroll view, laid out below the top
    bar, still reported the bar's height as its top inset (102 points on an iPhone 11's screen), and the visible part
    started that much too low.
  - Left as it is: the form may scroll the text back into view when a dictation changes the text's height, or when
    the row's own height changes (a recording notice).
  - The first version (scroll the row above the keyboard whenever it was covered) pushed the line being typed off the
    top in a tall form (craft mode's selects, Edit Text, landscape) and scrolled back against the person's own
    scrolling; it is gone.
  - Dragging the text down into the keyboard closes it: `.scrollDismissesKeyboard(.interactively)` was there already;
    the walk's drag stopped about 90 points above the keyboard, where it does nothing.
  - Checked on iPhone 17 (iOS 26.3) with the software keyboard, craft mode on and off: Write New Entry with the caret on
    the first line of an empty entry and at the end of a 22-line entry (no jump after a pause), a thread's reply
    scrolled up by hand with the keyboard open (it stays), Edit Text with the caret near the top of a 40-paragraph
    entry, Text mode, landscape, and a dictation started in the pinned row that kept running when the keyboard was
    dragged away and the row went back into the form.
- **Account's Subscription row** read "Included with your plan (Free)." during the free days (they let the account in
  as a plan set by hand). `statusText(plan:freePeriod:)` says the web's sentences: running ("Your free period runs until
  24 December. When it ends, Loore offers a subscription. Nothing is charged unless you choose it
  then."), not started, ended ("Your 14 free days ended on 24 December."). Deviation: the web's "here" and ", so the
  first payment is due at checkout" are left out; both name a place to buy, which the app does not offer.
- **The end of the free days.** `FreePeriodNotice` (web's): from `ending_soon` (3 days), one line at the top of each
  page under its navigation bar, "Your free period ends on 24 December.", a "Subscription" link to Account's row
  (`/account#subscription`) and × (dismissed for that end date, the web's key `loore:free-period-notice-dismissed`). Not
  on Voice or a thread (the web's `isConversationPage`; Text mode shows it, as `/textmode` on the web). It is a top inset
  of each page of `TabStack`, not of the `NavigationStack` (there it covered the back button). After the end,
  `NoSubscriptionView` says the web subscribe page's "Your free days have ended" and its line; still no price, link or
  button to subscribe.
- **Before the start** (`FreePeriodView`): "Open your letter" (outline, under Start) opens the person's own letter in
  Safari, where the reflection lives: `free_period.paths.letter` on the user (sent before the start, for the account's own
  live invitation only), else `reflection.letter_path` from `GET /api/free-period`; only an `/invitation/<code>` path on
  the environment's site opens (`FreePeriodScreenModel.letterURL`). The screen reads `GET /api/free-period` on opening and
  when the app comes back; with `reflection.usage.limit_reached` it says the web's "Your first reflection is complete for
  now." and "The rest of it, and of Loore, opens when you start your free period: 14 days of everything, with no card.",
  and the dialog's note drops its sentence about the reflection continuing.
- **References** on the iPhone showed the Chrome clipper's install card. In a build with the share extension
  (`ShareKeychain.buildHasShareExtension()`: the Info.plist key `share-extension.yml` writes) the card is "Save from
  Safari or another app" with PR 873's account of the share sheet and the clipper card's sentence on what a saved page
  is; clipper tokens made on a computer are listed there with Revoke, and no token is made on the phone. Account's
  External references helper says the share sheet and the clipper stop saving when it is off and points to References
  for the share sheet. A build without the extension keeps the clipper card.
- **Delete my account**: the sentence above the button follows the dialog's per-case rule ("at once" only without an
  email address), on the web (Account, the waitlist page: `deleteAccountSectionText`) and here.
- **Sign-in**: "Terms & privacy" under the About links opens `/terms` in the same sheet; `AppRoute` parses `/terms` and
  `/privacy` as web pages.
- **Dates**: `AccountDeletion.formatDate` writes "10 January 2027" (the web's `formatDeletionDate` example).
- **Not a defect of the app**: the "?" box in Confirm Import's AI-usage selector is the 💬 of "💬 Chat · …" (the web's
  own label); this simulator runtime draws every emoji as that box, and Safari in the same simulator draws 💬 the same.
- Unit tests 1,365 (19 new; 5 skip without their inputs): `PinnedFormActionsTests`, `SubscriptionTests.testTheFreePeriodInTheSubscriptionRow`, `FreePeriodTests` (the
  notice, the ended screen, the letter, the complete reflection), `AccountSwitchesTests.testOnTheIPhoneSavingPagesMeansTheShareSheet`,
  `AccountDeletionTests` (the date, the section sentence), `AppRouteTests` (the terms link).

## Three parts of the web's Account page: Sign out everywhere, Delete all my content, Background tasks (2026-12-13, A.193)

The web's Account page had three parts the iPhone's lacked. The rule: the phone apps mirror the web, with the web's
sentences. Branch `feat/ios-account-parts`, on `fix/free-period-offer-wording`. No server change: every route was
there (`POST /auth/sign-out-everywhere`, `GET`/`DELETE /api/account/data`, `POST /api/account/data/restore`,
`PUT /api/dashboard/user {profile_both_providers}`), and the user already carried `data_deletion`,
`profile_both_providers` and `profile_provider`. No price anywhere.

- **Sign out everywhere** (A.153; `AccountModel` "Sign out everywhere", `SignOutEverywhereDialog`). A "Signed-in
  devices" row after X, as on the web: "Sign out everywhere…" asks first with the web dialog's title, two paragraphs,
  "Sign out everywhere" (accent) and Cancel; Cancel or a tap outside sends nothing. Confirmed, the app posts `{}` as
  JSON (the server refuses any other body), and only a 2xx answer signs this phone out
  (`AppState.signedOutEverywhere`): the session state is reset first (answers still in flight cannot start a second
  sign-out), the share sheet's token is forgotten (the server revoked it with the sign-ins, A.171), and the stored
  session is cleared as at Logout (`AuthService.clearLocalSession`); the sign-in screen shows. A refusal stays in the
  dialog with the server's words, else the web's "Could not sign out everywhere. Please try again."; a redirect counts
  as a failure (the route answers JSON); a 401 signs out the app's usual way. Recorded audio that has not reached Loore
  stays on the phone and is sent when the same account signs in again, as after any sign-in the server ended
  (`UnsentAudio.keep`); Logout deletes it after asking (#763), but this question is about other devices.
  Deviation: the row's second sentence names the phone's Logout, "Logout in More signs out only this phone." (web:
  "Logout in the menu signs out only this browser.").
- **Delete all my content** (#268; `DeleteContent.swift`). The web's section above "Delete my account" (anchor
  `delete-data`) with its states and sentences: nothing waiting (the description, and after a finished deletion its date
  and, when it removed the X connection, the X steps), the content hidden and restorable ("Your content is deleted.",
  the date, "Restore my content"; when something was written since, the web's paragraph and the button again), waiting
  but not restorable, running, failed. The state is read again when the page opens (`GET /api/account/data`).
  "Delete all my content…" opens the web dialog as a sheet, as "Delete my account" is: every paragraph of the web's
  (the "since your content was deleted" variant with the one new date and ", instead of <old date>" when the day
  differs; the X note when X is connected), "To confirm, type your username, **name**.", the field, and "Delete all my
  content" with the web's subline, in the error colour with the destructive role, disabled until the username matches
  (case and surrounding spaces aside; an empty username never matches); the keyboard's Done is the web's Enter, under
  the same gate. "Keep my content" and a swipe down send nothing; the sheet cannot be swiped away while the request
  runs. The request is `DELETE /api/account/data {"confirm": "<typed, trimmed>"}`; nothing is sent before the username
  matches. Success: the sheet closes, the section shows the server's state, asked again it says the web's "What you
  wrote since is deleted too. You can restore all of it until …", the user is read again (the web's `reloadUser`,
  `AppState.reloadUser`), and the Log, artifacts, todo and References read their lists again
  (`AppState.contentChanged`). A failure keeps the sheet with the server's words, else "Could not delete your content.
  Please try again."; when the earlier deletion started meanwhile (`already_running`) the user is read again so the
  section says so. Restore: `POST /api/account/data/restore`, then "Your content is restored." or the server's words,
  else "Could not restore your content. Please try again.".
- **The status bar on every other page** (web `DataDeletionBanner`): while a deletion waits or runs, every page of a
  tab but Account shows "CONTENT DELETED" (or "DELETING YOUR CONTENT"), the web's sentence and, while it can be
  restored, "Restore my content", with a failed restore's words under it. It stands at the top of each page, in the
  same inset as the free period's line (`PageTopNotices` in `TabStack`), above it as on the web; on the web's
  `--accent-subtle`.
- **Background tasks** (#599; `AccountModel` "Background tasks"). After Default model, as on the web: a select with
  "Anthropic and OpenAI" and "<provider> only" (`profile_provider`; "your default model's provider" without one), "Not
  answered yet" shown and not offered until the user answers (no answer is not a no), the web's helper with ", as it
  does until you answer." before an answer. A change sends `PUT /api/dashboard/user {profile_both_providers}` and the
  answer replaces the user; a failure says "Couldn't save your answer. Please try again." and the select keeps the saved
  answer. Not here: the web's both-providers question itself (on opening Loore, after a model change, after an import).
- `ChoiceButton` takes a `role`. Anchors: `sign-out-everywhere`, `background-tasks`, `delete-data`. Test identifiers:
  `account.signOutEverywhere`, `signOutEverywhere.confirm` / `.cancel` / `.error`, `account.backgroundTasks`,
  `deleteContent.open` / `.confirmField` / `.confirm` / `.keep` / `.restore` / `.error` / `.message`,
  `dataDeletion.notice` / `.restore` / `.error`.
- Review of PR 904: an app kept in memory past the deletion's date offered a restore that no longer exists. Now
  neither the bar nor the section offers "Restore my content" from the server's `purge_at` on
  (`DataDeletionStatus.restorable(at:)`, `isDue(at:)`); past it both say the web's "being deleted forever now". The
  state is read again (`AppState.refreshDataDeletion`, one request at a time) when Account opens, when a bar shows a
  deletion that is due or running, when the app returns to the foreground while one waits or runs, and after any
  refused restore, whose line is the server's words ("There is nothing to restore." for `not_scheduled`); when that
  read ends the bar, the words come as a toast. After a deletion or a restore, thread and saved-reference pages left
  open in the tabs close (`AppState.contentChanged`; no signal reloads a thread page), except the page in front, and
  nothing closes while a recording runs. Four tests more in `DeleteContentTests` (22), run alone.
- Tests: `AccountPartsTests.swift`, 29 new (`SignOutEverywhereTests` 6, `BackgroundTasksTests` 5,
  `DeleteContentTests` 18: every state and sentence, the confirmation gate, the requests, success, failures, 401),
  against stubbed answers. Unit tests 1,399 (5 skip without their inputs), all passing on an iPhone 17 simulator
  (iOS 26.3). Not run against a backend (the deletion is never sent to a server), not drawn, not on a phone.

## Keyword search: Search further (Peter, 2026-12-04, A.150)

Keyword search (admins only) read every entry of the account on each request and each keystroke; on a large archive
a request took longer than the server allows, and the sheet then said "No results found". The server now scans newest first and stops
when the page is full, after a time budget, or at the end, and says how far it looked (the backend half of this PR).
The app follows it in Keyword mode only; search by meaning is unchanged.

- Starting: a keyword search starts from the keyboard's Search key (`.onSubmit` of `search.field`), never while
  typing and not when a date changes. No words and no dates: back to the empty state, which reads "Tap Search to
  search your entries" ("... your references" on the References page). Search by meaning keeps its 300 ms debounce
  and "Type to search ...".
- `KeywordSearchModel` (`Features/Search/KeywordSearchModel.swift`) holds the keyword state; `SearchView` draws it.
  A search captures its words, dates and scope (`Request`); "Search further" sends them again with
  `cursor=<next_cursor>` and no `page`. A newer search, a mode switch and closing the sheet cancel the request in
  flight (task cancellation, which cancels the `URLSession` call), and an older search's answer, first page or
  continuation, is ignored (a generation number). A cancelled request shows nothing. A mode switch clears both
  modes' results.
- Nothing loads by itself: the old "Show more" auto-load on appear is gone. Under the results:
  - "Searched back to Mar 12, 2026" (`LooreDateFormat.date`, absolute form) and the button "Search further", which
    appends; while it runs it reads "Searching..." and is disabled. An answer without `searched_back_to` keeps the
    previous date; with none at all the line reads "Searched some of your entries" ("references").
  - No results yet and not at the end: "Nothing yet. Searched back to Mar 12, 2026." and "Search further".
  - At the end: "Searched everything" and no button; with no results at all only "No results found", the one place
    a keyword scan says it.
  - Rows the server could not read (`unreadable`, summed over the answers): one quiet line "N entries could not be
    read." ("1 entry", "references").
  - A failed request: "Search failed. Try again." in place of the results for the first request; under the kept
    results for a continuation, with "Search further" enabled to try again.
- A search by dates only (no words) is not a scan on the server (no `exhausted`; it still has a total): it keeps
  "Show more (x of y)", now on a tap only. A scan answer never shows "Show more".
- `SearchResponse` decodes `exhausted` (optional; its presence marks a scan answer), `next_cursor`,
  `searched_back_to` and `unreadable` (0 when absent), each tolerantly, so the old answer shape still decodes.
- What an older build shows: it reads `total`, which the server now sets to the number of results in the answer,
  so its "Show more" never appears and it never auto-loads: it shows the first answer only (the results the first
  20 s found, or "No results found" if they found none even though older entries were not searched). It still
  searches 300 ms after typing stops.
- `SearchView(scope:keyword:)`: a test can draw a given keyword model.
- Test identifiers: `search.status`, `search.further`, `search.unreadable`, `search.failed`.
- Tests: `KeywordSearchTests.swift` (`KeywordSearchDecodingTests`: a scan answer, an exhausted one with nulls, the
  old shape, odd values, a semantic answer; `KeywordSearchModelTests`: nothing searched before Submit, the first
  answer, "Search further" with the cursor and the captured parameters, the button while it runs, the end, "No
  results found" only at the end, "Nothing yet", the line without a date, failures of the first request and of a
  continuation, `unreadable` summed, a newer search ignoring an older answer and a continuation in flight, a
  cancelled request, reset, the page-based search by dates, the request path through `APIClient`;
  `KeywordSearchRenderingTests`: seven states drawn light and dark). Seen in those renders; not run against a
  backend and not on a phone.

## Sign-in help card (2026-12-15, A.204)

Under Sign in with X the two notes are now behind one line, `SignInView.helpLine`
"Trouble signing in?" (Peter: the notes were a wall of text). A tap opens them in a
card drawn as the web letter's note card (`.loore-link-preview`: card surface,
hairline border, radius 8, shadow, the reading serif at 1rem, placed below the line or
above it as `LinkPreviews` places it), over the whole screen so a tap anywhere else
closes it. VoiceOver reads the card first, then a Close element; the escape gesture
closes it. The same sentences as before, in the same order (`helpNotes`). Tests:
`SignInHelpTests` (draws closed and open, light and dark, to
`TEST_RUNNER_LOORE_SNAPSHOT_DIR`), `AppRouteTests`, and the UI test
`M5ParityUITests.testSignedOutSignInHelpOpensItsCard` (signed out, no input needed).

## The Profile page says when an edit waits (2026-12-25, #619, A.248)

While an edit the person saved is not in the profile yet, the page says between the meta line and the divider, over the
text and over the editor: "Some of your edits are not in this version yet. The next update adds them." The same words,
place and look as on the web. It reads `edits_waiting` of the dashboard's `latest_profile`; a server that doesn't send
the field means no line. The version history shows single versions and has no line. Tests:
`FeaturePageModelTests.testProfileSaysWhenAnEditWaits`, `ProfileWaitingEditPageTests` (draws the page to
`TEST_RUNNER_LOORE_SNAPSHOT_DIR`).

## A link to /pricing opens in Safari (2026-12-22)

`AppRoute` did not know `/pricing`, so a tapped link (the Beta announcement's) closed the changelog and opened
Home. It is now `AppRoute.browserPage(URL)`, absolute and relative, with its query and hash: the phone's own browser
gets the address (`Router.openInBrowser`), not a page inside the app, and the changelog sheet stays open and unread,
before the Terms too (`AppRoute.outsideURL`). The Terms screen's links already went to Safari through the system.
The hash of the About and legal pages is kept: `/vision#find-your-people` opens the page at that part. Tests:
`AppRouteTests`.

## Errands (2026-12-23, A.240)

The whole errand in the app; what it is and what a phone needed beyond the web: `docs/ERRANDS.md`, "iPhone".

- `Core/Models/Errands.swift`: the errand as the server tells it, and the words that depend on it (`ErrandText`, a port
  of `frontend/src/utils/errands.js`: the offer's line, the parts of what came back, the trail, how it ended).
- `Features/Errands/ErrandModel.swift`: `ErrandModel` (one errand's page: reading, saving, sending), `ErrandDesk` (in
  `AppState`: words that could not be saved yet with the texts the server may have, errands deleted here, which page of
  an errand is up; emptied at sign-out), `ErrandPress` (a press and its answer). Words left out of the errand:
  `ErrandModel.behind`, `ErrandWordsBehind`. `ErrandView.swift`: the page. `SheetText.swift`: the note's text view. `ErrandParts.swift`: the offer,
  what stands under the answer, the judgement.
- Elsewhere: `AppRoute.errand(id:)`; `ThreadView`'s focal card (the offer under a reply; under what came back Loore's
  words, then the rest); `VoiceView` (`VoiceErrandSlot`); cards leave out the heading over an offer; "what an errand
  brought back" among the reasons why a write waits for approval; the server's sentence why replies stay at Chat.
- The focal card is now an accessibility container (`.contain`): before, its identifier replaced those of its parts.
- `UpdatesSheet`: in the notice of an errand's end "Take a look" is the filled button, in the last place, and "Got it" the
  plain one (`UpdateNotification.lookFirst`); every other notice is as before.
- The thread's rows stand in a plain stack: "A thread's rows stand in a plain stack" below. It came out of this work.
- Lists: the marker's column is as wide as the list's widest marker (`MarkdownSpacing.markerColumn(_:depth:style:traits:)`).
  It was 18 points at every text size: a number that reached past it (any number at the largest sizes) left the rest of
  the text run undrawn. Test: `SelectableTextTests/testEveryNumberedItemIsThereAtEveryTextSize`.
- Tests: `ErrandTests` (words, order, states, saving, sending, 404), `ErrandNoteTests` (words taken back, saves and
  sends whose answer was lost, changed, sent or deleted in another place, two tabs), `ErrandUITests` (README, "UI
  tests").

## Voice begins in the thread it was opened from (2026-12-24)

"Voice Mode" on a reply in the Log, a turn in Voice, back to the Log, "Voice Mode" again (on the same reply or in
another thread): the recording went under the last turn of the first conversation. `NavigationStack` keeps the page of a
route that is replaced at the same place by an equal or another one, and the page had read its thread once. Back to the
first of two Voice pages went on in the second one's conversation.

- `AppRoute.voice` has a number, `opening`, which `Router` gives (`numbered`), another one each time: a new page per
  opening, and two pages with the same thread are two.
- The conversation knows its page (`VoiceTurnController.page`). `VoiceView.ours`: only that page shows the
  conversation and records into it. A page that comes up and finds another's conversation, or none, begins anew
  at its own entry, after the page's usual checks (`beginAnew`).
- What stays: another tab and back, or Text Mode and back, goes on with the conversation, under its last turn.
- Voice opens where it was pressed. The one exception (`AppState.returnToRecording`): while a recording runs or is
  paused, Voice from anywhere leads to that recording's page, over its own thread; no reply is asked for the other
  entry. When the page is in no stack any more ("Text Mode", then a tap on Home), `Router.showVoice` opens it again
  with its number. That page says why it came up, beside Text Mode (`VoiceView.returnLine`: running, or paused), where
  it neither covers nor moves Resume.
- What is being sent, a reply awaited, read aloud or paused hold nothing. The server puts the recording and its reply
  into their own thread.
- What was finished with Stop goes on being sent whichever way Voice is left, also while the next recording runs
  (`VoiceTurnController.send`: a task of its own per recording, with its thread, model and entry; `VoiceRecorder.stop`
  leaves the recorder free). Leaving Voice or a new conversation ends the turn only. A failure is said without a sound,
  and the recording is offered as unfinished. Out of the app iOS gives it about 30 seconds (`BackgroundTime`); it goes
  on when the app is opened again. A sign-out ends it.
- For the server a recording without a new piece for 45 s was left behind: it gives its draft to the form of that
  place and lists it as unfinished, and a form that takes it has it closed, so the piece still on its way is refused.
  Everything that takes or offers an open recording asks `VoiceRecorder.hasInHand` first (recorded, paused, left with
  its last piece on the way, or being sent, in Voice and in dictation): `Writing.find` (every form: reply,
  Write, Text Mode, edit) and `VoiceView.checkInterrupted`.
- Back from the Voice page, or Home tapped on it, still ends a recording that runs and keeps it (#753).
- `onAppear` is not dependable for a page with others on it (called when a page is pushed over it, and not on Back):
  `VoiceView` also follows the router (`isUp`).
- Tests: `VoicePageTests` (the app's real tabs, router, Voice page, conversation and recorder, a played server and a
  tone file as the microphone; the entry each recording is sent under). `VoiceThreadUITests` walks it with taps against
  `scripts/voice_server.py`. Not tried on a phone.

## A form opened again keeps the settings chosen with its draft (2026-12-25, A.245)

The privacy level and the AI usage a person chose by hand for a new entry, a reply or an edit belong to the draft, as on
the web. `Writing.chosen` (`ChosenSettings`) holds them, nil for one not chosen, and every save carries the chosen
ones (`POST /api/drafts/`, `privacy_level` and `ai_usage`); one not chosen is left out.

- A choice counts at once: it is saved with the draft's text, also after the last letter, during a save on its way (then
  after it) and over an emptied box, whose draft still has its text (`Writing.choose`). A save that fails is tried
  again as for the text. Without a draft there is nothing to keep: the first text takes the choice along.
- Opened again, the form takes over what `GET /api/drafts/` answers, as if it had been chosen in it
  (`Writing.show`); null leaves the form's own start (`Writing.start`: the account's defaults, the thread's
  or the entry's settings, as they are now). The server has already taken the stricter one where the entry, the thread or the
  account changed since. A choice made in the form before its draft arrives stays, and is saved with the draft's text. An
  older edit brings its settings when it is used ("Use my edit"), a recording with its recovered text.
- While a dictation runs, or a recording's text is still to come (also one being recovered), a choice goes to the
  recording's own draft at once (`POST /api/drafts/streaming/<id>/settings`, every setting chosen since it began;
  `Writing.dictationBegins`, `dictationStarted`, `recordingEnds`), so it is there when the form is left before the
  text is in. Chosen before `/streaming/init` has answered, it follows once the session is known. The request is made
  again every 3 s until the server has the choice or refuses it (any 4xx; 404 is an entry already, a discarded one or an
  older server), also when the form has let go of the recording by then or was closed: it is the app's
  (`RecordingSettings`, as the web's `recordingSettings.js`), and ends with a sign-out. A recording left behind is offered
  once it is there (`DictationController.Callbacks.left`).
- A recording that ends for the form (its text is in, it goes on on another device, holds nothing, was left behind, sent or
  discarded) takes no later choice, which is for the form's text. Only while an earlier one is still on its way there and
  the recording's text is in the box does a later one follow it, so that the newest arrives last.
- A recording that ended without its text (it failed, or could not be recovered) is still there, and its text may come
  later. What is chosen in the form from then on may be for another text, so the recording takes a stricter choice and
  never a more open one (`recordingFailed`, `ChosenSettings.stricter`). A recovered one's settings come into the form with
  its text (A.247 below).
- The first part of a recording's text, shown while the rest is still turned into text, is no draft of its own: a choice
  made then goes to the recording only.
- Only starting a recording can be locked: it can always be stopped or resumed and a failed one cleared, also when None is
  chosen while it runs (`StreamingMicButton`). What is said is still turned into text; the entry is None from then on.
- "Discard draft" and Send forget the choice with the draft (`Writing.forgetChoice`); after "Discard draft" the form
  shows its start again. From then on the form's saves say null for what is not chosen, so nothing of the discarded draft
  stays, also where its DELETE did not get through; the same in a form that could not read its draft. While a recording's
  text is still to come, "Discard draft" takes only what is typed: the recording goes on with what was chosen.
- Without craft mode the form shows its two selectors for a draft that brings a setting, until "Discard draft" or Send, so
  the person sees what will be used and can change it (`NodeFormModel.showsSelectors`; a heuristic, the same on the web
  and Android). For any other draft it shows none.
- A new entry is never sent as Circles: where a draft brings it (a reply's, whose thread is gone), Private stands.
- A reply form follows its entry's AI usage when that is changed on the page, as it follows its privacy: at once as the
  page shows it, then as the server names it for a reply (`reply_ai_usage`). One chosen in the form stays. An edit of the
  text alone changes nothing there.
- Tests: `DraftSettingsTests`, `DictationSettingsTests` (the real controller, recorder and upload queue).

## Recorded audio stays on the phone until the server has it (2026-12-25, A.247)

The iPhone's half of #769, #752 and #987; the server's is `backend/utils/recording_pieces.py`.

- Every piece goes with its SHA-256 and the account it was recorded under. It leaves the phone when an answer names that
  very digest, or says that the person discarded the recording on this phone (`session_discarded`). A server that names no
  digest is an older one: its 2xx counts as before, if it is a JSON object. Every other answer keeps the piece
  (`ChunkUploader.classify`), a network's own page in place of the server's answer too.
- The folder of the audio that waits is in no backup of the phone (`PrivateFiles.keepOutOfBackups`, set at every start).
- Stop waits for the pieces of the latest stretch (since the start, or since "Continue recording"). One of an earlier
  stretch that the server doesn't take now stays on the phone and takes its place later (`Manifest.isPart`).
- What waits is tried again at the next launch, when the app or the connection is back, with the next recording and with
  the next piece the server takes (`resumePending`, `sendWaiting`). Stop's pass over the queue ends at the first piece that
  gets no answer at all.
- `RecordingAnswer.State` says what a recording is for this phone. `full`: it stops and is finalized. `continued_elsewhere`
  and `ended`: it stops, what is left is sent, nothing is finalized (`onOver`, `Outcome.over`). A piece that has no place in
  it any more lies in a recording of its own (`Manifest.movedTo`), which is released once all of it is there. The server's
  sentence is shown once per recording, as a toast that stays; when a recorder stopped, with the error sound and a
  notification. An older server's refusal gets "What you recorded is kept on this phone, and Loore tries again later."
- A recording nobody on this phone records or finishes is released once all of it is sent, however old it is
  (`releaseIfSent`). It replaces the release within the server's 45 s after a relaunch (`mayRelease`).
- `SignsOfLife` tells the server that a recording is still this phone's while it is paused, or while audio waits here and
  none was confirmed for 60 s; once at Resume; once before iOS suspends the app (`…/alive`). An older server wants none.
- Full storage: a piece that cannot be written is kept in memory and sent from there, and the recording stops and says why
  (`ChunkUploader.storageFullMessage`, Android's words).
- A folder whose manifest is missing or can't be read is made whole from its pieces when the account they name signs in.
  When they name none, or several, it stays as it is, unsent, at every sign-in and Logout, until its recording is continued
  on this phone (`rebuiltManifest`, `belongs`).
- Voice offers the unfinished recordings one after the other, also one that another device holds ("Continue here", "Leave
  it there"; not a browser's WebM), and with it the server's note (`RecordingOffer`). A Discard waits for the answer; one
  that is refused or fails is said in the banner, and the offer stays.
- A Voice recording that doesn't start, or can't be continued, because Loore gives no answer or can't answer now is said
  aloud too, by the device's own speech (`SpokenRefusal.notReached`, #1032). A refusal in the server's words and a missing
  microphone are shown as before.
- A writing form asks before a recording's text comes into its box, as the web's does (#389): `NodeFormModel.offer`,
  `takeRecording`, `dismissRecording`; `LeftRecording` makes the requests. It sends first what this phone still has of the
  recording. "Continue here" stops it on the other device. If the text does not come, the box is as before and the
  recording is offered again; until then it takes a stricter choice made in the form, as a failed dictation's does. One
  that goes on or was ended elsewhere takes none (`DictationController.Callbacks.over`). Once the text is in and saved,
  and after "Discard", the form asks what else waits: there may be another recording.
- A typed text and a recording in one place (#1027): whichever is newer, the text stands in the box and the recording is
  offered (`older_draft`, `interrupted`). "Discard" at the offer leaves the text. The newest text can also be that of another recording, which is all text
  already: it is held as that one's, with its note, and the other is offered once this one is sent or discarded.
- What the person has in the box stays, also while a dictation's text is still coming, up to minutes after Stop
  (`SpokenText`, a port of the web's `utils/lateWords.js` with its tests). Each new paragraph is added at its place in the
  recording. Where the person changed the text on both sides of that place it goes to the end, and a sentence above the
  box says so. The caret stays at its letter (`UITextView.looreChange`). The draft is saved with all of it.
- A recording's words never stand in a form, or in its draft, with more open settings than the recording has: what it
  began with, and what was chosen for it since (`Writing.recorded`, `recordingArrives`). In a dictation that is
  from the first words on; after Recover with all of its text. For each of the two settings the stricter one of it and the
  form's holds, the selectors show it (in the simplified form too, where it is stricter than what the form starts with),
  and each save names both. It stays so when the entry above is made public later. A choice made since the recording
  began, or since Recover was pressed, counts for the whole and goes to the recording at once, a single time and alone. If the
  recording has something stricter when its text comes, chosen on another device after that, this holds. One from before counts
  only where it is stricter; the recording gets it once Loore begins to make the text. That request names it in
  `only_stricter`, and the server compares it with what the recording has by then: something stricter may have been chosen
  for it on another device since it was offered. Until the answer, `RecordingSettings.newest` compares the same way.
- The server names both of a recording's settings as they are now (`recorded`), with the offer and with each `/status`: the
  answer that brings the text counts. An older server leaves out what is no stricter than what the form starts with then.
  That is noted with the offer (`NodeFormModel.offeredHere`), as the start can become more open while the recording waits.
  At every "Recover" the form asks once more what the recording has. What that answer names counts, and what it leaves
  out stays as it was offered. A choice still on its way to the recording comes with its text into the next form (`show`).
- A choice made in a form before its draft was in was made for something else. It counts only where it is stricter than
  the draft's, or where nothing was chosen for the draft (`Writing.show`).
- While a recording on offer is turned into text the box is closed: the words so far are shown in it, and no draft gets
  them. When the text doesn't come they go, and the form has the text and the settings it had. The same when the person
  has emptied the box and nothing more is to come, and after "Discard draft".
- A form that loads the text of a finished recording keeps its session, so the entry gets the audio. When that session is
  gone at Send, the form says so and the next Send saves the text as a typed one.
- Heuristics: a form gives up on a text when the server has answered for 5 min without anything new (the web's); at a
  launch Voice waits at most 5 s for what is left to be sent and released (`AudioCenter.releaseTimeout`).
- Tests: `RecordingsKeptTests`, `SignsOfLifeTests`, `RecordingsQueueInTheAppTests`, `RecordingOfferTests`,
  `LeftRecordingTests`, `SpokenTextTests`; changed: `ChunkUploaderTests`, `VoiceTurnTests`, `DraftSettingsTests`,
  `DictationSettingsTests`, `VoiceRefusalSpeechTests`.

## What a person writes stays until they send or discard it (2026-12-25, A.246)

The iPhone's half of #1014, #1024 and #1029. `docs/DRAFTS.md` has the rules, the cases and the sentences for all apps.

- **`Writing` is what the app has at one place** (a new entry, the reply under an entry, the edit of one): the text in
  the box, what was chosen for it, the recording it is the text of, its draft on the server. Every form that is open at
  the place shows the same one, so for the server they are one form (`form_key`, `revision`, `version`): Text mode behind
  "Write New Entry", a thread's reply form left and opened again. `NodeFormModel` is one form: Send, the dialogs, a file.
- **What is known of the entry is one for all of them too** (`PlaceSettings`): the settings a text has where nothing was
  chosen, whether the entry above is public and the person's own, and so the question before a public reply. An answer of
  the server, or a change made on a page, counts over the copy a page opened the form with, and the later question over
  the earlier one. Of two pages' copies the stricter value counts: nobody knows which is the newer one. So a page that shows an older state of the entry changes nothing for a text written on another.
- **The answer to Send is for what was sent** (`SentText`: text, settings, `revision`, `version`). Only that draft is
  deleted. What was changed meanwhile stays in the form and as a draft: "What you sent is saved as an entry. Send saves
  this text as a new one." The host then stays where it is (`onSavedMeanwhile`), and a reply to the entry is asked for all
  the same. The same for a recording begun or a file chosen meanwhile. Otherwise the host goes to the entry as always;
  the sent text stays visible, closed for writing, until the host has replaced the form. An edit that stays goes on from
  the text in the answer: a change of the spaces around a text isn't stored.
- **The phone's copy of a key** (`SendKeys`) goes with the last answer to a Send with that key, though the automatic
  reply may still be asked for (`Writing.keysOnTheWay`).
- **A draft that comes in after something was begun** (a text, Record, a file, Send) is offered below the box, and so is a
  second draft of the place in a new entry and a reply, as in an edit before. "Use my edit" is there only for an edit from
  before the entry changed; only such a one goes with a Save. A text copied from a draft on offer gets the form's
  settings, so the line above it says which stricter ones it had: "It was set to Private and AI usage None."
- After a Send the deletion names the entry (`entry_id`), and the server also deletes an earlier state of its text. After
  "Discard draft" that one stays: its words may be nowhere else.
- **When Loore can't say whether there is a draft** (no answer, or a 5xx), the form says so, can be written in, and asks
  again after 3, 6, 12, 24 and then every 30 s, and at once when the connection is back, or right after the question that was on its way then (`askAgain`).
- **What isn't saved stays** (`Writings`, `UnsavedText`): it is saved when its form closes, tried again every 3 s and when
  the connection is back, and the next form at the place goes on with it at once. The phone's storage has it before each
  try and when the app leaves the screen, so an app that has ended has it at the next start: one file each in Application
  Support, with the protection of recorded audio that waits, in no backup. It goes when the server has it, with Send and
  with "Discard draft". A refusal (4xx; not 401, 408 and 429) ends the tries by itself, not the text.
- **It is its account's alone.** Another account is neither shown it nor does it send it, and each save names the account
  (`user_id`). A sign-out by the server keeps it for the next sign-in, a deleted account's goes with the account's audio.
  "Sign out" tries once more to save (at most 5 s) and asks one question about text and audio (`SignOutQuestion`,
  `UnsentHere`).
- An uploaded file deletes no draft; "Remove" brings the text beside it back. A save in a server from before keeps one
  draft at a place: a draft that comes in after something was typed is put before it in the box there.
- Tests: `ChangedAfterSendTests`, `DraftNotLoadedTests`, `UnsavedTextTests`, `WritingSaveTests` (with `DraftServer`, a
  stand-in that keeps drafts as the server does); changed: `SendOnceTests`, `DraftSettingsTests`, `LeftRecordingTests`,
  `StaleSaveTests`.

## A thread's rows stand in a plain stack (2026-12-24)

- The app hung with VoiceOver on: a thread whose reply is still being written, another thread opened over it, the reply
  arrives, Back. Seen on an iPhone SE's screen (simulator), at an entry of 4 lines and not at a shorter one. A UI test
  that reads the screen brings it about too; without either the same walk is fine, at 1 to 14 lines. SwiftUI laid the
  thread's `LazyVStack` out without end. It takes the reply's row and the reply form under the entry: with either one
  left out it did not hang, nor did a small list with nothing of the app's in it. The part that does it was not found.
- So the page of a thread with up to 30 entries above is a plain `VStack` (`ThreadRows`). The replies below are a
  `LazyVStack` of their own, however few: with two or more side by side drawn at once, a letter typed in the reply form
  took 47 to 280 ms on the SE with some texts, and 4 to 11 ms this way (review of #1012).
- The lazy stack's guess of the page's height above the open entry is gone with it: at the end of a long entry the page
  jumped back to the entry's beginning.
- A thread with more than 30 entries above is laid out as before, one lazy stack, and scrolls as before: the entries
  above in a lazy stack of their own moved the page by 140 to 410 points on the first scroll up. So the hang and the
  jump are still possible there. How many were above when the page was opened decides (`ThreadModel.isLong`), for as long
  as it is open. The number is a heuristic.
- In a plain stack the reply form with a long draft stopped a line or two below the caret in 6 of 25 openings: the text
  view's own guess of its height was too low when it scrolled to the caret. `NodeFormBody.showCaretAgain` lays the text
  out in full 0.3 s (heuristic) after the focus and shows the caret again; then 0 of 25. This is in every writing form
  but the reply form of a thread with more than 30 above.
- Known and left: a thread that was covered can still say "[LLM response generation pending...]" after Back although the
  reply is there, until it is opened anew (`onAppear` comes as the page is covered, not every time on Back).
- Tests: `ThreadHangTests` (reads the screen as a UI test does; hangs without the change on an iPhone SE),
  `ThreadOpensTests`, `ComposerLayoutTests/testAThreadsReplyForm`.

## Home asks the first question of a person without an invitation (2026-12-22)

For an account that signed up without an invitation (`free_period.source` "signup"), as on the web:

- **One press starts the free days.** The start screen's "Start the 14 days" sends `POST /api/free-period/start` itself
  ("Starting…" and disabled meanwhile; a failure is said under it), without the dialog again. The dialog stays where it
  opens by itself (`FreePeriodView`). Under the button: "Started today, they end on January 5. Nothing is charged
  unless you choose it then." (`FreePeriodText.startNote`, web `accountStartNote`).
- **After the start the usual Home shows.** While the person has written nothing (`has_own_entries` false) its heading
  is the question's first sentence (`question.lead`, else `text`; `CurrentUser.homeQuestion`), and Voice and Text, or
  the Reflect card in the chosen way, open the thread that holds the question (`CurrentUser.firstQuestionWaits`,
  `AppState.openFirstQuestion`: `POST /api/free-period/reflection`, then the server's `open` path). The same when that
  thread was made and left unanswered; not with the account's AI usage at None. Glean and Share stay as they are. A
  failure is said under the cards. An entry sent from any form, or a Voice turn, ends it without reading the user again
  (`AppState.markHasOwnEntries`). `FirstQuestionView`, its Listen button and "Not now" are gone.
- **The step about the person's public tweets** and its wait stay before Home (`StepBeforeHomeView`,
  `CurrentUser.stepBeforeHome`), not for a person who has already written something. What the wait left to say stands
  above Home's greeting. The empty-account notice does not open over the Home right after the start, but at the next
  visit (`EmptyAccountNotice.decide`).
- **Voice says the question aloud**, as any completed reply (`/voice?resume=<id>&parent=<id>`; its speech is
  `/api/free-period/question.mp3`, which the player asks for with the session's cookie), then waits at the record
  button. Nothing of the question is written there; without its audio, or on a route that does not play it, the text
  shows (`VoiceView.prompt`).
- **Continue asks for the microphone as Record does** (`AudioCenter.startTurnFromScreen`), since on this route the
  first recording starts with Continue. Refused, the same toast says so and the question stays.
- **An unfinished recording is offered here too**, on every `/voice?resume=` route, as on the web: the reply starts only
  once `GET /api/drafts/interrupted` found nothing or the banner was answered (`VoiceRouteParameters.playReplyOnce`).
  A page that begins anew (see "Voice begins in the thread it was opened from") asks again first.
- Tests: `FreePeriodTests`, `StartingPointTests`, `VoiceTurnTests`, `VoiceOpeningTests`.

## The account's defaults are read again (2026-12-25, A.254)

- Default privacy and Default AI usage can be set on another device. `AppState.refreshOnReturn` reads them again
  whenever the app is in front again or its connection is back; `refreshAccountDefaults` when a new entry's form opens and
  when Voice opens without a thread, at most once in 30 seconds (`AccountDefaults.readEvery`) after the last reading that
  succeeded. Nothing waits for it. Only the two are taken from the answer. A failure changes nothing. The same on the web
  and Android.
- With payments on every return reads the whole user, as before.
- Only the answer to the newest request counts, and only if nothing of the user was changed here since it was asked for;
  otherwise the account is read once more (`askForUser`, `readUserAgain`).
- An answer that sets the user or a part of it counts only for the sign-in that asked for it (`forThisSignIn`). So does
  a refusal: one for an ended sign-in no longer signs out the one that follows (`AppState.handle(_:askedBy:)`).
- An open form follows them where nothing was picked (`followAccountDefaults`). A form that holds text, a recording or an
  audio file takes only what is stricter (`Writing.defaultsAre`); where it then differs from the account's default, the
  form without craft mode shows its two selectors until "Discard draft" or Send.
- What a text was written under stays with it on this phone, in every form that takes it, also after a restart
  (`Writing.under`; `Writings.note` and `noted`, in `UnsavedTextFiles` by the draft's version; docs/DRAFTS.md, "A new entry
  keeps the stricter defaults"). Nothing is saved at the server for it.
- Tests: `AccountDefaultsTests`, `HeldDefaultsTests`.

## Glean asks its own question (2026-12-22)

A fresh Text or Voice screen opened from Home's Glean card asks "What are you up to today?", also of a person whose first
question still waits, with a quiet line under it: "Loore looks through today's tweets for what could help. After Loore
replies, press Glean." ("today's news" for News, "the latest world risks" for World risks; `GleanSources.question`,
`GleanSources.line`, `GleanLine`). In Voice both stand until the thread has a message. Reflect and Home are unchanged.
Tests: `VoiceOpeningTests`.

Voice's Glean button chooses its source (the same day; web `GleanSourceCell` on the Voice page): with more than one
source an arrow at the button's right end opens the thread screen's list (`GleanSourceList`, with what is waiting in
each). A choice is saved with `AppState.setGleanSource` and starts nothing; the name gleans. The two parts are off
together while Loore's reply is awaited, a glean runs or the phone is offline. With one source: "Glean", no arrow.

## Send pressed again after a lost answer (2026-12-24, #1008, A.244)

`docs/SEND-ONCE.md` says what a client sends and gets. In the iPhone app:

- `SendKeys` makes the key at the first press of Send. The form keeps it (`Writing.sendKey`; a form that opens
  with the draft takes the draft's key, because another form may be sending both at that moment), and
  `UserDefaults` has a copy per place (`loore_send_key:new`, `loore_send_key:<parent id>`), so it is there again when the
  app was ended and the draft comes back.
- It goes along with every request of the form that makes an entry: Write New Entry, Text mode, a reply, a reply under a
  gleaning (`ThreadModel.submitReadReply`), a dictated entry of each (with `parent_id`, the entry it was recorded under)
  and a file up to 10 MB. The form compares nothing. An edit has no key, nor has a file above 10 MB.
- Forgotten when the entry is saved (after its draft is deleted, not before), when the box is emptied or the draft
  discarded, and when a form opens and the server says that there is no draft (`Writing.Found.isNone`: only a 404).
  An uploaded file's key goes as soon as the server has the file.
- Where the app itself asks for the automatic reply after the save (Write New Entry with Agentic Reply off, a reply in a
  thread), it asks once for each press (`ReplyOnce`): two forms can get the entry of the same press.
- 409 `recording_closed`: the form lets go of the recording, so the next Send saves the text as a typed entry. 503
  `still_saving`: the server's words, and the key stays.
- An entry for circles is shared once. The form reads `audience_set` in the answer; if the entry was shared before, it
  shares nothing and says so when the readers aren't the ones it shows. Otherwise its request has `if_unset`, and the
  server changes nothing if another form was faster (`NodeFormModel.shareCreated`).
- The draft's readers are kept beside the key (`DraftReaders`, `loore_draft_readers:<place>`): the circles, the names and
  the two switches under them. A form that opens with the draft shows them again. They go with the key, with another
  choice, and when a different account signs in (`DeviceChoices`). The level and the AI usage come with the server's
  draft (A.245): a phone that doesn't know the readers shows Circles with nobody chosen, and Send asks for them.
  "Discard draft" of an edit returns the readers the entry has.
- Voice sends no key: a turn's recording is sent by another way (`VoiceTurnController`).
- Tests: `SendOnceTests`, `SendOnceSharedTests`.

## An older answer on an entry's page (2026-12-25, A.252)

The entry's page no longer goes back to the state before an edit when an older answer arrives late.

- The page asks for its entry whenever it is shown again. `ThreadModel.changes` counts what the page changes or saves:
  an edit (of a reply too), a tick or "+", a pin, a deleted reply, an accepted proposal, a decision on a waiting change,
  new speech, a finished reply.
- An answer asked for before the last of them, or one that arrives while a tick is being saved
  (`ContentEditQueue.isSaving`), can hold the entry as it was before. It isn't shown: the page waits for its saves and
  asks once more (`latestEntry`). When that fails the page stays as it is.
- The proposal card on the page saves its ticks through the page's `ContentEditQueue`, as on Android, so the page knows
  of them, and they go in one order with the ticks in the entry's text. On the Voice page the card keeps its own.
- Not covered: the marks on quoted items, which a request of their own brings (`resolve-quotes`).
- Tests: `LateAnswerTests` (8), with the answer held back. And one in `SignOutUnsentAudioTests`: the recording log goes
  when the server ends the sign-in and when the account is deleted.

## "Revert to this version" asks first (2026-12-23, #893)

As on the web (`RevertDialog`): `VersionHistorySheet` shows `RevertDialog`, a `looreDialog` card with the same
words (`RevertQuestion`), before any revert. `RevertFlow` runs nothing before the yes, and one yes runs it once.
Cancel, Escape and a tap outside leave the history as it was. `LooreDialogCard` takes a title font: this title
uses lining figures. Android does the same. Tests: `RevertQuestionTests`.

## Small repairs around the Terms and a sign-out (2026-12-25, A.251)

- The Terms screen of an account still waiting to be let in (not `approved`) says "Not ready to agree? You can delete your
  account or sign out, without agreeing.": it can't export and has no button for it (`TermsAcceptance.notReadyText`, and
  `outdatedMessage` for an app with older Terms). The same on the web and Android.
- A file that arrives after its person has signed out is deleted at once, and the sign-in screen reports no failure:
  `AppState.fileOfThisSignIn`, for every export (`DataExport.download(app)`) and for an entry's audio
  (`DownloadAudioButton`). The sweep of the sign-out (`PrivateFiles`) runs before such a file is there.
- "Keep my account" and "Keep my content" are off while the deletion's request runs, as a swipe down is, so that a
  failure is seen. The same on the web and Android.
- Tests: `DataExportTests`, `TermsAcceptTests`.
