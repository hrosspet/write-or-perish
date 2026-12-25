# Send once (#1008, A.244)

On a weak connection an entry can be saved while its answer is lost. The form
still holds the text, and the person presses Send again. The second press gets
the entry that is there, with its thread and its reply; nothing is saved,
generated or counted a second time.

Code: `backend/utils/send_once.py`, `frontend/src/utils/sendKey.js`,
`Node.send_key`. Tests: `test_send_once.py`, `test_send_once_shared.py`
(circles, errands), `test_send_once_postgres.py` (needs a throwaway PostgreSQL),
`test_free_period_gate.py`, `NodeForm.sendOnce.test.js`,
`sendOnce.reopened.test.js`, `NodeForm.sendOnceShared.test.js`,
`SendOnceSharedTests` (iPhone).

Whether a request is the same press as an entry is decided in one place,
`send_once.same_press`. The routes ask it, and so must any check that runs
before one of them.

## What a client sends and gets

The web does this, the iPhone app (`SendKeys.swift`, `NodeFormModel.swift`;
tests: `SendOnceTests`) and the Android app (`SendKeys.kt`, `NodeFormModel.kt`,
`AskOnce.kt`; tests: `SendOnceTest`).

**Send**, with every new entry from a form: `send_key`, a random text of at
most 64 characters. It goes into the JSON body, or as a field of the multipart
form with an uploaded file.

| Request | Also needed |
|---|---|
| `POST /api/nodes/` (a text, or a file up to 10 MB) | |
| `POST /api/textmode/start` | |
| `POST /api/textmode/from-node/<id>` | |
| `POST /api/drafts/streaming/<session>/save-as-node` | `parent_id` when the recording was made under an entry. The server reads it only together with the key; the entry still goes where the recording was made. Send `content` too; without it the recording's own text counts. |
| `PUT /api/nodes/<id>` | No key. Send the same body again. |

**Keep the key** from the first press of Send until an answer says that the
entry is saved (2xx), or until the person empties the box or discards the
draft: what they write then is new, also with the same words. Every error
keeps it, also a lost connection and a timeout. Keep one key per place (one for
new entries, one per entry replied to), stored wherever the form's draft is
stored, so that it is there again whenever the draft is. The phones forget the
key of a saved entry only after the request that deletes its draft: an app ended
while that request is under way would otherwise find the draft without its key.

**Forget a key that has no draft.** When a form opens and the server answers
that there is no draft for its place (404), it forgets the place's key: the text
it belonged to is gone, and what is written now is new. Not when the draft can't
be read (no connection, a server error), and not when the person pressed Send in
this form before that answer came. A form that pressed Send holds on to its own
key while it is open: another form at the same place can forget the place's key,
and not that one.

**A draft comes with its key.** A form that takes the server's draft as its text
also takes the place's key as its own. It reads the key before it asks for the
draft; an edit has none. The case: Send on a slow connection, the form closed
and opened again while that press is still under way. The answer then deletes the
draft and the place's key, while the new form shows the text; Send there is the
same press. Text that is changed, emptied or discarded is a new entry as always.

**And with its readers.** If the draft is to be shared with circles or people,
the form keeps that choice on the device beside the key: the circles, the names,
"Loore reads only this thread" and the discussion above it
(`frontend/src/utils/draftReaders.js`; `DraftReaders` in `SendKeys.swift`, with
the AI usage if it was chosen by hand; the Android app has no Circles in its
form). It is forgotten with the key, when the person chooses Only me or
Everyone, and when another account signs in. A form that takes the draft as its
text shows the same readers again. With the text alone Send would save the text
a second time, beside the entry that the first press shared. The readers are
looked up again and named before Send, as always. They are not taken where the
form hides the choice, where the thread decides who reads, and by a form in
which the person has already chosen.

On the web the level and the AI usage come with the server's draft (#1016,
`utils/draft_settings.py`). The readers are taken only if that level is Circles.
For a recording's draft the server answers no level that is more open than the
form's start: there the readers say that it was Circles. A device that doesn't
know the readers shows Circles with nobody chosen, and Send asks for them.

**Share it once.** Two forms can get the entry of one press before it is shared,
and each would share it. `if_unset: true` in `PUT /api/nodes/<id>/audience`
shares only an entry for which nobody has been chosen yet; otherwise the server
changes nothing and answers with `already_set: true`. An entry that its author
has taken back meanwhile stays theirs alone.

**Ask for the reply once.** Where the client itself asks for the automatic reply
after the entry is saved (`POST /api/nodes/<id>/llm`), it does so once for each
press: two forms can get the same entry this way, and each would ask.

**Don't compare anything.** The server recognises the same press by the key
together with the place, the text (for an uploaded file its bytes and its
extension, not its name), the privacy, the circles and people it is shared with,
the AI usage, `agentic` and `entry`. If any of them changed, the change is saved
as an entry of its own. Send the text
and the settings as the form shows them, in the same form each time (a missing
field is not the same as an empty one). The model and Auto-generate aren't part
of it.

**Get:**

| Answer | What it means | What the form does |
|---|---|---|
| 2xx | The entry is saved, now or by an earlier press. Same fields as always; the settings are the entry's present ones. | Goes on as after a first answer; forgets the key. |
| 2xx with `audience_set: false` | The entry is for circles and nobody is chosen yet (a route that takes no readers). | Sends its choice (`PUT /api/nodes/<id>/audience` with `if_unset: true`), then forgets the key. With `audience_set: true` it sends none. Then, and when the answer has `already_set: true`, it says so if the entry's readers aren't the ones it shows. While Circles is off the key isn't there: nothing is shared. |
| 503 `still_saving` | The first request is still running. The server waited up to 3 seconds for it. | Shows `error`. Keeps the text and the key. |
| 409 `recording_closed` (save-as-node) | The recording is no longer open and this press saved nothing: the text or a setting was changed after the first press, or the entry was deleted. | Shows `error` and lets go of the recording. The next Send goes as typed text. |
| any other error | As without a key. | As today. |

`task_id` can be null in the answer to a repeated press although the reply is
there: the reply is saved first, its job is queued right after, and the press
came in between. Follow the reply by `llm_node_id`; no client reads `task_id`.

A request without a key is handled as before.

## Decisions

- **The entry was deleted meanwhile:** the text is saved as a new entry.
- **Its privacy, AI usage or text was changed meanwhile:** the answer is that
  entry as it is now. Nothing is set back, and a reply that is still missing
  follows the present settings.
- **Its reply was deleted:** no new one is written.
- **It is shared with a circle:** a second press shares it with nobody again and
  tells nobody again. A reader who has left since stays away, and an entry its
  author took back stays theirs alone: `audience_set` is `true` then, so the
  form has nothing to share.
- **The same words, once to a circle and once kept to oneself:** two entries,
  whatever the key.
- **The same words to two circles:** two entries on `POST /api/nodes/`, which
  takes the readers along. The order of the circles and names doesn't count.
  The other routes don't know the readers: if the entry was shared with the
  first circle already, a press that chose the second one after a reload finds
  it and leaves it as it is. The form compares (`GET /api/nodes/<id>/audience`)
  and says: "The entry is saved and was shared before. Open it to see who can
  read it."
- **An entry about an introduction:** the page asks for the introduction's
  reference at every press and gets the same one, so the text is the same.
- **A key of another route:** the same entry, if place, text, settings and
  `agentic` are the same. This is how a recording comes back as typed text
  after a reload.
- **The same words recorded again** after a lost answer: an entry of its own,
  with its own sound.
- **A key of another account** finds nothing; keys are looked up among the
  account's own entries. A key alone finds nothing either: the whole text is
  part of what is compared, and only a digest is stored.
- **Keys have no end date.** A draft that was left behind can be sent days later.
- **Before a free period starts**, the first reflection's limit does not refuse
  a repeated press whose entry is already in it.
- **Editing:** when the stored text already is the text being saved, Save goes
  on if everything still is as the first press left it. If the author has
  changed something since that this press would set back (who reads the entry,
  the discussion above it or a reply below it, or what AI may read), nothing is
  saved: 409 `content_changed`.
- **Editing, with the entry's text changed since the form was opened:** a new
  text is refused. Settings alone may take access away, and are refused if they
  would let more people or AI read the entry, the discussion above it or a
  reply below it.

## Not covered

- An introduction that was taken back between the two presses: the page says so,
  and Send saves the text without the reference as an entry of its own.
- The entry is saved and the deletion of its draft doesn't get through: the
  draft comes back later without its key and can be sent a second time.
- An uploaded file chosen again after the form was closed: a file has no draft,
  so its key is forgotten and it is a new entry.
- An uploaded file above 10 MB (`/nodes/upload/...`): a lost answer to
  `finalize` still leads to a second upload.
- The same draft sent from two devices, or from a browser that keeps no
  storage and was reloaded: they have no key in common.
- On the iPhone: "Only me" and "Everyone", and the AI usage of an entry that isn't for circles,
  when they were chosen by hand and differ from the default: a form opened again starts from the default, as it
  did before. If that is not what the first press sent, Send saves an entry of
  its own.
