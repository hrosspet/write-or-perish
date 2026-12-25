# The drafts of a writing form (#1014, #1024, A.246)

What a person writes stays until they send it or discard it:

- The answer to Send deletes the draft of the text that was sent, and no text
  that was changed since.
- A save never goes over a text that its form hasn't shown to the person.
- Where two texts meet, both stay.

Code: `backend/utils/draft_forms.py` (which draft a request means),
`backend/routes/drafts.py`, `Draft.form_key`, `Draft.form_revision`;
`frontend/src/hooks/useDraft.js`, `utils/openForms.js`,
`components/NodeForm.js`. Tests: `test_draft_forms.py`,
`test_draft_forms_postgres.py` (needs a throwaway PostgreSQL),
`changedAfterSend.test.js`, `NodeForm.changedAfterSend.test.js`,
`NodeForm.draftNotLoaded.test.js`.

A *place* is a new entry, the reply to one entry, or the edit of one entry. A
*form* is one opening of a writing form. A place can have several forms at
once: one whose Send still waits for its answer and the one opened after it,
two tabs, two devices. Each of them has its own draft.

## What a client sends and gets

| Field | What it is |
|---|---|
| `form_key` | A random text of at most 64 characters. The form makes it when it is opened and keeps it while it is open. Opened again, it is another form with another key. |
| `revision` | A whole number: 0 when the form opens, then one more for each change of its text or of a chosen setting, also for a change that isn't saved yet. |
| `version` | The server's name for a draft as it is now: the draft, its text and the settings chosen for it. The client keeps it and sends it back as it came. |
| `continues` | The `version` of the draft this form goes on with: the one it took as its text, and after each save the one in the answer. Left out while there is none. |
| `shown` | The `version` of a draft the person has seen and now sends or discards. May repeat. |
| `session_id` | The recording whose text the form holds, until the text is sent or discarded. |

| Request | What the form adds | What the answer adds |
|---|---|---|
| `GET /api/drafts/` | `form_key` | `version`; in every place `older_draft`: another draft that lies under this one (`id`, `content`, `updated_at`, `version`, `privacy_level`, `ai_usage`, in an edit `older_than_entry`). What this form wrote itself is in neither. |
| `POST /api/drafts/` | `form_key`, `revision`, `continues`, `session_id` | `version` |
| `DELETE /api/drafts/` | `form_key`, `revision`, `shown`. Without `revision`: only the drafts in `shown`. | 404: there was nothing to delete. |
| `POST /api/drafts/streaming/<session>/save-as-node` | `form_key`, `revision` | |
| `DELETE /api/drafts/streaming/<session>/discard` | `form_key`, `revision`, when the form discards the text with its recording | |

All of it is optional; for a request without `form_key` see the end of this page.
A field that isn't what it should be: 400, and nothing is done.

**A save goes** into the draft of the recording whose text the form holds, unless
another form has written there; else into the form's own draft; else into the
one it `continues`, if that is unchanged; else into a new one. An earlier
`revision` that arrives after a later one changes nothing.

**A deletion takes** the form's own draft unless it holds a later `revision`,
and each draft in `shown` that is unchanged. For a new entry and a reply also a
typed draft whose text is the beginning of the deleted one: an earlier state of
it.

**A recording** that is saved as an entry or discarded takes its draft along. If
a form has changed that text since, the text stays, as a typed draft.

## What a form does

1. **It opens.** It makes a key and asks for the draft. If another form of the
   same app has just closed here, it first waits for that one's last save and
   deletion, at most five seconds. The draft becomes its text, with its `version`
   and its settings. An `older_draft` is offered below it, to copy or to discard.
2. **The question gets no answer, or a 5xx.** The form says so in one line and
   can be written in. It asks again after three seconds, then after twice as
   long each time, at most every thirty, and at once when the connection is
   back. If nothing was typed, the draft becomes its text. If something was, the
   typed text stays and the draft is offered below it.
3. **The text or a setting changes.** The revision goes up. Each save says it.
   What isn't saved yet is saved when the form closes.
4. **Send is pressed.** The form remembers what it sends: text, settings,
   `revision` and `version`.
5. **The entry is saved.** The draft is deleted with what was remembered, after a
   save that is still on its way. Then each form that is open at the place is
   asked whether it holds something else. It does if it was changed after Send
   was pressed, isn't empty, and its text (without spaces around it), a chosen
   setting or a chosen file differs from what was sent. It also does while it
   records or turns a recording into text.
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
   its `version` as `shown` and no `revision`.

**An edit** does the same. What was sent is the entry's text now, so the form
that stays open sends that as `base_content` from then on, and no automatic
reply is asked for before its own Save. When the edit is done, the older edit on
offer is deleted too.

**A recording's text** that was sent and changed since is a typed text from then
on: the form leaves out `session_id`, because the sound belongs to the entry.

**An uploaded file** deletes no draft: a text typed before it isn't in it.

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
| Typed, then dictated in the same form | One draft, the recording's, with both |

## The sentences

| When | What it says |
|---|---|
| A new entry or a reply stays open | What you sent is saved as an entry. Send saves this text as a new one. ("an entry" leads to it) |
| An edit stays open | What you sent is saved. Send saves this change too. |
| The draft could not be asked for | Loore couldn't check for an earlier draft here. It tries again by itself, and you can write meanwhile. |
| An older draft of a new entry or a reply | An older draft from (date), not sent. Copy what you need into the form. |
| Another edit, on the entry's present text | Another unsaved edit from (date). Copy what you need into the form. |

An edit written on an older version of the entry says what it said before.

## A client or a server from before

- **Without `form_key`** a client has the drafts of the place that have no key,
  as before: a save goes into the newest of them, a deletion takes them all.
  `GET` answers the newest draft of the place, whoever wrote it, and takes its
  key away (and that of an `older_draft` it offers beside it). So the client goes
  on in what it was given, and never writes over or deletes a text it wasn't
  given. The form that wrote the draft goes on in it too, by its `version`, until
  the client has changed it.
- **A server from before** ignores the new fields and answers no `version`. The
  form then goes on as it did. An app that can meet one goes on sending
  `draft_id` with the deletion of an edit; with `form_key` it isn't read.

## Not covered

- A deletion that doesn't get through leaves the draft of a text that was sent.
- The last letters typed right before the page is reloaded or the app is ended,
  as before.
- The place has one key for Send. When the older draft was sent before without an
  answer, its key isn't kept for it.
