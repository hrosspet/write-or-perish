# Send once (#1008, A.244)

On a weak connection an entry can be saved while its answer is lost. The form
still holds the text, and the person presses Send again. The second press gets
the entry that is there, with its thread and its reply; nothing is saved,
generated or counted a second time.

Code: `backend/utils/send_once.py`, `frontend/src/utils/sendKey.js`,
`Node.send_key`. Tests: `test_send_once.py`, `test_send_once_postgres.py`
(needs a throwaway PostgreSQL), `test_free_period_gate.py`,
`NodeForm.sendOnce.test.js`, `sendOnce.reopened.test.js`.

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
and opened again while that press is still under way. Send in the new form is the
same press. When the answer arrives, the new form lets go of the same text; one
that was changed meanwhile stays there and is a new entry ([DRAFTS.md](DRAFTS.md)).
Text that is changed, emptied or discarded is a new entry as always.

**Ask for the reply once.** Where the client itself asks for the automatic reply
after the entry is saved (`POST /api/nodes/<id>/llm`), it does so once for each
press: two forms can get the same entry this way, and each would ask.

**Don't compare anything.** The server recognises the same press by the key
together with the place, the text (for an uploaded file its bytes and its
extension, not its name), the privacy, the AI usage, `agentic` and `entry`. If
any of them changed, the change is saved as an entry of its own. Send the text
and the settings as the form shows them, in the same form each time (a missing
field is not the same as an empty one). The model and Auto-generate aren't part
of it.

**Get:**

| Answer | What it means | What the form does |
|---|---|---|
| 2xx | The entry is saved, now or by an earlier press. Same fields as always; the settings are the entry's present ones. | Goes on as after a first answer; forgets the key. |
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
  on. If the request would let more people or AI read an entry whose text
  changed since the form was opened, it is refused as before.

## Not covered

- The entry is saved and the deletion of its draft doesn't get through: the
  draft comes back later without its key and can be sent a second time.
- An uploaded file chosen again after the form was closed: a file has no draft,
  so its key is forgotten and it is a new entry.
- An uploaded file above 10 MB (`/nodes/upload/...`): a lost answer to
  `finalize` still leads to a second upload.
- The same draft sent from two devices, or from a browser that keeps no
  storage and was reloaded: they have no key in common.
