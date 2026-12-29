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

The server's share, measured the same day through its own routes (local, no key service, Opus 5.5 at low effort, a prompt of 11,000 tokens, one invented account), from the request with the words to the event at the browser:

| | first words of the text | first part of the speech |
|---|---|---|
| five turns of a new call | 1.75, 1.32, 1.27, 1.64, 1.82 s | 3.49, 2.79, 2.76, 2.84, 4.33 s |

The medians: 2.8 s to the first part, of it the model 1.4 s to its first words, the end of the first sentence 0.25 s, the speech model 1.3 s, and everything Loore does itself 0.2 s (medians of single stages do not add up to the whole). The last turn's first two sentences had 169 characters (the first alone was too short to be a part): the time to make the speech grows with the length of the part. Since then a long first sentence is cut at a clause (the rule is under "Server"). The same five sentences made into speech whole and up to the clause: 1.54 and 0.96 s (medians, one try each). Three more turns with it: 2.10, 1.43, 1.13 s to the first words and 4.08, 3.13, 2.89 s to the first part; two of them were cut at a clause (67 and 101 characters). Three turns are too few to say how much a call gains.

In a real room (23 December, a MacBook's own loudspeaker and microphone, Chrome): Loore's voice did not come back through the microphone at the volumes 8, 19, 35 and 50 of 100, neither as words nor as a sound that made it quieter. A call needs no headphones there. Not measured yet: speaking over Loore through the air, a quiet voice, a voice from across the room, phones, and other browsers. A voice on television is taken for the person's.

### What the microphone takes for a voice

Three rules on the same sounds, 23 December 2026: two recordings of a desk where somebody worked (173 s, sounds nobody spoke), and nine short words said by twelve synthetic voices. "Shh." is not among them: none of the rules hears it in 8 of the 12.

| | the same strict rule for all | the same lenient rule for all | sent leniently, held strictly (built) |
|---|---|---|---|
| short words not found, Loore silent / speaking (of 108) | 9 / 9 | 2 / 2 | 1 / 0 |
| of these "Stop." (of 12) | 3 / 3 | 1 / 1 | 1 / 0 |
| three whispers, seconds not sent (of 11.6) | 5.4 | 0.8 | 0 |
| a very deep voice, seconds not sent (of 5.8) | 1.5 | 0 | 0 |
| sounds of the desk sent, Loore silent / speaking | 4 / 2 | 11 / 9 | 6 / 9 |
| of these that made Loore quieter | 2 | 9 | 2 |
| words the transcription had made of them, Loore silent | "It's" | "It's", "Yes, I see" | "It's" |
| the same, Loore speaking | none | "Okay" (goes on) | "Okay" (goes on) |

The words are those the transcription wrote on the day of the recording, when every one of these sounds was sent. A word that is made of a knock while Loore is silent becomes an entry, and Loore answers it. It would still have happened once in these 173 s; "Mute" is there for work at the desk.

## The rules of the conversation

1. **A pause is a question, not the end.** At a pause of 0.6 s, or 0.35 s when the words so far end a sentence, Loore sends what was said and starts a reply. As long as its voice has not begun, the person can go on: the reply is dropped, the new words join the same entry, and the whole is sent again at the next pause. So a person has about 3 s to think without being cut off, and nobody waits longer for it.
2. **The model decides whether they are finished.** If the words sound unfinished, it answers only `[listening]`. Nothing is said, the entry stays open. After 8 s of silence the entry is sent once more with the note that they have been silent, and then it answers. The page says "Thinking" only when the turn is over: when the model has begun to answer, when a closed sentence was followed by 1 s of silence, or after the 8 s. Until then it says "Listening", also while a reply is made in the background, and the person's next sound brings "Listening" back at once.
3. **Speaking over Loore works.** The moment the person makes a sound with a tone while Loore speaks, Loore gets quieter. After 0.7 s of voice without a break it waits where it is, because words come only 0.9 to 1.4 s after a voice begins. Then what was said decides, and only a word ends the answer. "Mhm", "yeah", "that's right", "ok" on their own do not, nor does a cough or music (3 s without a word): Loore is loud again, or goes on from the last pause between two words. A sound that may be a word but is not surely a voice (a very short "Stop.", a whisper, but also a key or a knock) makes Loore neither quieter nor wait; it is written down, and a word in it stops Loore like any other. An "okay" that the transcription makes of a knock lets it go on. Waiting works only after Loore has spoken for 2 s in the call without the microphone reacting to it, and no longer after three times when it was no speech. "Yes" is an answer when at most 1.5 s were left of what Loore was saying, however long it waited since; earlier it only shows that the person listens.
4. **Loore knows what was heard.** An interrupted reply is kept whole in the thread; the model is shown where the person began to speak and that they did not hear the rest.
5. **Three dropped replies in one entry at most.** After that a pause of 2.5 s is needed. Dropped replies cost the person money.
6. **Silence is fine.** Loore never asks "are you still there". After 3 minutes without a word the call ends by itself, quietly, and says so on the page.
7. **Nothing spoken is lost.** Every entry is in the thread before its reply starts. Words not yet sent when the page closes are saved as an entry without a reply. If the live transcription breaks, the entry's recording is transcribed the usual way.

## Server

`backend/routes/call.py`, prefix `/api/call`; helpers in `backend/utils/live_call.py`. Gate as for other new features: `LIVE_CALL_V1`, then admins, `LIVE_CALL_USER_IDS`, `LIVE_CALL_FOR_ALL`. Off or not allowed: 404. The user payload carries `live_call: true` for those who have it.

- `POST /start` `{node_id?}`: a new thread, or go on under a node of one's own thread. Runs the same refusals as the start of a recording (AI usage None, spending, waiting approval, too long, counts; same codes and texts). Warms the reply's prompt cache (Anthropic models only, as for a recording). Answers `{call_id, parent_id, transcription: {value, expires_at, url, model}}`. No node is made yet. Nothing about the call needs a table; `call_id` is a signed token holding the user and the start time, good for 12 hours.
- `POST /secret` `{call_id}`: a fresh transcription secret, `{value, expires_at, url, model}` (a session lasts 60 minutes at most; a secret opens a connection for 5 minutes). Here and at the start the languages of the browser (`Accept-Language`, at most four) go to the transcription as a hint (`live_call.hint_languages`): without one the first half second of a Czech sentence came back in Korean letters. Another language is understood all the same. 429 `too_many_secrets` past the limits under "Cost".
- `POST /turn` `{call_id, key, text, parent_id, replaces?, silent?, seconds, recording?}`: makes the entry and its reply, and starts it. `replaces` is the entry the person went on with: its reply is stopped and removed and its text replaced; only the newest entry of the call, without anything under it but that reply. If the entry can't be gone on with (it was answered or written under in another window), the whole text becomes a new entry beside it, so go on with the `entry_id` of the answer. When the person has edited the entry in another window since, their text stays, and only what they said after it follows (`live_call.words_now`; what was said is kept as an earlier version of the entry). `silent`: they have said nothing for 8 s, answer now. `key` makes a repeated request answer with the first one's result, also when the server died in between: one entry, one reply. `seconds`: the sound sent since the last request that reported seconds. `parent_id` may be any node the server named: the first step of a reply stands for its last one, and a node that is gone for the nearest one above it that is still there. A step that failed before it had a word is passed over, so the model never reads its placeholder as its own words. Answers `{entry_id, reply_id}`.
  - A refusal (402, 403, 409, 429, with the usual `error` and `code`) keeps what was said: it carries `entry_id` too, and `reply_id: null`.
  - `recording: true`: the live words were not usable and the entry's recording follows. The entry is made with the words there are (`text` may be empty), without a reply: `reply_id` is null. The reply starts with the recording's words, see below. Only such an entry's recording is transcribed, once for each turn that said so. Together with `replaces` (they went on, and the live words are still missing) what the entry says stays, whether `text` repeats it or not, and the entry's recording is sent again from its beginning.
- `GET /reply/<reply_id>` server-sent events. One stream covers the whole answer, also when Loore looks something up in between:
  - `text` `{text}`: the reply so far, always the whole text.
  - `part` `{index, url, seconds, text}`: as soon as a part of the speech is ready; `text` is what is said in it.
  - `listening` `{}`: not finished yet, nothing is said; the reply is gone.
  - `done` `{text, parent_id, speech}`: after the last part. `parent_id`: where the next entry goes (the `reply_id` works too). `speech: false`: the sound is missing or not complete, the text is whole.
  - `failed` `{error, parent_id}`. `parent_id`: the reply's last step with words, or the entry when it has none; `reply_id` works too.

  The browser connects again by itself after a break and gets only the parts it does not have (`Last-Event-ID`, or `?after=<index>`). A part reaches the browser within 0.2 s after it is ready: the task wakes the stream through Redis with a message without content; the text and the part are read from the database.
- `POST /stop` `{reply_id, heard}`: the person spoke over it. Stops the model and the speech, keeps the text written so far, stores the position heard (characters of the reply as `text` sent it). Answers `{parent_id}`: where the next entry goes. A reply without a word yet is removed. A stop that comes after the next turn (sent once more) moves that turn's entry to where the stop would have sent it.
- `POST /entry/<entry_id>/audio` (multipart: `audio_file`, `call_id`): the entry's recording, attached as for a voice entry; `{entry_id}`. `?transcribe=1`: the live words were not usable, transcribe this recording and use its text. The answer waits for the words (up to 50 s) and starts the reply: `{entry_id, reply_id, text}`; `text` is all the entry says. The words are joined with what the entry already says (`live_call_text.joined_words`): a transcript of the whole takes the place of its first part, with what only the first transcript had put back; words of other speech follow. Nothing said before disappears: where the two differ by more than a word or two that sound alike, both stay, each as a whole sentence, so something may be there twice. Form fields: `silent=1`; `reply=0` for no reply (after the end of the call). 202 with `reply_id: null` when it takes longer (the words still reach the entry; send the same request again), also when the entry's earlier recording is still being transcribed: the longer one is stored and transcribed when the request comes again. 422 `no_words` when there were none, or the transcription failed. 413 `text_too_long` for a turn or an end with more than 100,000 characters. 409 `recording_not_expected` for an entry whose turn did not say `recording`, or when the recordings of a call's entries together (each at its longest) would be longer than the call has lasted. The recording is kept in each case. An account that reached its limit meanwhile gets its words, as at the end of a recording, and no reply (402); a recording that comes again, longer, is not transcribed for it.
- `POST /end` `{call_id, text?, parent_id?, seconds?, key?, recording?}`: also as a beacon (any content type); saves words not yet sent as an entry without a reply. `{entry_id}`, null when there was nothing to save.
- `GET /timing`: the last calls' turns with the seconds of each stage (`backend/utils/voice_timing.py`).

When Redis can't be reached, `/turn` and `/end` still save the words. The reply then fails, as it can't be queued.

Errors carry `{error, code}`; `error` is a sentence for the person. 404 `call_over`: the token is not valid any more.

The reply runs in the task that writes every reply, with a call's settings: the thread is a Voice thread (same prompt, so it can be continued by voice or text afterwards); a note says it is a call; reading tools only, nothing that proposes a change; effort `LIVE_CALL_EFFORT` (default `low`, empty = as everywhere else); the first part of the speech may be cut at the first sentence end after 40 characters, the following ones as usual, so that there is one seam, not many. When 60 characters are written without such a sentence end, the first part ends with a clause instead (comma, semicolon, colon or dash with at least 40 characters before it; not inside a number, a quotation or brackets, nor before a word with a capital or the same word again), and the silence at that seam is shortened to that of a comma (`tts.SpeechAsReceived.without_silence`: whole MP3 frames are left out). Measured on five sentences: 0.17 to 0.34 s of silence at the seam, 0.2 to 0.66 s at the same place in one reading; untrimmed it was up to 1.4 s. Only with `TTS_ENGINE=speech`. A reply that starts with `[listening]` gets no speech and is removed from the thread.

A reply is encrypted, written and spoken as every other; everything one call writes shares one data key, so the key service is asked once per call and process instead of for every value.

The first turn of a new thread takes the very text the warm-up at the start sent (kept encrypted with the other prompts, `prompt_cache.call_render_key`): a prompt made a second time names another moment and would be read, and paid, in full.

With `TTS_ENGINE=realtime` (needed from 6 January 2027, when OpenAI ends the engine used today) every part is checked before it is released (`TTS_READ_CHECK_EDGE`: its first and last words are transcribed and compared with the text). Two turns of a real call with it: 4.7 and 5.1 s from the end of the clip to the voice, against 3.1 to 4.4 s with today's engine. The new engine makes the first part as fast as today's (0.6 s); the check takes about 1.4 s.

Cost: transcription is charged by the seconds of sound sent (`gpt-live-transcribe`, $0.017 a minute; the page sends no silence). Dropped and interrupted replies are charged for what they used. Only the page knows how much sound it sent, and a secret opens a session of up to 60 minutes, so the server bounds what the page reports. All of these numbers are heuristics (`backend/utils/live_call.py`):

- every secret is charged 30 seconds when it is given; the seconds reported later count towards them;
- a turn is charged at least the time its new characters take to say, at 25 characters a second, and at most 3600 seconds;
- at most 8 secrets in an hour for one account;
- after 4 secrets in an hour whose call never reported any use (seconds of sound, an entry with words, or a recording), no further one until there is room again; the refusal says in how many minutes (`retry_after`, in seconds).

What is left is an account whose page reports too little: accounts are approved one by one, and the number of secrets is limited, so that is accepted.

## Page

`/call` and `/call?node=<id>`. Entry: a quiet telephone button on the Voice page, named "Start a call" in its tooltip.

- `frontend/src/call/engine.js`: the rules above as a pure state machine: events in (sound, silence, words, reply parts, played), commands out (send turn, drop, duck, stop, play). No browser objects, so every rule has a test.
- `frontend/src/call/microphone.js` with a worklet in `public/`: echo cancellation, noise suppression and gain control on; 24 kHz mono 16-bit. `voice.js` finds the voice from the energy against the room's own level, and from its tone: whether a frame of 20 ms repeats itself at the pitch of a voice (45 to 400 Hz).
  - *While Loore is silent* a voice has a tone in 3 of the last 12 frames, not more than 15 dB below the loudest of them, because what rings after a knock fades and the tone of a voice is its loudest part. Without a tone it is one when 42 of the last 60 frames are loud: a whisper, but also fast typing close to the microphone.
  - *Over Loore's voice* any 3 tones and any whisper are sent, because a word that is missed there can't stop it. Only 5 clear tones of 12 are surely a voice and make Loore quieter, or wait.
  - Sound is sent from 0.4 s before the first sound of a voice until 0.5 s after its last one. A voice is known a while after it began, a whisper almost a second; so the last 4.4 s are kept, and a whisper's first words are sent too.
- `frontend/src/call/transcriber.js`: WebSocket to OpenAI with the short-lived secret, protocols `realtime` and `openai-insecure-api-key.<secret>`, `?intent=transcription`; commits at a pause of 0.3 s; words by `item_id`; when the person goes on in the same entry, up to 4 s of the sound before the pause are sent again with the new sound as one item, whose text replaces both, so that a breath doesn't cut a sentence in two (the seconds sent again are counted; in the simulated calls it doubled the sound sent and brought sentences in pieces from 36 % down to 6 %); reconnects with a fresh secret.
- `frontend/src/call/player.js`: plays the parts without a gap, volume down within 50 ms, waits and goes on, knows how many characters were heard.
- `frontend/src/hooks/useCall.js`, `frontend/src/pages/CallPage.js`.

What the person sees: the Voice page, with the sound itself where its pulse and its bars are drawn. One line as wide as the page's other parts (440 px at most), theirs in the accent colour, Loore's in the text colour, flat in silence. It is written at a dot on its right end and moves to the left, where it fades. The dot has the colour of whose turn it is, breathes while Loore thinks, and is hollow when it is nobody's (muted, reconnecting, no microphone). When the call begins, the drawn pulse moves out to the left and the line follows it (`frontend/src/call/CallLine.js`). Above the line the words, as they are understood (about six lines, the newest), or the sentence Loore is saying, always whole, as is an answer whose voice is missing. They have their room from the start and grow upwards in it, so the line and the buttons stay where they are, also when the call begins; only a text longer than that room makes the page longer. Below it the state in a word, never only by colour ("Listening", "Thinking", "Speaking", "Muted", "Reconnecting", "No microphone"), and the round buttons "Mute" and "End", icons whose names are tooltips (on the phones, read aloud by the screen reader). On a phone on its side the words stand to the left of the line. Afterwards the thread opens. Reduced motion: the line stands still and gets thicker with the voice. The screen stays awake where the browser allows it.

## iPhone

`Loore/Audio/Call/` and `Loore/Features/Call/` in `ios/`. Entry: a telephone button on the Voice screen ("Start a call" to VoiceOver), for accounts with `live_call`.

- The rules (`CallEngine`, `CallWords`, `CallVoice`, `CallWave`) are ported line by line from `engine.js`, `words.js`, `voice.js` and `wave.js`: same names, same numbers. `frontend/src/call/conformance/*.json`, recorded by the web's own tests, is replayed by `CallConformanceTests`: a change to the web's rules that isn't ported fails the app's tests, and a port that drifts fails the web's.
- `CallSession`, `CallTranscriber`, `CallServer`, `CallRecordings` around them use one injected clock and callbacks (no `async`), so `CallSimulationTests` runs whole calls, with the network breaking, a phone call taking the microphone, and the screen going away mid-call, in simulated time.
- Sound: `AVAudioSession` mode `voiceChat` (the system's echo cancellation, noise suppression and gain control) from the start of a call to its end; ordinary recordings keep mode `default`, unchanged (#423). While a call has the session, nothing else gets it: other sound pauses, a recording can't start, and a call doesn't start while a recording runs. `CallMixer` (Loore's voice) knows to the sample what was heard, through a new route or an interruption.
- Places: the loudspeaker, or a headset that is there. A headset that connects takes over; one that is taken away hands over to the earpiece, never to the loudspeaker, so that nothing is said aloud by surprise (iOS reports the person's own choice of another place as a change of route, too: that one stays). A menu ("Speaker", "Phone", the headset's name) changes it during a call. At the ear the screen goes dark.
- A phone call or another app takes the microphone: the call waits. It goes on by itself where iOS allows it (iOS may say that the phone call is over before it gives the sound back, so it is tried ten times in five seconds, also on a locked phone), else the screen and the lock screen show "Continue", until it has worked. After three minutes the call ends, as it does when nobody speaks, also when Loore was in the middle of its answer: a timer sees to it, and as the app may have slept, the call looks at its watch before anything goes on.
- A new engine is made when the route changes or the microphone brings nothing: three at once, then one every three seconds, until a sound arrives. After two seconds without one the page says "No microphone", also when they were over before the server had answered.
- Locked phone: the call goes on (`UIBackgroundModes: audio`). Its Live Activity shows the state and "Mute", "End", "Continue" (iOS 18). The app tells it once a minute that it is there; an activity that a closed app left behind says "The call is over" after five minutes.
- End: the microphone goes off at once, also while the last words are still on their way. iOS is asked for time to send them and the recordings (about half a minute on a locked phone). An app that iOS closes sends the last words before it goes, and takes its card off the lock screen. A page that is left ends the call in the ordinary way: its last words are tried on, and what that call still reports doesn't reach the next one. Text and sound of a call are never written to the phone's storage.
- The sign-in can end during a call (401). The call ends by its next answer and shows the words that are not saved; the app signs out when the person leaves the page.
- The transcription's hint is the phone's own languages (`Accept-Language` of the two requests that make a key).
- Only the press on "Start a call" starts a call. A link to `/call` shows the page with its button; on an account without `live_call` it opens Voice in the same thread, as on the web.
- `CallControllerTests` runs the call beside the rest of the phone (the next call, places, a long phone call, leaving, signing out) with a pretended phone, network and clock.
- `ios/scripts/call_server.js` with `ios/LooreUITests/CallUITests.swift` walks through whole calls in the simulator, without a model, a microphone or a loudspeaker (`ios/README.md`).

## Android

`core/.../call/`, `app/.../call/` and `app/.../feature/call/` in `android/`. Entry, screen and words are the iPhone's; here is what differs.

- The rules (`CallEngine`, `CallWords`, `CallVoice`, `CallWave`, `CallRules`, `CallTiming`) are ported from the web's files with the same names and numbers. `CallConformanceTest` replays the same recorded cases as the iPhone's tests, `CallSimulationTest` runs whole calls in simulated time, `CallBesideThePhoneTest` the call beside the rest of the phone (the next call, a long phone call, leaving, signing out). All of it, with the player, the transcription, the network and the controller, is in `:core` and runs on the JVM; `:app` holds only what needs Android.
- Sound: `MODE_IN_COMMUNICATION`, the microphone as `VOICE_COMMUNICATION` with the phone's echo cancellation, noise suppression and gain control, and an `AudioTrack` for voice, from the start of a call to its end. Ordinary recordings keep their source and mode. `CallMixer` knows to the sample what was heard.
- Places: as on the iPhone, through `setCommunicationDevice`. A headset is one that has a microphone or takes a phone call (Bluetooth headset, cable, USB, hearing aid); Bluetooth for music only isn't one. It is known by its name: a phone that gives it a new number doesn't move the call away from the place the person chose. A tablet without an earpiece has no place to hand over to when the headset goes: the call waits, and only "Continue" goes on aloud, also when the headset went during a phone call. With only one place its button is pale.
- A phone call: while it only rings, the call goes on (Android silences the ringing for it). Android gives nobody the focus of the sound while it rings, so the call goes on without it. Once it is taken, or another app takes the sound, the call waits; it goes on by itself when the sound is free again, and "Continue" is there all the time. After three minutes it ends, also when Loore was in the middle of its answer. A short sound of another app (a message) changes nothing. While another app only has the microphone, Android gives the call silence: the call says that it can't hear and goes on by itself, too, also when it was so before the call began (another app, or the microphone's switch in Quick Settings).
- The microphone and the player are opened anew when one of them stops or the microphone brings nothing, with the iPhone's limits. What the app plays otherwise lets go of its media during a call, so that a headset's button can't start it.
- Muted, the microphone is really off: Android's microphone sign goes out.
- With the screen off or another app in front the call goes on in a foreground service (types microphone and media playback; `CallService`). Its notification says "Call with Loore", the state, and has "Mute"/"Unmute", "End", and "Continue" while the call waits. While the call only starts, "End" gives the start up and its page goes, and "Mute" lets it begin muted. The notification works on a locked phone and shows none of the words. After "End" it stays with "Ending" until the last words and recordings are sent (at most three minutes): without it Android may stop the app before that.
- Loore's screen follows the route, not the drawing: a phone turned on its side goes on with the call. A page that is left ends the call in the ordinary way: its last words are tried on, and what that call still reports doesn't reach the next one. Swiping the app away from Recents ends the call in the same way: behind the notification "Ending" the app goes on until the last words are saved (at most three minutes), and nothing is sent twice. An app that Android had closed never opens on a call.
- Android asks for the microphone at the first call, and once per phone for notifications. Without notifications the call works; only its card is missing.
- The transcription's hint is the phone's list of languages, on the two requests that make a key.
- `ios/scripts/call_server.js` with `android/scripts/call_walk.py` walks through whole calls on the emulator, without a model, a microphone or a loudspeaker (`android/README.md`).

## Not in the first version

Choosing the voice; changing lists or settings during a call; CallKit and Android's Telecom (Loore would show up as a phone app); muting from AirPods' stem.
