# A live call with Loore

Behind `LIVE_CALL_V1` (off). Web first. Issue #153.

Voice today works in turns: record, press, wait 10 to 22 seconds, listen, press again. In a call the person only speaks. Loore notices a pause, answers aloud, stops when they speak again, and listens on.

The person's own chat model answers, through the same path as every other reply: same thread, same context, same consent, spending and saving. Nothing here is a second way of talking to a model. OpenAI writes down the speech and reads the reply aloud, as in Voice today.

## What a turn takes

Measured on 22 December 2026 with the production model, an invented person and a cached context:

| Step | Voice | Call |
|---|---|---|
| words understood | 2 to 6 s after Stop | about 0.2 s behind the speech; final 0.2 to 0.7 s after the pause |
| the reply's first sentence | 4 to 15 s | 1.4 to 2 s at low effort, 2.2 to 2.6 s at the usual effort |
| its sound | 2 to 5 s | about 1 s |

Goal: the voice starts 3 to 4 s after the person stopped, on a short exchange.

## The rules of the conversation

1. **A pause is a question, not the end.** At a pause of 0.6 s Loore sends what was said and starts a reply. As long as its voice has not begun, the person can go on: the reply is dropped, the new words join the same entry, and the whole is sent again at the next pause. So a person has about 3 s to think without being cut off, and nobody waits longer for it.
2. **The model decides whether they are finished.** If the words sound unfinished, it answers only `[listening]`. Nothing is said, the entry stays open. After 8 s of silence the entry is sent once more with the note that they have been silent, and then it answers.
3. **Speaking over Loore works.** The moment the person makes a sound while Loore speaks, Loore gets quieter. A word stops it. A cough does not, nor do "mhm", "yeah", "right", "ok" on their own: it gets loud again.
4. **Loore knows what was heard.** An interrupted reply is kept whole in the thread; the model is shown where the person began to speak and that they did not hear the rest.
5. **Three dropped replies in one entry at most.** After that a pause of 2.5 s is needed. Dropped replies cost the person money.
6. **Silence is fine.** Loore never asks "are you still there". After 3 minutes without a word the call ends by itself, quietly, and says so on the page.
7. **Nothing spoken is lost.** Every entry is in the thread before its reply starts. Words not yet sent when the page closes are saved as an entry without a reply. If the live transcription breaks, the entry's recording is transcribed the usual way.

## Server

`backend/routes/call.py`, prefix `/api/call`; helpers in `backend/utils/live_call.py`. Gate as for other new features: `LIVE_CALL_V1`, then admins, `LIVE_CALL_USER_IDS`, `LIVE_CALL_FOR_ALL`. Off or not allowed: 404. The user payload carries `live_call: true` for those who have it.

- `POST /start` `{node_id?}`: a new thread, or go on under a node of one's own thread. Runs the same refusals as the start of a recording (AI usage None, spending, waiting approval, too long, counts; same codes and texts). Warms the reply's prompt cache if the existing rules allow it. Answers `{call_id, parent_id, transcription: {value, expires_at, url, model}}`. No node is made yet. Nothing about the call needs a table; `call_id` is a signed token holding the user and the start time.
- `POST /secret` `{call_id}`: a fresh transcription secret (a session lasts 60 minutes at most). At most 20 secrets in 15 minutes for one account.
- `POST /turn` `{call_id, key, text, parent_id, replaces?, silent?, seconds}`: makes the entry and its reply, and starts it. `replaces` is the entry the person went on with: its reply is stopped and removed and its text replaced; only the newest entry of the call, without anything under it but that reply. `silent`: they have said nothing for 8 s, answer now. `key` makes a repeated request answer with the first one's result. Answers `{entry_id, reply_id}`.
- `GET /reply/<reply_id>` server-sent events: `text` (the reply so far), `part` `{index, url, seconds, text}` as soon as a part of the speech is ready, `listening`, `done`, `failed` `{error}`. A part must reach the browser within 0.2 s after it is ready: no polling once per second. No content through Redis; a wake-up without content is fine.
- `POST /stop` `{reply_id, heard}`: the person spoke over it. Stops the model and the speech, keeps the text written so far, stores the position heard (characters of the reply).
- `POST /entry/<entry_id>/audio`: the entry's recording, attached as for a voice entry. `?transcribe=1`: the live words were not usable, transcribe this recording and use its text.
- `POST /end` `{call_id, text?, parent_id?}`: also as a beacon; saves words not yet sent as an entry without a reply.

The reply runs in the task that writes every reply, with a call's settings: the thread is a Voice thread (same prompt, so it can be continued by voice or text afterwards); a note says it is a call; reading tools only, nothing that proposes a change; effort `LIVE_CALL_EFFORT` (default `low`, empty = as everywhere else); the first part of the speech may be cut at the first sentence end after 40 characters, the following ones as usual, so that there is one seam, not many. A reply that starts with `[listening]` gets no speech and is removed from the thread.

Cost: transcription is charged by the seconds of sound sent (`gpt-live-transcribe`, $0.017 a minute; the page sends no silence). The page reports them; the server takes at least what the text's length implies. Dropped and interrupted replies are charged for what they used.

## Page

`/call` and `/call?node=<id>`. Entry: a quiet "Start a call" on the Voice page.

- `frontend/src/call/engine.js`: the rules above as a pure state machine: events in (sound, silence, words, reply parts, played), commands out (send turn, drop, duck, stop, play). No browser objects, so every rule has a test.
- `frontend/src/call/microphone.js` with a worklet in `public/`: echo cancellation, noise suppression and gain control on; voice activity from the energy against the room's own level; 24 kHz mono 16-bit; sound is sent from 0.4 s before the voice until 0.5 s after it.
- `frontend/src/call/transcriber.js`: WebSocket to OpenAI with the short-lived secret, protocols `realtime` and `openai-insecure-api-key.<secret>`, `?intent=transcription`; commits at a pause; words by `item_id`; reconnects with a fresh secret.
- `frontend/src/call/player.js`: plays the parts without a gap, volume down within 50 ms, knows how many characters were heard.
- `frontend/src/hooks/useCall.js`, `frontend/src/pages/CallPage.js`.

What the person sees: one line across the page that is the sound itself, theirs in the accent colour, Loore's in the text colour, flat in silence. Under it the words, as they are understood, and the sentence Loore is saying. A mute button and "End". States in words, never only by colour: "Listening", "Thinking", "Muted", "Reconnecting". Afterwards the thread opens. Reduced motion: the line's height changes without movement. The screen stays awake where the browser allows it.

## Not in the first version

Phone apps; a call with a locked phone; changing lists or settings during a call; choosing the voice.
