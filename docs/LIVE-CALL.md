# A live call with Loore

Behind `LIVE_CALL_V1` (off). Web first. Issue #153.

Voice without it works in turns: record, press, wait 10 to 22 seconds, listen, press again. In a call the person only speaks. Loore notices a pause, answers aloud, stops when they speak again, and listens on.

There is one way to speak (Peter, 29 December 2026): the Voice page's Record begins the live conversation, and Stop ends it. No second button, no page of its own. Stop also means "answer now", as it always did. Without live calls (`user.live_call` false) the Voice page is unchanged, in its markup and its requests (`frontend/src/pages/VoicePage.withoutLive.test.js`).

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

### Loore's own voice in the microphone

Measured on an iPhone 11 with its loudspeaker (the app, 29 December 2026, one level a second): while Loore speaks, the system's echo cancellation turns the microphone about 20 dB below the quiet room (from -75 to -96 dB), and what leaks of Loore's voice comes in bursts of -40 to -55 dB between. The person's own voice was -22 to -33. The page learned the room all the time, took -96 for the room, and every burst for somebody speaking: Loore got quieter although nobody made a sound. Safari on an iPhone most likely uses the same echo cancellation (not measured). So:

- The room is learned only while Loore is silent, from half a second after its voice on. While Loore speaks, and for that half second, a sound is compared with the lower of the learned room and the quietest of the last 3 s: a fan may stop, a noise may come and go, the microphone may be turned down, and a word has to be sent all the same.
- How loud Loore's voice comes back is learned, too (the leak): its loudest part, up by at most 5 dB a second of its voice, down by 0.3. On an iPhone or iPad it begins at -35 dB, elsewhere at nothing: with -35 a computer would have noticed only 12 of the 28 voices below. A page can't know whether a headset is connected; with one the -35 falls only by those 0.3 dB a second, and until then a soft voice stops Loore by its words.
- Only a sound 7 dB above the leak, for three frames of its tone, makes Loore quieter or wait, and that lasts while it is 3 dB above it. **What is sent for its words does not depend on the leak:** a soft "stop" still ends the answer, by its word, about a second later.
- When a sound that made Loore quieter was its own words, or, from the second time on, held no word (`lessSensitive`), the leak goes up by 5 dB, at most to that sound, and never above -30. A person's "mhm" changes nothing, nor do Loore's own words that did not make it quieter.

| The same sounds through the detector, before / after | |
|---|---|
| the iPhone's quiet room, 75 s of Loore's voice: times it got quieter | 18 / 0 |
| the iPhone with a noise in the room, 21 s | 0 / 0 |
| a computer: 24 real recordings of the page's sound (23 December, 41 minutes): voices that made Loore quieter | 28 / the same 28, 26 of them in the same 20 ms, one 20 ms later, one earlier |
| a computer, a noise of 2 s or a fan that stops while Loore speaks: of 16 words after it (eight synthetic voices), sent | 15 / 15 (14 / 14 right after Loore's voice) |
| made levels, a voice over Loore 18 to 40 dB above the room: until Loore gets quieter | 140 to 180 ms / 140 to 180 ms, also the tenth time |

The iPhone's levels are played as made syllables, four a second. On an iPhone a person has to reach about -28 dB before Loore's first answer to make it quieter, after three answers about -33. Not tried: Safari on a real iPhone, a headset there, an Android phone's browser (it begins with no leak, as a computer does, and learns).

## The rules of the conversation

1. **A pause is a question, not the end.** At a pause of 0.6 s, or 0.35 s when the words so far end a sentence, Loore sends what was said and starts a reply. As long as its voice has not begun, the person can go on: the reply is dropped, the new words join the same entry, and the whole is sent again at the next pause. So a person has about 3 s to think without being cut off, and nobody waits longer for it.
2. **The model decides whether they are finished.** If the words sound unfinished, it answers only `[listening]`. Nothing is said, the entry stays open. After 8 s of silence the entry is sent once more with the note that they have been silent, and then it answers. The page says "Thinking" only when the turn is over: when the model has begun to answer, when a closed sentence was followed by 1 s of silence, or after the 8 s. Until then it says "Listening", also while a reply is made in the background, and the person's next sound brings "Listening" back at once.
3. **Speaking over Loore works.** The moment the person makes a sound with a tone while Loore speaks, Loore gets quieter. After 0.7 s of voice without a break it waits where it is, because words come only 0.9 to 1.4 s after a voice begins. Then what was said decides, and only a word ends the answer. "Mhm", "yeah", "that's right", "ok" on their own do not, nor does a cough or music (3 s without a word): Loore is loud again, or goes on from the last pause between two words. A sound that may be a word but is not surely a voice (a very short "Stop.", a whisper, but also a key or a knock) makes Loore neither quieter nor wait; it is written down, and a word in it stops Loore like any other. An "okay" that the transcription makes of a knock lets it go on. Waiting works only after Loore has spoken for 2 s in the call without the microphone reacting to it, and no longer after three times when it was no speech. "Yes" is an answer when at most 1.5 s were left of what Loore was saying, however long it waited since; earlier it only shows that the person listens.
4. **Loore knows what was heard.** An interrupted reply is kept whole in the thread; the model reads all of it, with one line at the place where the person began to speak, which says that they did not hear what follows. The line stands between the two words nearest to that place, also in the middle of a sentence. People see the same place: "An answer that was spoken over".
5. **Three dropped replies in one entry at most.** After that a pause of 2.5 s is needed. Dropped replies cost the person money.
6. **Silence is fine.** Loore never asks "are you still there". After 3 minutes without a word the call ends by itself, quietly, and says so on the page.
7. **Nothing spoken is lost.** The usual recording runs along with every call (see "The recording that runs along"). Every entry is in the thread before its reply starts. If the live transcription breaks, the entry's recording is transcribed the usual way. If live breaks altogether, the recording goes on without it.

## Stop

What Stop does depends on what is unanswered:

- **Something was said that Loore has not begun to answer aloud**, also in the middle of a sentence: the page waits up to 2 s for the last words and sends one final turn. Its answer is the usual Voice reply: usual effort, every tool, proposals. The page follows it as the reply after a recording ("Thinking", playback, proposals), and then shows Record again, which is live again. The final turn takes the place of a reply that was still being made and was not heard, so there are never two replies to the same words.
- **Loore has just begun to speak:** less than 1 s of the answer was heard (`STOP_HEARD_MS`, an introduced number, not measured). The person was still waiting for it when they pressed, and Stop means "answer now". So the microphone goes off, this answer is said to its end, and no other is made. Then it is as after any Stop: a promised change is prepared, a sound that the transcription never told of is the recording's, else the page shows Record. What they had said before Stop still counts: a word in it ends the answer, as always, and gets the usual reply. Meanwhile the page says "Speaking", Mute is off, and Stop pressed again (1 s or more after the first time) means silence. When the page can't speak any more (a phone call, a locked phone), it ends at once.
- **Loore is speaking since 1 s or more, or nothing new was said after its answer:** the voice stops, nothing is sent, and the page shows Record.
- **Something may have been said that live has no word of:** the recording is used, see the next paragraph.
- **Loore promised a change** (see below) and nothing new was said: Stop asks for the reply that prepares it, under the answer with the promise.

**Stop never deletes a recording silently.** Live hears less than a recording holds: a voice less than 9 dB above the room is no voice to it, and words can be lost with the connection. So the page finalizes the recording, exactly as Stop does without live (it is written down whole and answered; one without a word is kept with its sound and a note, and that is said), when

1. live has not sent one turn, whatever was heard or not (a lone "um" included). The end after 3 minutes without a word counts as Stop then;
2. words are missing: the transcription has not told within 2 s what a sound was, however short, also when it was over Loore's voice (any sound since the turn that Loore's last answer was for; the recording holds nothing older), or the connection broke during a sound of 0.4 s or more, or a turn's words were to come from its recording;
3. there was a voice for 1.5 s or more in all since Loore's last answer, and no word of it came (`UNWRITTEN_MS`; one cough is shorter). Also when other words were heard since.

The phone apps do the same; the engine decides it (`answerStop`, `isUnheard`), and the conformance files hold the cases. When the page is left without Stop, `POST /end` says `unheard: true` in cases 1 and 3, and the recording is offered as unfinished.

What it can't tell cheaply, and what therefore stays silent: sound after an answer that the detector does not take for a voice, in a conversation in which it understood them before; and a word that is missing among others in the same piece of speech. When the recording was used after an answer and has no word either, it is kept as an entry with its sound and the note, however short it is, and the page says so.

After the final turn the call takes no other turn. The same request sent again gets the same answer.

**Stop with a bad connection.** If the final turn gets no answer for 8 s, the page gives Stop to the recording: it is finalized, which has its own ways without a network. The server may have carried out the final turn all the same, or may still get it. One of the two counts, whichever the server came to first, decided under the account's lock (`live_call.take_rest`, `claim_recording`):

- The final turn was first: its entry and its reply are the recording's too. Nothing is transcribed a second time. The page's finalize gets 400 (or 404 when the row is gone already), and the status of the recording names the entry and the reply, or why there is none; the page follows that reply as usual. A chunk that is refused meanwhile is no sign that the recording was ended elsewhere. When both the answer and the last piece of sound (15 s at most) are lost for longer than the page waits, the entry has all its words, and its sound ends before that piece.
- The recording was first: it goes on with the entry that is there, or becomes one, and a turn that comes later is answered with 404 `call_over` and writes nothing.

**A change they ask for.** During the call the model has reading tools only. Asked for a change it says that it will prepare it when they press Stop, and begins that answer with the mark `[at stop]`, which is neither shown nor spoken. The page keeps the promise until Stop. When Stop is the recording's, the server knows of the promise and keeps it, also if nothing was said since.

**"Just listen."** They can ask Loore, in their own words, only to listen. The model decides it from the meaning; there is no word list. The call's note (`backend/prompts/live_call_note.txt`) describes the intent and what it is not ("she never just listens to me"), and the model answers `[silent until stop]`. Nothing is said then, the page's state is "Listening until you press Stop", the call ends and the recording goes on alone: no pause is a question any more, nothing goes to the chat model, and the end after 3 minutes without a word does not apply. Only Stop ends it, and the usual reply answers all of it. Mute stays.

## An answer that was spoken over

Decided by Peter on 29 December 2026: the rest of such an answer was not part of the conversation, and the thread has to show that; it stays useful, so nothing of it is hidden.

- **What was said stands as an ordinary answer** and ends where the person spoke. Below it, as a block of its own, stand the line **"You spoke here. Loore didn't say the rest:"** and then the rest, in a dimmer text colour (`--text-never-said`; at least 4.5:1 on the page's backgrounds, light and dark) and slightly indented. Nothing folds.
- Nothing was said yet: the line is **"You spoke before Loore did. It would have said:"** and the whole answer stands under it. A later part of the same answer (after Loore looked something up), when an earlier part was spoken over: **"Loore didn't say this:"**.
- Nobody spoke, but Stop was pressed, the page was left, or live gave way to the recording: **"Loore was stopped here. It didn't say the rest:"**, or "Loore was stopped before it spoke. It would have said:". The page tells the server with `ended: true` in `POST /stop`; it is kept as the mark `_stopped` in `Node.tool_calls_meta`.
- "You" is the person who spoke. Everybody else who may read the entry gets their name: "@name spoke here. Loore didn't say the rest:"; "Somebody" when that account is deleted.
- For a screen reader the block is a region, named with its line.
- **Where:** the thread, a card when it is opened, the public and shared pages (also what the server writes: the page, the author's feed, the text file, of an answer shared on its own, too), a quote of the answer, and the data download, where the line stands in square brackets between the two parts. One line of it (Log, closed cards, search results, a page's title and description, the name of a link to it, the entry named when a quote can't be published) shows only what was said, or "You spoke before Loore did." when nothing was.
- **The whole answer** stays in the stored text, in what the model reads (with its line, rule 4), in copying, in editing, and in reading aloud with the speaker button. Another person's model reads a public answer without the line: its "they" is the person whom the model answers. An answer with a proposal card is shown as before.

The server makes the two parts, and the apps show them as they come. An entry has `interrupted`: `{"said", "line", "rest"}`, both texts Markdown of their own, beside `content`, the whole text. It is missing or null for any other answer, and when no word is left for the rest (`backend/utils/interrupted.py`). It is in the entry, its replies and the entries above it, in `llm-status`, in resolved quotes and in public threads.

The place is `Node.heard_chars`, moved to the nearest border between two words. It is empty when the answer was finished and heard to its end; the place is an estimate, so the last word may be missing. The model's line stands at the same border (`cut_place`, for both); for the model the text is cut there as it is. `backend/utils/markdown_cut.py` cuts for people: open emphasis and links are closed in the first part and opened again in the second; a code span, an image, a table and a code block are never cut; the rest of a list item becomes a paragraph, and the items after it a list that goes on counting. The place is kept when the answer is edited before or after it; an edit across it empties `heard_chars`, because nobody can say any more where the place is: the answer is then shown as one text, and the model is no longer told that it was interrupted.

## When live can't start, or breaks

The press on Record always starts the usual recording. The call listens to the same microphone. So where live can't go on, the recording does, with the state "Recording" and without an error: no sound access for live in this browser, no answer to the start within 5 s, no transcription secret, too many starts, the transcription gone for 20 s, the live time of the first reflection used up. The page says "Loore answers when you press Stop."; Loore finishes what it is saying first.

What refuses a recording refuses this one too, with today's screens and the refusals read aloud: AI usage None, spending, a waiting approval, a thread that is too long.

When the page is hidden and the microphone stops (a locked iPhone), live gives way to the recording as well. Not tried on a real iPhone yet.

## The recording that runs along

`backend/utils/call_recording.py`, `frontend/src/hooks/useStreamingTranscription.js` (its `along`).

- While live goes on, the recording's chunks (every 15 s) carry `store_only=1`: they are kept and not transcribed a second time.
- When an entry is answered and its own recording has arrived, `POST /recording` lets go of what the running recording holds of it: the sound is deleted, the chunk rows stay as numbers. When the recording takes over while the entry's own one is still on its way, it is let go of at once: its words are in the thread, and its sound is still being sent.
- **A cut starts the recorder again.** To let go of the answered part, the running recording is cut at that place. A piece that a running MediaRecorder gives out begins in the middle of a WebM cluster and can't be read on its own up to the next cluster, which was up to 15 s of lost words in the first walk. So a second recorder starts on the same stream, then the first one stops; the new one brings its own stream header, which the server knows (#124). In Chrome a cut takes about 1 ms, and four cuts in the middle of a sentence lost no word. Where a second recorder can't start, there is no cut, and more is kept than needed. The phone apps need the same: every piece after a cut must be readable by itself.
- When the page closes or crashes, at most the last 15 s are missing, as with any recording. What was answered is in the thread; what was not is offered as the unfinished recording when the page opens again ("Continue recording", "Discard"). `POST /end` names the recording, so a page that closes in order offers it at once, a killed one after the usual 45 s without a sign of life.
- After Stop's answer the recording belongs to the entry and is kept until the entry has its own sound: when the page has sent that, the running one goes at once, rows and files. If the page is gone, `keep_call_recording` makes the running one the entry's after 5 minutes, or deletes it if the entry was deleted. The daily clean-up finds what that task never came to.
- `GET /drafts/streaming/<session>/status` answers 404 when the recording is over and its row is gone. It names the entry and the reply then (`user_node_id`, `llm_node_id`), so that a page which was offline while its reply was made goes on instead of waiting. This holds for recordings without a call too.

One recording belongs to one call: it is linked at its start (within 60 s of the call's), and not again.

## The first reflection

The first reflection is live too, before the free period starts and after it (Peter: "It should be ideally a representative sample"). Loore's first message is read aloud, then Record is live. `backend/utils/reflection_live.py`; the gate is `free_period.refuse_before_start`.

- Only inside that thread. The call is signed for it at the start; every request must name a node in it, and passes the checks a recording passes there.
- **No tools**, as in its text replies: a thread that starts with the prompt without tools gets none live either. The note doesn't speak of looking things up or of preparing a change, `[at stop]` isn't offered, and Stop's answer is that thread's usual reply with its caps.
- Its limits before the start stay: 5 turns, 2 hours of sound. Everything from Record to Stop is **one** turn, however many entries it becomes, also when the page is closed without Stop. The entries carry the call's mark (`Node.started_from`), so the server counts, not the page.
- New: at most 20 minutes of live talk altogether (`FIRST_REFLECTION_LIVE_MINUTES`). Then Record records as usual within the turns that are left.
- A limit reached in the middle of a conversation is told with the turn that reaches it (`then`): `record` = after this answer the page only records, and Loore says so in one sentence; `close` = this is the last answer, with the closing words of today's limit. No answer is cut.
- Two windows at once count twice. 3 minutes after the time is used up no live turn is taken any more, whatever the page does. The entry the time ended with can be gone on with 8 times. At most 400 live answers in all, those included that were dropped after the model had begun. In the simulation a lively conversation of 20 minutes (70 to 79 turns, 104 to 120 answers) stays far below these (`frontend/src/call/simulation.limits.test.js`).

## Server

`backend/routes/call.py`, prefix `/api/call`; helpers in `backend/utils/live_call.py`. Gate as for other new features: `LIVE_CALL_V1`, then admins, `LIVE_CALL_USER_IDS`, `LIVE_CALL_FOR_ALL`. Off or not allowed: 404. The user payload carries `live_call: true` for those who have it.

- `POST /start` `{node_id?, have_secret?, secret_of?}`: a new thread, or go on under a node of one's own thread. Runs the same refusals as the start of a recording (AI usage None, spending, waiting approval, too long, counts; same codes and texts). Warms the reply's prompt cache (Anthropic models only, as for a recording). Answers `{call_id, parent_id, transcription: {value, expires_at, url, model}}`. `have_secret`: the page still has a secret that is good; `transcription` is null then and none is counted. `secret_of`: the `call_id` it came with; when that is another account's (a browser tab stayed open while somebody else signed in, or the answer came after the sign-out), a new secret is given all the same. No node is made yet. Nothing about the call needs a table; `call_id` is a signed token holding the user and the start time, good for 12 hours.
- `POST /secret` `{call_id}`: a fresh transcription secret, `{value, expires_at, url, model}` (a session lasts 60 minutes at most; a secret opens a connection for 5 minutes). Here and at the start the languages of the browser (`Accept-Language`, at most four) go to the transcription as a hint (`live_call.hint_languages`): without one the first half second of a Czech sentence came back in Korean letters. Another language is understood all the same. 429 `too_many_secrets` past the limits under "Cost".
- `POST /turn` `{call_id, key, text, parent_id, replaces?, silent?, seconds, recording?, session?, entry?, final?, after?, promised?}`: makes the entry and its reply, and starts it. 404 `call_over` also when the recording `session` was finalized before the call had an entry: it has the words. `replaces` is the entry the person went on with: its reply is stopped and removed and its text replaced; only the newest entry of the call, without anything under it but that reply. If the entry can't be gone on with (it was answered or written under in another window), the whole text becomes a new entry beside it, so go on with the `entry_id` of the answer. When the person has edited the entry in another window since, their text stays, and only what they said after it follows (`live_call.words_now`; what was said is kept as an earlier version of the entry). `silent`: they have said nothing for 8 s, answer now. `key` makes a repeated request answer with the first one's result, also when the server died in between: one entry, one reply. `seconds`: the sound sent since the last request that reported seconds. `parent_id` may be any node the server named: the first step of a reply stands for its last one, and a node that is gone for the nearest one above it that is still there. A step that failed before it had a word is passed over, so the model never reads its placeholder as its own words. Answers `{entry_id, reply_id}`.
  - `final: true`: Stop. This one request saves what was said and starts the usual Voice reply to all of it, with its speech. `after`: the `key` of a turn whose answer the page has not seen; the final turn goes on with that turn's entry. `promised: true`: Loore promised a change; `text` may be empty then. One final turn a call: the same request again gets the same answer, anything else 404 `call_over`.
  - `session`: the recording that runs along; it belongs to this entry from now on, and is over with `final`. `entry: "glean"`: a new thread is started from the Glean card.
  - The answer may carry `then` (`record`, `close`), see "The first reflection". 409 `live_over`: live turns are over for this call, a final one is still taken.
  - A refusal (402, 403, 409, 429, with the usual `error` and `code`) keeps what was said: it carries `entry_id` too, and `reply_id: null`.
  - `recording: true`: the live words were not usable and the entry's recording follows. The entry is made with the words there are (`text` may be empty), without a reply: `reply_id` is null. The reply starts with the recording's words, see below. Only such an entry's recording is transcribed, once for each turn that said so. Together with `replaces` (they went on, and the live words are still missing) what the entry says stays, whether `text` repeats it or not, and the entry's recording is sent again from its beginning.
- `GET /reply/<reply_id>` server-sent events. One stream covers the whole answer, also when Loore looks something up in between:
  - `text` `{text}`: the reply so far, always the whole text.
  - `part` `{index, url, seconds, text}`: as soon as a part of the speech is ready; `text` is what is said in it.
  - `listening` `{until_stop?}`: not finished yet, nothing is said; the reply is gone. `until_stop: true`: they asked Loore only to listen.
  - `done` `{text, parent_id, speech, at_stop?}`: after the last part. `at_stop: true` (here and in `text`): the answer promises a change at Stop. `parent_id`: where the next entry goes (the `reply_id` works too). `speech: false`: the sound is missing or not complete, the text is whole.
  - `failed` `{error, parent_id}`. `parent_id`: the reply's last step with words, or the entry when it has none; `reply_id` works too.

  The browser connects again by itself after a break and gets only the parts it does not have (`Last-Event-ID`, or `?after=<index>`). A part reaches the browser within 0.2 s after it is ready: the task wakes the stream through Redis with a message without content; the text and the part are read from the database.
- `POST /stop` `{reply_id, heard, ended}`: the person spoke over it (`ended`: Stop, a page that was left, or live giving way stopped it). Stops the model and the speech, keeps the text written so far, stores the position heard (characters of the reply as `text` sent it). Answers `{parent_id}`: where the next entry goes. A reply without a word yet is removed. A stop that comes after the next turn (sent once more) moves that turn's entry to where the stop would have sent it.
- `POST /entry/<entry_id>/audio` (multipart: `audio_file`, `call_id`): the entry's recording, attached as for a voice entry; `{entry_id}`. `?transcribe=1`: the live words were not usable, transcribe this recording and use its text. The answer waits for the words (up to 50 s) and starts the reply: `{entry_id, reply_id, text}`; `text` is all the entry says. The words are joined with what the entry already says (`live_call_text.joined_words`): a transcript of the whole takes the place of its first part, with what only the first transcript had put back; words of other speech follow. Nothing said before disappears: where the two differ by more than a word or two that sound alike, both stay, each as a whole sentence, so something may be there twice. Form fields: `silent=1`; `reply=0` for no reply (after the end of the call). 202 with `reply_id: null` when it takes longer (the words still reach the entry; send the same request again), also when the entry's earlier recording is still being transcribed: the longer one is stored and transcribed when the request comes again. 422 `no_words` when there were none, or the transcription failed. 413 `text_too_long` for a turn or an end with more than 100,000 characters. 409 `recording_not_expected` for an entry whose turn did not say `recording`, or when the recordings of a call's entries together (each at its longest) would be longer than the call has lasted. The recording is kept in each case. An account that reached its limit meanwhile gets its words, as at the end of a recording, and no reply (402); a recording that comes again, longer, is not transcribed for it.
- `POST /recording` `{call_id, session, before, entry_id, parent_id}`: what the running recording holds from before chunk `before` is answered; it is let go of there, and what follows belongs under `parent_id`. Answers `{parent_id}`.
- `POST /end` `{call_id, text?, parent_id?, seconds?, key?, recording?, unheard?, session?}`: the call ends without an answer; also as a beacon (any content type). `{entry_id}`, null when there was nothing to save. With `session` and words not yet sent, no entry is written while the recording holds them: it is offered as unfinished (`recording: true` in the answer). Without its sound the words become an entry without a reply. The recording stays as well with `unheard: true` (there may be speech live has no word of), and when the call has no entry at all.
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
- at most 40 secrets in an hour for one account (8 while a call had a page of its own; every press on Record needs one now, and the page uses one again for 3 minutes);
- after 12 secrets in an hour whose call never reported any use (seconds of sound, an entry with words, or a recording), no further one until there is room again; the refusal says in how many minutes (`retry_after`, in seconds).

What is left is an account whose page reports too little: accounts are approved one by one, and the number of secrets is limited, so that is accepted.

## Page

The Voice page. `/call` and `/call?node=<id>` lead there.

- `frontend/src/hooks/useLiveCall.js` starts the call in the press on Record and says what it shows; `useVoiceSession.js` adopts Stop's answer as the reply after a recording; `frontend/src/call/CallScreen.js` is the Voice page while it is live; `session.js` puts the parts together.
- `frontend/src/call/engine.js`: the rules above as a pure state machine: events in (sound, silence, words, reply parts, played), commands out (send turn, drop, duck, stop, play). No browser objects, so every rule has a test.
- `frontend/src/call/microphone.js` with a worklet in `public/`: echo cancellation, noise suppression and gain control on; 24 kHz mono 16-bit. `voice.js` finds the voice from the energy against the room's own level, and from its tone: whether a frame of 20 ms repeats itself at the pitch of a voice (45 to 400 Hz).
  - *While Loore is silent* a voice has a tone in 3 of the last 12 frames, not more than 15 dB below the loudest of them, because what rings after a knock fades and the tone of a voice is its loudest part. Without a tone it is one when 42 of the last 60 frames are loud: a whisper, but also fast typing close to the microphone.
  - *Over Loore's voice* any 3 tones and any whisper are sent, because a word that is missed there can't stop it. Only 5 clear tones of 12, three of them louder than what leaks of Loore's own voice, are surely a voice and make Loore quieter, or wait.
  - Sound is sent from 0.4 s before the first sound of a voice until 0.5 s after its last one. A voice is known a while after it began, a whisper almost a second; so the last 4.4 s are kept, and a whisper's first words are sent too.
- `frontend/src/call/transcriber.js`: WebSocket to OpenAI with the short-lived secret, protocols `realtime` and `openai-insecure-api-key.<secret>`, `?intent=transcription`; commits at a pause of 0.3 s; words by `item_id`; when the person goes on in the same entry, up to 4 s of the sound before the pause are sent again with the new sound as one item, whose text replaces both, so that a breath doesn't cut a sentence in two (the seconds sent again are counted; in the simulated calls it doubled the sound sent and brought sentences in pieces from 36 % down to 6 %); reconnects with a fresh secret.
- `frontend/src/call/player.js`: plays the parts without a gap, volume down within 50 ms, waits and goes on, knows how many characters were heard.

What the person sees: the Voice page, with the sound itself where its pulse and its bars are drawn. One line as wide as the page's other parts (440 px at most), theirs in the accent colour, Loore's in the text colour, flat in silence. It is written at a dot on its right end and moves to the left, where it fades. The dot has the colour of whose turn it is, breathes while Loore thinks, and is hollow when it is nobody's (muted, reconnecting, no microphone). When the call begins, the drawn pulse moves out to the left and the line follows it (`frontend/src/call/CallLine.js`). Above the line the words, as they are understood (about six lines, the newest), or the sentence Loore is saying, always whole, as is an answer whose voice is missing. They have their room from the start and grow upwards in it, so the line and the buttons stay where they are; only a text longer than that room makes the page longer. Below it the state in a word, never only by colour ("Starting", "Listening", "Thinking", "Speaking", "Muted", "Reconnecting", "No microphone", "Listening until you press Stop", "Recording", "Stopping"), Stop where Record was, and beside it, quieter, Mute. The second click of a double click on Record is no Stop. Reduced motion: the line stands still and gets thicker with the voice. The screen stays awake where the browser allows it.

## How it is tested

- `engine.test.js` and the conformance files (`frontend/src/call/conformance/`): the rules, for the phone apps too. `RECORD_CALL=1` writes them again.
- `simulation.js` runs whole calls with invented speech, lost connections, slow servers and Stop at any moment, and checks that every word is in the thread once and answered once. Of 230 new calls on 29 December 2026 (seeds 12000 to 12229) one was wrong: a last word was missing, because the connection to the transcription broke before it was written; the call's recording has it. Of 200 calls with the page left in the middle (13000 to 13199) none.
- Walked through in Chrome with a fake microphone and mocked providers, at 1440 and 390 px. For Stop: its answer lost while the last piece of sound was being sent again; the final turn arriving after the recording was finalized; live giving way to the recording after an answered entry; no word heard, with and without an answer before it; the page left before a word was heard. Not tried: Safari, a real iPhone (lock, Bluetooth), real people. The wording of the "just listen" note has not been tried with a model yet.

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

`core/.../call/` and `core/.../voice/` (`VoiceTurnController`, `LiveScreen`), `app/.../call/`, `app/.../audio/AudioCenter.kt` and `app/.../feature/voice/LiveRecording.kt` in `android/`. One way to speak, as on the web: Record on the Voice screen; there is no call screen, no "Start a call", and a link to `/call` opens Voice in the same thread. Here is what differs from the web.

- The rules (`CallEngine`, `CallWords`, `CallVoice`, `CallWave`, `CallRules`, `CallTiming`) are ported from the web's files with the same names and numbers. `CallConformanceTest` replays the web's recorded cases, `CallSimulationTest` runs whole conversations in simulated time, `CallBesideThePhoneTest` one beside the rest of the phone (the next one, a phone call, leaving, signing out), `VoiceLiveTest` the turn around it. All of it is in `:core` and runs on the JVM; `:app` holds only what needs Android.
- **One microphone, two listeners.** With the press on Record `CallController` takes the phone's sound and asks for the start; the recorder gets its samples from there (`CallMicrophone`, 24 to 48 kHz). When the conversation gives way, or never starts, the microphone stays open for the recording. When the phone doesn't give the conversation its sound, the recording opens its own as before.
- **From the press on.** The microphone is on from the press on Record, the recording begins when the server has opened it (seconds on a slow day). What is said until then is kept in memory, 90 s at most (longer than the app waits for that answer). The recorder gets it first, and the conversation too, which goes through it with the clock of the moment each frame was heard: a long pause made meanwhile counts as one, and a short one ends no sentence. "Stop" before the opening turns the microphone off at once and is carried out as soon as the recording is open. When the server refuses it while the person is still there, nothing is kept, and the message is the usual one.
- **Left before the opening**, with or without "Stop", or the server can't be reached while the person is still there ("Loore can't be reached right now. What you said is kept and will be sent later."): at least two seconds of sound become the usual pieces in the phone's storage (`UnopenedRecordings`). A recording is opened for them at once, then after 2, 6, 20 and 60 s, then at the app's next start and each time Voice is opened; the app stays awake for the first tries behind "Saving". The usual queue sends them, and the recording is offered as unfinished, like any that was left. It is never finalized by itself. A refusal ends only the tries of that round, because it may pass: a toast says the server's words (each sentence once per start of the app), and it stays on the phone. What the last try did not bring to the server is shown on the Voice screen below Record, with its time, its length, the reason and "Discard", to the account that spoke and nobody else. It belongs to the account that was signed in at the press on Record, also when that sign-in has ended by then (401): only that one's sign-in sends it, and the person's own sign-out deletes it.
- **The recording is the app's usual one** (`VoiceRecorder`, `ChunkUploader`): on the phone until the server has it. A cut only closes the piece: each piece is a fragment that can be read with the recording's one header, which the server keeps. So the recorder doesn't start again, as the web's has to.
- **Leaving** is an ordinary end, not the web's beacon: the recorder's last piece is queued, `/end` waits for it for up to 5 s and is tried again when the connection is gone, and the app stays awake for it behind the notification "Saving" (at most three minutes). `recording: true` in its answer gives the recording free, so that the Voice screen offers it at once, also when it is open again by then.
- A recording that is gone on with after "Continue recording" is an ordinary one, without a conversation.
- Sound: `MODE_IN_COMMUNICATION`, the microphone as `VOICE_COMMUNICATION` with the phone's echo cancellation, noise suppression and gain control, and an `AudioTrack` for voice, from Record to the end of the recording. The reply after Stop, and recordings of an account without `live_call`, keep their source and mode. `CallMixer` knows to the sample what was heard.
- Places: the loudspeaker, the phone at the ear, or a headset, through `setCommunicationDevice`; the button right of Stop. A headset that connects takes over; one that goes hands over to the earpiece, never to the loudspeaker. A headset is one that has a microphone or takes a phone call (Bluetooth headset, cable, USB, hearing aid); Bluetooth for music only isn't one. It is known by its name: a phone that gives it a new number doesn't move the sound away from the place the person chose. A tablet without an earpiece has no place to hand over to: the conversation waits, and only "Continue" goes on aloud, also when the headset went during a phone call. With only one place its button is pale.
- A phone call: while it only rings, the conversation goes on (Android silences the ringing for it). Once it is taken, or another app takes the sound, the conversation waits; it goes on by itself when the sound is free again, also before the recording is open, and "Continue" is there all the time. After three minutes it ends as after three quiet ones, also when Loore was in the middle of its answer. A short sound of another app (a message) changes nothing. While another app only has the microphone, Android gives silence: the screen says that Loore can't hear and goes on by itself, also when it was so before the press (another app, or the microphone's switch in Quick Settings). A recording that is alone is held as ever, and waits for "Resume".
- The microphone and the player are opened anew when one of them stops or the microphone brings nothing: three at once, then one every three seconds. Another place for the sound alone opens nothing anew. **If nothing brings sound within six seconds, the ordinary recording's microphone takes over** for the same recording, and the conversation gives way without an error text. After two conversations in a row without any sound, the next recordings begin with the ordinary microphone until the app is started anew. What is said before the change is not recorded.
- The leak of Loore's own voice begins at -35 dB when the conversation begins on the loudspeaker or the place changes to it, and at nothing at the ear and on a headset. That number is an iPhone's: no Android phone was measured. The recording's log on the phone says the levels each time Loore gets quieter or waits, and at the end.
- "Mute" is left of Stop. Muted, the microphone is really off: Android's microphone sign goes out, and the recording has nothing of that time either.
- With the screen off or another app in front it goes on, in the one foreground service that recordings have (`AudioService`). Its notification shows the state ("Listening", "Thinking", …), "Mute"/"Unmute" or "Continue", and "Stop"; it works on a locked phone and shows none of the words.
- The screen stays on while an account with `live_call` records.
- Back leaves Voice, as it does during a recording today. The conversation follows the route, not the drawing: a phone turned on its side goes on.
- Signing out ends the requests of every conversation of that account (`CallController.Net.close`), and a transcription key belongs to the sign-in it was asked for (`CallSecrets.epoch`): an answer that comes later is dropped. `secret_of` goes along with `have_secret`, as from the web.
- The transcription's hint is the phone's list of languages, on the two requests that make a key.
- An answer that was spoken over: `SpokenOverAnswer`, in the thread and in quotes; cards and the page's title show what was said. TalkBack has no regions, so its line is a heading.
- Emulator: `android/scripts/voice_walk.py` with `voice_server.js` (`android/README.md`).

## Not in the first version

Changing lists or settings during a call (they are prepared at Stop); choosing the voice; CallKit and Android's Telecom (Loore would show up as a phone app); muting from AirPods' stem.
