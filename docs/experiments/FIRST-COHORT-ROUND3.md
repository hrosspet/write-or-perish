# First experience, round 3: what changes (design by Claude from Peter's notes of 1 December)

Peter's words are quoted where they decide something. Everything stays behind `COHORT_V1`.

## The experience, in order

1. Peter replies on X under one of the person's tweets, with a link to the letter.
2. **Letter page, signed out.** Three parts:
   - **Shared part:** the same for everyone (who Peter is, what Loore is, what people who use it said, what he is inviting to). Markdown.
   - **Personal public part:** written for the person from their public tweets. Anyone with the link reads it.
   - **Private part, covered:** "more intimate ... covered behind signup". The covered text is NOT sent to the browser. In its place: a fixed placeholder of grey bars (same for every invitation; it must not reveal the real length) and the explanation, framed as privacy, never as a paywall: "The rest of this letter is for @handle alone. Sign in with X, so that only you can read it. No card is asked for." Then the button "Sign in with X to read the rest", and "Not for me", and the existing quiet line for other people (waiting list).
3. **Letter page, signed in as the invited account** (this is where they land after sign-in and the terms; no longer the group page): the whole letter with the private part shown in place, then the choice:
   - **"Reflect in private"**: "Loore has a question prepared for you." Voice or text.
   - **"Interview for <group name>"** (only when the cohort offers a group): one or two sentences on what it is and what it asks (interview with Loore, a report you redact and send, one call with Peter, the group calls).
   - "Not for me" stays.
   Both ways stay open afterwards: someone who reflected first can start the interview later, and the other way round. The letter stays reachable from the group page / the top link.
4. **Private reflection.** An ordinary Loore conversation (the standard agentic prompt, profile, memory saving all as usual) with one added section for this thread only (prompt key `cohort_first_reflection`). Loore writes the first message: one or two sentences saying that this is private and that a question was prepared for them from their public tweets, "that you might benefit from asking yourself", then the question, verbatim as stored on the invitation. Nothing else in the first message. If the invitation has no question, the default (Peter): "ask the user to reflect on what brought them into this moment in time. And what their expectations from, or hopes for Loore are." After the first message it is a normal reflection: follow the person, no interview list, no report.
5. **Interview** (only when the cohort offers a group). As built, with new ground and a new opener (below). After the report is sent, the page offers the private reflection: "Loore has a question prepared for you based on your public tweets, that you might benefit from asking yourself."
6. **Report: redact, do not rewrite.** Peter: "they would just get the report draft and they would be only able to select it ... highlight part of a text and ... press delete ... It wouldn't be delete but blank" ("better called redacting. I mean the black box character, that would replace each character that was selected"), "they can undo", then a free section "do you want to add anything else we should know?", then exactly two choices: "send this to the founder or delete my account and all my data ... they'll be able to close it and everything will be saved".
   - The draft is shown read-only. Selecting text and pressing "Redact" (button near the selection, and the Delete/Backspace key while a selection is active) blacks it out. Clicking a redacted span offers "Restore". "Restore everything" exists. Works with touch selection on a phone.
   - One free text field under the draft: "Anything else Peter should know?" (optional, the person's own words, editable freely).
   - Buttons: **"Send to Peter"** and **"Delete my account and all my data"**. A line under them: "You can also close this page. Everything is kept, and you can come back."
   - "Delete my account…" uses the EXISTING account deletion (scheduled, restorable for thirty days) with one confirming step that says so. No new deletion code.
   - Gone from this page: "Send nothing", "Write it myself", free editing of the draft. Kept: "Continue the interview", "Draft again" (drafting again discards redactions after a confirm).
   - What is stored and sent: redactions are stored as ranges on the draft, server-side. On send, the server builds the report text with every redacted character replaced by `█` (U+2588), line breaks kept, spaces inside a redacted range also replaced (one continuous bar), and appends the free section under a heading. The original text of redacted ranges never reaches the founder's side by any route (entry, versions/history, search, notifications, exports). The person keeps their unredacted draft privately, so that after "take it back" they can restore and send again.
   - Display: a run of `█` is drawn as a bar about as wide as the text it replaces (for example a span of width N `ch`), not as N full-width block glyphs, in the report editor and in the report as the founder reads it. If doing that in the general entry view is not a small change, do it in the report views only and leave raw `█` elsewhere.
   - Redacting everything is allowed; the founder then receives only bars. An empty free section is fine.
7. **Call with Peter, admit, group**: as built. Peter: "either the group thing happens, or it doesn't. If it does, then the 1:1 with me is required."
8. **Profile banner** (Peter): after the person's first reflection or interview, a dismissible banner in Loore: "Have you seen the private profile Loore prepared for you from your public tweets?" linking to the profile page; it disappears for good once they visit their profile page or dismiss it. Only for accounts that came through an invitation and have a prepared profile.

## Data and admin

- `Cohort`: `offers_group` (bool, default true). A cohort with it off is a plain batch of invitations: letter → private reflection only; no interview, report, call or group page; the free period and the cost ceiling work the same. The existing `about` text becomes the shared part of the letter (label in admin: "The part of the letter everyone reads"); keep a separate short text for the group description used on the choice and the group page if the code needs one.
- `CohortInvitation`: `letter_private` (encrypted like the letter), `first_question` (encrypted, nullable), `reflection_node_id`, `reflection_started_at`, redaction ranges + free section for the report draft, banner-dismissed marker (wherever it fits best).
- Admin form per invitation: public personal part, private part, question (optional; the form says what the default is when empty). Preview shows both states: signed out (covered) and signed in. The table gains "reflection begun" as a step; still no text of theirs and no link to any.
- The founder never sees the reflection, as with the interview.

## Interview prompt: new ground

Peter: "the whole experience set up must convey the gravity of the looming singularity, but shouldn't bias the user only towards x-risk and dark stuff. The user should be aware of it, but focus on 1) how it's all landing on them, how they are experiencing it (that's the reflective, introspective aspect of Loore) and 2) what they personally can/want to do about it (that's the potentially more collaborative aspect)". From his notes: their role in it; "hopes and fears regarding the singularity"; "what good do they want to preserve for the singularity or what good things would they want to amplify as well as ... what to decrease or to have less of"; "let them ask anything regarding Loore and the singularity support. We want to hear more from them"; then an open one: "How are you feeling about all this, about Loore, about the singularity support and or anything?"

Ground, replacing the old six items:
1. How the arrival of transformative AI is landing on them: what they notice in their days, work, body, sleep, relationships. The experience, not the opinion.
2. What they hope for and what they fear, both, in that order of their choosing; ask for the one they named less.
3. What good they want kept or made more of through this change, and what they want less of.
4. What they personally can or want to do about any of it, and what stops them.
5. What they would want from a small group of people who meet about this, what they would bring, and what would make them leave.
6. Their questions: anything about Loore, the group, or Peter. And whether there is something Peter should know or should not ask about.
7. Last, open: how they are feeling about all this now — Loore, the group, anything.

Opener: the three sentences about privacy and the report stay. The first question is about item 1, made specific from what they wrote in public about AI when the profile or letter gives something; otherwise plain. It is NOT the question stored for private reflection, and the interview must not ask that question at all. The rules for asking stay (one at a time, follow the answer, no interpretation, no praise, no selling, nothing promised). Add: do not steer toward catastrophe or toward optimism; take both seriously when the person brings them.

Report sections follow the new ground: How it is landing on me / What I hope and what I fear / What I want kept, and what I want less of / What I can or want to do / What I want from the group and what I would bring / My questions / What to be careful with. The intro draft for the group follows from the report as before, built only from unredacted text.

## Decided since, 1 December (Peter)

- **The letter is written out the first time.** "The first time the letter is opened on a device, the text appearing on the screen should be animated in the similar way a LLM response would be generated on the fly. If they refresh or come back later to it from the same device, it should be already displayed in full." The public parts are written out word by word (the whole public letter in 10 to 20 seconds); the cover, the explanation and the buttons appear when it ends. After sign-in the private part is written out the same way, once. Nothing skips it ("NO skip"); it is marked as shown on the device only when it ends. Reduced motion shows everything at once, and screen readers get the whole text from the start.
- **Sending the report is one-off.** It is sent once and can't be taken back. After Send the redactions and the free section are frozen; no new report is drafted or sent; the interview stays a private conversation. Before Send the page says so beside the button, and Send asks once more. The page after Send shows the report as the founder reads it, read-only.
- **The full draft exists only as the person's own private, encrypted entry**; what is shared is a separate entry whose stored text already has the bars, and nothing is redacted when it is read.

What was built, and what is still open, is in `FIRST-COHORT-PR.md`, "Changes after Peter's notes, 1 December".

