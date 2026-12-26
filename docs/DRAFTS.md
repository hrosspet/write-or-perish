# The drafts of a writing form (#1014, #1024, #1029, A.246; #1027, A.247)

What a person writes stays until they send it or discard it:

- The answer to Send deletes the draft of the text that was sent, and no text
  that was changed since.
- A save never goes over a text that its form hasn't shown to the person.
- Where two texts meet, both stay.
- What isn't saved yet stays when its form closes, and the next form at the
  place goes on with it.

Code: `backend/utils/draft_forms.py` (which draft a request means),
`backend/routes/drafts.py`, `Draft.form_key`, `Draft.form_revision`;
`frontend/src/hooks/useDraft.js`, `utils/unsavedDrafts.js`,
`utils/openForms.js`, `utils/writtenUnder.js`, `components/NodeForm.js`. Tests: `test_draft_forms.py`,
`test_draft_forms_postgres.py` (needs a throwaway PostgreSQL),
`changedAfterSend.test.js`, `NodeForm.changedAfterSend.test.js`,
`NodeForm.draftNotLoaded.test.js`, `NodeForm.leaving.test.js`,
`NodeForm.recoveryFails.test.js`, `NodeForm.lateWords.test.js`.

A *place* is a new entry, the reply to one entry, or the edit of one entry. A
*form* is one opening of a writing form. A place can have several forms at
once: one whose Send still waits for its answer and the one opened after it,
two tabs, two devices. Each of them has its own draft.

## What a client sends and gets

| Field | What it is |
|---|---|
| `form_key` | A random text of at most 64 characters. The form makes it when it is opened and keeps it while it is open. Opened again, it is another form with another key, unless it goes on with a text that wasn't saved. |
| `revision` | A whole number: 0 when the form opens, then one more for each change of its text or of a chosen setting, also for a change that isn't saved yet. |
| `version` | The server's name for a draft as it is now: the draft, its text and the settings chosen for it. The client keeps it and sends it back as it came. |
| `continues` | The `version` of the draft this form goes on with: the one it took as its text, and after each save the one in the answer. Left out while there is none. |
| `shown` | The `version` of a draft the person has seen and now sends or discards. May repeat. |
| `session_id` | The recording whose text the form holds, until the text is sent or discarded. |
| `entry_id` | After Send of a new entry or a reply: the entry that the text was saved as. |
| `user_id` | The account the text belongs to. When somebody else is signed in by then: 403, and nothing is saved. |

| Request | What the form adds | What the answer adds |
|---|---|---|
| `GET /api/drafts/` | `form_key` | `version`; in every place `older_draft`: another draft that lies under this one (`id`, `content`, `updated_at`, `version`, `privacy_level`, `ai_usage`, in an edit `older_than_entry`, for the text of a recording its `session_id`). What this form wrote itself is in neither, nor an edit's draft that changes nothing: it has the entry's settings, and the entry's text or its own `base_content`. For a recording see below. |
| `POST /api/drafts/` | `form_key`, `revision`, `continues`, `session_id`, `user_id` | `version` |
| `DELETE /api/drafts/` | `form_key`, `revision`, `shown`, `session_id`; after a Send also `entry_id`. Without `revision`: only the drafts in `shown`. | 404: there was nothing to delete. |
| `POST /api/drafts/streaming/<session>/save-as-node` | `form_key`, `revision` | |
| `DELETE /api/drafts/streaming/<session>/discard` | `form_key`, `revision`, when the form discards the text with its recording | |

All of it is optional; for a request without `form_key` see the end of this page.
A field that isn't what it should be: 400, and nothing is done.

**A save goes** into the draft of the recording whose text the form holds, unless
another form has written there; else into the form's own draft; else into the
one it `continues`, if that is unchanged; else into a new one. An earlier
`revision` that arrives after a later one changes nothing, and two first saves
that arrive together leave one draft. When the text goes into a recording's
draft, the typed draft it was in before goes away.

**A deletion takes** the form's own draft unless it holds a later `revision`,
that of the recording whose text the form holds, unless another form has written
there, and each draft in `shown` that is unchanged. With `entry_id` also a typed
draft that is the beginning of that entry's text, an earlier state of it: all of
it is in the entry. Without `entry_id`, so after a discard always, such a draft
stays: its words may be nowhere else.

**A recording** that is saved as an entry or discarded takes its draft along. If
a form has changed that text since, the text stays, as a typed draft.

**A text and a recording at one place** (#1027). A recording whose text is still
to come (`has_stored_chunks`: nobody pressed Stop, or some of its audio isn't
text yet, also while a Stop is still being worked on) is only offered. Its text
comes into the form when the person takes it, and the other text at the place is
the form's meanwhile. `GET` names both,
whichever is newer: the text under such a recording is its `older_draft`; the
recording beside a newer text is `interrupted`, with `id`, `session_id`, `label`,
`chunk_count`, `streaming_mime_type`, `updated_at`, `privacy_level`, `ai_usage`,
and `recovered` with `note` when it was made for audio that came late.
`live_elsewhere` has the same fields and names one that another tab or device
holds without sending audio, also in the body of a 404.

A dictation that ended without a text is offered in the same way: no word was
heard in it, or the person took them all out before the form was closed. Its
sound is still there. `/status` answers it with its own words, if it has any.

## What a form does

1. **It opens.** It makes a key and asks for the draft. If another form of the
   same app has just closed here, it first waits for that one's last save and
   deletion, at most five seconds. The draft becomes its text, with its `version`
   and its settings. An `older_draft` is offered below it, to copy or to discard.
   A setting that the person chose before the draft was in was meant for an empty
   box: it counts where it is stricter than the draft's, or the draft has none.
   If the draft is a recording whose text is still to come, the `older_draft`
   becomes the text, and the recording is offered above Send; else `interrupted`
   is, else `live_elsewhere`. Not while the form holds the text of another
   recording: an entry has the audio of one.
   If something was begun before the draft is in (a text typed, Record pressed, a
   file chosen, Send pressed), the draft is offered below and never comes into the
   box.
2. **The question gets no answer, or a 5xx.** The form says so in one line and
   can be written in. It asks again after three seconds, then after twice as
   long each time, at most every thirty, and at once when the connection is
   back (if a question is on its way then, right after it has failed). If
   nothing was typed, the draft becomes its text. If something was, the typed
   text stays and the draft is offered below it.
3. **The text or a setting changes.** The revision goes up. Each save says it.
   What isn't saved yet is saved when the form closes or the page is left (next
   section).
4. **Send is pressed.** The form remembers what it sends: text, settings,
   `revision` and `version`.
5. **The entry is saved.** The draft is deleted with what was remembered and the
   `entry_id`, after a save that is still on its way. Then each form that is open
   at the place is asked whether it holds something else. It does if it was
   changed after Send was pressed, isn't empty, and its text (without spaces
   around it), a chosen setting or a chosen file differs from what was sent. It
   also does while it records or turns a recording into text.
   - **One does:** it stays open with its text and settings, says in one line
     that what was sent is saved, and saves its text as a draft. The next Send is
     a new entry with a new key ([SEND-ONCE.md](SEND-ONCE.md)). The app doesn't go
     to the first entry. An automatic reply to it is asked for all the same.
   - **None does:** a form with the same text lets go of it, and the app goes to
     the entry as always. What such a form saved since (a space, a setting chosen
     and taken back) is deleted with its present `revision`, also when the form
     was closed by then. Nothing is deleted beside an uploaded file.
6. **Send gets no answer, or is refused.** Nothing is deleted. Text and key stay.
7. **"Discard draft"** deletes what this form shows, by the present `revision`
   and `version`. An older draft on offer stays. **"Discard"** at that one sends
   its `version` as `shown` and no `revision`. While a dictation runs, only what
   was typed before it goes: its text comes alone, with what was chosen for it.
8. **A recording is turned into text**, one that was just made or one that was
   left at the place ("Recover"). Send waits for the text, which comes after
   what was typed. After "Recover" the box, Record, Upload and "Discard draft"
   wait too. Only from then on is it a text of this recording: the recording's
   settings hold for it too (below), `session_id` goes with each save, and Send
   saves the recording as the entry.
   - **The text doesn't come** (the request for it is refused or gets no answer,
     or nothing more of it comes for five minutes): the form lets go of the
     recording. What is in the box is a typed text, and Send saves it as an entry
     of its own. After "Recover" that is what was typed before, with its own
     settings and not the recording's, and the recording is offered again at
     once, else by the next form. What is chosen from then on reaches the
     recording only where it is stricter than what it has.
   - **No words are in it:** the form says so. The recording's sound goes with
     what is written there, or with "Discard draft".
   - **It goes on elsewhere:** the same, but it isn't offered here.
   - **The form is closed meanwhile:** the recording stays at its place, with its
     text.

**An edit** does the same. The entry has another text now, so the form that stays
open sends the one from Save's answer (`node.content`) as `base_content` from then
on: a change of the spaces around a text isn't stored. No automatic reply is asked
for before its own Save. When the edit is done, the edit on offer below it is
deleted too if it was written on an older version of the entry
(`older_than_entry`). Another edit on the present text stays, and is offered the
next time.

**A recording's text** that was sent and changed since is a typed text from then
on: the form leaves out `session_id`, because the sound belongs to the entry.

**The person takes the recording on offer.** Its text goes after the one in the
box, and the form saves the whole at once, with the `version` of its text as
`continues` and with the `session_id` of the recording. Until then the text in
the box is saved without that `session_id` and with its own settings. Once the
whole is saved, the form asks for the draft again, also after a recording was
discarded there: another one can be at the place.

**The words of a recording keep its settings.** They never stand in a form, or in
its draft, with a more open privacy level or AI usage than the recording's. A
recording has the settings it began with and what was chosen for it since. Each
answer about one names both as they are now, never null: `recorded`
(`{"privacy_level", "ai_usage"}`), in `GET /drafts/` beside the draft's
`session_id`, also in `older_draft`, `interrupted` and `live_elsewhere`, and in
`/streaming/<session>/status`. The form takes the recording's settings from there.
Where `privacy_level` or `ai_usage` is null beside it, they are no stricter than
what a form starts with by the server's account and entry; what this one starts
with can be older.

- From the moment the form's own text has words of the recording in it, the
  stricter one holds for the whole, of the recording's settings and the form's.
  The form shows it, without craft mode too, and each save names both. In a
  dictation that is from the first words on, because the box can be changed while
  they come. After "Recover" it is when the text is whole, with the `recorded` of
  the `/status` that brings it: nobody can change the box before, and the settings
  can have been changed elsewhere since the recording was offered.
- It holds also when what the form starts with becomes more open later: the entry
  above is made public, for one.
- What the person chooses after the recording began, or after "Recover" was
  pressed, counts for the whole, whatever it is. It goes to the recording's own
  draft at once (`/streaming/<session>/settings`), once and alone. If something
  stricter was chosen for the recording on another device after that, the text
  comes with that one (`recorded`). A choice from before was made
  for something else: it counts where it is stricter, and goes there when
  "Recover" begins, so that it holds also when the form closes before the text is
  in. It goes with `only_stricter`, and the server compares it with what the
  recording has then: None may have been chosen for it on another device since the
  form was opened. As long as a choice hasn't arrived there, the next form of the
  same page or app counts it when it takes the recording.
- Once none of the words are in the form, because the text didn't come or was
  discarded, the form has its own settings again.
- On the server, null clears neither setting of a recording's draft, and a text
  that a form made of a recording keeps both when it becomes a typed draft.

**A new entry keeps the stricter defaults** (A.254). Where nothing was chosen, a
form for a new entry shows the account's defaults, also when they are changed
while it is open, here or on another device. A form that holds a text, a recording
or a file takes only a stricter one. So a more open default never reaches a text by
itself, in no form of this device that takes it: not in one open beside it, not
when it is closed and opened again, not after a restart or a reload.

- For each of the two settings the stricter one holds, of the account's default now
  and of the strictest that the text has been under here. What the person chose for
  it by hand wins over both. A form that shows a stricter one than the account's
  shows its selectors too, without craft mode.
- The device remembers it with the `version` of the draft: the two settings and no
  text, for the account whose draft it is. An unsaved text has it beside it.
- Nothing is saved at the server for it, and the draft doesn't name it: there it
  would look like a choice, and a stricter default wouldn't reach the text any
  more. Nor is there a save because a default changed: the text can have been sent
  or gone on with on the other device meanwhile, and a save would bring it back, or
  put an older state of it on top.
- A draft that has another `version` now was changed on another device, or the
  answer to a save didn't come. What is remembered here counts all the same, as far
  as the draft names no settings, and so does what the open forms have of the same
  draft, or without an answer yet. If that can have been more than one draft, the
  strictest counts.
- It is forgotten once the server has deleted the draft that was sent or discarded.
  One that comes back because the server didn't hear of it, or that was changed on
  another device meanwhile, still has it. (Not where both come together: a text
  whose save was never answered, and whose draft was changed on another device
  before the older state was sent here.)
- An emptied box still has its draft: Undo brings the text back, and so does opening
  the form again. So it keeps them too, until the draft is discarded.
- It goes when the draft is sent or discarded, and when the server answers that the
  place has no draft. On the phones it goes with a sign-out like the texts there.
  What can't be read counts for nothing: the text opens with the account's defaults.
- On another device the text starts with the account's defaults, as they are then.

**A dictation becomes text while the person writes.** Its words come into the box
while they speak and after Stop, until all of the sound is text. That can take
minutes, and the box can be changed all the time. What the person changed stays,
and only they take words out of the box. Each time the form gets the whole text
of the recording and adds the paragraphs that are new in it:

- What comes after all earlier words goes to the end of the box.
- What comes before the first words goes right after the text that was in the box
  when the dictation began. A finished text's heading ("# (date) Voice note")
  goes there too.
- What belongs between two paragraphs goes there if the place can be told: the 40
  characters before it, or the 40 after it, stand in the box as they came, once,
  with the empty line.
- Else it goes to the end, and the form says so until the next dictation, Send or
  "Discard draft". The heading is left out then, as it is when nothing follows it.

The cursor stays at its letter. When the last words are in, the form saves the box
as it is, with the `session_id` of the recording (`utils/lateWords.js`).

**An uploaded file** is sent alone and deletes no draft: a text typed or dictated
before it isn't in it.

## What the server doesn't have yet

Typed a moment ago, or without a connection: the text stays with the app until a
save of its last `revision` was answered, also after its form has closed. With it
stay the place, the chosen settings, an edit's `base_content`, `form_key`,
`revision`, `version`, `session_id` and the account it belongs to (`user_id`).
Nobody else who signs in gets it.

- **It is saved** when its form closes, then every three seconds and at once when
  the connection is back. One that was refused (4xx) isn't tried again by itself
  after its form has closed.
- **A form opened at the place goes on with it.** It has the text and the settings
  at once, and for the server it is the same form: the same `form_key`, `revision`
  and `version`. It asks for the draft like every form. An answer with this
  `version` is the draft that the text goes on with: it isn't offered, only an
  `older_draft` under it is. Any other draft is offered below the form.
- **An edit** goes on with it only while the entry still has the text it was
  written on. Otherwise it is saved first and then offered below the entry's text.
- **When several forms were closed** at the place, the text of the last one is
  taken. The others are saved and offered.
- **It goes** when the server has it, with Send and with "Discard draft".

**On the web** it is in the page's memory and nowhere else. When the page is left
or hidden, what isn't saved goes out once for each `revision` in a request that
outlives the page (`sendBeacon`). Before the page is closed the browser asks, in
its own words, unless the connection works and that request was taken along: then
nothing is lost.

**The phone apps** keep it on the device, as they keep recorded audio that hasn't
reached Loore: with the same protection, for its account only, and across a
restart. There it goes with a sign-out too, after the question that such audio
gets.

## Cases

"More" is a text or a setting changed after Send was pressed.

| Before the answer to Send arrives | When it arrives | The drafts then |
|---|---|---|
| Nothing changes | The form is emptied or closes, the app goes to the entry | none |
| More in the same form | The form stays open and says that the first text is saved | more |
| Closed, opened again, unchanged | The form opened again is emptied or closes, the app goes to the entry | none |
| Closed, opened again, more | The form opened again stays open and says so | more |
| Closed, opened again, more, closed again | The app goes to the entry | more, offered at the next opening |
| Closed, opened again and emptied | The app goes to the entry | none |
| Closed, opened again, a recording begun there | The form goes on with it and says so | the recording's |
| More, and sent as well | Two entries with a key each. The first answer changes nothing in the form but the line | none, once both are there |
| More on another device | This device goes to the entry | more, on the other device |
| The other device only opened the draft | This device goes to the entry | none; the text is still in the other form, and its next save makes a draft again |

| Without a Send | What happens |
|---|---|
| Two forms go on with the same draft, on two devices or in two tabs | The first save goes on in it, the other form gets a draft of its own. Two drafts, however often each of them saves. The next form gets the newest and is offered the other. |
| Two forms with different texts, one is sent or discarded | The other one keeps its text and its draft |
| The draft could not be loaded, and the person writes | A draft of its own. Once the question is answered, the older one is offered below. |
| Record, a file or Send comes before the draft is in | The same: the draft is offered below and stays |
| A dictated text waits unsent, and somebody types in a form that was open before | Two drafts, the dictated one with its sound |
| Typed, then dictated in the same form | One draft, the recording's, with both |
| Typed, and a recording left there doesn't become text | Two drafts. The form has the typed text, which can be written on and sent, and the recording is offered again. |
| The text of the older draft on offer is copied into the form, and one of the two is discarded | The other one stays |
| "Discard draft" while a dictation runs | The typed text goes. The dictation's text comes, with what was chosen for it. |
| Typed, then dictated, and closed before Stop | The next form has the typed text and offers the recording. Taken, its text goes after the typed one, in one draft. Discarded, the typed text stays. |
| Dictated, closed before Stop, then typed | The same |
| Dictated, Stop, and the page reloaded before all of it is text | The recording is offered until then. Loaded as it is, half of the text would look like all of it. |
| Dictated a reply, Stop, and no word was heard; the form is closed | The next form offers the recording. Taken, the form says that there are no words, and the sound goes with what is written there. |
| Dictated under Private, and the entry above is made public meanwhile | The reply stays Private, until the person chooses Public |
| Typed under None, and the account's default is made Chat meanwhile, here or elsewhere | The text stays None on this device, also closed, opened again or after a restart, until the person chooses Chat |
| Dictated, and a word corrected while the rest becomes text | The correction stays. The rest comes to its place, or to the end where the person changed that place. |
| Dictated and not sent, then dictated again and closed before Stop | The next form has the text of the first one, for an entry with its audio. The second one is offered once the first is sent or discarded. |
| Closed right after the last letter | It is saved. The next form at the place waits for that. |
| Closed without a connection, opened again | The form goes on with text and settings, and they are saved when the connection is back |
| Closed without a connection, not opened again | Saved when the connection is back. The next form gets it as its draft. |
| The same, and its draft was changed on another device meanwhile | Two drafts. The form goes on with its own text, the other one is offered below. |
| The page is left right after the last letter | It is saved with the page's last request |
| The page is closed without a connection | On the web the browser asks. Closed all the same, what was typed since the last save is gone. On the phones it is there at the next start. |

## The sentences

| When | What it says |
|---|---|
| A new entry or a reply stays open | What you sent is saved as an entry. Send saves this text as a new one. ("an entry" leads to it) |
| An edit stays open | What you sent is saved. Send saves this change too. |
| The draft could not be asked for | Loore couldn't check for an earlier draft here. It tries again by itself, and you can write meanwhile. |
| Words of a dictation came to the end that belong elsewhere | Some of what you said became text later. It is at the end, because you had changed the text where it belongs. |
| An older draft of a new entry or a reply | An older draft from (date), not sent. Copy what you need into the form. |
| Another edit, on the entry's present text | Another unsaved edit from (date). Copy what you need into the form. |
| After any of these, where a setting chosen for it is stricter than what the form shows | It was set to Private. / It was set to AI usage None. / It was set to Private and AI usage None. |

An edit written on an older version of the entry says what it said before.

## A client or a server from before

- **Without `form_key`** a client has the drafts of the place that have no key,
  as before: a save goes into the newest of them, a deletion takes them all.
  `GET` answers the newest draft of the place, whoever wrote it, and takes its
  key away (and that of an `older_draft` it offers beside it). Any other draft
  without a key is set apart then, until it is given to such a client again. So
  the client goes on in what it was given last, and never writes over or deletes
  another text. The form that wrote the draft goes on in it too, by its `version`,
  until the client has changed it.
- **Such a client and a dictated text.** It doesn't say whether its form holds the
  text of a recording or was open beside it, so the server tells that from the
  texts. A save goes into the draft that differs least from it: into a recording's
  only if at least half of that text is still there, and before any typed one if
  all of it is. Otherwise the dictated text stays as it is, the client's next
  deletion leaves it, and it is answered at the next opening.
- **A server from before** ignores the new fields and answers no `version`. The
  form then goes on as it did. The deletion names the draft by its `id` too
  (`draft_id`, may repeat), for such a server: without it that one deletes every
  draft of the place. The new one doesn't read it beside `form_key`.

## Not covered

- A deletion that doesn't get through leaves the draft of a text that was sent.
- Two clients without `form_key`: one has dictated, the other sends a text it
  typed before that and hasn't changed since. Its deletion takes the dictated
  one too, as before.
- Two clients without `form_key` that both type at one place: the one's save goes
  into the draft the other one wrote or was given last, as before.
- On the web, what isn't saved goes with the page when the connection is gone and
  the person leaves in spite of the browser's question, or when a phone's browser
  ends the page: that one asks nothing. The same for more than 64 KB, which no
  browser takes along.
- The place has one key for Send. When the older draft was sent before without an
  answer, its key isn't kept for it.
