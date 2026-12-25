# The drafts of a writing form (#1014, #1024, #1029, A.246)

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
`utils/openForms.js`, `components/NodeForm.js`. Tests: `test_draft_forms.py`,
`test_draft_forms_postgres.py` (needs a throwaway PostgreSQL),
`changedAfterSend.test.js`, `NodeForm.changedAfterSend.test.js`,
`NodeForm.draftNotLoaded.test.js`, `NodeForm.leaving.test.js`,
`NodeForm.recoveryFails.test.js`.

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
| `GET /api/drafts/` | `form_key` | `version`; in every place `older_draft`: another draft that lies under this one (`id`, `content`, `updated_at`, `version`, `privacy_level`, `ai_usage`, in an edit `older_than_entry`). What this form wrote itself is in neither, nor an edit's draft that changes nothing: it has the entry's settings, and the entry's text or its own `base_content`. |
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

## What a form does

1. **It opens.** It makes a key and asks for the draft. If another form of the
   same app has just closed here, it first waits for that one's last save and
   deletion, at most five seconds. The draft becomes its text, with its `version`
   and its settings. An `older_draft` is offered below it, to copy or to discard.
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
   wait too. Only from then on is it a text of this recording: the settings
   chosen for the recording come with it, `session_id` goes with each save, and
   Send saves the recording as the entry.
   - **The text doesn't come** (the request for it is refused or gets no answer,
     what became of it can't be asked, there is none, or five minutes pass): the
     form lets go of the recording. What is in the box is a typed text, and Send
     saves it as an entry of its own. After "Recover" that is what was typed
     before, with its own settings and not the recording's, and the recording is
     offered again at once, else by the next form. What is chosen from then on
     reaches the recording only where it is stricter than what it has.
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
| Typed, and a recording left there can't be turned into text | Two drafts. The form has the typed text, which can be written on and sent, and the recording is offered again. |
| The text of the older draft on offer is copied into the form, and one of the two is discarded | The other one stays |
| "Discard draft" while a dictation runs | The typed text goes. The dictation's text comes, with what was chosen for it. |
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
