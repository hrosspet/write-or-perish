# The Four-Feature Distributed Intelligence Network

**Date:** November 21, 2025
**Last updated:** April 6, 2026
**Status:** Feature 1 in alpha (live at loore.org), Features 2–4 in design phase
**Vision:** A complete ecosystem for thinking, learning, creating, and connecting

**Purpose of this document:** Product vision and feature design. Describes what Loore is and where it's going from a user's perspective. Features 2–4 are detailed design specs for future work. Use this to understand the "why" and "what" — for the "how", see TECHNICAL-ROADMAP.md.

---

## Executive Summary

Write or Perish evolves from journaling app to **distributed intelligence network** with four core features:

1. **Effortless Journaling** (Input) - Capture thoughts via text/voice
2. **Download** (Consume) - User-aligned content recommendations from MemeOS
3. **Upload** (Broadcast) - User-consented sharing of internal state to multiple channels
4. **Intention Market** (Matchmaking) - Serendipitous connection through complementary needs/offerings

**The Innovation:** These four features create a closed loop where private reflection fuels public contribution, consumption informs creation, and expressed intentions enable serendipitous collaboration.

---

## The Complete Architecture

### Feature 1: Effortless Journaling (Already Exists)

**Purpose:** Capture thoughts with zero friction.

**Current State:**
- ✅ **Text + voice journaling** — Write or speak your thoughts, with resilient voice recording that survives interruptions and tab closures without dropping the pre-interruption audio. A recording continued on another device belongs to that device: the first one stops and says so instead of losing chunks silently (#388)
- ✅ **Tree-structured conversations with AI** — Hierarchical threads with multiple LLM models (Opus 5.6, Opus 5.5, Opus 4.6, Fable 5.1, GPT-6.3 Astra, GPT-6.2 Astra/Sol, GPT-6 Luna, GPT-5.6 Sol/Luna) and up to 1M context windows. ✅ **Model picker (#355, 2026-09-24):** the picker shows a short list (the models flagged `featured` in `SUPPORTED_MODELS`, currently Opus 5.5 / Opus 4.6 / GPT-6.2 Astra, plus the selected model) and "More models…", which swaps in the full list grouped by provider, newest first. Each action carries its own picker joined to its right edge (`[LLM Response | model]`, `[Read | model]`). Reads run only on the models flagged `read` (GPT-6 Sol/Luna, GPT-5.6 Sol/Luna; default `READ_DEFAULT_MODEL` = GPT-6 Luna): the read routes refuse any other model, and a read reached another way (a reply asked for under a read prompt or read reply) is switched to the read model when its placeholder is created. Defaults never cross: a read takes the model of the thread's last read (else GPT-6 Luna) and a chat reply walks past read replies to the nearest chat reply Loore made for the user, never another member's or an imported one (A.132; else the preference, else `LLM_NAME`). Deprecated: Opus 4.7/4.8/5, Fable 5, GPT-5.4/5.5, Sonnet 4.6; short display names ("Opus 4.6"); code fallbacks moved from `claude-opus-5` to `claude-opus-4.6` and the app refuses to boot on a deprecated `LLM_NAME`. ✅ **Read-only models (2026-10-02):** a `"chat": False` flag keeps a model to reads (only the Read picker offers it; refused as account default, `LLM_NAME` and poll model; a non-read reply sent with it is refused with a 400 and never moved to another model). GPT-6.1 Sol, Sonnet 5.5 and Haiku 5.5 (2026-10-08) are read-only read models. ✅ **GPT-6.2 Astra (A.125, Peter 2026-11-23):** OpenAI's newest frontier model is offered for chat in every model picker (web and iPhone), in the short list first among OpenAI's models, beside GPT-6 Astra, which stays. Not a Read model. It is OpenAI's chat default (`CHAT_MODEL_OPENAI`, was GPT-6 Astra; Peter, voice review 2026-11-23): the model for an OpenAI account whose saved model is no longer offered and for a thread whose last reply ran on one. Nobody's saved model changes: an account that saved GPT-6 Astra keeps it, and a text reply in a thread on GPT-6 Astra stays on it (a Voice turn too since A.132, #784). `LLM_NAME` and the background-job models are unchanged. Announced in What's new. ✅ **GPT-6 Astra and GPT-6 Sol retired, GPT-6.2 Sol added (A.134, Peter 2026-11-24):** GPT-6 Astra and GPT-6 Sol are in no picker any more (web and iPhone, no app change). GPT-6.2 Sol is offered in their place, for chat and for Read, outside the short list, as GPT-6 Sol was; GPT-6.2 Astra is the only OpenAI model in the short list. An account whose saved model is GPT-6 Astra or GPT-6 Sol gets GPT-6.2 Astra or GPT-6.2 Sol (replies, the Account page, the pickers' default, background jobs); the saved value is not rewritten. A thread whose last reply ran on one continues on its 6.2 version, and so does a Glean again after the user's own read on GPT-6 Sol. Each retired model names its replacement, always of the same provider. Their prices stay in the config for the replies that ran on them. GPT-6 Luna, GPT-5.6 Luna and Glean's default (GPT-5.6 Luna) are unchanged. Announced in What's new.
- ✅ **Agentic Voice workflow** — Single voice-first mode where AI actively helps during conversation: creates and manages todos, proposes changes, creates GitHub issues — all hands-free
- ✅ **Replies while they are written (#367, 2026-09-28)** — an AI reply's text appears on its node as the model writes it (text mode opens the reply node as soon as the reply is requested: the model thinking, then the text). Voice can speak a reply while it is written instead of after it is complete (`STREAMING_VOICE_TTS`, dark until a staging pass): chapters, chapter pauses and interim → continuation playback are kept. A provider failure after text arrived keeps the text with a note instead of failing the reply
- ✅ **Faster first audio in voice (#371, 2026-09-29)** — each voice turn records when it passed each stage between the end of the recording and the first audio (`GET /api/voice/timing` lists recent turns with per-stage medians). From those measurements: a streamed reply starts speaking at its first sentences (at least 80 characters) instead of after ~320 characters, the reply starts up to ~1.7 s sooner after transcription finishes (0.25 s poll instead of 2 s), and a chunk uploaded twice at once from a hidden page (lock screen) no longer fails and delays the reply by ~3 s
- ✅ **AI-generated user profile** — Automatic analysis of your full writing archive, kept fresh as you add new entries. The archive is read in equal planned chunks that always reach your newest entries (PR #285, `docs/design/chunk-planner.md`): a pre-filled or imported archive is folded in to the end instead of leaving a tail for a "next update" that never comes, and the chunk size respects each model's input cap and pricing tier. A first profile appears after ~5k units of writing and is rebuilt from scratch at each step of a small ladder until it covers a full chunk; from there on it is updated incrementally An update whose model output is cut off (empty or partway) saves nothing and fails, so the profile keeps its last good version; it retries once after an hour, then stops until a new version is saved or an import rebuilds the profile (#368). Profile builds, intentions inference and poll drafts read only the user's writing and the replies in it: no system prompt, earlier profile or todo list (#550). Every entry a profile chunk covers is in the text the model reads (#552). A large archive (a build of two or more chunks, such as a huge ChatGPT import) is read in independent windows, all at once on the Batch API, by the smaller model of the user's own provider, and the versions are merged by its frontier model (in one call while they fit its input limit, else in fixed groups); your current profile stays in use until the new one is complete, and later updates redo only the newest group (#545). Loore asks each user whether such a build may use both Anthropic and OpenAI (GPT-6 Luna versions, Opus 5.5 merges); until they say yes, their writing goes to their own provider only, and they can change the answer under Background tasks on the Account page (#599). A small build is read the same way, as one window, and then rewritten as the profile, so recent events are kept: both steps by the user's own chat model, or, for public pre-filled writing, GPT-6 Luna and Opus 5.5 (2026-11-03; models by the rules of 2026-11-05). The recent-context summary that supplements the profile (regenerated every ~10k units of new writing) is generated through the provider Batch API at half price (#380); while a batch runs, Voice and chat keep using the previous summary.
- ✅ **Todo management** — AI-proposed actionable tasks with collapsible nested lists, arising naturally from voice and text conversations. An accepted proposal is applied as edits to the list (#234): existing items are never rewritten, only ticked
- ✅ **Global search (Cmd+K)** — Search across all entries with date filtering
- ✅ **Text-to-speech** — Listen to any entry or your AI profile read aloud, with section-aware chapters: markdown headings become navigable chapters with a live now-playing indicator and a jump-to-chapter dropdown. Links in an entry or reply are spoken as their text, and addresses short ("PR 460", "a link to example.com") instead of character by character (#461). A code block is not read out: its place is spoken as "Code omitted.", once per block; inline code is still read (#646). Audio is billed per chunk as it is made, and tapping the speaker after a failed read makes only the part that is missing (#526)
- ✅ **Audio download** — Download voice sessions as mp3
- ✅ **Customizable AI prompts** — View and edit the system prompts that guide AI behavior, with per-thread overrides
- ✅ **Data import** — Import conversation history from Claude, ChatGPT, an X/Twitter archive or markdown files, and documents: Word (.docx) and PDF (2026-10-16); one file is one entry, its chapters headings inside it, and a single document's confirm dialog shows only its tokens, privacy and AI usage (2026-12-15). A PDF someone else wrote can be saved as a Reference instead of entries: the confirm step asks whose writing it is, with no default; scanned PDFs, old .doc files and PDFs inside a zip get a message saying what to do. An import invalidates only the profile versions whose window would have held the imported data and regenerates the chain from the last still-valid version to the end; data newer than the profile is treated like any other new writing. Only what an import changed counts (#625, 2026-11-11): the entries it created or restored, or moved from None to Chat; an archive imported again unchanged starts no profile work, and the profile is rebuilt from the oldest changed entry on, a large profile's windows before it kept. A re-import that sets entries to None asks whether to rebuild the profile, when the profile may include them. An import that arrives while a profile build is waiting in the Batch queue is applied once that build is in, from the same date, instead of starting the profile over (#639, 2026-11-12). ChatGPT and Claude imports run in the background like the Twitter one (2026-10-20): the analyzed export stays on the server, encrypted, and the confirm dialog shows "N of M messages" until the result; an import whose worker was killed outright continues within minutes, and stops with a message after repeated crashes that make no progress (#546). The confirm dialog's AI usage starts at the account's AI usage setting, on the web and in the iPhone app; the value shown also applies to the entries a re-import finds already in Loore (#593, 2026-11-10), to every chapter of a document and every part of a long entry or message (#638, 2026-11-12)
- ✅ **Pin to profile** — Curate your profile by pinning selected entries
- ✅ **Version history** — All artifacts versioned behind the scenes (not yet exposed in UI)
- ✅ **Delete an artifact** (#603, 2026-11-06; web and iPhone) — On the web a ⋮ menu at the end of an artifact's meta line, and on iPhone a long press on its bubble, has Edit and, for artifacts you or the AI made, Delete. Built-in artifacts, the Saved References Digest, Profile and Todo can be edited but not deleted. A deleted artifact and all its versions disappear at once, the AI no longer sees it in any session, and it is deleted for good after 30 days; a new artifact of the same name starts again at v1, and an old link says the artifact was deleted
- ✅ **The AI sees its own artifact writes; every write names its version** (#604, 2026-11-06) — Each later turn of a thread replays the AI's earlier writes to memory, scratchpad, intentions or another artifact as the system's answer on the provider's tool channel ("'memory' updated to v13 (from v12)" and what changed), so a later edit builds on what it wrote instead of on the copy from the start of the conversation. Inline copies, reads and writes carry the version as the Artifacts page numbers it, and a write names the version it is based on: if the artifact changed since (in another thread, or by the user's hand), nothing is saved and the AI gets the current text to retry against. Every version a later turn names comes with its text (a replayed write is a diff only against a version the conversation already shows, otherwise its full text, and a replayed refusal carries the text it was shown), so a write that names the latest version is based on a copy that includes the changes made elsewhere. Under a reply, "Actions taken" shows what a write changed on request (web; iPhone app: follow-up)
- ✅ **Personal Log** — Private chronological view of all your entries (`/log`, `GET /api/log`; #298 renamed it from Feed end to end, 2026-09-16). Deleting the last entry of a text/voice session asks whether to delete the system prompt too, so the Log never lists a session by its prompt text; sessions already in that state show their first alive entry or AI reply instead
- ✅ **Issue-close notifications** (#236) — When a GitHub issue you submitted via Loore is fixed (or declined), you learn it in-app through the dev-update channel, targeted to you alone; v0 of the automated issue→fix→verify loop (#237)
- 🔧 **The person who asked tries the fix** (A.233, in review, off by default) — An issue filed from Loore is followed under "What you asked for": heard, being built, ready to try, waiting for the release, live, or not being built with the reason. When a reviewed fix is ready, the person is told once, tries it in a private copy of Loore (a sample person, their own entries, or empty), and says "Not yet" or "It works". See `docs/FIX-COPIES.md`.
- ✅ **Platform label on issues** (2026-10-02) — An issue Loore files for you gets `ios` when you filed it from the iPhone app and `web` when you filed it from the web app, so one tracker serves both apps
- ✅ **Select and copy text in the iPhone app** (2026-11-10) — Entries, replies, the profile, the todo list, the other artifacts, references, gleaned tweets, version history and shares can be selected as in Safari: a long press selects a word, the handles widen the selection (across paragraphs too), and Copy copies exactly that, as plain text. Links still open on a tap, and a card that opens on a tap still does
- ✅ **Apply settings to replies** — Changing an entry's privacy or AI usage when it has replies offers "this node only" or "this node and all my replies" (your own entries and AI responses you requested; other people's replies untouched)
- ✅ **AI replies in shared threads are private; public entries quote only public entries** (Peter, 2026-11-12) — Every AI reply is created private, also in a public or circles thread; its owner can make it public once it is written. Auto-generate is off and can't be turned on in a public or circles thread (the reply is asked for with LLM Response). A node made public, a public entry's new text and a new public entry can't quote an entry that isn't public: a dialog names the quoted entry and links it, to make it public first
- ✅ **AI changes to your data wait for you when the thread holds text you didn't write** (Peter, 2026-11-12) — When a reply's history holds another person's writing (their entry or AI reply, a quote of theirs in your entry), a saved reference or tweets from Glean, the AI's calls that change your data directly (memory and other artifacts, applying todo changes, filing an issue, sending feedback, saving a share) wait. One dialog per reply on the web and the iPhone shows each with its diff; you approve or reject each; nothing changes until you approve. Todo proposals keep their own Apply button
- ✅ **Long threads: a notice near the limit, no AI reply at it** (#648, Peter, 2026-11-12) — Every AI reply reads the whole thread, so a thread's next prompt is measured before any model call (its last measured prompt plus what was written since). From 90 % of the limit (250k prompt tokens) the reply form on the web and the iPhone says the thread is getting long and AI replies will stop soon; at the limit every way of asking for a reply (LLM Response, auto-generate, Text mode, Voice, recordings, Glean) is refused, writing in the thread still works, and the form offers a new thread. In Voice mode the refusal is also said aloud. No price or numbers are shown
- ✅ **A Glean refused because the thread is too long says why** (#746, Peter, 2026-11-22) — When the server refuses a Glean because the thread, even without the day's tweets, leaves no room for one tweet, the thread page on the web and the iPhone shows the thread-length sentence as a message and goes back to the entry. Before, it went back with no message, and each press of Glean repeated the refusal without a reason. A chat reply refused for the thread's length still shows the limit in the reply form.
- 🧪 **Glean news (experimental, off by default, admins only; for everyone with `NEWS_GLEAN_FOR_ALL`, A.215)** (A.145) — Behind `NEWS_GLEAN_V1`. Loore collects the articles of about 40 public news feeds every 30 minutes (world news, science, technology, AI research; most of the list from Sentinel's English-language feeds): title, link and the feed's own short description, never the article page. "Glean news" on a thread reads the last day of them against the thread, your profile and your intentions, and picks at most 20, one per story; few or none is a fine answer. Each pick shows Loore's note on why it matters to you above the article's card (outlet, title, description, "Open original"), with the same read mark and verdicts as a tweet pick. An article you were shown as a pick is never listed again; gleaning news again in the same thread reads only articles the thread has not listed. The tweet Glean is unchanged. Since 2026-12-03 one press reads in two steps: a broad shortlist from the titles and descriptions, then a strict reading of the shortlisted articles' own text (read from their pages with robots.txt obeyed; for a picked article, what Loore read of it is kept with the pick and shown on its card), so each reason rests on what the article says. Hacker News stories with 10+ points, Wikipedia's Current events, LessWrong and the EA Forum are among the sources. The first pass now scores every article of the day from 1 to 10, each with a few words on why, and the best go to the close reading; the reply's page says how many articles were read, kept and read in full. Since round 5 Glean reads one of three sources, chosen from a small menu beside the Glean button and remembered: People (the tweets, as before), News, and World risks, the Sentinel monitor's daily digest of important world developments, read against your profile and intentions (a development grave enough to concern everyone may be picked too, and says so). A picked article's card shows what Loore read of it. Every Glean pick card has a bookmark that saves the pick to your references.
- 🧪 **Glean's sources on the iPhone (experimental, admins only)** (A.146) — The iPhone app does the same inside the experiment: the Glean card on Home has a small row of the sources under Voice / Text; in a thread Glean says which source it reads ("Glean: News"), and a small arrow beside it lists the sources with what is waiting in each; in other threads "Glean for this reflection" in an entry's ⋯ menu lists them; the Voice screen's Glean reads the chosen source. News and World risks gleanings show their picks as article cards (outlet, date, title, text, "What Loore read", "Open original", a discussion link where Sentinel has one) with the two verdicts and the bookmark, and Account has "What Glean reads" with a switch per source. Outside the experiment the app is unchanged, except that every Glean pick card has the bookmark, as on the web.
- 🧪 **First letters (experimental, off by default)** (A.154) — Behind `COHORT_V1`. The founder writes a letter to one person and sends its link himself. Anyone with the link reads its opening and the part written for the person; the rest is covered until the person it is for signs in with X, and the server never sends it before. Then they reflect in private, by voice or in text, starting from a question prepared for them (nobody else reads that conversation, the founder included), or press Not for me. Someone else who signs in from the link waits on the waiting list for the Beta. The founder writes and edits each letter in Admin → Cohorts and sees states and times only. The cards a link in the letter shows on hover come from the server's own folder, never from the code.
- 🧪 **The letter screen (experimental, off by default)** (A.155) — Behind `COHORT_V1`. In Admin → Cohorts the founder types an X handle and Loore prepares that person's account from the material made earlier from their public tweets, brings in their newest tweets, updates their profile, and drafts the letter with its three candidate questions and notes for the founder. He reads and edits it, chooses the question, and makes the invitation, which gives him the link to send. Loore reads an account only while nobody has used it; anyone else's letter is written by hand.
- 🧪 **How each letter was read (experimental, off by default)** (A.156) — Behind `COHORT_V1`. On each invitation in Admin → Cohorts the founder sees a line (opened how often, how far and how long it was read, whether the person signed in and as whom, what they chose at the end, how many turns their reflection had) and a timeline: each visit, on a phone or a computer, from which site, how long the page was visible and how far down it was read; the link cards and notes opened, the links and testimonials clicked, how many testimonials were seen; Sign in with X and its return; the card pressed at the end; the reflection's turns, whether Loore's spoken reply was heard to its end, whether a recording or a typed reply was begun; and on how many of the fourteen days after the first reflection the person used Loore, counted as the Activity tab counts it, with a link to their line there. Nothing anyone wrote or said is recorded, nor an IP address or a browser's identity, and nothing is kept in the reader's browser. The record goes with the invitation and with the person's account.
- 🧪 **A letter's intentions, read in windows (experimental, off by default)** (A.157) — Behind `COHORT_V1`. The letter screen's "Infer intentions" step (on by default when the founder runs the steps) reads the person's public tweets in windows on GPT-6 Luna, a cheap model, each window listing every intention it shows with the dates it shows up, the number of posts behind it and an ending only when a post says so; then the account's own model writes the list from those window lists alone, each intention with the span of its evidence. In an experiment on three long histories this cost about a tenth of reading the whole archive in one call (13 to 35 cents a person against 1.1 to 3.9 dollars at list prices, half that through the Batch API), with most of the difference in which intentions appear within what two runs of the same kind differ by. The list is saved as any inferred list, so the letter reads it unchanged. Since A.167 (below) the admin's "Infer intentions" on a user's page is the same run, and the model that reads the windows is the profile's choice.
- 🧪 **The first reflection without a wait (experimental, off by default)** (A.158) — Behind `COHORT_V1`. The invited person's private reflection has a prompt of its own, without tools: nothing in it is written to memory, the to-do list or anywhere else. Its first message (a short welcome, that the conversation is private, and the prepared question word for word) is written ahead: the founder writes it, or has the person's own model draft it from their profile, intentions, the letter and the question, and edits it. When he makes the invitation, the thread with that first message and its audio is made in the person's account, so Reflect by voice plays it at once and Reflect in text shows it. Not for me removes it while it holds nothing of theirs.
- 🧪 **A letter's link says whom it is for (experimental, off by default)** (A.159) — Behind `COHORT_V1`. When a letter's link is sent in a messenger, its preview reads "A letter for @handle" and "Written for one person. Only @handle can read all of it." instead of Loore's generic preview, while the letter is open; the picture stays Loore's. Nothing of the letter is in it, and a letter's address is kept out of search engines. Every other case (an accepted, declined or closed letter, an unknown link, the experiment off) shows the generic preview. Admin's tabs now have addresses of their own, so a reload on Cohorts stays on Cohorts.
- 🧪 **Deleted at once after "Not for me" (experimental, off by default)** (A.165, Peter, 2026-12-08) — Behind `COHORT_V1`. Under a declined invitation, "Delete my account and everything in it" deletes the account right away, after a warning that this can't be undone, when it holds nothing of the person's own: only what Loore prepared from their public tweets (the letter, the profile, the intentions, the tweets, a reflection thread they never answered). An account with anything of their own (writing, a draft, a saved reference, a payment, an invite they sent, also when a waiting "Delete all my content" hides it), with an email address, or whose content deletion is still waiting gets the standard deletion, with 30 days to undo it.
- 🧪 **The free period starts when the person starts it (experimental, off by default)** (A.178, #849, Peter, 2026-12-10) — Behind `COHORT_V1`, and only with payments on. Accepting an invitation offers a free period of the cohort's length (14 days by default). The person starts it themselves, in a dialog that appears the first time they open anything other than their letter or their first reflection; until then only those two are open, the first reflection with a limit (5 turns from the prepared question, 120 recorded minutes) at which Loore closes it in its own words. "Not now" goes back to the first reflection. No card before or during the days; at their end the subscribe page offers the subscription. The founder sets the length and sees each person's period and the funnel (counts and times only). Invitations accepted before keep their cohort's date.
- 🧪 **The same free period for people who sign up uninvited (experimental, off by default)** (A.182, Peter, 2026-12-11) — Behind `UNINVITED_FREE_PERIOD`, on top of `COHORT_V1` and payments. A person who signs up by themselves, and is let in (the waiting list from 20 new accounts a day still applies first), no longer sees the subscribe page with its card trial: right after sign-up and the terms they meet the same dialog that starts 14 days with no card ("Not now" leads to Account; nothing that costs happens before the start). Once started, the web asks the question Loore prepares for everyone ("What brought you here, at this point in your life? …"), with its audio when the one file for everyone is there, until they answer it (an ordinary Text mode or Voice thread) or skip it. Its cost counts toward the same 30-dollar ceiling, counted from the start; the daily email counts new accounts let in. The iPhone mirrors it: the same dialog, then the same question screen (Answer by voice or in text on the app's own Voice and thread screens, Not now), until answered or skipped. Since 2026-12-14 (Peter: "we decided against card before the free period") nobody gets a card trial: a person without a letter, also one whose account was prepared from the Community Archive, gets the same free period once let in. With the switch on they are let in at sign-up (the waiting list from 20 a day); with it off they join the waiting list from the first sign-up and get the same dialog when the admin lets them in.
- 🔧 **A public pricing page (in review, with payments only)** (A.185, Peter, 2026-12-11) — loore.org/pricing shows the two prices of the same Loore, Standard and Supporter, each a month plus tax where it applies, how to ask for a lower price, the free days and how paying and cancelling work, to anyone, signed in or not. The amounts are the server's settings, so they change without a new version of the page. The dialog that starts the free days on the website has a quiet "See pricing" link that opens it in a new tab. The page and its link exist only while payments are on; the phone apps, the landing page and the about pages name no price.
- 🔧 **The Beta's free period before the payment provider is live (in review, off by default)** (A.201, Peter, 2026-12-14) — "The free period dialog and the 14 day counter must work for Beta independent of Stripe." Behind `FREE_PERIODS_ENABLED` with `COHORT_V1`: with payments still off, an invited person meets the letter, the start dialog, the 14 days and the period's usage ceiling exactly as with payments on, and people without an invitation follow the same waiting list and free period. Nothing offers a way to pay: where one would be, Loore says "Subscriptions are not open yet.", and the public pricing page shows the prices. Someone whose days end before payments open keeps Loore and is told so; the day payments open, their days run three more days with the ordinary notice, then the subscription is offered. Nothing is charged by the switch.
- 🔧 **The pages say Beta when the Beta opens (in review, off until then)** (A.187, Peter, 2026-11-24) — "yes, this should all change with the Beta launch." Behind a setting the owner turns on the day the Beta opens; until then every page reads as today. Then the landing, Why Loore and Vision pages' button says "Join the Beta"; under the landing's two sign-in buttons, and in place of Why Loore's "And this is just the Alpha", one line says "Loore is in Beta. It is a paid product, with a free period to try it first."; Why Loore says who builds Loore and links his X account; and the Welcome page, on the web and the iPhone, says "Loore is in Beta — still changing" instead of "This is an alpha". No price, amount or date on these pages. The Android app and the Terms follow in their own pull requests.
- 🔧 **Intentions made the way the profile is made (admin, in review)** (A.167) — The admin's "Infer intentions" on a person's row and the letter screen's intentions step are now one run. It reads all of the person's writing that a model may read, their tweets and their private entries, in windows, as their profile is built, with the model their profile would use: their own provider's model when anything in it is private, GPT-6 Luna only when everything is public or they agreed to both providers. Then the person's own model writes the list from the windows' lists and from every version of the list the person wrote, edited or had updated in a conversation, each at the date they saved it; an older edit counts only for the lines they did not change again later. Nothing of theirs is replaced, so the admin is no longer asked first; a list the person saves while the run is out stays, and the run's list is not saved. The earlier one-call run over the whole archive and its "Run now" are gone. Nothing changes for anyone at the deploy; a run starts only when the admin starts it.
- ✅ **The issue card says the issue is public** (A.173, Peter, 2026-12-10) — When the AI proposes a GitHub issue, the card now says before the button: "This issue will be public on GitHub and will show your Loore username. Check that the text has nothing private in it." It shows on the web and on the iPhone and goes once the issue is filed.
- 🔧 **The terms and privacy text as a public page (in review)** (A.174, Peter, 2026-12-10) — Anyone can read Loore's terms and privacy text at loore.org/terms and loore.org/privacy without signing in (the second opens at the privacy section). It is today's text, unchanged; the landing page's footer and the sign-in page link to it.
- 🔧 **Write a new entry from the Log's plus, for everyone (in review)** (A.183, Peter, 2026-12-11) — The Log has a plus at the right end of its header, where References has the same plus. It opens Write New Entry. With craft mode on, the form is the one the ⋮ menu's "Write new entry" opened. Without craft mode it is the same form without privacy, AI usage, Agentic Reply and Auto-generate, and an entry written there is saved with what those controls would have shown (the account's defaults, or the last choices made in the full form with craft mode on; the simplified form itself remembers nothing, so a change in Account applies to the next entry); when that is Public, a line above Send says "This entry will be public." (Peter, 2026-12-11), in Text mode without craft mode too, so it is private or shared, replied to or not, exactly as with craft mode and nothing touched. "Write new entry" is no longer in the ⋮ menu. Web first; the iPhone and Android get the same plus.
- ✅ **Glean's switch on the iPhone** (A.147, Peter, 2026-12-04) — The iPhone's Account screen has Glean's own on/off switch, for the same accounts as the website's Account page, with the web's explanation under it. Turning it off takes away every Glean card, button and menu entry in the app at once, also on the Voice screen and the lock screen of a conversation started from the Glean card, and hides "What Glean reads"; turning it on brings them back. The line under the last source that stays on now says to turn Glean off, instead of pointing to the website.
- ✅ **Voice mode says every refusal aloud** (#651, Peter, 2026-11-12) — When a Voice turn gets no AI reply because the monthly usage limit is reached, AI usage is None, a change to the user's data waits for approval, or the thread is too long, Loore says why in one short sentence, in the replies' voice, on the web and the iPhone (also with the phone locked), so someone talking hands-free knows why Loore stays silent. The on-screen message stays. Each sentence is its own cached clip, never part of a reply's audio; where it can't be played the device's own speech says it. No numbers, no prices, nothing about buying
- ✅ **A refused automatic reply says why** (#747, A.121, Peter, 2026-11-22) — When an entry is saved with Auto-generate on but Loore may not reply to it (for example an uncapped `{user_export}` on a plan without it, or a model that is only for Glean), the same message appears on every path, on the web and the iPhone: after a typed entry with Agentic Reply off and after a recorded entry, as already after a reply in a thread. An edit that makes a thread too long for its reply shows the thread's limit on the iPhone at once, as on the web.
- ✅ **No search for an account whose AI usage is None** (#684, Peter, 2026-11-13) — Search finds entries by meaning, which sends the search words to an AI model. For an account whose Default AI usage is None, search on the web and the iPhone shows "Search needs AI" and where to change the setting instead of the search box, the server refuses the search before any model call, and the AI's own search in a reply searches nothing. An entry set to None on an account that allows AI does not turn search off. Admins keep their keyword search, which the server now refuses to everyone else
- ✅ **Keyword search answers in time and goes further on request** (A.150, Peter, 2026-12-04; web and iPhone) — Keyword search (admins) starts when Enter or the Search key is pressed, not while typing. It reads the archive newest first and answers after at most about 20 seconds with what it found, under the results a line saying how far back it looked ("Searched back to Mar 12, 2026") and a "Search further" button that goes on from there; "Searched everything" once the whole archive was read. "No results found" appears only when everything was read; a search that has found nothing yet says "Nothing yet." with how far it looked, and a failed one says "Search failed. Try again." Entries that cannot be read are skipped and counted. Nothing is stored for the search; search by meaning is unchanged
- ✅ **Limits on recording uploads and on transcription per recording** (2026-11-13) — The server holds every recording and upload to limits (the lengths Peter's, 2026-11-21; the rest far above what the apps send). A recording that has started is turned into text to its end, up to two hours of audio, whatever pauses it has; past that the rest is kept as audio, the entry ends with a note saying why, and the web and iPhone dictation say it once while recording. A recording takes audio up to about four hours (960 chunks of 15 s; pauses cut shorter ones): there the server takes no more, the recording stops on the web and the iPhone with "This recording has reached the longest Loore takes, about four hours, and has stopped. Everything before this is saved.", and the entry (and a Voice reply) is made from the audio taken, as after Stop. An account holds at most six open recordings with audio and five audio uploads waiting for their transcript; an interrupted upload continues within a day; an upload accepted at its start is turned into text up to four hours of a file, the rest kept as audio with a note. Transcription cost is recorded from the decoded audio length. Data downloads: one at a time, 10 an hour.
- ✅ **A new start counts audio still waiting for its transcript** (2026-11-13) — A new recording or upload counts the audio the account has stored or queued but whose transcription cost is not recorded yet, against the monthly usage limit and the trial's or free month's ceiling, so new starts see the account's usage at once. A start refused only because of that audio is told "Loore is still working through your earlier recordings. Try again in a minute."; it is not the usage limit, and it clears by itself. A recording that holds audio is never refused for it.
- ✅ **Back to the page after signing in** (#704, 2026-11-13; web and iPhone) — Someone who opens a shared entry and signs in from it comes back to that entry: with X (also after Cancel on X's page), and with the emailed link, also opened on another device. A new account sees its steps first (the terms; a waiting account the waiting screen). An entry that is not open to the account says so plainly ("This entry isn't shared with you"), with a link Home, instead of looking like a broken link.
- ✅ **Delete all my content** (#268, 2026-10-06; renamed in #590) — From the Account page a user can delete everything they wrote, recorded or imported and what Loore made from it (AI replies, profile, documents, references), keeping the account. The writing disappears at once, for them and for everyone else; they can restore it safely within 30 days ("Restore my writing", also in a status bar on every page), after that it is deleted forever, and what they write meanwhile stays, unless they delete all their writing again: then everything waits for one new date and one Restore brings it all back (2026-10-15). Admins can purge a user's data after seeing a dry run; it works the same way (hidden at once, the user can restore it, deleted after 30 days), and the admin can undo it until then. Cost records are kept without the person's name. **#590 (2026-11-10): renamed "Delete all my content", and a fresh start:** the account is not on hold while the request waits. Jobs that read after it see only the new content and run as for a new account (`hidden_rows.read_before_deletion` replaces the account-wide `writing_on_hold`; an account deletion still holds everything); a result read before it is dropped with its cost row written; provider batches carrying only the user's old work are cancelled at the request (their rows stay pending, so late results are collected and costed); the X bookmark connection ends at once (revoked at X); a restore makes the restored profile current again and drops the versions Loore built since, keeping a version the user saved by hand, which merges at the next update; the purge after 30 days deletes only what the request hid and keeps what came after, a new X connection included.
- ✅ **Delete my account** (#269, 2026-10-09) — From the Account page a user can delete the account itself: it is hidden at once (signed out everywhere, public pages gone, other people see its public entries as deleted), and after 30 days the account and everything in it are deleted. Email accounts confirm from a mailed link. Signing in during the 30 days offers a restore. Admins delete an account after a dry run that shows its public entries and replies to other people; the user can restore it by signing in within the 30 days, and the admin can undo it until then. Cost records are kept without the person's name; the username stays reserved for a year
- ✅ **Sign out everywhere, and sign-ins that can be ended** (A.153, in review) — A sign-in (the session and the "stay signed in" cookie) now carries a random token of the account next to its id, and the server accepts it only while that token is the account's. The Account page has "Sign out everywhere…" under the ways to sign in: after a question, every browser and phone signed in to the account is signed out, this one too; Logout in the menu still signs out only the browser it is clicked in. A confirmed change of the sign-in email ends every other sign-in (the browser that confirmed stays signed in), and so does restoring a deleted account (only the browser that restored it is signed in; a phone that held on to its sign-in through the deletion signs in again, its unsent audio waiting for that); an admin's Undo of a deletion leaves the sign-ins as they were. API tokens (the Chrome clipper) are separate and stay. Nobody is signed out by the deploy: sign-ins from before carry the id alone, keep working and get the token on their next request, until `ACCEPT_BARE_SESSION_IDS` is turned off (suggested from 2027-01-15). A sign-in link opened in a browser signed in to another account no longer switches accounts: `/switch-account` asks "You are signed in as A. Sign in with b@… instead?"; the same account, or a browser signed in to nobody, signs in at once as before, and a deleted account's link still goes to its restore question. The iPhone app signs in with the same cookies, so it is signed out by Sign out everywhere too (it has no button of its own yet).
- ✅ **The iPhone's sign-in pages stay on Loore's and X's own addresses; after sign-out the app accepts no sign-in cookie until the next sign-in begins** (A.181, in review) — Sign in with X, Connect X and the Admin page open in the app on Loore's and X's own addresses only; any other link opens in the browser (the Sign in with X sheet then says so), and the app's sign-in goes to Loore's own address only. An X account that signs in to X only with Apple or Google signs in to Loore with the email link: X shows those in a popup window, which the sheet does not show. From Logout until the next sign-in begins, the app takes no sign-in cookie, so the next launch is signed out; a sign-in that fails or is cancelled leaves nothing behind. Reaches phones with the next TestFlight build.
- 🔧 **Chrome clipper ready for the Chrome Web Store** (A.170, in review) — version 0.2.0 asks Chrome for access to loore.org only (staging and localhost became optional permissions, asked when picked in Options, and any other address is refused in code); the popup says what is sent and, with no token yet, how to connect; `extension/package.sh` builds the upload zip from the committed files; the listing texts, permission justifications and privacy-form answers are in `extension/store/`. Not submitted: Peter creates the developer account, and Loore still needs a public privacy page that covers the clipper.
- 🔧 **The Chrome clipper connects with one press** (A.175, Peter, 2026-12-10, in review) — After installing, a person clicks the extension's button and presses Connect to Loore. Loore opens, asks them to sign in if needed, names the account, says who reads saved pages, and connects when they press Connect: the extension gets its own token, listed on the Import page as "Chrome clipper, connected <date>" and revocable there. Nothing is copied or pasted; a pasted token still works under Advanced in the extension's Options.
- 🔧 **With External references off, the clipper saves nothing and saved references are not indexed or read for the digest** (A.177, in review) — With the Account switch "External references" off, the Chrome clipper saves nothing: a press shows "External references are switched off in your Loore account. Turn them on in Account to save pages." in the extension, and Options' Test connection says the same. Loore does not index the account's saved references or read them for the nightly digest, and the AI neither reads nor writes the digest in conversations; what was saved stays on the References page, and its search finds what was indexed while the switch was on. Turning the switch on again resumes the clipper, the indexing and the digest. The text under the switch (web and iPhone) says so.
- ✅ **Semantic neighbours panel removed** (A.209, Peter, 2026-12-15, in review) — The panel of semantically near entries beside an open entry is removed (Peter, 2026-12-15: "pls also make a PR that will remove the semantically near previews"). Only admins saw it, on windows at least 1200 px wide, and only for an entry that had an embedding. Gone: `SemanticNeighbors.js` and its use in `NodeDetail.js`, the route `GET /api/search/neighbors` and its tests. Kept: embeddings, the search index, Cmd+K semantic search, the agentic search tool, Commons and Glean.
- 🔧 **The Loore Clipper's privacy page** (A.206, 2026-12-15, in review) — `https://loore.org/clipper-privacy`, the page the clipper's Chrome Web Store listing names as its privacy policy: what the extension reads and when, what it sends and to whom, what it keeps in the browser, its permissions, what connecting creates, what Loore does with a saved page, when a saved page reaches OpenAI or Anthropic and what stops it, deleting, the contact address, and Google's Limited Use statement as its last paragraph. Public and signed out, in the frame of the public terms page. The extension's Options page links it (version 0.3.2). The wording is a first draft of facts checked in the code; the final wording is the owner's.
- 🔧 **Your public tweets, when Loore has them** (A.202, Peter, 2026-12-14, in review) — A person without an invitation who signs in with X is asked "Your public tweets are in the Community Archive" right after starting their free days, and only when Loore found them: with a profile (and intentions) the lab drafted, or the tweets alone, from which Loore drafts the profile. A Yes waits until they are in, then the first question follows, so the first reflection already knows the person. "Not now", or nothing found: the question at once, and Home says once that the account is new and empty and where to import what the person already wrote. Web and iPhone.
- 🔧 **Your tweets alone, when your own writing comes first** (A.208, Peter, 2026-12-15, in review) — "when a bundle is refused for own writing, fetch the tweets alone. It gives the person what they said yes to". A person who signs in with X and already wrote in Loore (or uploaded their X archive) is now asked about their public tweets when the Community Archive holds them, instead of not being asked. A Yes brings in the tweets alone, as private entries: the profile and intentions prepared in advance are not loaded. The person's profile is rebuilt as after any import of older writing (as after uploading their X archive), reading all their writing, the tweets included; an edited profile is merged back in by the rebuild. Tweets already in the account are not brought in twice and keep their settings. Where the archive does not hold the tweets, the person is told to upload their X archive, as before. Web, iPhone and Android.
- 🔧 **What a new person met on the Beta path, fixed** (A.188, 2026-12-12, in review) — After the free days end, the letter and the first reflection stay readable, as the start dialog promises; only a new turn asks for a subscription. One Markdown or text file imports on its own, on the web and the iPhone. The subscribe page asks "Did someone prepare a Loore account for you?" only of an empty email account that came through no letter. The start dialog's note says what "Not now" does from where it opened. The delete dialog says only what is true for the account. Loore's prepared first message is labelled Loore. A note from a zip keeps its own time. `/privacy` is headed "Privacy". Admin's Cohorts row counts turns as the limit does. Staging can switch payments and the free days on.
- 🔧 **What a new person met in the iPhone app, fixed** (A.190, 2026-12-12, in review) — Send stays above the keyboard while writing, and dragging the text down closes the keyboard. Account says until when the free days run. In their last three days a quiet line at the top of each page says when they end; after the end the app says they have ended. No price and no way to buy appear in the app. Before the start, "Open your letter" opens the letter in Safari, and the screen says when the first reflection is complete. References on the iPhone explains how to save a page with the share sheet instead of the Chrome clipper's install. The sentence above "Delete my account…" says "at once" only where it is true (web and iPhone). The sign-in screen links "Terms & privacy". Dates of a deletion read "10 January 2027".
- 🔧 **A review account for the stores' reviewers** (A.207, Peter, 2026-12-15, in review) — "We'd need to create a subscription level: test, that has no AI usage and can't turn it on." A reviewer from the Chrome Web Store (later Apple's and Google Play's) signs in at `/review-sign-in` with a username and a code, without a mailbox, to one account that uses no AI, keeps everything private and can change nothing outward-facing; the clipper connects and saves pages there as anywhere.
- 🔧 **The first visit, fixed from user stories of it** (A.203, 2026-12-14, in review) — An invited person reads their letter with no terms screen in the way: under Sign in with X a small line links Loore's Terms and Privacy, and starting the reflection agrees to them, as a line under the cards says; every other page asks for the terms as before. The sign-in card says "Sign in to Loore" and names both ways in; on the way back to a letter it offers X only, since the letter is tied to the X account. After the free days end, the letter's card says "Read your reflection". Saving a reference says when External references are off, and a replayed reply sounds as good as its first play. Changed on 2026-12-14 after Peter's listening: dates stay as they were on the web (timestamps "2026/12/14 09:05", dates in words month first); the simple writing form says nothing about Loore's reply; a new entry starts from the account's default privacy and AI usage, with or without craft mode, instead of the last-used values; the clipper card links to the Chrome Web Store once `CLIPPER_WEB_STORE_URL` is set.
- 🔧 **A prepared account without a letter is told where its tweets came from** (A.210, Peter, 2026-12-15, in review) — A person whose account Loore filled from their public tweets before they arrived, and who got no invitation letter, reads once on Home (web, iPhone, Android): "Loore started your account from your public tweets and drafted a profile and a list of intentions from them, so that you begin with your own words. No other user can read them. If you do not want them, "Delete all my content" on the Account page removes them." with a link to Account and "Got it". An invited person is not told: the letter told them. Nothing is asked.
- 🔧 **Text Mode from Voice stays in the conversation** (A.211, 2026-12-15, in review) — On the Voice screen, Text Mode opens the conversation's thread page: the turn's reply from the moment the server names it, also while it is still being written and already being spoken, else the last reply, else the thread Voice was opened on. Only a conversation with nothing saved yet opens a fresh Text mode. Before, Text Mode waited for the reply's finished text, so a press while hearing the start of a reply (spoken while written, #367) opened a fresh Text mode, and Voice opened from a thread opened a fresh Text mode until its first reply was written. Web, iPhone and Android.
- 🔧 **An account that keeps to Anthropic is told which three things still use OpenAI** (A.213, in review) - In the both-providers question (after "Replies use your default model either way.") and under Background tasks on the Account page (web, iPhone, Android), an account whose own provider is Anthropic also reads: "Three things use OpenAI whichever you choose: turning recordings into text, reading text aloud, and Glean with its default model." An OpenAI account sees nothing new. (A.224 replaces the sentence: Glean no longer uses OpenAI for an account kept to Anthropic.)
- 🔧 **Prices of 16 December and the sentence on what a level includes** (A.214, 2026-12-16, in review) — Supporter and Reduced have new default prices (the owner's decision of 16 December; Standard unchanged, tax on top, Supporter's usage ceiling now equals Standard's; Supporter's description says the same Loore with the same limits). The public pricing page and the subscribe page say once, for every level: replies come from the strongest models of Anthropic or OpenAI, whichever the person chooses, with no daily or weekly limit on messages. Web only; the phone apps name no price. The pricing page also opens with a list of what every level includes (seven items under "Every level includes"). New amounts reach Stripe when the catalog is synced by hand.
- 🔧 **Glean's News and World risks for everyone, from the day the Beta opens** (A.215, Peter, 2026-12-16, in review) — "I want this to be open to everyone when Beta releases", "not tested, just available". Two server settings, off until that day: with the first, every account that may use Glean gets News; with the second, World risks too (its own switch, separate from News, off by default). Glean is then on by default also for an account without X or Community Archive data: the Glean card on Home, "Glean" in its threads and "Glean for this reflection" read the day's tweets, or the last day of news once the person picks News, against what the person said, their profile and their intentions. Every source is ticked by default, People (the tweets) too (Peter, 2026-12-22). Account's "What Glean reads" lists the sources the account can have, on the web, the iPhone and now Android, and the helper above it names the sources instead of the tweets. Nothing else changes: AI usage None still means no request, the account's spend ceilings still apply (before a glean starts, its whole estimated cost is checked against each of them), Glean off and an unticked source are respected, and the model is the person's choice or Glean's default.
- 🔧 **iPhone: the composer no longer cuts its text off above the box's end** (A.216, 2026-12-17, in review) — "There's an unnecessary cutoff of text on the iPhone app." In Text mode on a phone the size of an iPhone 11, with the keyboard up, a long text stopped about one and a half lines above the end of its box, cut through a line, and the box's bottom ran under the Send row. Now the text fills the box down to its padding and scrolls inside it, the caret's line stays in view, and the box's bottom border shows above the Send row with a small gap. "What's on your mind?" and a sheet's title stay where they were (on a phone as small as an iPhone SE, Text mode's box takes the space above the keyboard and the question scrolls away while typing); in a thread the reply box still takes the visible part, as before. Not focused, a long text shows all its 18 lines (12 in a thread).
- 🔧 **References' "?" without its circle, and the review sign-in lands on References** (A.217, Peter, 2026-12-17, in the merge train of 2026-12-18) — "could you make the question mark icon subtler? No circle around it." The "?" beside the References title is a plain question mark in the muted text colour, on the title's baseline, brighter while its explanation shows (web, iPhone, Android); its tap area, name and explanation are unchanged. After the review sign-in the reviewer lands on References instead of the Profile page ("So that the review of the chrome extension goes smoother"), with the terms dialog over it first; every other sign-in keeps its destination.
- 🔧 **Microsoft's voice, off by default** (A.238, Peter, 2026-12-29, draft PR) — One server setting gives everything that speaks (Voice, reading aloud, the announcement clips) a voice made only for reading: Seraphina, one voice for 90 languages and variants, told which one each text is in. Loore finds the language on its own server. The engine has spoken with the real service once, with invented texts. Nobody's texts go there until the owner switches it on, and people are told before that (docs/SPEECH-AZURE.md).
- 🔧 **Loore's voice, chosen by each person** (A.259, Peter, 2026-12-29, in review) — On the web's Account page a person hears 115 voices say the same words and picks the one Loore reads to them in; the phone apps lead there. Who never chose hears Loore's default. What was read keeps its sound, a reading under way is finished in its voice. There once Microsoft's voices read (docs/SPEECH-AZURE.md).
- 🔧 **Other languages in a text, marked in the text itself** (A.260, Peter, 2026-12-29, draft PR) — A quotation, a title or a phrase in another language is pronounced in that language, also a short one that Loore's own look at each sentence can't tell. The model that writes a reply says where, and a person can do the same in their own entries: `<lang cs>…</lang>`. The marks show only in the edit window. Foreign words of everyday speech ("fresh start" in a Czech sentence) stay as they are. They are heard only with Microsoft's voice (docs/SPEECH-AZURE.md).
- 🔧 **The letter says which part Loore wrote from the person's public tweets, and what else it prepared** (A.218, Peter, 2026-12-17, in the merge train of 2026-12-18) — "I wouldn't place it into the main text, more like another preview." The line "This is what Loore wrote to you based on your public tweets:" stands right before the part written for the person, and "public tweets" in it carries a note like the one on "Reflection" (hover, keyboard focus or a tap): "From your public tweets Loore also prepared a first profile, a list of intentions, and a special question for you, so that your first reflection is better grounded. After you sign in you can read them, correct them, or delete them." Peter's wording; the PR lists what is not true as written. The letter's stored text and the prompts do not change, and a letter without that part has neither the line nor the note.
- 🔧 **The empty-account notice on Home is a dialog** (A.219, Peter, 2026-12-17, in the merge train of 2026-12-18) — "the card's text is good, but it should be a modal, instead. This is out of Loore's style". The same words in the app's own dialog (the free period's look on the web, the dialog card on iPhone and Android): "Your Loore is new and empty." as its title, the rest as its text, then "Import" and "Not now"; a click or tap beside it, Escape or Back is "Not now". When it shows and how it is remembered are unchanged (once, and the server is told). It waits while another dialog is open (the terms, the updates, the both-providers question). Web, iPhone, Android.
- 🔧 **The first reflection's prompt is the invited person's to edit** (A.220, Peter, 2026-12-18, in the merge train of 2026-12-18) — "make it editable the same as other prompts", and in the thread too. On the Prompts page the person sees their own filled prompt (their letter and question in it) and edits it like any prompt: versions, history, revert, and "default" is their own prompt as Loore made it. A thread made after the edit starts from it; the thread that exists keeps its prompt. In the thread the prompt stays collapsed and is edited for that thread only, before the free period starts too. The founder still reads the template and cannot change it there. Web, iPhone, Android.
- 🔧 **The empty References page names the Loore Clipper** (A.221, 2026-12-18, in the merge train of 2026-12-18) — web, with `clipper_web_store_url` set, adds "In Chrome, the Loore Clipper saves the page you are reading with one key press." (the name links to the store); iPhone and Android add "On a computer, the Loore Clipper for Chrome saves the page you are reading with one key press." as plain text, and decode `clipper_web_store_url`; no separate changelog section (Peter, 2026-12-18): the announcement joins the Beta announcement to alpha users.
- 🔧 **The pricing page's levels side by side** (A.222, Peter, 2026-12-18, in the merge train of 2026-12-18) — "I was expecting a side by side … that's how it's usually done." Each level is a card: its name, one line, the price per month with the tax note under it, and a checklist. Standard lists what every level includes, starting with the free days (the rest of what is said of them opens in a card, as the notes on the invitation letter do) and the replies from the strongest models, and says of References that you can think a saved page, post or PDF through with Loore; Supporter says "Everything in Standard, and:" with two items of its own: that you make Loore's larger vision more likely (linked to the vision page's "Find your people" step) and that you support the reduced subscriptions of people who can't afford the Standard price. On a phone the cards stand one under the other. Web only; the phone apps have no pricing page.
- 🔧 **The pricing page's third card, Reduced, and a line that prices may change** (A.223, Peter, 2026-12-21, draft PR) — Reduced is the first card, paler than the others (dashed border, no fill, muted tones) and built as they are: name, "The same Loore as Standard, with the same limits.", "$15 / month" with the tax note, and four one-sentence items (what Loore is for, that it should not depend on what you can afford, "write to us for a code" as a mail link, no proof needed). It replaces the separate "Need a lower price?" line on the pricing page. Amounts on the page drop the "US". A small footnote under the cards says prices may change and that a subscriber's price changes only after an email.
- 🔧 **The account's defaults for a new entry are up to date on every device** (A.254, 2026-12-25, in review) — Default privacy and Default AI usage set on one device are read again on the others when the app or the page is in front again, and when a new entry's form or Voice opens. An open form follows them where nothing was picked by hand; one that already holds text, a recording or an audio file takes only a stricter default, never a more open one, also when its text is opened again on the same device. Replies keep their thread's settings and edits their entry's. Web, iPhone and Android.
- 🔧 **Glean on Haiku for an account that keeps to Anthropic; Luna or Haiku for everyone but the admin** (A.224, Peter, 2026-12-21, draft PR) — "We should make Haiku the Glean default model for users who want only Ant." An account that answered the both-providers question with "keep to Anthropic" gleans on Haiku 5.5 by default (People, News, World risks); one kept to OpenAI, and every account that never answered or answered "both", keeps GPT-5.6 Luna. The Glean picker offers every read model to an admin only; everyone else, kept accounts too, picks "Luna" or "Haiku" (no versions), per run, and the server refuses any other model. An earlier run on the other provider never becomes a kept account's default. The note for an Anthropic account (both-providers question, Account page, web, iPhone, Android) now reads: "Two things use OpenAI whichever you choose: turning recordings into text and reading text aloud. If you keep to Anthropic, Glean uses Anthropic's Haiku, and search by meaning is off, because search data is computed by OpenAI." A Glean on Haiku stays under Haiku's 100,000-token price step as before (#743); a News or World risks Glean with no room under it now gets the model's sentence too.
- 🔧 **An older answer doesn't undo a change on an entry's page** (A.252, 2026-12-25, in review) — On the phones the page of an entry asks for its entry again whenever it is shown again. When something was changed there before the answer came (an edit, a ticked checkbox, a pin, a deleted reply, a decision on a waiting change), that answer can hold the entry as it was before. It is not shown: the page keeps what it shows and asks once more. With it: Android's technical log of recordings (no audio, no words) is deleted at every sign-out, as on the iPhone.
- 🔧 **Alpha accounts into the Beta: the month by list, the others on the waiting list** (A.225, Peter, 2026-12-21, draft PR) — "pls make it run without payments on and take a list of accounts for which it will apply. also, possibly a separate command, should make all other alpha accounts Beta, but on waiting list." `flask alpha-free-month --ids` gives the alpha testers' month to the accounts named, whenever the Beta's rules apply; while no payment can be taken nothing offers a way to pay, and a month that ends then stays open until payments go on, then runs 3 more days, as an invited person's free period. `flask alpha-to-waiting-list` moves every other alpha account someone used to "free" on the Beta's waiting list: it signs in, reads, writes, exports and deletes its own writing, with no AI and nothing billed, and sees "Loore is now in its Beta, and your account is on the waiting list. Your writing is saved: you can read it, export it or delete it. AI replies are paused until you are invited." (web, iPhone, Android). An invitation for its X handle gives it the invitation's free period as to anyone invited. An account that comes in by an invitation is shown no What's new announcement dated on or before the day of its acceptance, one on the waiting list none, and one moved there nothing dated on or before its move however it is let in: the Beta's announcement reaches accounts made on or before the opening day that were not moved and did not come in by an invitation (the testers with the month included).
- 🔧 **A live call with Loore** (A.229, #153, in progress, off by default) — The person only speaks. Loore answers aloud at a pause with the thread's own chat model, stops when they speak again, waits when they are not finished, and knows how much of an interrupted answer they heard. What is said is kept as an ordinary Voice thread, private as in Voice, which can be continued by voice or text. Web first; `docs/LIVE-CALL.md`. A "mhm", a cough, typing or a knock doesn't end Loore's answer (2026-12-23). The iPhone app follows, on branch `feat/live-call-ios`: the same rules ported and checked against the web's own recording, a call in the background with the lock screen, and a place to choose where the sound goes. The Android app has the same, on branch `feat/live-call-android`.
- 🔧 **A Home of one's own** (A.234, in review, off by default) — A person says or writes what they would rather meet when they open Loore, and the model that answers them writes that page. It works with their own intentions, entries and to-do list, opens a recording under a question of theirs, and can send nothing out of Loore. They see it beside the page they have, keep it or not, and go back to any earlier one or to Loore's own Home with one press. Spec: `docs/OWN-HOME.md`.
- 🔧 **The ways out on Android's Terms screen** (A.250, 2026-12-25, in review) — Below "I Agree" the Android app says "Not ready to agree? You can take your writing with you, delete your account, or sign out, without agreeing.", with a button for each, as the web and the iPhone do. The export opens the phone's share sheet with the file, a sign-out asks first when audio still waits on the phone, and the deletion is the Account page's.
- 🔧 **Small repairs around the Terms screen and the deletions** (A.251, 2026-12-25, in review) — An account still waiting to be let in can't export, so below "I Agree" it reads "Not ready to agree? You can delete your account or sign out, without agreeing." (web, iPhone, Android). Everybody else reads the same as before, an alpha account moved to the waiting list too: it can export. The dialog or sheet that deletes the account or its content stays open until the server has answered, and "Keep my account" and "Keep my content" are off until then, so that a failure is seen (web, iPhone, Android). On Android the confirmation of the emailed link goes on when its sheet is closed. On the iPhone an export or an entry's audio that arrives after its person has signed out is not kept.
- 🔧 **One way to speak** (A.258, in review, off by default) — Record on the Voice page is the live conversation, and Stop means "answer now", as before. The usual recording runs along, so nothing said is lost when live breaks or the page closes. "Just listen", in any words, and Loore is silent until Stop. The first reflection is live as well. An answer that was spoken over ends in the thread where the person spoke; what Loore had not said yet stands below it, marked as such. Stop ends the reflection: when Loore has answered in the conversation, it says one to three closing words, notes down what matters in silence, and asks nothing (2026-12-30).
- 🔧 **Unread changelog sections before the Terms, the Terms after** (A.226, Peter, 2026-12-21, in review) — "Could we change the Terms to be shown after the changelog?" When the Terms change and an announcement explains why, a returning person reads the announcement first; closing it (Got it, Later, or any other way) brings the Terms, which still have to be accepted before anything else of Loore opens. Before the Terms the window holds only the changelog: notifications and questions from the developer come after them, without the sections already shown. Nothing unread, or a first visit: the Terms first, as before. Web, iPhone and Android. On the web a link in an announcement opens in a new tab, and the announcement stays open, unread, where it was.
- 🧪 **Introductions: the intention market's first form** (A.228, Peter, 2026-12-22, branch `feat/find-your-people`, off by default) — A person asks Loore to look for somebody whose intention moves theirs forward while theirs moves the other's. Only intentions people published are compared; for people of the Community Archive, who are not on Loore, the intention is Loore's guess from their public posts. At most three introductions a week, often none: what the two could do together with a first step this month, what each would have, what may not fit, and then who the other one is. The other person hears of it only when the first one asks to be introduced, and says yes or no; after two yeses Loore opens a thread that no other user can read, with the two texts at its start (2026-12-23); where one of them has no Circles, both read how to reach the other instead. A person gets one request at a time; whoever asks reads that theirs may have to wait. Either of them can think about it in a private entry first, with the introduction attached. Loore writes to nobody outside Loore; the person can, with a message Loore drafts if they like and a page for that one reader, who can say yes, no, or "leave me out", which holds for every user and for good. On the Intentions page the person endorses or deletes what Loore inferred, publishes a single intention in their own words, and turns the search for people on or off; it is off until they do. Specification: `docs/INTRODUCTIONS.md`.
- 🔧 **Errands: Loore does a piece of work that belongs to an intention** (A.240, 2026-12-23, off by default, in review; spec: `docs/ERRANDS.md`) — When something the person wants is waiting for something that can be looked up, a reply ends with one sentence ("I could find out ...") and "Write the note". Loore asks up to two questions and writes a note; the person sees the whole text that would go out and what was left out of it, changes it and sends it. Whoever goes searches the web and knows only that note. The answer is read once more against its pages before it comes. The result comes back into the session as an entry (the answer, how sure it is, every claim with its page and the sentence in it, looked up by code, what wasn't found, a draft), and directly under the answer Loore's own words on what it means for the person, from a request without the web. No push, no email, no count. Web, iPhone and Android.
- 🔧 **ElevenLabs as a third speech engine, off by default** (A.237, 2026-12-23, draft) — One server setting gives everything that speaks (Voice, reading aloud, the announcement clips) a voice that does not depend on OpenAI: English, German, Czech and Slovak read by the same voice, the first sentence in 0.3 to 2 s. What ElevenLabs keeps of a reading is deleted when the job ends, or later when that fails. Not switched on before people are told who gets the texts. A long reading looks at its entry's AI usage before every part. docs/SPEECH-ELEVENLABS.md.
- 🔧 **Hours of speech in one recording** (A.249, 2026-12-25, in review) — No recording ends or loses anything at an hour, or after a pause, however long. Two hours of one are turned into text and four are kept, as before, now counted by the length of the audio, so short pieces (a page in the background, many pauses) end nothing early. That the text ends at two hours is said at that moment, with the sound. On the web, what is recorded while nothing answers or after the sign-in has ended stays in the browser and is sent when it can be, also by a later page; one sentence says so, with one sound. When the browser's recorder fails it is started again, else the page says at once that recording has stopped. The phones say with the sound and a notification that the sign-in has ended and that the audio is kept. When the text isn't there a minute after Stop, each app says so once, with the soft sound: what was said is saved, Loore keeps trying, and one needn't wait. A stopped recording always gets its entry, also when the server's task that makes it is lost.
- 🔧 **What is written while Send waits for its answer stays** (#1014, #1024, #1029, A.246, `docs/DRAFTS.md`, 2026-12-25, in review) — The answer to Send belongs to the text that was sent. A text or a setting changed since stays in its form, or in the form closed and opened again, as a draft with its settings, and Send saves it as an entry of its own; one line says that the first text is saved. Each open form has a draft of its own, so a save never goes over a text its form hasn't shown, from another device either: the other one is offered below the form, to copy or to discard. A dictated text that waits unsent stays too when somebody types in a form that was open before it, also in an installed app. A form that can't load the draft says so, asks again by itself and can be written in meanwhile. What was typed last is saved when the form closes or the page is left; without a connection it stays in the page, the next form there goes on with it, and the browser asks before the tab is closed. A recording left behind that can't be turned into text is offered again, and the form can be used for another text meanwhile. Server and web; the iPhone and Android follow.
- 🔧 **A form opened again keeps the settings chosen with its draft** (A.245, 2026-12-25, in review) — The privacy level and the AI usage a person chose by hand for a new entry, a reply or an edit are kept with the text's draft and come back with it. A choice counts at once, also after the last letter, while a dictation runs, and before its text is in; the dictation goes on to its end and can be stopped whatever is chosen. What was not chosen follows the account's default, the thread or the entry, as they are when the form is opened. Where one of them became stricter since, the stricter setting stands. The two pickers show what will be used, with craft mode off too when a draft brings a setting. "Discard draft" and Send forget the choice with the draft, but not while a recording runs or is turned into text: its text comes with what was chosen for it. A recording whose text could not be made waits at its place; what is chosen in the form after that reaches it only where it is stricter. An open reply form follows the entry above it when that is edited on the same page. The same branch repairs the start of a recording on the web (#1032): when Loore gives no answer or can't answer, Voice is ready again at once and says in one sentence, on the screen and aloud, that the recording didn't start. Server and web; the iPhone and Android follow in the same branch.
- 🔧 **Spoken words are kept when a recording is touched from two places** (A.247, 2026-12-25, in review) — A piece of audio that reached Loore after its recording had ended, or after another device had gone on with it, was thrown away by the phone. Now it is kept: in the recording, at the place where it was spoken, while the recording is open; else in a recording of its own, which Voice and the writing form offer with one sentence that says what it is. What comes late of a recording the person discarded, or whose entry they deleted, goes to no model before they continue it; it keeps the privacy and the AI usage of its recording. A recording that is paused stays with the device that holds it. Another tab or device can take it over by hand ("Continue here", or "Leave it there", which deletes nothing). Voice offers every unfinished recording, one after the other, and the text of a finished one that is loaded into a form again is sent with its audio. A text that was typed beside an unfinished recording is in the form again, and the recording's words go after it (#1027). What the person changes in the box while the rest of a dictation becomes text stays. The words of a recording never stand in a form, or in its draft, with a more open privacy level or AI usage than the recording's, unless the person chooses it. Server and web; the web's recorder comes with the branch for long recordings, the iPhone and Android follow. Phone apps that are installed today lose less, because the server alone can keep most of it.
- 🔧 **The iPhone's Account has Sign out everywhere, Delete all my content and Background tasks** (A.193, 2026-12-13, in review) — The three parts of the web's Account page the iPhone lacked, with the web's sentences and behaviour. Sign out everywhere asks first, then ends every sign-in of the account, the phone's too, and the app shows its sign-in screen. Delete all my content has the web's section, its dialog with every warning and the typed username; the content can be restored on Account, and while a deletion waits every other page says so with "Restore my content". Background tasks lets the person choose whether Loore's background work uses both Anthropic and OpenAI or only their default model's provider. No price appears in the app.
- 🔧 **The web's first-visit fixes, on the iPhone** (A.198, 2026-12-14, in review) — The sign-in screen says "Sign in to Loore" and names both ways (X, or a link sent to your email), and says that signing in to X with Apple or Google does not work inside the app yet. The free-period dialog says "You can read your letter and your first reflection either way." A poll's "Drafted by" names the model that wrote the draft. The usage limit's message says until when new AI requests are paused. Save a reference says when External references are off, with Account one tap away, and an audio file uploaded from the simple writing form gets its reply. Changed on 14 December after Peter's listening: dates stay month first, as on the web ("Dec 14, 2026"); the simple form has no "Loore will reply to this entry." line; every new entry starts from the account's default privacy and AI usage, with or without craft mode, never from the last values used; the Log has the web's header "Log | References", which switches between the two; the share sheet has only Close; the waiting list says "You are on the waiting list".
- 🔧 **iPhone recordings through a Bluetooth headset keep the whole voice** (A.197, Peter, 2026-12-14, in review) — Recordings made through a Bluetooth headset had parts of the voice turned down within words. Peter compared the iPhone's recording setups by ear, and the app now records in the setup that kept the voice whole. The headset's microphone stays the one in use, and a recording still pauses when the headset goes away.
- 🔧 **External references on for everyone, with the Beta** (A.186, Peter, 2026-12-11, in review) — "I want everyone to be able to save references and make them searchable." Once the owner turns the setting on with the Beta's legal pages, every new account starts with External references on: the Chrome clipper and the iPhone share sheet save, saved references are indexed for search, the nightly digest reads them, and the AI can search them. Accounts that exist then are switched on once by a command the owner runs (a dry run first), except accounts whose person turned the switch off, as far as Loore can tell. The switch stays on the Account page and off means what it meant: AI usage None still sends nothing, and an account that keeps its writing with one provider other than OpenAI still gets no search index. The switch no longer counts as a sign that someone used an account prepared ahead of them. The text under the switch, on the web and the iPhone, no longer ends with "Experimental." (Peter: "It's no longer experimental, I've been using it for months").
- 🔧 **Reading a reference aloud follows the account's AI usage setting** (A.189, in review) — A saved reference has no AI usage setting of its own, so the account's Default AI usage decides: with None, Loore makes no new speech of a reference and says why ("Your Default AI usage is set to None, so no speech can be generated. You can change it in Account settings."), and the speaker on the reference is off as on an entry set to None. Speech made before still plays. On the web and the iPhone. Opening a saved reference in a reply follows the same setting: with None, the AI does not open a saved reference on its own and says why.
- 🔧 **An account prepared in advance that nobody has used gets the owner's models** (A.199, Peter, 2026-12-14, in review) — "The hard line should be whether the account has already been used by a user, or whether it comes from a prefill." While nobody has used an account Loore prepared from a person's public posts, GPT-6 Luna reads its writing in windows and Opus 5.5 merges them, for its profile and its intentions, also when it was loaded from prepared material. Once a person has used it ("if a user has used the account, we need to respect their choices"), their own rules apply as before: their provider only, unless they agreed to both (an Anthropic account gets Haiku 5.5 for the windows). Loore decides this from records only, never from the writing, and counts any doubt as used: a sign-in, a setting the person chose, anything in the account Loore did not put there. The first sign-in takes effect at once, also during a build: nothing more goes to the other provider. Every sign-in is now recorded before it starts.
- 🔧 **AI usage None: nothing new is asked of AI, and what was made before still plays** (A.200, Peter, 2026-12-14, in review) — "account ai usage None means no AI requests go out. Already created AI content should be able to be viewed / heard". With an entry, a reply or a profile version set to None, or the account's Default AI usage set to None, Loore makes no new speech and starts no Voice turn. Speech made before and the person's own recordings play and download on the web and the iPhone; the speaker is off only where nothing is stored, and a tap that would need new speech says why and sends nothing. While the account is set to None, nothing goes to an AI even under entries marked Chat or Train: no reply, no transcription, and the writing form offers only None (an entry keeps its mark for when the account allows AI again).
- 🔧 **Every edit of the profile is kept until the profile holds it** (#619, A.248, 2026-12-25, in review) — An earlier edit could vanish when a person edited the profile while a rebuild was under way, or saved a form that had been open since before it. Now every version a person saved is in the profile they see, or it waits and is merged into it; only they end that, by changing the same words again or by going back to a version from before the edit. While an edit waits, the Profile page says so: "Some of your edits are not in this version yet. The next update adds them." Server, web, iPhone and Android (`docs/design/profile-batch-processing.md`).
- ✅ **Pre-filled accounts nobody claimed are deleted** (#685, Peter, 2026-11-13) — When Loore opens an account for someone ahead of them and fills it with their public posts, and nobody signs in to it, the account is deleted with everything in it 90 days after it was pre-filled (preparing it again starts the 90 days again). Signing in before then makes it theirs for good; someone who comes later signs up as new and keeps their handle. Material kept outside Loore accounts is not touched. Ships as a dry run the owner reads first; an admin can keep accounts longer, one or many at once, and inviting someone keeps their account for the invitation's 30 days.
- ✅ **The names of your artifacts are yours** (A.112, Peter, 2026-11-20) — The admin Activity tab groups user-created artifacts into one anonymized count: how often they were opened and how many different artifacts that was, as in "user-created x5 (2 artifacts)". Only the artifacts Loore itself defines (memory, scratchpad, predictions, AI preferences, intentions, todo, profile, recent context, the saved-references digest) appear by name. Error reports name the artifacts page and the artifact routes without the artifact's name.
- ✅ **Names removed from records written before that change** (A.113, 2026-11-21) — Views and last-visited addresses recorded before A.112 still held the names users gave their artifacts, though nothing showed them any more. The admin command `flask artifact-names-cleanup`, run once after the deploy, removes them (a dry run first, then `--apply`). The Activity tab shows the same counts before and after, except that an artifact viewed both before and after A.112 and deleted since counts once instead of twice; its views are deleted with it. Accounts whose content or account deletion is waiting are left for a later run.
- ✅ **iPhone Voice: the length messages stay until dismissed** (A.117, #736, Peter, 2026-11-21) — In the iPhone's Voice mode, when a recording reaches the longest Loore takes (about four hours) and stops, the message stays on screen until the person dismisses it, the error sound plays, and a notification with the same words is posted, because Voice is often used hands-free with the screen off. The reply made from the recording still plays, and the message is still there afterwards, also after the app was in the background. Past two hours of audio, iPhone Voice now also shows the one-time message that the rest is saved as audio but not turned into text, in the same lasting way, without a sound (as on the web). The web and dictation keep their ten-second messages.
- ✅ **Audio you recorded on the iPhone is not lost to a sign-out** (#763, #754, A.122, 2026-11-22) — When Loore stops accepting the phone's sign-in (after 30 days, or when the account's deletion was scheduled on another device), the app signs out on its own. Audio that had not reached Loore yet now stays on the phone, tied to the account it was recorded under, and uploads when that account signs in again; it is never sent under another account. Logging out yourself first says that such audio would be deleted from the phone, with the choice to stay signed in. "Continue recording" on an unfinished recording whose last pieces are still on the phone numbers the new pieces after them and sends the old ones first, so nothing is written over. When the account is deleted (on the phone or elsewhere), that audio stays while the account can still be restored: a restore and sign-in uploads it, and it leaves the phone when the 30 days end (#777).
- ✅ **iPhone: leaving a recording keeps everything said** (A.123, #753) — Leaving the Voice screen while recording, or closing a writing form while dictating, no longer loses the last seconds (up to 15). Everything recorded is kept, and Voice offers the unfinished recording to continue or discard as soon as its last piece has reached Loore, instead of 45 seconds later. Closing a writing form now stops its dictation; switching tabs or opening another screen over the form does not. A Record tapped by accident (under 2 seconds, nothing recorded before) is not kept.
- ✅ **iPhone: an old unsaved edit never replaces newer text** (A.124, #761) — When you edit an entry on the iPhone and leave without saving, and the entry changes afterwards (a checkbox ticked on its page, an edit on another device), opening Edit again shows the entry as it is now. Your unsaved edit is shown below it with its date, to use instead, copy from, or discard. If you type in the entry's text instead, both texts are kept until you choose: the next time you open Edit, your new typing loads and the older edit is still shown below it. Before, the old edit silently took the entry's place in the form, and saving it undid the newer change.
- ✅ **The waiting page says Beta** (A.126, Peter, 2026-11-23) — The page an account sees while it is not let in yet says "Loore Beta" on the web and on the iPhone. It names no opening date: the date is not final (Peter, 2026-11-24).
- ✅ **Your prompt is public only when both your default and your message are** (A.128) — A Text-mode thread starts with a prompt entry: your prompt text, with the versions of your profile and other documents it was started with. A new one is public only when the default privacy on your Account page is Public and the message you write under it is public; otherwise it is private. Voice and Glean prompts stay private. Making a thread public "with all my replies" includes its prompt entry, and you can set the prompt entry's privacy on the entry itself. Public pages, your public profile, the feed and the Commons show a thread by your first public message, never by the prompt text: a thread with a private prompt is listed from its first public message, which has its own address, and one with a public prompt is listed with your first public message under it on its card (a recording once its transcript is ready). A public prompt with no public message of yours under it is not listed; it can still be opened by its link, and your Log shows the thread by your first private message in it. When you continue in Text mode under a public entry of yours, your public messages still show inside that thread for everyone; a private prompt entry between them shows only to you.
- ✅ **The default model is saved only when you pick it** (A.131, #785) — Opening Account on the web no longer saves the model the picker shows into an account that chose nothing, so a later change of the default reaches that account. Models already saved stay.
- ✅ **Voice continues a conversation on its own model** (A.132, #784, Peter, 2026-11-24) — A Voice turn in an existing thread is answered by the model of Loore's last reply to you there, as a typed reply that names no model is, not by the account's model. Another member's AI reply in a shared thread and replies from an imported ChatGPT or Claude conversation never decide it; without a reply of your own, your account's model answers. A new Voice conversation still starts on the account's model. The thread's prompt cache belongs to one model, so the turn reads it instead of sending the whole thread again at full price. On the web and the iPhone, also in iPhone builds already installed.
- ✅ **Typed replies continue a conversation on its own model** (A.133, #791, 2026-11-24) — A reply typed on a thread's page is answered by the model of Loore's last reply to you there, not by the account's model. Before, its automatic reply moved the thread to the account's model unless the LLM Response model picker was on screen. A model you pick in that picker still decides. A new conversation still starts on the account's model. On the web now; on the iPhone with the next TestFlight build.
- ✅ **A private reply under your own public entry** (A.135, Peter 2026-11-24) — Under a public entry of your own, including a public Glean, a reply you set to Private or Circles is saved at that level, typed or recorded, on the web and the iPhone. Nobody else sees it: not on the public pages, not in the thread as other members read it, not in counts, listings or feeds, and not in what their AI replies read. The reply form's privacy selector (shown in Craft mode) starts at Public there and lets you choose; "This reply will be public" asks only when you send it Public. Under someone else's public entry replies are still public: to think about it privately, quote it in a thread of your own.
- ✅ **A tick never puts back older text** (A.137, #795, Peter, 2026-11-24) — Ticking a box (or adding a row with "+") in an entry, an artifact, a todo proposal or the todo list shows at once, and is saved only if the page still shows the current version. When the text changed somewhere else since the page loaded (another tab, the phone, the AI updating an artifact or the list), nothing is saved: the tick is undone and a message says there is a newer version and to reload the page before continuing. Before, the tick saved the page's whole older text, and every newer edit was undone without a word. Quick ticks in a row still work: they are saved one after the other. Quick-add on the todo page still goes onto the newest list. The iPhone does the same from its next TestFlight build; installed builds, and tabs opened before this change, save as before until they are updated.
- ✅ **Saving an edit never puts back older text** (A.138, #799, #800, Peter, 2026-11-24) — When you press Save in an entry's or an artifact's edit form after the text changed somewhere else (another tab, the phone, a ticked box, the AI), nothing is saved: the form stays open with what you typed and says there is a newer version, with a button to copy your text, so you can reload and apply your changes to the newer version. Changing only the privacy, the AI usage or the artifact's description still saves, and keeps the newer text. An unsaved edit made on an older version is shown below the entry's current text when you open Edit again, to copy from or discard, instead of replacing it. When the AI rewrites an artifact you edited in place during its turn (a ticked box, a line added), its write saves nothing and it redoes the change on your version in the same turn; a write waiting for your approval saves nothing once you ticked a box in that artifact meanwhile. On the todo page, a tick made while a quick-add was still saving is undone when the quick-add found a newer list. An unsaved edit is never deleted without being shown: each device's unsaved edit of an entry is kept, the one on the current text opens in the form and an older one is shown below it; a refused Save keeps its text as a draft at once; Edit always opens on the entry as it is now. Changing only the privacy or AI usage from a form opened on an older text may make the entry more private, but not more widely readable. The iPhone does the same from its next TestFlight build.
- ✅ **Background jobs' prompts and results don't stay at the AI provider** (#667, #693; Peter, 2026-11-13) — Profile builds, intentions, digests, recent context, poll drafts and Glean replies that run through a provider's Batch API are deleted there once Loore has saved their results (or no longer needs them): OpenAI's batch files and Anthropic's message batches. Otherwise they stay at the provider (Anthropic keeps a batch's results for 29 days after it was created, and the batch after that).
- ✅ **One-shot background jobs write no prompt cache** (A.140, #803, Peter 2026-11-24) — On GPT-5.6 and later, OpenAI writes every prompt to its prompt cache unless the request says otherwise, and bills the written tokens at 1.25× the input price, in Batch too. The jobs whose prompt no later request starts with now ask for no cache (`prompt_cache_options: {"mode": "explicit"}` with no breakpoints): the external digest, recent context, intentions, profile windows, merges and integrations (batch and synchronous), poll drafts and the pre-fill bundle's final merge, live and in Batch. That is 20 % of each such request's input cost. Each call site says it is one-shot (`one_shot=True`); the field goes only to models flagged `cache_diagnostics` (GPT-5.6 and later), never to older OpenAI models or Anthropic. Conversation turns and their tool rounds, Glean, the voice pre-warm and the todo merge keep their cache and send the same bytes as before.
- ✅ **No AI reply where AI usage is None** (2026-10-01) — The server generates a reply only when the entry, everything above it that the model would read, and the reply are 'chat' or 'train'; Voice mode on an account or thread set to None explains (and links to the AI usage setting) instead of recording
- ✅ **Posts fetched from X never train** (#689, A.92, 2026-11-13) — Tweets Loore fetched through the X API (the paid pre-fill) are at Chat at most: created that way, never raised by the editor (web and iPhone offer no Train and say "Posts fetched from X can't be used for training, under X's rules for developers."), by "apply to my replies", by a re-import or by the account's Train default. The same holds for what a model writes from them: an AI reply or a memory written from such posts, and, for an account that has had an X API pre-fill, its profile, intentions and the other documents Loore writes from its writing. No reply whose prompt carries any of these goes out on the training key. Tweets from the user's own archive upload (which, when it holds a pre-filled post, replaces its text with the upload's) and from the Community Archive keep Train; saved references work as before
- ✅ **Welcome question until the first entry** (#391, #392; 2026-10-02) — Until you have written something in Loore (imports and AI replies don't count), the homepage, Voice and Text ask the welcome page's question, "What brought you to Loore — and what are you hoping to find here?"; developer polls wait for your first entry, and the updates modal doesn't open over the welcome page

**In Progress:**
- 🔧 **Native iPhone app (PR #384, 2026-10-01; awaiting device testing)** — a SwiftUI app at parity with the desktop web app against the unchanged backend (`ios/`, design in `docs/IOS-APP-DESIGN.md`). Why: on a locked iPhone Safari cannot start a reply's audio by itself; the app keeps its audio session alive from the record tap to the end of the reply, with a soft "thinking" cue while it waits, lock-screen controls and background uploads. Every member screen is native (Home, Voice, Text, Log, threads with replies and proposals, Profile/Todo/artifacts with history, References, Prompts, Account, Import, Share, Commons, onboarding); Admin and the public pages open as web views. Built and checked in the simulator against the local backend; the locked-phone behaviour, AirPods and calls need Peter's iPhone, and streaming voice TTS, Commons and real X OAuth need a staging pass (checklists in `ios/README.md`)
- 🔧 **Native Android app (A.179, draft PR #876, 2026-12-11; in progress, two emulator runs, not yet on a phone)** — a Kotlin and Jetpack Compose app that behaves as the iPhone app, against the unchanged backend (`android/`, design in `docs/ANDROID-APP.md`). Built: signing in with a pasted email link (kept encrypted on the phone, 30 days), the Log, the tabs and links, the Terms, waiting, No subscription, Not active and restore screens, the Updates sheet, More, the basic Account rows, and reading a thread with its replies. Checked by unit tests and builds on GitHub's runners, and in one emulator run on 2026-12-10 (`android/PROGRESS.md`); a phone is still needed (list in `android/README.md`). Since then: writing (replies, new entries, Text mode, edits) with drafts saved on the server, the thread's actions, LLM Response and watching a reply being written, Search, approving the AI's changes, Home's cards and more of Account; then proposals, Glean, References, the workspace pages (Profile, Todo, artifacts, version history, Prompts), deleting the account, Welcome, Export, Share and the Commons. Then (2026-12-11): Import, Sign in with X with Connect X and the Admin web view, recording (15-second chunks uploaded as they are made, kept on the phone and sent later when offline), the conversation notification with Pause, Resume and Stop, Voice mode with its turn loop, the thinking cue and tool approvals, dictation in the writing forms, reply audio (the speaker and download, Listen on the Profile and references, the mini-player) and the thread's Voice Mode; tried on the emulator against a stub server and, in a few short paid turns, the local backend. Then (2026-12-12) the changes the Beta walk brought to the web and the iPhone: one Markdown or text file in Import, the delete-account sentences, "Loore" on a message Loore prepared, the end of the free days without prices, how to save a page with the share sheet, "Terms & privacy" on sign-in, and Send kept above the keyboard, pinned there while typing in a long entry as on the iPhone; Account's free-period sentence as corrected in #901. Still to check on a phone: the locked screen, the background, Bluetooth and calls.
  - 🔧 **The web's first-visit fixes, on Android** (2026-12-14, in review) — The sign-in screen says "Sign in to Loore" and names both ways (X, or a link sent to your email), and says that signing in to X with Apple or Google does not work inside the app yet. The X card's last sync and the clipper's tokens show the day in the person's own time. The free-period dialog says "You can read your letter and your first reflection either way." A poll's "Drafted by" names the model that wrote the draft. The usage limit's message names its day, and in the free period it is the server's own sentence. Save a reference says when External references are off, and after the free days the app says the letter and the first reflection stay readable on the web. Changed on 2026-12-14 after Peter's listening: dates as on the web ("2026/12/14 09:05" under entries, month first in words, "Dec 14, 2026"); no line saying Loore will reply; a new entry starts from the account's default privacy and AI usage, also in craft mode, and the app no longer keeps the last ones used; the Log and References share the header "Log | References"; the limit says "New AI requests are paused until" its date; the waiting list says "You are on the waiting list" and that Loore is open by invitation for now.
- ✅ **Subscriptions, built dark (#438, 2026-11-12)** — paying for Loore on the web through Stripe-hosted Checkout with Managed Payments (Stripe, through Link, is the merchant of record). Standard 30 USD a month, Supporter 99 USD (the same Loore, paid to keep the lower price open), and a 12 USD price opened by a code a user asks for, no proof needed, each plus tax where it applies; 14 days free with a card. An account is let in once it has a subscription; until then it can still download its data. When a subscription ends, or a payment fails after the first one went through, the account keeps writing, reading and export, and everything that costs Loore money stops: AI replies, Voice mode, dictation, search by meaning, profile updates and background jobs. A recording already under way when the subscription ends is still saved and turned into text; only its reply is skipped, and Voice mode says why aloud. Subscribers switch between Standard and Supporter themselves: moving up is charged for the rest of the month at once, moving down takes effect when the month they paid for ends. Alpha testers and accounts set by hand stay as they are. The iPhone app shows the state and sells nothing. Off until `PAYMENTS_ENABLED`; referrals (#439) and legal pages (#440) are still to come before the Paid Beta opens.
- ✅ **The alpha testers' free month, built dark (#438, 2026-11-12)** — people who used Loore during the alpha get a free month from the Beta release date, the same dates for all of them, with no card; until then nothing changes for them. After it, Loore is 12 USD a month for them, plus tax where it applies, without asking for a code. They can subscribe during the month and are first charged when it ends. If they don't, they keep their writing, reading and export, as after any ended subscription.
- ✅ **Referrals, built dark (#439, 2026-11-12)** — each person may invite one friend a month, on the Account page and nowhere else: no reminders, no counts, nothing kept from a month without one (2026-11-13). The invite is made for one named person, by X handle or email address, and only that person signing up through it is recorded as theirs, so a link posted in public earns nothing; anyone else who follows it is told the invitation was for someone else and may sign up without it. When the friend first pays, both get a free week, taken off their next payment, and each gets a short note that names nobody. The week is the same for both, whatever level either pays for: a quarter of Standard's monthly price (2026-11-13). A refund later takes nothing back.
- 🔧 **Text mode** — Non-voice agentic interaction for text-first users (last major feature before wider alpha)
- 🔧 **Onboarding flow** — First-login walkthrough for privacy settings, core UX, and feedback channel
- ✅ **Nobody waits for approval, built dark with payments (#697, 2026-11-13)** — with payments on, the trial with a card is the filter (Peter: "waiting for my approval is a bad first UX"): a new account goes from the terms straight to the subscribe page, and an account the admin whitelists or pre-fills is ready at its owner's first sign-in. The admin can block an account; it then sees only "This account is not active. Write to info@loore.org." "Start from your tweets?" is asked on the subscribe page. With payments off, approval works as before. Because anyone can sign up, a free trial is given once per card as well as once per account (Loore keeps only a keyed hash of Stripe's card identifier), and a blocked account gets no background jobs. A blocked account can still download its data and, on the web, cancel a subscription that still runs. If payments are turned off again, people let in automatically who never paid wait for approval again.
- ✅ **Accounts marked as spam are never let in automatically, built dark with payments (#713, 2026-11-20)** — with payments on, an account the admin marked as spam is not let in at its next visit as other accounts are, and an account let in automatically that the admin marks as spam later stops working from that moment. It is treated as a blocked account: it sees "This account is not active. Write to info@loore.org.", can download its data, cancel a subscription and delete itself, and gets no background jobs. Activating it by hand lets it in; removing the mark alone does not. With payments off, the mark only hides the account in the admin's list, as before.
- ✅ **An account held as spam gets no prepared material and no profile merge (#732, A.114, 2026-11-21)** — with payments on, an account held as spam that said Yes to "Start from your tweets" keeps its answer, but Loore loads nothing into it and makes no final profile merge (about 10 cents). A load already under way when the admin marks the account stops before its next part, and its merge makes no call. The admin's "Make ready" refuses such an account. Once the account is no longer held (the mark removed, or Activate by hand), the load goes on from where it stopped at the person's next visit, without asking them again, and the merge is made then.
- ✅ **Trials of accounts not prepared in advance: an email above one number, the waiting list from a higher one, built dark with payments (Peter 2026-11-23)** — "One -> email me. A higher one -> hard stop, put them on a waiting list as it was in Alpha." Both levels count the last 24 hours and only accounts that were not prepared in advance (no `prefilled_handle` and no `prefilled_at`). More than `OUTSIDE_TRIALS_EMAIL_PER_DAY` (10) such trials started: one email to the admin a day, counts only, nothing stopped. From `OUTSIDE_TRIALS_HOLD_PER_DAY` (20) places taken (such accounts on a trial, or let in and not yet on one), a new such account is not let in at its first request: it sees the waiting page of the Alpha in both apps, the admin gets the "New signup" email that asks for approval, the Users tab says "Waiting", and Activate lets it in to the trial step. The first time in a day that an account is held, the admin gets one email that the waiting list is in effect (counts only). It keeps waiting after the count falls; an account prepared in advance or already approved is never held. Both numbers are heuristics, settable in the environment (0 = off). Nothing while `PAYMENTS_ENABLED` is off.
- ✅ **A renewal whose event from Stripe is late still starts the next period, built dark with payments (A.127, Peter 2026-11-23)** — A subscriber's usage ceiling is counted over the paid period, and the account learns of the next period from Stripe's event. Every hour Loore now reads from Stripe the subscription of each account whose stored period ended more than 10 minutes ago and records what Stripe says, exactly as the event would: a subscriber at the ceiling can use Loore again at most 70 minutes after the new period began (unless what was carried over fills the new period too), a subscription that ended is recorded as ended, and a failed payment as a late payment. An account whose renewal payment failed is asked about every hour as well (Peter 2026-11-24): when the person pays later and Stripe's events of that payment are lost, the account gets its access back within the hour; once Stripe cancels the subscription after its last retry, the account is not asked again. When it was the first payment after a trial, the account also leaves the trial's usage ceiling for its level's, as soon as Stripe shows the invoice paid (Peter 2026-11-24: "the usage ceiling should be updated too"); the free weeks of an invitation follow when Stripe's event arrives. Nothing runs while payments are off.
- ✅ **An invited person who signs in by email reaches their prepared account (#714, A.106, 2026-11-20)** — accounts Loore prepares are keyed by the X account id, so an email sign-in made a second, empty account. The subscribe page of an email account without X said, until 2026-12-14, a line asking whether someone had prepared a Loore account for the person, with Sign in with X (Connect X); that line is removed (A.182), and Connect X on the Account page is the way across. When the X id that authorizes belongs to a prepared account nobody has signed in to, Loore does not attach it to the email account but asks (`/prepared-account`): open the prepared account, or stay. Opening it signs in to it as Sign in with X would; an email account with no writing that never paid is deleted on the way (the usual 30-day deletion), its address then signs in to the prepared account, a trial started on it ends with nothing charged and the card's trial mark moves along, so the prepared account can still start its trial. Never without the X proof of this browser session; an email address or handle never opens a prepared account. The iPhone app's Connect X says where to answer the question (the web)
- 🔧 **Send pressed again after a lost answer saves an entry once (in review)** (#1008, A.244, `docs/SEND-ONCE.md`) — the forms of the web, the iPhone and the Android app send a key with a new entry, and the same press again gets the entry that is there, with its thread and its one reply.
- ✅ **Admin setting: "Email me about new signups" (#715, Peter 2026-11-20, branch `feat/715-admin-signup-email`):** On by default, per admin account (`User.notify_new_signups`; checkbox on the Users tab, `GET/PUT /api/admin/signup_email`). When the person first accepts the terms: payments on sends an information email (username, X or email sign-in, prepared in advance or not, time; no address, no content, no approval request); payments off sends today's approval email. Sent once per account (`User.signup_notice_sent_at`, claimed atomically), not again after a terms update; nothing when no admin has the setting on. Needs the new columns, created by the deploy's auto-migration.
- ✅ **Caps on sign-in emails, and request limits (A.152, 2026-12-05)** — Sign-in emails are counted per network address (10 a day) and for everyone together (200 a day), the same way whether the address has an account or not. Over a cap a new address gets no email, an existing account still gets its own, and the page says the same as always; the admin gets one Sentry event a day when the shared cap is reached. Both numbers are settings (`SIGN_IN_EMAILS_PER_CLIENT_PER_DAY`, `SIGN_IN_EMAILS_PER_DAY`; raise them before a workshop or a launch, docs/RUNBOOKS.md). nginx limits requests per address with room for a person's heaviest use, and the social-card images of public pages are cached with the pages.
- ✅ **A customer deleted in Stripe, built dark with payments (#718, 2026-11-20)** — when Stripe no longer has an account's customer (deleted in the Dashboard or by a test cleanup), starting a checkout, opening Stripe's billing page or receiving a referral's free week tells the person "Something is wrong with your billing record. Write to info@loore.org and we'll fix it.", and an error naming only the account goes to Sentry. Nothing is made in the customer's place, since it may have been deleted on purpose. The admin clears the stored id with `flask stripe-forget-customer --user ID` (a dry run unless `--apply`), and the person's next checkout makes a new customer. If the account still shows a running subscription because its cancellation never reached Loore, the command reads it from Stripe and records it as ended first.
- 🔧 **Expanded agentic tool use** — Intentions tracking, feedback submission, memory/artifact management

**Status:** ✅ Production-ready, actively used. Voice workflow stabilization and text mode in progress before expanding alpha.

---

### Feature 2: Download - Quote-as-Response over Saved References (✅ Shipped v1)

**Purpose:** Surface relevant content from your saved external corpus (X bookmarks, Community Archive) when it genuinely serves the moment.

**How It Shipped (#208, 2026-07-03)** — reframed from "recommendations sidebar" to **quote-as-response**: Loore's default way of surfacing pre-existing content is to *quote it inside its reply* and explain relevance in its own live voice. A quote borrows its author's validity (the user chose to save that voice); the commentary defeats recency bias by re-timing old content into the present.

- ✅ **Substrate**: `ExternalItem` (separate from Nodes — references ≠ lore), X OAuth sync (nightly, per-user 3am via `User.timezone`; early-stop pagination ≈ 1 paid request/night; revocation handling; costs metered to `APICostLog`), Community Archive fetch, craft-mode JSON import (deep backfill beyond the API's ~100-item window) with enrichment folding (quoted tweet, link card, media alt, expanded links). **Publicness recorded at write time (2026-09-21, #295 step 0):** `ExternalItem.public_source` — True when the source itself vouches the text is public (Community Archive tweets incl. Read picks; X bookmarks whose author is not protected — the sync now requests `user.fields=protected`), False for a web clip (whatever tab was open, private pages included), NULL = unknown (JSON-imported bookmarks, clipped tweets, rows from before). A clipped tweet whose author wears a protected-account lock arrives as False straight from the extension (`author_protected`, reported only when the lock was seen — a missing lock is never "public"); the remaining unknown tweets are resolved by the nightly `verify_public_source_sweep` against X's free oEmbed endpoint (served → True, refused → False, no answer → retried; runs at 05:00 UTC off an hourly beat gate, ≤300 lookups a night counted per distinct tweet id, each verdict committed as it lands, no API credits, the request carries only the tweet id; the same sweep vouches pre-column Community Archive rows True). The log-side companion is `Node.provenance` on imported nodes (`archive_upload` / `prefill_ca` / `prefill_x`). Both exist so the shared public-reference tier and the open "public tweets public on Loore?" decision (design record on #295) can be applied later without guessing; nothing reads them yet.
- ✅ **Search**: agentic `semantic_search` covers own archive + references in one query embedding; labeled previews (`[A]`, `[B]`) with surfacing-history metadata; server-side canonicalization to `{quote:<id>}`/`{quote_ext:<id>}` (kills the id-typo bug)
- ✅ **Two intents, two mechanics**: `read_full` tool = query intent (read before answering, uniform for entries + references); quote markers = presentation only (verbatim card from DB, never LLM-retyped — trust invariant)
- ✅ **Digest artifact** (`external_digest`): topic map of the corpus, rebuilt once a night in the user's own night (local ~4am) when the corpus changed — never per saved reference, since each rebuild is one LLM call over the whole corpus — submitted via the provider Batch API (~50% cheaper; a beat collector saves results), read on demand via the artifacts index
- ✅ **The digest reads more of the list, on Sol or Sonnet 5.5, and says when a list stops fitting** (A.139, #772, Peter 2026-11-24) — The Saved References Digest runs on GPT-6.2 Sol for accounts on an OpenAI model and for accounts that agreed to both providers, and on Sonnet 5.5 for accounts that keep to Anthropic; if that model can't be used, no digest is built that night, as before, and no other provider or model is tried. The list is read newest-saved first (references saved the same day by publishing date) until the request reaches 258,400 OpenAI tokens, 5 % under the 272,000-token step above which GPT-6.2 Sol bills the whole request at a higher price; the same list goes to Sonnet 5.5. There is no limit on the number of items, so a list like the owner's (1,346 items, about 91,000 tokens) is read whole instead of leaving out 14 % of its items, and a list in a language that takes more tokens is cut sooner instead of crossing the step. The first time an account's list is cut, one warning goes to Sentry (all accounts in one issue, numbers only), and again only after its list fitted in between. Nothing is rebuilt by the change itself: each account's digest moves at its next rebuild, after its next save. Windows (one topic map per part of the list, then a merge) are not built; #772 keeps them as a note.
- ✅ **A digest the nightly run did not reach is made later the same night** (A.141, Peter 2026-11-25) — The nightly run prepares one account's digest request at a time and sends it as its own batch before it reads the next account's list. Before, every account's request waited for one submission at the end of the run, so a run stopped by its time limit or by an outage of the key service lost all of them, and the accounts waited a day (an hour later they were no longer at 4 o'clock), possibly every night. Now a stop loses only the account being prepared, and an account that was due at 4:00 and not reached is taken at 5 or 6 o'clock the same night, once a night; an account whose list changed only after 4:00 waits for its next night, as before. Accounts are taken in a fixed order, those that waited longest first. A long list renders in about an eighth of the time, its keys unwrapped in groups, and nothing past the cap is read. If the run stops while a request is being sent, the account is still sent only once that night. On OpenAI the batch is found again later and collected, or its upload removed if only that got there; on Anthropic it is not searched for, and the account gets its digest the next night. Once a provider refuses a request (a spending limit, billing, a full queue), the run reads no further lists for that provider; those accounts are taken in the next hour. The digest's model, the Batch API, the cost rows and what makes a digest due are unchanged.
- ✅ **Paused for accounts nobody uses** (#647, Peter 2026-11-12: "a month", `UNUSED_ACCOUNT_PAUSE_DAYS` = 30, 0 = off): the nightly X sync and the digest skip an account whose owner has not used Loore for 30 days (`utils/activity.in_use_user_ids`: `User.last_seen_at`, written only by the signed-in app's requests, the sign-in and a restore, or the clipper token's `last_used_at`; a pre-filled account nobody signed into counts as unused). `ExternalAccount.sync_paused_at` records the pause; within an hour of the owner's return one catch-up sync reads every bookmark saved meanwhile (up to X's 800 newest), and the digest is rebuilt once in their next night. Profile, recent context and embeddings are not paused: they run only on new writing or new references, which an unused account no longer gets
- ✅ **Activation**: per-user toggle (`external_content_enabled`, Account page "External references"; off by default, on for new accounts while `EXTERNAL_REFERENCES_DEFAULT_ON` is on, A.186) — the #229 pattern; `SEMANTIC_SEARCH_AGENTIC` env is killswitch-only. Since #329 (2026-09-22) the toggle gates ONLY saved references (whether the search also returns them, the references guidance paragraph, the Chrome clipper's token requests, and the embedding sweep's and the nightly digest's reading of them, A.177); agentic own-archive search (#197) is on for everyone under the killswitch
- ✅ Surfacing history (`surfaced_count`/`last_surfaced_at`) as visible metadata — no hardcoded cooldowns; timing/restraint/validity mechanics live in `{external_content_guidance}`
- ✅ **Chrome clipper** (#232, 2026-09-12): MV3 extension in `extension/` — one key press reads the active tab in the browser (Readability → Markdown via Turndown; tweet extractor on x.com), POSTs to `/api/external/clip`, closes the tab. Any page becomes a `web_clip` item (keyed by sha256 of the canonical URL, `title` column added); a tweet URL becomes a `twitter_bookmark` keyed by tweet id so it dedupes against the sync. Auth = personal API token (`ApiToken`, sha256 at rest, scope `external:write` — can add references, cannot read anything; minted/revoked on the Import page). Same 100k-char cap as an entry. References stay out of the profile by construction (separate table). Follow-ups shipped the same day: `/references` Log-shaped list + `/references/:id` page (tweet pages embed the real tweet via X's widget — the one third-party browser call, only on a tweet page the user opened; the log stays text-only), and a user-only **Mark as read** (`read_at`; opening the reference page marks it read, Peter 2026-10-14, logged as an open against the reply it was opened from) shown next to the AI's surfacing history (`surfaced_count`/`last_surfaced_at`, bumped when a reply quotes the item). **References search** (2026-09-12): the Log's search button + ⌘K on `/references` open the same modal scoped to saved references only (`scope=external` on `/api/search` and `/api/search/semantic`); semantic by default for everyone, keyword toggle admin-only, as in the Log. Keyword matches titles too; results open the reference page. **Mark as read from the quote** (2026-09-13): the inline quote bubble a reply renders for `{quote_ext:ID}` carries the owner's read toggle in its footer (same endpoint as the reference page), so a recommendation can be marked read where Loore surfaced it instead of only on `/references/:id`. Beside it, **good / bad quote** (`ExternalItem.feedback`: thin ⊕/⊖ contours, muted until chosen; same control on the reference page) — the hit-or-miss half of the recommendation record next to `surfaced_count` (shown) and `read_at` (read). The model sees the verdict as metadata on search previews. ✅ Only where Loore quoted the reference (an LLM-authored node): a reference the user quoted in their own node gets the read toggle alone, since nothing recommended it (2026-09-25, #363).
- ✅ **Save a link** (A.162, 2026-12-09, Peter: saving a reference is too hard, above all from the phone): a "Paste a link" field at the top of References, on the web and in the iPhone app (with the system Paste button). Loore opens the page itself, takes its title, author, date and readable text, and keeps it as a reference of the clipper's kind; no extension, no token, and no model call. A page it cannot read (a sign-in wall, a paywall, an app that draws its text with JavaScript, a file that is not a web page) is kept as a link, and the reference page offers "Paste the text". Tweet links take their text from what Loore already holds, the Community Archive, or X's public embed service. On Android, sharing a link to the installed web app fills the field.
- 🔧 **Loore in the iPhone's share sheet** (A.171, 2026-12-10, Peter: for the Beta if at all possible; draft PR) — Share → Loore in Safari and in any app that shares a link, and a small sheet says "Saved to References" and closes by itself; nothing to type. A link goes to Save a link (A.162), which opens the page on the server; from Safari the page is read as the person sees it (signed in, past a paywall) with the Chrome clipper's own reader and saved as a clip, the link alone when that fails. A refusal is one sentence, with "Open Loore" when signing in would help. The extension signs in with a token the app asks for while it is signed in: it can only save a reference (every other route answers it as no sign-in), only its hash is kept, and it ends when the app signs out (also one made a moment before), with Sign out everywhere, after 30 days, and when an account holds more than five. Saved references are stored exactly as the References field stores them (encrypted, not vouched public, no model at save time). The server side goes live at the merge and does nothing until an app asks; the share sheet reaches phones with TestFlight build 7.
- 🔧 **Your own tweets from the Community Archive, as entries** (A.184, 2026-12-11, Peter: "yes, but we need to explain the choice. Importing them as ones entries makes them go into the user profile, etc. While as references it only allows them to be searched and referenced"; merge train of 2026-12-18): the Import page shows "Your tweets from the Community Archive" to an account whose X account Loore knows (an X sign-in, Connect X or the X bookmarks connection) and says that entries shape the profile and intentions while references are only searched and quoted; Loore reads that X account's tweets from the archive and opens the X archive's confirm dialog, which says how many are not in Loore yet; replies always come in (Peter, 2026-12-18), as with the accounts Loore prepares from the archive. Typing one's own handle in References' Community Archive card asks first: Save as references, or Import as entries. Tweets already held (an archive upload, a pre-fill, an earlier run) are not imported again. Web and iPhone; Android next.
- ✅ **Import is for your own writing; what someone else wrote is added on References** (A.172, 2026-12-10, Peter while testing staging: "import page should import everything as the user's content … on both reference and import pages it should be made clear what is each of it for and link the other one for the other case"): the Import page says that everything imported there becomes the person's entries and is treated as written by them (in imported conversations the AI's replies stay AI replies), and links References for things written by someone else. A PDF imported there goes in as the person's own, without the "Whose writing is this?" question; the confirm step says so and names References. The former "Import References" section (Community Archive, X bookmarks with Connect X, the Chrome clipper and its tokens) and a new "A PDF by someone else" card (the same `/import/analyze` and `/import/confirm` with `whose_writing: someone_else` that the Import page used) are on References under "Add from other sources", below "Paste a link": open when there are no references yet or a link names one of its cards (`#sources`, `#x-bookmarks`, `#pdf`, `#clipper`, `?x_connect=`), closed otherwise. References' intro says what a reference is (written by someone else, searchable next to your own writing, kept out of the profile) and links Import for your own writing. The search shortcut is named as the viewer's system has it ("⌘K" on Apple systems, "Ctrl+K" elsewhere, the search icon on a touch device without a keyboard; `utils/searchShortcut.js`), and "→ Semantic" is gone. The X connect callback and the "X disconnected" notice lead to References; old `/import#x-bookmarks` links are sent there, on the web and the iPhone. The Chrome clipper's options, popup and messages name the References page. The iPhone app has the same split (it has no PDF upload). What is stored is unchanged, and the External references switch gates what it gated before (the clipper card and tokens, references in conversations).
- 🔧 **Save a reference from a plus (in review)** (A.183, 2026-12-11, Peter: "There should be a plus instead, which would pop up a modal with the input field and save button that is now at the top of the page"; and the PDF by someone else "should work under the same plus"): References has a plus at the right end of its header. It opens Save a reference: the "Paste a link" field with Save first, then, quieter, "Choose a PDF" for a PDF someone else wrote. After a save the dialog closes and the new reference is on top of the list; a link or PDF saved before shows "Already in your references" and its card (or its page); a refused link or PDF keeps the dialog open with the reason. A link shared into Loore opens the dialog with the link filled in. The field is no longer on the page, and the PDF card is no longer under "Add from other sources", which keeps the connections (Community Archive, X bookmarks, the Chrome clipper). A page with no references says "Nothing saved yet. Save a link or a PDF, or add references from the sources below."
- 🔧 **"Add from other sources" inside Save a reference (in review)** (A.212, 2026-12-16, Peter: "Pls move this menu into the dialog that opens after clicking the plus icon. The dialog should open with the menu collapsed. The choose a pdf should be part of the collapsed menu") — The plus's dialog holds the link field and, folded under it, a PDF someone else wrote, the Community Archive, X bookmarks and the clipper; a link to one of them opens it unfolded there. A fetch or sync started in it goes on when it closes, and its result shows as a message. What a reference is is behind a "?" beside the References title. Web, iPhone and Android.
- 🔧 **Your year** (A.232, Peter, 2026-12-23, in review, `YEAR_V1` off by default): at the end of a year Loore looks back at it with the person, in their own words: what they wanted and what came of it, what happened that they did not notice, what kept coming back, then one question that opens a session about the next year. Private, started only by them, every claim beside the entry that shows it, no numbers and no praise (`docs/YOUR-YEAR.md`).

- 🧪 **Community Archive personal feed — PoC** (2026-09-13, local branch `feat/ca-tweets-feed-poc`): the "needle in the haystack" design — read a whole day of the Community Archive (~4.7k tweets, ~250k tokens) against the user's current entry, profile and intentions, and ask whether anything there would change what they do next, with *nothing* as the expected answer. Mechanics: `{ca_tweets?days=N}` prompt placeholder (whole corpus from the nightly parquet snapshot, per-account sections, tweets numbered so picks are cited as `#n` and linked on collect), sent as a one-item Anthropic batch (half price) that the completion task polls. The reply is a verdict plus up to 20 picks; every pick becomes a saved reference, so the existing read mark and good / bad verdict are the feedback channel, and a `FeedPick` row keeps the model's rank, relevance % and recommend flag next to them for calibration (was a 6 % pick good?). Picks render under the verdict as one run of full tweets, relevance in the margin, read ones faded. No nightly job yet. Intention-over-engagement applies with force here: the feed exists to answer "is there anything I'd benefit from reading", not to give the user something to scroll.
  - **Quote-tweet form (2026-09-16, PR feat/feed-v2):** the reply is now the whole feed in the node text — the verdict, then for each pick Loore's quote-tweet (two or three sentences addressed to the user on why this tweet meets their situation) over a `{quote_ext:ID}` marker that renders as the quoted tweet with the user's read mark and good/bad verdict, and that a later read in the same thread sees with those marks. A read never runs under the agentic system prompt (Voice / Text mode prompt nodes are dropped from the context wherever they sit; the sharing around them stays); every read node is AI usage `chat` and the editor / cascade refuse `train` on them (no licence to train on public tweets); admin cancel-and-rerun on a pending or failed reply (`POST /api/read/<id>/rerun`, batch again or live with the same structured output); the prompt tag reads "Read" for both prompts.
  - **Batch poll hardening (2026-09-18, PR feat/feed-v2, after the 2026-09-17 prod failure):** a poll is one provider call made before the context is built (the chain and the `{ca_tweets}` render happen only on the run that finds the batch ended); while the batch is submitted only the provider's verdict on the item (`BatchItemFailed`) or the poll cap fails the node, any other error (a worker restart mid-render, KMS, the network, the DB) logs and re-queues the poll with the entry still submitted; the entry flips to `ended` in the same commit as the completion, so an interrupted collect fetches the same result again and never pays for a second batch; the key type is stored on the entry at submit. A persistent error therefore retries until the existing 800-poll cap (~27 h) rather than failing at once, except a reply the collect cannot use (truncated or unparseable, `FeedReplyError`), which is terminal because the stored result is immutable; no separate error cap was added. Spend cap during the batch window: a batch is billed when the provider processes it, not at submission, so a poll that finds the user capped while the batch is still queued asks the provider to cancel it (entry `cancelling`) and the provider's answer decides: an item that ran before the cancel took effect is billed and therefore collected and logged as usual; one that never ran (Anthropic result `canceled`, OpenAI `cancelled` without the item in the output file, `BatchItemCancelled`) is not billed, gets no cost row, and the node ends `cancelled` with a line saying why. A batch that had already ended is collected and billed regardless of the cap.
  - **Second feedback round (2026-09-19, branch `fix/read-feedback-round2`):** the read refreshes the cached export before rendering (the archive exports ~07:00 UTC; nothing on prod refreshed the snapshot after a pre-fill, so a 09-19 read served 09-14/09-15) and a beat sweep (`refresh_community_archive_snapshot`, every 30 min) keeps it current, both only where a snapshot already exists and under a file lock; what the reader has already seen — read-marked picks, X bookmarks and likes, clipped tweets — is dropped from the render before the model sees it (`seen_tweet_ids`; an unread earlier pick stays a candidate and the model decides); each render's numbering is pinned on the reply (`FeedRender`: export, UTC window, counts, tweet ids in order) so a batch collected hours later resolves its numbers against what was sent, fetching only the picked tweets by id (a batch from before pinning re-renders as before); turn semantics — only a read feeds the day in: the first reply under the prompt, or a reply asked for directly under a read reply (a read-again: the day minus what was seen since, the earlier picks resolved in the assistant turn without marks, the reader's marks and the request in the closing user turn); a user message after a read reply is a chat turn (stub where the day was, picks and marks in context, no feed schema). The marks note is no longer gated on an agentic chain (a read turn never is, so the model had never seen the verdicts). A chat turn under a read reply is a Text-mode session (#323, decided 2026-09-21): the reply box posts to `POST /textmode/from-node/<id>` (a recorded reply: `save-as-node` with `agentic`), which attaches the textmode prompt under the read reply when no agentic prompt sits above, so the conversation about the picks runs with the assistant's tools and can move the user's intentions and memory; read and read-again turns still drop every agentic prompt from the context. The Read button inside a read thread reads further from any node (`POST /read/from-node/<id>` makes a read turn under it marked `_read`, no second prompt, whole thread in view: comments, chat replies, earlier picks with marks); outside one it attaches `read_thread` as before; the button reads "Relevant tweets" (was "Read the archive": archive is the user's own; briefly "Read the day"), tooltip "Loore reads the last day of Community Archive tweets and shows you the ones relevant to this thread". Opening a pick (the quote, or Open on X in the legacy list) marks it read, and so does a good / bad verdict (server-side, in the feedback route); Mark as unread stays for the ones to come back to. Thread page: the window line above the verdict (local time, counts, how many seen tweets were left out), a tail with the list's read state and Mark all as read, the reply box says a reply talks about the picks; under every node of a read thread the action row carries "Read further" beside LLM Response and the model selector (each button carries its own model picker since #355: reads run only on the read models; LLM Response is disabled directly under the picks — tooltip "To chat about the recommendations, send your reply first. To read further, use the button on the right." — and enabled again under a comment with "Chat about the picks"), so the action stays at hand in a long conversation without pinning anything to the viewport — small screens.
  - **One row per tweet and a recommendation log (#352, 2026-09-24, branch `feat/352-read-picks-accuracy`):** a pick of a tweet the user has not saved gets source `read_pick` and is not a reference (the references list and counts, the digest, the embedding sweep and reference search skip it); a pick of a tweet the user already has reuses that row, and saving a picked tweet (clip, bookmark sync, JSON import, Community Archive import) turns the pick's row into the reference in place, so one tweet has one read mark and one verdict; Delete on a saved reference that has Read picks turns it back into a pick. The seen filter drops only tweets marked read, from any source (bookmarks and clips not marked read stay in). Every reference an agentic reply quotes is logged like a pick (`FeedPick.kind='quote'`), and every pick carries `decided_at` (the read's submit / the turn's start) and what the model could know then (`prior_read`, `prior_verdict`); a new `ReferenceAction` table logs each open, read / unread mark and verdict with the reply it was done in. Which verdicts count for which recommendation is computed when read (`utils/reference_log.outcomes`): blind picks of a tweet (made before any verdict) share the latest verdict, opens and read marks across all Reads, quotes within their thread; a recommendation made after a verdict is judged on its own and shows "You rated this good on …". `backend/scripts/recommendation_report.py` prints the counts per kind, model and mode; `backend/scripts/backfill_read_picks.py` brings existing rows into this shape (prod run after deploy).
  - **Replies under a Read keep the user's AI usage (#362, 2026-09-25; revised 2026-09-29) ✅:** only the Read's own nodes are 'chat' by construction: the read prompt and the recommendation reply that presents the picks. Nothing below them inherits that. A reply's default skips the Read's nodes and takes the nearest node left (a Read at the root: the account default), in the reply form, Voice, Text mode and the streaming voice path alike. LLM replies after the recommendation, including the first AI answer to the user's reply, take the thread's setting and can be 'train'; a call that quotes external content verbatim still runs on the chat key. The editor and the "apply to replies" cascade do not lock them. Existing replies are left as they are.
  - **Read tracking (voice review 2026-10-02, branch `feat/read-tracking`) ✅:** `FeedRender.opened_at` records the first time the reply's owner fetches the finished Read reply (GET of the reply node, or the llm-status poll that returns it to a thread page left open while the batch ran, only while its tab is visible: the web page sends `?visible=1`, and a background tab's poll does not count; never another user, an admin or a reply still being made). `FeedRender.dropped_picks` counts the model's picks Loore could not show (the tweet had left the archive snapshot by the collect, or the number was outside the render; on the batch collect and the admin's live rerun alike), so a Read that shows nothing says whether the model picked nothing or every pick was dropped. `recommendation_report.py` adds a Reads table per model, variant and turn (reads, picked, empty = nothing + dropped, opened and its share); the pick table is unchanged. A Read the provider billed but whose reply the collect cannot use (not the promised JSON, or cut off) now writes its `api_cost_log` row with the failure, once per batch.
  - **Glean for every user (#435, 2026-10-09, branch `feat/435-glean`) ✅:** the read is called Glean in everything users read ("Today's gleanings" on the result). Who gleans: the rollout gate (`GLEAN_FOR_ALL` / `GLEAN_USER_IDS`, admins always) and the user's own switch in Account settings, on by default with Community Archive or X data (or X connected later), off otherwise; an explicit choice wins, and with it off there is no Glean card or button. Glean is a step in the conversation: threads started from the Glean card offer the Glean button at every turn (next to LLM Response in text; under the record button in voice, after the first recorded message); other threads offer "Glean for this reflection" in the entry's menu, at any time. A glean is always a live call, by default on the glean model set for the user's provider (settings; GPT-5.6 Luna for both providers while Glean is tested, Peter 2026-10-14); the model picker beside the Glean button lets the user choose another read model, another provider's too, the view switches to text when it is ready, and it is never read aloud. The tweet card shows the display name, handle and date, the text cut at 500 characters, and opens the tweet's reference page in Loore; "Open on X" stays a button. The tracking above works unchanged for gleans (live calls log their cost per call). Rework after Peter's local test (2026-10-09): a glean never goes to the Batch API (it is opt-in for the admin's experiments) and never waits for the archive's nightly download (the refresh runs in the background); no rerun buttons; Glean and its picker also on the Glean entry; a failed gleaning says so and where to try again. Next: the iPhone app.
  - **Home page by purpose (#436, 2026-10-09, branch `feat/436-home-glean`) ✅:** a user who gleans sees a Reflect card and a Glean card on the home page, each with Voice and Text (Share stays exactly as today when it is on); everyone else keeps the Voice / Text cards. The admin-only Read card is gone. The navbar's first link says "Home". Since Peter's local test (2026-10-13) the two cards have the old cards' size and hover glow, the whole card starts it, and Voice / Text is a switch on the card that only chooses the mode (Voice by default, remembered per card in the browser); Share sits centered below at one card's width.
  - **iPhone app: Glean and the Reflect / Glean home (#475, 2026-10-09, branch `feat/475-ios-glean`) ✅:** the app follows the web: the Reflect and Glean cards and the "Home" tab for users who glean; the Glean button under the record button after the first recording (and on the lock screen, as a labeled button in the Live Activity), which stops the reply and opens the gleaning in text when it is ready, never read aloud; Glean with its model picker in the action row of a Glean-card thread and "Glean for this reflection" in the ⋯ menu elsewhere; the new tweet card, which opens the reference page in the app.
  - **The reference page as the gleaning's card (2026-10-13, web + iPhone) ✅:** every reference (tweet, saved page, video) opens in the same card as a gleaning's pick, at page size: a hairline border and no accent rail, so it never looks like one of the user's own entries; the source in a sentence ("Tweet from the Community Archive"), the byline, the text in a reading serif, then Listen, the link out, ⊕/⊖ and Mark as read. X's embedded tweet is gone (Peter: out of style for Loore), so the reference page now makes no call to X; the YouTube player stays for videos.
  - **A stale archive shows, and Glean's day from API v1 (#688, 2026-11-13) ✅:** the Community Archive's daily export stopped after 3 November. When the newest tweet a gleaning read was over 36 hours old, its window line now says "The newest tweets available are from 3 November; the archive's daily export has not updated since." (web and iPhone), and the failed refresh is reported to the owner. With the archive's API v1 key set on the server, a stale export is replaced by the last day fetched from API v1, picked from in exactly the same way; the pre-fill and the archive lookups move to API v1 before the archive retires its old API on 19 November.
  - **The retired REST path is removed (#721, A.119, 2026-11-21) ✅:** without the API key the admin lookups, the pre-fill and the donated-archive import say the key is missing and request nothing (Glean skips the key-only day fetch quietly, as before).
  - **Glean reads the newest tweets that fit, and pages through the day (#717, 2026-11-20) ✅:** a day of the archive (about 46,000 tweets) no longer fits one prompt, and Gleans were refused at the long-thread limit (#648). Now a Glean reads the newest of the day's tweets that fit its prompt (about 6,000 when the rest of the prompt is 20k tokens), and the next Glean in the same thread reads the next older ones, with no overlap. Another thread, or the next day's tweets, starts again at the newest. When the thread has read all of the day, Glean says "You've gleaned through all of today's tweets. New ones come in once a day." without calling a model; in Voice mode it is said aloud and the screen stays. A day that fits whole is read as before. The window line shows when the gleaning's own tweets were posted.
  - **A Glean on Haiku 5.5 stays under Haiku's price step (#733, 2026-11-21) ✅:** Haiku 5.5 bills a whole request at five times its price once the prompt is over 100,000 tokens, and a Haiku Glean used to fill 245,000. Now a Glean's size is the smaller of the thread limit and the model's price step, from the price table, less 2 %: 98,000 tokens on Haiku, unchanged on every other Glean model. A Haiku Glean holds about 590 of the newest tweets when the rest of the prompt is 20k tokens, so a 46,000-tweet day takes at least 68 Gleans, and one thread will probably fill up before the day's oldest tweets, as every Glean also re-reads the thread's earlier Gleans; each costs about a tenth of what it did. When a thread is too long for a Haiku Glean but not for other models, the Glean says "This thread is too long for a Glean on Haiku 5.5. Pick another model for this Glean, or start a new thread."
  - **A gleaning pick's two verdicts (#502 merge train, 2026-10-14, option B) ✅:** each pick is judged in two parts, Loore's intro (the paragraph above the card) and the tweet, each good, unrated or bad. At rest one ⊕ ⊖ pair under the card ("Good pick" / "Bad pick"); a tap rates both parts and opens it into "The intro ⊕ ⊖  The tweet ⊕ ⊖"; clearing both closes it again. The card's footer in a gleaning keeps only "Twitter ↗" and Mark as read. The tweet's verdict is the reference's verdict as before; the intro's is stored on the pick as its value only (no text of the intro), owner-only, and goes with the pick on a data purge or account deletion. The next Glean in the thread reads the intro verdicts in its marks note. Web and iPhone alike; elsewhere (an agentic reply's quote, the References pages) one verdict stays, labelled "Good tweet" / "Bad tweet" on a tweet's page.

**Deliberately not built (follow-ups):** overnight batch pre-selection with draft reasoning (#233 — always lags one day, by design), embedding tripwire as spending gate (#231), the extension's *bookmarks-page deep backfill* mode (#232's original ask — the clipper covers one tab at a time; the console exporter + JSON import still covers bulk backfill), plaintext keyword search for public tweets, likes import, og-fetch for cardless links. The 70/30 spaced-repetition blend was replaced by legible age/surfacing metadata + prompt instruction (no hidden fudge factors). MemeOS dependency dropped.

**Value:** Your writing context becomes the query for what to read next — delivered as a quoted voice in the conversation, not a sidebar to ignore.

**Status:** ✅ Shipped v1 (dark, per-user opt-in) — #208

---

### Feature 3: Upload - Broadcasting Internal State (NEW)

**Purpose:** Share your current internal state - needs, desires, intentions, opportunities - to appropriate audiences and channels.

**Shipped so far (2026-08):**
- ✅ **Crawlable public pages (SEO/no-JS pass)** — published articles (`/@author/slug`), author pages, and marketing pages are server-rendered by Flask into the SPA shell: full article text in semantic HTML, per-route meta/OG/Twitter tags, JSON-LD Article schema, sitemap.xml, per-author Atom feeds, and a markdown representation (`/@author/slug.md`). Explicit robots.txt welcoming search + AI crawlers. Only `privacy_level=public`, living nodes by opted-in authors are ever rendered; `public_sharing_enabled` off now takes ALL of an author's public content down immediately (API + SSR + sitemap, Redis page cache invalidated on publish/revoke/edit/toggle).
- ✅ **Rename-safe permalinks (#253, 2026-09)** — a username rename keeps every shared and indexed `/@handle/...` URL alive: former handles 301 to the current one on every public route (and the SPA rewrites its address bar via the permalink/profile APIs), stay reserved for their owner on every path that issues a username, and only redirect where the target page is public, so an account that went private after renaming gives nothing away.
- ✅ **Save to shares works on your own writing** (A.142, Peter 2026-11-25) — A `:::share <type>` block you write yourself, in an entry you typed or recorded, or into an AI reply by editing it, shows the same share card as a block the AI proposes, and its Save to shares button saves it as a private draft on your Share page, exactly as for the AI's proposal: same type word, same publish step on the Share page. Before, such a block in an AI reply answered "No pending share found", and a block in your entry under an AI proposal saved the AI's text instead. Only you can save blocks from your own nodes; writing the tag or importing text that contains it creates nothing until you click; saving never publishes. When you edit the node, a block you already saved stays marked saved while its text is the same; a changed or new block gets its own Save button; the share you saved earlier, and anything you published, keeps the text it had. Which blocks of a node you saved is returned to you only: anyone else who can read the node gets it as if no share had been saved.
- ✅ **Backend tests in five parallel CI jobs** (A.168, 2026-12-10) — The pull-request CI runs the backend tests as five jobs, each a fifth of the test files, so the check takes about a fifth of the time. `backend/scripts/ci_test_shard.py` shares the files out by their number of tests; a new test file lands in one shard without a list to edit. No user-facing change.
- 🔧 **Backend tests in parallel on a developer's machine (in review)** (A.169, 2026-12-10) — `python backend/scripts/run_tests_parallel.py` runs the five CI shards at the same time and prints one result, so the suite that takes about 17 minutes as one process takes about 5 minutes (measured 2026-12-10, other work running on the machine). No user-facing change.
- 🔧 **An email to the admin for each private feedback entry (in review)** (A.176, Peter, 2026-12-10) — When someone sends feedback from a conversation, the admin gets one email: the time, the category, how many entries are waiting, and a link to the Feedback tab. The text, the person's name and address are never in it; the text stays in Loore.
- 🔧 **Something to give (in review)** (A.235, 2026-12-23, spec `docs/SHARE-SUGGESTIONS.md`) — The person asks, on the Share page or in an entry's menu, and Loore looks through their private entries (never one with AI usage None) for something that could help somebody. It shows at most three texts in their words, for whom, and beside each the entries it was made from: what is in the text, what stays with them and why. Every sentence is checked in a second request and by rules without a model; what those can't read or place counts as found. Then "Keep as a draft", "Not this" (for good), and in a step of its own who gets it: people they choose (Circles) or everybody. Behind `SHARE_SUGGEST_V1`, off. This is the first half of 3.1's "the system extracts the shareable essence"; routing to channels outside Loore is not built.

#### 3.1 Core Concept

**Traditional Content Creation:**
"I will write a polished blog post and publish it"
- High activation energy
- Publishing pressure
- Perfectionism blocks sharing

**Upload Feature:**
"I've been thinking about X, the system extracts the shareable essence and routes it appropriately"
- Low activation energy
- AI handles transformation
- Natural byproduct of journaling

#### 3.2 What Gets Shared (Internal State Types)

**1. Needs**
- "I'm looking for..."
- "I need help with..."
- "I wish I could learn..."
- "I'm stuck on..."

**Examples:**
- "Looking for recommendations on managing remote teams"
- "Need a designer for a side project"
- "Wish I could find a thinking partner for exploring consciousness"

**2. Desires**
- "I want to..."
- "I'm hoping to..."
- "I'd love to..."
- "I'm aspiring toward..."

**Examples:**
- "Want to write a book about AI alignment"
- "Hoping to find a cofounder for climate tech startup"
- "Would love to collaborate on research about spaced repetition"

**3. Intentions**
- "I'm planning to..."
- "I'm committing to..."
- "I'm starting..."
- "I'm going to..."

**Examples:**
- "Planning to run daily for 100 days, starting tomorrow"
- "Committing to publishing weekly essays on decision-making"
- "Starting a study group on category theory"

**4. Opportunities / Offerings**
- "I can help with..."
- "I'm offering..."
- "I have capacity for..."
- "I'm looking to give..."

**Examples:**
- "Can help early-stage founders with growth strategy"
- "Offering free resume reviews for career changers"
- "Have capacity to mentor 2 people on technical writing"

**5. Insights / Learnings**
- "I've learned that..."
- "I've discovered..."
- "Here's what I know about..."
- "After X months of Y, I've realized..."

**Examples:**
- "After 6 months of daily meditation, I've learned these 3 things"
- "Discovered a framework for prioritizing tasks by energy level"
- "Here's what I know about building habits as someone with ADHD"

**6. Questions / Explorations**
- "I'm wondering about..."
- "I'm exploring..."
- "I'm confused by..."
- "How do you think about...?"

**Examples:**
- "I'm wondering if burnout is actually a signal, not a problem"
- "Exploring whether AI alignment is fundamentally a coordination problem"
- "How do you balance ambition with presence?"

#### 3.3 Multi-Channel Distribution

**The Innovation:** Different content goes to different channels based on format, audience, and permanence.

**Channel Types:**

**A. User-Defined Circles (Private → Semi-Public)**

> **Status (2026-11-10, A.111):** ✅ built, dark behind `CIRCLES_V1` / `CIRCLES_USER_IDS` (both off by default; awaiting review). A circle is a named list of people owned by one user; an entry is shared with circles and/or with Loore names for that entry only ("Who can read this": Only me / Circles / Everyone). Readers are worked out from current membership each time an entry is opened, so removing a person, deleting a circle or taking the entry back closes it at once. Readers get "Shared with you", one note per shared entry, and can hide a sender without the sender being told. A reader can leave (Peter, 2026-11-23): from a shared entry's page, the circles through which they read it and their name on it; from the list of people they hid, everything of that person's. They then get the answers a removed reader gets, nobody sees their name among the readers, and the author sees them gone from her circle and the entry, with no note. The share step says that readers can play the entry's original recording, also after its text is edited (Peter, 2026-11-23: "keep & say so"). Replies in a shared thread are read by exactly its audience. AI replies work as in a private thread (Peter, 2026-11-11): every current member may ask for one under their own nodes of the thread, as in a public thread (Peter, 2026-11-12: "public rule": a member writes a reply first and asks under it); it is the requester's (their model, the chat key, their spend), is named "<model> via @<requester>" on screen and in other members' prompts, and, like every AI reply (Peter, 2026-11-12), is created private: only its requester reads it until they share it with the thread through Edit, never while it is still being written. Auto-generate is off in a circle thread, for the author too, and LLM Response shows there without Craft mode. "Share also the discussion leading up to this node?" shares the path from the thread's start to the entry, the prompt included; a shared prompt is filled and shown with the requester's own artifacts; when it is edited or written from scratch and reads the requester's data or turns tools on, the dialog before the reply names what it reads (the server makes no reply for a prompt changed since), and Loore's current default prompt, unedited, needs no dialog: the prompt node still links a version the server seeded from the default file, and that version's text hashes to today's default; an older default version asks, saying it is old (Peter, 2026-11-12). An entry, a reply or an AI reply shared with a circle never quotes an entry one of its readers cannot read: the save is refused and a dialog ("Not shared yet") names the quoted entry. A quote of another person's circle entry in the requester's own entry counts for the approval of AI writes exactly when the model is shown its text. Other people's entries never enter a reader's Log, export, profile builds, recent context or search; the reader's own replies there, typed or asked of their AI, are theirs. Text a model writes from a turn whose input held another person's writing in a shared thread is marked `unlicensed_input = "circle"` (the #689 column) and is Chat at most for good, for the author and the readers alike. Web and iPhone. Open: invitations for people not on Loore, shared groups that every member posts into. **Added 2026-12-23** (branch brought onto the Beta's code; spec `docs/CIRCLES.md`): the author can tick "Loore reads only this thread" (off by default): every answer asked for there, by anybody, is then written from the shared thread alone, with no profile, no other entries and no tools; before an AI reply is shared, the form says what it was written with ("Loore wrote this with your profile and 2 private entries in view."), from a record made with the request; the database is asked again right before each request of a reply in a shared thread; and `utils/thread_of_two.open_thread_of_two` opens a thread that only two people can read and neither owns, for Introductions (not connected yet).

- Family
- Close friends
- Colleagues
- Professional network
- Accountability groups

**B. External Publishing Platforms (Public)**

1. **Twitter/X** (Short-form, high-velocity)
   - Insights (1-3 sentences)
   - Questions to audience
   - Quick updates on progress/intentions
   - Format: Thread or single tweet
   - Frequency: As insights emerge

2. **Substack/Newsletter** (Long-form, low-velocity)
   - Essays (1000+ words)
   - Deep dives on topics
   - Synthesized learnings over time
   - Collections of related journal entries
   - Format: Polished article
   - Frequency: Weekly/monthly

3. **LinkedIn** (Professional, career-building)
   - Career insights
   - Professional learnings
   - Thought leadership
   - Format: 300-500 word post
   - Frequency: 2-4x per month

4. **Personal Blog/Website** (Long-form, owned platform)
   - Similar to Substack but self-hosted
   - More control, more technical setup

5. **GitHub Gists** (Technical sharing)
   - Code snippets with context
   - Technical TILs (Today I Learned)
   - Format: Code + explanation

**C. Intention Market (Discovery platform within Write or Perish)**
- Needs, desires, opportunities
- Structured for matchmaking (see Feature 4)
- Searchable and filterable
- Time-limited (intentions expire)

#### 3.4 Tiered Sharing Model

**Tier 1: Private Circles (Opt-in, named individuals)**
```
Sharing to: Family (12 people)
Privacy: Only these specific people can see
Format: Can be raw, unpolished
Content: Personal updates, vulnerable shares
```

**Tier 2: Semi-Public Circles (Opt-in, defined groups)**
```
Sharing to: Professional Network (LinkedIn connections)
Privacy: Anyone in this group can see
Format: Polished, professional
Content: Career insights, learnings, opportunities
```

**Tier 3: Fully Public (Opt-in, anyone can see)**
```
Sharing to: Twitter / Substack / Intention Market
Privacy: Public, indexed, discoverable
Format: Highly polished, valuable
Content: Universal insights, offerings, questions
```

**Progressive Disclosure:**
- User starts with Tier 1 (private circles)
- Builds confidence and habits
- Gradually opts into Tier 2 (semi-public)
- Eventually explores Tier 3 (public)
- Can always move content between tiers

#### 3.5 AI-Driven Content Routing

**The System Analyzes:**
1. **Content type** - Is this a need? Insight? Question? Opportunity?
2. **Shareability** - Is this complete enough to share?
3. **Audience fit** - Who would benefit/resonate?
4. **Format fit** - Tweet-sized? Essay-length? Technical?
5. **Channel match** - Where should this go?

**Routing Decision Tree:**

```
Journal Entry: "I've been thinking about habit formation..."
│
├─> Contains universal insight?
│   YES → Extract key framework
│   │
│   ├─> Length?
│   │   SHORT (1-3 sentences) → Suggest Twitter
│   │   MEDIUM (2-3 paragraphs) → Suggest LinkedIn
│   │   LONG (1000+ words) → Suggest Substack
│   │
│   └─> Also suggest: Professional circle, Public feed
│
├─> Contains personal need?
│   YES → Extract need statement
│   │
│   └─> Suggest: Intention Market + Close friends circle
│
├─> Contains offering/opportunity?
│   YES → Extract opportunity
│   │
│   └─> Suggest: Intention Market + Professional network
│
└─> Raw processing/venting?
    NO SHARE → Keep private
```

#### 3.6 Example Flow: Journal → Multi-Channel

**Scenario:** You write a journal entry about your struggle with burnout.

**Journal Entry (Private):**
```
God, I'm so burnt out. Work is crushing me. Had another
panic attack today. Manager keeps piling on more. I can't
say no. I hate that I can't say no. Why am I like this?

[...500 more words of processing...]

Wait. Maybe the problem isn't that I'm weak. Maybe it's
that I've been treating my energy like it's infinite. Like
burnout is a personal failing instead of a system signal.

What if burnout is feedback? Like pain telling you to
stop touching the hot stove?

Three things I'm realizing:
1. Rest isn't optional, it's strategic
2. Boundaries are skills you build, not personality traits
3. Burnout is usually a mismatch between values and actions

I need to figure out what I actually value and whether
this job aligns. And I need to learn to say no.
```

**AI Analysis:**
```json
{
  "content_type": ["insight", "need"],
  "shareability": 0.85,
  "requires_transformation": true,
  "privacy_concerns": ["mentions manager", "mentions panic attacks"],
  "suggested_shares": [
    {
      "channel": "twitter",
      "audience": "public",
      "format": "short_thread",
      "content": "After 6 months of burnout, 3 realizations:\n\n1. Rest isn't optional, it's strategic\n2. Boundaries are skills, not personality traits\n3. Burnout = mismatch between values and actions\n\nStill figuring this out, but these shifts helped.",
      "reasoning": "Universal insight, actionable, vulnerable but resolved"
    },
    {
      "channel": "linkedin",
      "audience": "professional",
      "format": "medium_post",
      "content": "[300-word version with more context, less vulnerability]",
      "reasoning": "Professional relevance, career insight"
    },
    {
      "channel": "intention_market",
      "audience": "public",
      "format": "need",
      "content": "Looking for: Thinking partners exploring the relationship between burnout and values alignment. Especially interested if you've navigated this transition.",
      "reasoning": "Explicit need, could lead to valuable connections"
    },
    {
      "channel": "family_circle",
      "audience": "close_friends",
      "format": "personal_update",
      "content": "[More raw version, includes struggle context]",
      "reasoning": "Inner circle can hold vulnerability"
    }
  ]
}
```

**User Sees:**
```
💡 Your entry today could help others:

[Twitter] (Public)
After 6 months of burnout, 3 realizations:
1. Rest isn't optional, it's strategic
2. Boundaries are skills, not personality traits
3. Burnout = mismatch between values and actions

Still figuring this out, but these shifts helped.

[Share to Twitter] [Edit] [Dismiss]

---

[Intention Market] (Public)
Need: Thinking partners exploring burnout and values alignment

[Add to Market] [Edit] [Dismiss]

---

[Close Friends] (8 people)
[Shows more personal version with context about panic attacks]

[Share to Friends] [Edit] [Dismiss]
```

**User approves all three** → Content distributed to appropriate channels.

**Results:**
- **Twitter:** 47 people resonate, 3 share their own burnout stories
- **Intention Market:** 2 people reach out who are exploring similar questions
- **Close Friends:** Mom and 2 friends respond with support and advice

#### 3.7 Cross-Platform Publishing Mechanics

**Twitter Integration:**
```python
# User authorizes Twitter OAuth
# System can post on their behalf when they approve

POST /api/upload/twitter
{
  "content": "After 6 months of burnout...",
  "type": "thread" | "single",
  "draft": false  # If true, creates draft for manual posting
}

# Returns link to tweet/thread
# Stores reference in Share model
```

**Substack Integration:**
```python
# System generates draft in Substack via API
# User can preview, edit, schedule in Substack directly

POST /api/upload/substack
{
  "title": "What I Learned About Burnout",
  "content": "[Full essay from multiple journal entries]",
  "draft": true,  # Always draft first
  "notify_subscribers": false  # User controls in Substack
}

# Returns link to Substack draft
```

**Key Principle:**
- Always create drafts first for external platforms
- User has final say before going live
- Can edit in native platform after export
- Link back to original journal entry

#### 3.8 Collections & Synthesis

**Multi-Entry Essays:**

Sometimes a shareable insight emerges across multiple journal entries over weeks.

**Example:**
- Week 1: "Started thinking about habit formation"
- Week 2: "Realized habits are identity-based"
- Week 3: "Tested a new approach, it worked"
- Week 4: "Three principles I've discovered"

**System suggests:**
"You've written 8 entries about habits over 4 weeks. There's a coherent narrative here. Want to synthesize into an essay?"

**User approves** → AI generates draft essay:
- Pulls key insights from all 8 entries
- Structures chronologically or thematically
- Adds transitions
- Creates introduction and conclusion
- Outputs 1500-word essay suitable for Substack

**User edits and publishes.**

**Value:** Your journal becomes the raw material for long-form content without additional writing burden.

#### 3.9 Privacy & Consent (Critical)

**Principles:**

1. **Explicit Opt-In**
   - Nothing shared without user approval
   - Each channel requires separate authorization
   - Can revoke channel access anytime

2. **Granular Control**
   - Choose exactly what goes where
   - Can edit before sharing
   - Can un-share after publishing (within platform limits)

3. **Privacy by Default**
   - Journal is private unless explicitly shared
   - Suggestions are suggestions, not automatic actions
   - Can disable suggestions entirely

4. **Transparent Routing**
   - Always show which channels/audiences
   - Preview exactly what will be shared
   - Explain why system is suggesting each channel

5. **Reputation Protection**
   - AI flags potentially controversial content
   - Warns about professional reputation risks
   - Requires extra confirmation for sensitive topics

---

### Feature 4: Intention Market - Serendipitous Matchmaking (NEW)

**Purpose:** Create a dynamic marketplace of needs, offerings, and intentions that enables serendipitous collaboration.

#### 4.1 Core Concept

**Traditional Networking:**
- You meet people randomly
- Exchange "what do you do?"
- Maybe find commonality, usually don't
- Weak signal of actual collaboration potential

**Intention Market:**
- You broadcast structured state (needs, offerings, intentions)
- System matches complementary intentions
- High signal of collaboration potential
- Serendipity through data

**Analogy:** It's like a bulletin board where everyone posts:
- "I'm looking for..."
- "I can help with..."
- "I'm exploring..."
- "I'm offering..."

And the system actively finds matches.

#### 4.2 Structure of Intentions

**Intention Types:**

**1. Needs** (Seeking input/help)
```json
{
  "type": "need",
  "user_id": 123,
  "statement": "Looking for thinking partner to explore consciousness",
  "details": "Interested in integrated information theory, panpsychism, and hard problem. Want to think through implications for AI.",
  "topics": ["consciousness", "AI", "philosophy"],
  "time_commitment": "1 hour/week",
  "format": ["async writing", "video calls"],
  "expires_at": "2025-12-21",  // 30 days from creation
  "visibility": "public"
}
```

**2. Offerings** (Providing help/value)
```json
{
  "type": "offering",
  "user_id": 456,
  "statement": "Can help early-stage founders with growth strategy",
  "details": "10 years in B2B SaaS growth. Will review your strategy, give feedback, answer questions. No cost.",
  "topics": ["startups", "growth", "B2B", "SaaS"],
  "time_commitment": "2-3 hours/month",
  "capacity": 3,  // Can help 3 people
  "spots_taken": 1,
  "format": ["async", "video calls"],
  "expires_at": "2025-12-21",
  "visibility": "public"
}
```

**3. Opportunities** (Collaboration/projects)
```json
{
  "type": "opportunity",
  "user_id": 789,
  "statement": "Looking for cofounder for climate tech startup",
  "details": "Building carbon accounting SaaS for SMBs. Have prototype, 5 beta customers. Need technical cofounder (full-stack). Funded, can pay market salary.",
  "topics": ["climate", "startups", "engineering"],
  "seeking": "technical cofounder",
  "requirements": ["full-stack dev", "climate interest", "startup experience"],
  "offering": ["equity", "salary", "funded runway"],
  "expires_at": "2026-01-21",  // Longer expiration for big opportunities
  "visibility": "public"
}
```

**4. Explorations** (Thinking together)
```json
{
  "type": "exploration",
  "user_id": 321,
  "statement": "Exploring: Is burnout a signal or a problem?",
  "details": "I've been reading about burnout as a mismatch between values and actions. Wondering if treating it as 'problem to solve' misses the message. Looking for others thinking about this.",
  "topics": ["burnout", "work", "values", "meaning"],
  "format": ["async discussion", "shared notes"],
  "open_to": "anyone exploring similar questions",
  "expires_at": "2025-12-21",
  "visibility": "public"
}
```

**5. Intentions** (Commitments/accountability)
```json
{
  "type": "intention",
  "user_id": 654,
  "statement": "Committing to publish 12 essays in 12 months",
  "details": "Writing about decision-making, mental models, and rationality. Publishing on Substack. Want accountability partners doing similar challenges.",
  "topics": ["writing", "accountability", "rationality"],
  "cadence": "monthly",
  "start_date": "2025-11-21",
  "end_date": "2026-11-21",
  "looking_for": "accountability partners with similar goals",
  "visibility": "public"
}
```

#### 4.3 Matchmaking Algorithm

**Three Types of Matches:**

**A. Complementary Matches** (Need + Offering)
```
User A: "Need: Help with growth strategy"
User B: "Offering: Growth strategy consulting"

Match Score: 0.95
Reason: Direct need-offering match
Action: Notify both parties
```

**B. Collaborative Matches** (Similar explorations)
```
User C: "Exploring: Consciousness and AI"
User D: "Exploring: AI alignment and sentience"

Match Score: 0.82
Reason: Overlapping topics, complementary angles
Action: Suggest connection
```

**C. Accountability Matches** (Similar intentions)
```
User E: "Intention: Write 12 essays in 12 months"
User F: "Intention: Ship 1 project per month for a year"

Match Score: 0.75
Reason: Similar commitment structure, different domains
Action: Suggest accountability partnership
```

**Matching Signals:**

1. **Semantic Similarity**
   - Embed intention statements
   - Calculate cosine similarity
   - Threshold: 0.7+ for suggestions

2. **Topic Overlap**
   - Explicit tags/topics
   - Must share at least 1 topic
   - More overlap = higher score

3. **Format Compatibility**
   - Both prefer "async writing" → +0.1
   - Mismatch (one wants calls, other wants async) → -0.2

4. **Time Compatibility**
   - Similar time commitments
   - Complementary timezones (if relevant)

5. **Reputation/Trust Signals**
   - How many past collaborations
   - Feedback from previous matches
   - Completion rate for intentions

6. **Recency & Activity**
   - Newer intentions ranked higher
   - Active users (recently posted) ranked higher
   - Expired intentions excluded

**Scoring Formula:**
```python
match_score = (
    0.40 * semantic_similarity +
    0.25 * topic_overlap +
    0.15 * format_compatibility +
    0.10 * time_compatibility +
    0.10 * reputation_score
)

# Only suggest if match_score > 0.7
```

#### 4.4 User Experience

**Posting to Intention Market:**

User writes in journal:
```
"I wish I could find someone to explore consciousness with.
I've been reading about IIT and panpsychism but don't have
anyone to think through the implications with."
```

System suggests:
```
💡 This sounds like an intention to share!

[Intention Market] (Public)
Intention: Looking for thinking partner to explore consciousness

Details: Interested in integrated information theory,
panpsychism, hard problem of consciousness. Want to think
through implications for AI and ethics.

Time: ~1 hour/week, async discussion or video calls
Topics: #consciousness #AI #philosophy

This will be visible to all users. People with similar
interests will be notified.

[Post to Market] [Edit] [Dismiss]
```

**Receiving a Match:**

Notification:
```
🎯 We found a match for your intention!

You posted: "Looking for thinking partner to explore consciousness"

@alex posted: "Exploring: How does consciousness relate to AI alignment?"

Match: 87% (high overlap in topics and interests)

Alex's background:
- AI researcher, philosophy hobbyist
- Written 15 entries about consciousness
- Currently exploring: panpsychism, integrated information theory

[View Full Profile] [Connect] [Pass]
```

**Connection Flow:**

1. **User clicks "Connect"**
2. **System creates introduction:**
   ```
   Alex, meet Jordan. Jordan, meet Alex.

   You both posted intentions about consciousness:

   Jordan: "Looking for thinking partner to explore consciousness"
   Alex: "Exploring: How does consciousness relate to AI alignment?"

   Your overlapping interests:
   - Integrated information theory
   - AI alignment and sentience
   - Philosophy of mind

   We think you'd have interesting conversations.

   This connection is private. You can:
   - Exchange writing (share journal entries)
   - Schedule calls
   - Create shared exploration thread

   [Start Conversation]
   ```

3. **Both users get private thread in Write or Perish**
4. **Can exchange messages, share journal entries, schedule calls**
5. **After collaboration:**
   - Can leave feedback (optional)
   - Can continue connection or close it
   - Can make public what emerged (optional)

#### 4.5 Market Views

**Browse View:**

User can browse all active intentions by:
- Type (needs, offerings, opportunities, explorations, intentions)
- Topic (#AI, #writing, #startups, #philosophy, etc.)
- Recency (newest first)
- Match score (if they have posted intentions)

**Feed View:**

Personalized feed based on:
- User's own posted intentions (show matches)
- User's topics of interest (from profile)
- User's writing patterns (from journal analysis)

**Search View:**

Free-text search across all intentions:
- "looking for cofounder"
- "help with growth"
- "exploring consciousness"
- "accountability partner"

#### 4.6 Expiration & Freshness

**Why Intentions Expire:**
- Needs get met (no longer looking)
- Offerings get filled (capacity reached)
- Explorations conclude (moved on to other topics)
- Intentions complete (goal achieved)
- Market stays fresh (no stale listings)

**Default Expiration:**
- Needs: 30 days
- Offerings: 30 days (or when capacity filled)
- Opportunities: 60 days
- Explorations: 30 days
- Intentions: Duration of commitment (e.g., 365 days for yearly goal)

**Renewal Prompts:**
```
Your intention "Looking for cofounder" expires in 3 days.

Status: You've connected with 5 people, 2 active conversations

[Renew for 30 more days] [Mark as Fulfilled] [Let Expire]
```

#### 4.7 Success Stories & Feedback Loop

**Track Outcomes:**
```
Intention: "Looking for growth advice"
  → Matched with User B (offering growth consulting)
    → 3 calls scheduled
      → User feedback: "Extremely helpful, changed my strategy"
        → Outcome: Successful match
```

**Learn from Patterns:**
- Which types of intentions get most matches?
- Which topics have highest successful collaboration rate?
- Which users are best at creating value in matches?
- What time commitments work best?

**Improve Matching:**
- Upweight factors that predict successful collaborations
- Downweight factors that don't matter
- Identify "super-connectors" (good at helping others)

#### 4.8 Community Norms & Moderation

**Guidelines for Posting:**

1. **Be Specific**
   - Bad: "Want to learn stuff"
   - Good: "Want to learn Rust, especially async programming"

2. **Offer Context**
   - Bad: "Need help"
   - Good: "Need help designing database schema for multi-tenant SaaS"

3. **Respect Time**
   - Always specify time commitment
   - Honor commitments you make
   - Communicate if things change

4. **Give More Than You Take**
   - Post offerings, not just needs
   - Help others when you can
   - Share what you learn

5. **Be Authentic**
   - Post real needs/offerings
   - Don't spam the market
   - Don't post for status

**Moderation:**
- User reporting for spam/abuse
- AI flags low-quality or vague intentions
- Reputation system (see next section)

#### 4.9 Reputation & Trust

**Reputation Signals:**

```python
class UserReputation:
    # Completion rate
    intentions_posted = 12
    intentions_fulfilled = 9  # 75% completion rate

    # Responsiveness
    average_response_time = "4 hours"
    response_rate = 0.92  # Replies to 92% of matches

    # Value created
    matches_initiated = 15
    successful_collaborations = 8  # As rated by partners
    feedback_score = 4.6  # Out of 5

    # Giving vs. taking
    offerings_posted = 8
    needs_posted = 4
    giving_ratio = 2.0  # Gives 2x more than takes
```

**Display on Profile:**
```
@alex
- 8 successful collaborations (94% positive feedback)
- Usually responds within 4 hours
- Strong track record helping with: growth, startups, writing
- Currently has capacity to help 2 more people
```

**Use in Matching:**
- Higher reputation users shown first
- Low reputation users (new or poor track record) shown with caution
- Super-connectors highlighted

**Earned Over Time:**
- New users start neutral
- Build reputation through successful matches
- Maintain reputation through responsiveness
- Lose reputation through flaking or poor feedback

#### 4.10 Advanced Features

**1. Group Matchmaking**

Instead of 1:1 matches, form groups:

```
5 users all posted: "Intention: Daily writing habit"

System suggests: "Want to form an accountability group?"

[Form Group of 5]
- Daily check-ins
- Shared progress tracking
- Peer support
```

**2. Event Creation**

From market intentions to organized events:

```
8 users in Bay Area posted about "exploring consciousness"

System suggests: "Want to organize a meetup?"

[Create Event]
- Date/time TBD (poll attendees)
- Location: SF
- Format: Discussion + shared readings
```

**3. Project Boards**

Long-term collaborations need structure:

```
Matched for: "Build climate tech project together"

[Create Project Board]
- Shared tasks
- Timeline
- Resources
- Meeting notes (integrated with Write or Perish journals)
```

**4. Referrals**

```
You posted: "Need help with growth strategy"
You matched with User B
User B helped you

System: "Know someone else who'd benefit from User B's help?"
[Refer a Friend]
```

**5. Market Analytics (Public)**

```
Intention Market Stats:
- 234 active intentions
- 89 matches this week
- Most common topics: #AI (45), #writing (32), #startups (28)
- Highest success rate: Accountability partnerships (87%)
- Average match score: 0.76
```

Transparency builds trust and helps users understand market dynamics.

---

### Alchemical Mode — Guided Depth Work (NEW, spec'd July 2026)

**Purpose:** Let a user progress through deep transformative source material — at their own pace, in their own language, at the right time — with Loore as the translator and guide.

**Not one of the four network features:** Alchemical Mode is a depth extension of Feature 1 (single-player, private). It exists because Loore holds something no book can use on its own: enough context on the user (profile, intentions, the full arc of their sharing) to know *what* in a source is relevant to them *right now*, and how to say it so they actually hear it.

#### Core Concept

Serious contemplative/meta-rational source material is famously hard to enter: the language is idiosyncratic, the relevant part depends on where the reader currently is, and reading it too early (or in the wrong frame) ranges from useless to destabilizing. Loore inverts the access problem — instead of the user going to the source, the source comes to the user, filtered for current relevance and translated into their vocabulary, keyed to what their recent sharing shows they're ready for.

#### Sources (user selects one)

1. **David Chapman's body of text** — Vividness, Meaningness, Buddhism for Vampires, … *(licensing/permission: open decision)*
2. **Mark Lippmann's (meditationstuff) Meditationbook.page** — freely available; the PoC source
3. **Petr's own book** — spirituality through a scientific lens

Sources are pluggable per-source content + prompt packages; more can follow.

#### Mechanics (authoritative spec, 2026-07-01)

1. **Mode unlock (our-side pre-filter):** a separate LLM process checks the last couple of months of the user's data against a safety/readiness checklist. Only users identified as "ready" — based on the depth and content of their sharing — are ever shown the mode.
2. **Offer + opt-in (user-side):** the mode is then *offered*, with strong disclaimers that this is experimental and at one's own risk. Nothing activates without explicit opt-in.
3. **The Alchemy home card:** opting in enables a new home card — **Alchemy** — backed by a special *hidden* prompt carrying the selected source. The agent walks the user through the material: surfacing what's relevant to their current state, translating it into their language, pacing by what their ongoing sharings show.

#### Design Notes

- **Double gate is the safety model:** readiness pre-filter (system) AND informed opt-in (user). Neither alone suffices.
- **The hidden prompt is deliberate:** the user meets the material through the guide, not as a text dump — that's the whole point of the mode.
- **Readiness is continuous, not one-shot:** the same signal (current sharings) that unlocks the mode paces progression inside it.

#### Open Decisions

- Contents of the safety/readiness checklist (safety criteria are Petr's call)
- Licensing/permission for third-party corpora (Chapman; Lippmann's page is freely available, used for the PoC)
- Adverse-effects handling: pause/exit mechanics, whether the mode can self-suspend if sharings indicate destabilization
- Discoverability: whether non-ready users ever learn the mode exists

**Status:** 📋 Spec'd (July 2026), PoC in development — readiness checker + opt-in flow + Alchemy card, dark behind a flag; Meditationbook.page as first source

---

## How The Four Features Work Together

### The Complete Flywheel

```
1. JOURNAL (Feature 1)
   Write about challenges, insights, questions
   ↓
2. DOWNLOAD (Feature 2)
   System surfaces relevant bookmarks from MemeOS
   You consume, learn, get inspired
   ↓
3. Process in JOURNAL
   Synthesize readings with your thinking
   New insights emerge
   ↓
4. UPLOAD (Feature 3)
   System suggests sharing insights to appropriate channels
   - Tweet the framework
   - Essay on Substack
   - Update to close friends
   ↓
5. INTENTION MARKET (Feature 4)
   Extract needs/offerings from your writing
   - Post: "Looking for feedback on this framework"
   - Match with people who can help or benefit
   ↓
6. CONNECTIONS FORM
   Matched users exchange ideas
   Collaborations begin
   ↓
7. Back to JOURNAL
   Write about collaboration, new questions emerge
   ↓
   CYCLE REPEATS
```

### Example: Complete Journey

**Week 1: Journal (Feature 1)**
```
"I'm struggling with burnout. Reading about it but
nothing seems to help. Maybe I'm approaching it wrong?"
```

**Week 1: Download (Feature 2)**
```
System surfaces from MemeOS:
- Article on burnout as system signal (saved 3 months ago)
- Podcast on values alignment (saved 1 month ago)
- Thread on boundaries as skills (saved 2 weeks ago)

You read/listen, insights click.
```

**Week 2: Journal**
```
"OH. Burnout isn't a personal failing, it's a mismatch
between values and actions. That's why rest alone doesn't
fix it. I need to examine what I actually value."

[Journal 3 more entries exploring this]

Realize: I value autonomy, but job is micromanaged.
That's the root cause.
```

**Week 2: Upload (Feature 3)**
```
System suggests:
[Twitter] "After 6 months of burnout, realized: it's not
about rest, it's about values alignment. Most burnout is
a mismatch between what you value and what you're doing."

[LinkedIn] Essay: "Burnout as Signal: What Your Exhaustion
Is Trying to Tell You"

[Intention Market] "Looking for: Others who've navigated
burnout → career transition. Want to think through next steps."

You approve all three.
```

**Week 3: Intention Market (Feature 4)**
```
Match found!

@sam posted: "Recently left corporate job due to burnout,
now consulting. Happy to share what I learned."

You connect. Have 3 conversations.

Sam shares their framework for evaluating next career moves.
```

**Week 4: Journal**
```
"Conversations with Sam were so helpful. Their framework
is brilliant:
1. List your top 3 values
2. Rate current job on each (1-10)
3. Identify what would be a 10 for each
4. Look for roles that match

Applied it. Realized I need: autonomy, impact, learning.
Current job: 3, 5, 4.
Consulting might be: 9, 7, 8.

I think I know what to do."
```

**Week 4: Upload**
```
[Substack Essay] "A Framework for Career Decisions When
You're Burnt Out" (synthesizes your journey + Sam's framework)

[Twitter] "Want to thank @sam for helping me think through
burnout → career transition. Their values-based framework
changed everything. Here's what I learned..."

[Intention Market] "Offering: Happy to share values-based
career framework with others navigating burnout. Paying
forward @sam's help. Capacity for 3 people."
```

**Week 5: Intention Market**
```
3 matches on your offering.

You help 3 people think through their career decisions.

Each conversation sparks new insights for you.

Back to journal to process.
```

**Result:**
- Personal growth through journaling
- Learning through curated content
- Sharing through multiple channels
- Connection through intention market
- Contribution by helping others
- Continuous insight generation

**The flywheel accelerates.**

---

## Technical Architecture

### Data Models

```python
# Feature 3: Upload
class Share(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    node_id = db.Column(db.Integer, db.ForeignKey("node.id"))

    # Content
    original_content = db.Column(db.Text)
    transformed_content = db.Column(db.Text)

    # Channels (can share to multiple)
    channels = db.Column(db.ARRAY(db.String))  # ["twitter", "linkedin", "substack"]

    # External references
    twitter_url = db.Column(db.String)
    linkedin_url = db.Column(db.String)
    substack_url = db.Column(db.String)

    # Audience
    audience_tier = db.Column(db.String)  # "private_circle", "semi_public", "public"
    audience_ids = db.Column(db.ARRAY(db.Integer))  # Specific users if private

    # Metadata
    content_type = db.Column(db.String)  # "insight", "need", "offering", etc.
    topics = db.Column(db.ARRAY(db.String))

    # Status
    status = db.Column(db.String)  # "suggested", "approved", "published", "deleted"
    published_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# Feature 4: Intention Market
class Intention(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    node_id = db.Column(db.Integer, db.ForeignKey("node.id"))  # Source journal entry

    # Core fields
    type = db.Column(db.String)  # "need", "offering", "opportunity", "exploration", "intention"
    statement = db.Column(db.String(500))  # Short headline
    details = db.Column(db.Text)  # Full description

    # Matching metadata
    topics = db.Column(db.ARRAY(db.String))
    embedding = db.Column(Vector(1536))  # For semantic matching

    # Logistics
    time_commitment = db.Column(db.String)  # "1 hour/week"
    format_preferences = db.Column(db.ARRAY(db.String))  # ["async", "video calls"]
    capacity = db.Column(db.Integer)  # For offerings (how many people can you help)
    spots_taken = db.Column(db.Integer, default=0)

    # Lifecycle
    status = db.Column(db.String)  # "active", "fulfilled", "expired", "cancelled"
    posted_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at = db.Column(db.DateTime)
    fulfilled_at = db.Column(db.DateTime)

    # Visibility
    visibility = db.Column(db.String)  # "public", "network", "private"


class Match(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    intention_a_id = db.Column(db.Integer, db.ForeignKey("intention.id"))
    intention_b_id = db.Column(db.Integer, db.ForeignKey("intention.id"))
    user_a_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    user_b_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    # Matching
    match_score = db.Column(db.Float)
    match_reason = db.Column(db.Text)  # Explanation of why they matched
    match_type = db.Column(db.String)  # "complementary", "collaborative", "accountability"

    # Status
    status = db.Column(db.String)  # "suggested", "accepted", "active", "completed", "cancelled"
    suggested_at = db.Column(db.DateTime, default=datetime.utcnow)
    accepted_at = db.Column(db.DateTime)
    completed_at = db.Column(db.DateTime)

    # Outcome
    feedback_a = db.Column(db.Float)  # Rating from user A (1-5)
    feedback_b = db.Column(db.Float)  # Rating from user B
    feedback_text_a = db.Column(db.Text)
    feedback_text_b = db.Column(db.Text)
    outcome = db.Column(db.String)  # "successful", "unsuccessful", "ongoing"


class Connection(db.Model):
    """Tracks connections formed through matches"""
    id = db.Column(db.Integer, primary_key=True)
    user_a_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    user_b_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    # Origin
    match_id = db.Column(db.Integer, db.ForeignKey("match.id"))

    # Type
    connection_type = db.Column(db.String)  # "accountability", "collaboration", "mentorship"

    # Activity
    last_interaction = db.Column(db.DateTime)
    interaction_count = db.Column(db.Integer, default=0)

    # Status
    status = db.Column(db.String)  # "active", "completed", "inactive"
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
```

### API Endpoints

```
# Feature 3: Upload
POST   /api/upload/analyze             # Analyze node for sharing opportunities
POST   /api/upload/channels             # Share to specific channels
GET    /api/upload/suggestions          # Get pending share suggestions
PUT    /api/upload/:id/approve          # Approve share
DELETE /api/upload/:id                  # Delete/unshare

# External integrations
POST   /api/upload/twitter              # Post to Twitter
POST   /api/upload/linkedin             # Post to LinkedIn
POST   /api/upload/substack             # Create Substack draft
GET    /api/upload/oauth/twitter        # OAuth flow for Twitter
GET    /api/upload/oauth/linkedin       # OAuth flow for LinkedIn

# Feature 4: Intention Market
POST   /api/intentions                  # Create intention
GET    /api/intentions                  # Browse market
GET    /api/intentions/:id              # Get specific intention
PUT    /api/intentions/:id              # Update intention
DELETE /api/intentions/:id              # Cancel intention

GET    /api/intentions/matches          # Get matches for my intentions
POST   /api/intentions/search           # Search market
GET    /api/intentions/feed             # Personalized feed

# Matching
POST   /api/matches/:id/accept          # Accept a match
POST   /api/matches/:id/decline         # Decline a match
PUT    /api/matches/:id/feedback        # Leave feedback after collaboration
GET    /api/matches                     # My active matches

# Connections
GET    /api/connections                 # My connections
GET    /api/connections/:id             # Connection details
POST   /api/connections/:id/message     # Message in connection thread
```

---

## Business Model

### Monetization Strategy

**Free Tier:**
- Unlimited journaling
- Basic sharing to circles (manual)
- View intention market (read-only)
- Limited downloads (10 MemeOS recommendations/month)

**Premium Tier ($15/month):**
- AI-powered share suggestions
- Multi-channel publishing (Twitter, LinkedIn, Substack)
- Post to intention market (unlimited)
- Unlimited MemeOS recommendations
- Advanced matching (get notified of matches)
- 5 active connections

**Pro Tier ($30/month):**
- Everything in Premium
- Auto-sharing mode
- Unlimited active connections
- Priority matching (shown first)
- Group matchmaking
- Analytics dashboard
- API access

### Value Proposition by Tier

**Free → Premium ($15/mo):**
"Upgrade to share your insights effortlessly and find collaborators through the intention market"

**Premium → Pro ($30/mo):**
"Upgrade for unlimited connections and priority matching"

### Network Effects

**Single-Player Value:**
- Feature 1 (Journaling): Works alone
- Feature 2 (Download): Works alone (with MemeOS)
- Feature 3 (Upload): Partly works alone (can publish without audience)

**Multi-Player Value:**
- Feature 4 (Intention Market): Requires network
- But: Even 100 active users creates significant value
- And: Grows exponentially with network size

**Cold Start Strategy:**
0. ✅ Per-account cold start (2026-08-27): admin pre-fills a whitelisted account from its Community Archive tweets → batch-built "public persona so far" profile, so a new signup never faces the blank page
   - ✅ Opt-in (2026-08-27): X-login signups answer yes / not now on `/alpha-thank-you` (and once more on `/welcome`); escapable, nothing preselected, unanswered ≠ declined
   - ✅ Changeable in Settings (#662, A.91): "Start from your tweets" on the Account page (web and iPhone) shows the answer and changes it both ways. A no stops every pre-fill (also one already fetching) and leaves the tweets a pre-fill brought in out of every AI read of the user's writing as a whole (profile builds, intentions, recent context, a reply's background writing); the tweets, profile and intentions already made stay (the profile and intentions in use until edited), and the text says so; a first build under way when the no comes merges nothing read from the tweets; an account loaded from a bundle behaves the same
   - ✅ Prepared material from the lab (#698, A.103): the lab exports each pre-filled Community Archive member's tweets, profile and intentions as a bundle in private storage, keyed by their X id (no model runs again). The admin's "Make ready from prepared material" loads one into the account with that X id, or opens one under its handle; a signed-in person whose X id an X sign-in proved and who answers Yes gets theirs loaded automatically ("Preparing your starting point…" on the web and the iPhone, then their profile) and is let in when it is ready. A no, no answer, AI usage None or a match by handle never loads; a no during a load keeps what was loaded, and a later Yes continues. Loaded material is always private, with AI usage at most "chat". A final the lab wrote with a small model is merged again once on production with the account's merge model (Opus 5.5 for a new person), from the loaded windows (Peter, 2026-11-13). Off until `PREFILL_BUNDLES_ENABLED`; runbook `docs/PREFILL-BUNDLES.md`
   - ✅ The latest export first, then only the newer tweets (#712, A.118, 2026-11-20): with the Community Archive's API key, a pre-fill imports the account's tweets from the archive's latest daily export and asks the archive's API only for the tweets after it, newest first, stopping at the first page of tweets the account already has. A large account costs a few requests instead of hundreds; an account the export does not hold is read whole, as before. A no to "Start from your tweets" stops the read between pages.
   - ✅ The usual profile notice after a late final merge (#731, A.115, Peter 2026-11-21): when the final merge of a loaded starting point takes longer than the wait and the person is let in with the loaded profile, the app's profile watcher follows the merge like a profile build (the Profile page shows "Integrating profile versions"), and when the merge saves its version the person gets "Your profile has been updated ✓" wherever they are in the app, on the web and the iPhone. A merge that finished within the wait gives no notice (the merged profile is the first one they read); one that ends without a version says nothing; an app opened after the merge finished shows nothing, as after a usual build
1. Launch Features 1-3 first (single-player value)
2. Build user base (waitlist, invite-only)
3. Launch Feature 4 when 500+ users (critical mass)
4. Growth through word-of-mouth (successful matches invite friends)

---

## Open Questions

### Product Design

1. **Share Approval**
   - Should all shares require approval, or trust AI after learning preferences?
   - What's the balance between friction (safe) and effortless (risky)?

2. **Channel Priorities**
   - If AI suggests 3 channels for same content, does user pick one or all?
   - How to avoid overwhelming user with too many suggestions?

3. **Intention Expiration**
   - Should system auto-renew popular intentions?
   - How to handle "evergreen" offerings (always have capacity)?

4. **Match Volume**
   - How many matches to suggest per user per week?
   - Too many = overwhelming, too few = limited serendipity

5. **Connection Management**
   - Should there be a limit on active connections?
   - How to transition from matched → connected → collaboration?

### Technical

6. **Substack Integration**
   - Substack API has limitations - is email export + manual import acceptable?
   - Or build custom Substack-like feature in Write or Perish?

7. **Twitter Rate Limits**
   - Twitter API restricts posting - how to handle if user is active?
   - Queue system? Rate limiting notifications?

8. **Embeddings Cost**
   - Embed every intention (ongoing cost)
   - Batch embedding vs. real-time?

9. **Matching Performance**
   - With 10k intentions, how fast can we match?
   - Precompute recommendations or on-demand?

### Community

10. **Moderation**
    - Human moderators or AI-only?
    - How to handle spam in intention market?
    - Report system design?

11. **Norms**
    - How to encourage high-quality intentions?
    - How to discourage low-effort posts?
    - Should there be "karma" or reputation beyond feedback?

12. **Collaboration Accountability**
    - If someone matches but never responds, what happens?
    - Reputation penalties for flaking?

### Privacy & Safety

13. **Public Sharing Risks**
    - What if someone posts something they regret to Twitter?
    - How to warn without being paternalistic?

14. **Doxxing Prevention**
    - Intention market profiles show location?
    - How much info to reveal before connection?

15. **Harassment**
    - Block users from seeing your intentions?
    - Report inappropriate match requests?

---

## Success Metrics

### Feature 3: Upload

**Engagement:**
- % of journal entries that generate share suggestions
- % of suggestions accepted
- Time from suggestion to approval (lower = more effortless)

**Value:**
- External engagement (Twitter likes, LinkedIn comments, Substack subscribers)
- User-reported value ("Did sharing this help others?")

**Don't Measure:**
- Total shares (incentivizes over-sharing)
- Vanity metrics (follower counts)

### Feature 4: Intention Market

**Participation:**
- % of users who post intentions
- Intentions per active user per month
- Balance of needs vs. offerings (goal: 60% offerings, 40% needs)

**Matching:**
- Match success rate (suggested → accepted)
- Time to first match (how fast do people find matches)
- Match quality (feedback scores)

**Outcomes:**
- Collaboration completion rate
- User-reported value ("Did this match help you?")
- Repeat collaboration rate (matched users work together again)

**Don't Measure:**
- Total intentions (incentivizes spam)
- Match volume alone (quality > quantity)

### Combined

**Flywheel Metrics:**
- % of users using all 4 features
- Time from journal → share → match → journal cycle
- Retention by feature usage (more features = higher retention?)

**Qualitative:**
- "Has Write or Perish helped you connect with valuable people?"
- "Have your journal insights helped others?"
- "Have collaborations led to real-world outcomes?" (projects, friendships, opportunities)

---

## Conclusion

The four-feature ecosystem creates a **complete loop for thinking, learning, creating, and connecting:**

1. **Effortless Journaling** - Capture raw thoughts
2. **Download** - Learn from curated content
3. **Upload** - Share refined insights to the world
4. **Intention Market** - Find collaborators and opportunities

**Each feature enhances the others:**
- Journaling generates content for Upload
- Upload creates visibility for Market
- Market creates connections that inspire more Journaling
- Download informs what you write about

**The result:** A platform where:
- Private reflection fuels public contribution
- Consumption informs creation
- Serendipitous collaboration emerges from expressed intentions
- Value flows in all directions (consume, create, share, connect)

**This has never been built before.**

Most platforms optimize for one thing:
- Twitter: Broadcasting
- Substack: Publishing
- LinkedIn: Professional networking
- Meetup: Events

Write or Perish integrates them all, rooted in authentic private journaling.

**Next steps:**
1. Validate assumptions with potential users
2. Design UI mockups for all 4 features
3. Answer open questions above
4. Build Feature 3 (Upload) first - it's valuable even without Feature 4
5. Launch Feature 4 (Market) when user base reaches critical mass

This could fundamentally change how knowledge work happens: from isolated individuals to distributed intelligence network.

Let's build it.
