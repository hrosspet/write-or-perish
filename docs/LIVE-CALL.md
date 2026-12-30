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

Stop ends the reflection at once (Peter, 30 December 2026: "when I press stop, I'm expecting the reflection to be done"). When Loore has answered in the conversation, it makes one more turn, **the closing turn** (below). The page sends one final turn at every Stop, also when nothing is unanswered and at the end after 3 minutes without a word, and the server says what it brings. What the page does before that depends on what is unanswered:

- **Something was said that Loore has not begun to answer aloud**, also in the middle of a sentence: the page waits up to 2 s for the last words and sends them with the final turn. The final turn takes the place of a reply that was still being made and was not heard, so there are never two replies to the same words.
- **Loore has just begun to speak:** less than 1 s of the answer was heard (`STOP_HEARD_MS`, an introduced number, not measured). The person was still waiting for it when they pressed, and Stop means "answer now". So the microphone goes off and this answer is said to its end. Then it is as after any Stop: a sound that the transcription never told of is the recording's, else the closing turn follows. What they had said before Stop still counts: a word in it ends the answer, as always, and goes with the final turn. Meanwhile the page says "Speaking", Mute is off, and Stop pressed again (1 s or more after the first time) means silence. When the page can't speak any more (a phone call, a locked phone), it ends at once.
- **Loore is speaking since 1 s or more, or nothing new was said after its answer:** the voice stops, and the final turn has no words. Nothing of theirs is on its way, so nobody waits for a slow line: without an answer after 2 s, or with a refusal, the page shows Record. When Loore has promised a change, that is waited for as words are: a refusal is told, and without an answer Stop goes to the recording.
- **Something may have been said that live has no word of:** the recording is used, see "Stop never deletes a recording silently".

### The closing turn

`backend/utils/live_call_closing.py`, `backend/prompts/live_call_end.txt`; the page's rules are in `frontend/src/call/closing.js`.

- **When:** Loore has given at least one answer in this conversation of which the person heard something. When the recording supplies the last words, the place that the page names tells which answers it has played; an answer that never reached it, with nothing new said, is what Stop brings then, as a usual reply. The server decides it (`closing` in the answer to the final turn, in the status of the recording and in `llm-status`). Otherwise Stop brings the usual Voice reply, as ever: "Thinking", read aloud, usual effort. That is so
  - when Loore had not answered yet,
  - when they had asked Loore only to listen,
  - when live gave way to the recording before Stop, also after an answer: the page has said that Loore answers when they press Stop. The page sends `gave_way: true` with the finalize. When live ran until Stop and the recording only has to supply missing words, the closing turn follows them.
- **What it does.** It runs on the person's own model, on medium effort (`CLOSING_EFFORT`), with every tool and what the reply after Stop always could do. It writes its closing words first, one to three sentences that ask nothing; a question in the person's last words is answered there. They are read aloud from the first finished sentence on (`aloud`; `LIVE_CALL_END_ALOUD=false` on the server turns that off). After them it does the housekeeping, in silence: it notes things in memory, prepares what it promised, proposes changes.
- **One node holds all of it.** Its words are complete, and its speech too, while its tools still run. What the model writes after a tool is dropped, neither shown nor spoken, except a proposal: proposals are headings in the text, so from its first heading on it is kept, as a card, and not read aloud. When the model writes nothing before its tools, what it writes after them are its closing words.
- **Nothing to say:** the model writes `[nothing to add]`. When nothing was done either, its node goes away. When something was done, the node stays and shows that, as a reply without words does, and nothing is spoken.
- **The page** shows Record at once, never "Thinking", and beside it the line "Loore is noting this down." until all is done; then the text and the cards. In a first reflection Loore has no tools and notes nothing down: there the line is "Loore is closing the reflection." (`tools: false`; both sentences stand in `frontend/src/call/closing.js`. The phone apps get it after the release and say the first one until then.) The words are played as any reply, and one press silences them. Record pressed before they begin: they are never spoken, only shown in the thread.
- **Its words are drawn by their own sound,** as every reply on the Voice page is ("Page").
- **Record pressed while it runs:** the new conversation stands under the closing turn's node. If that goes away, the server moves what was said up to what it stood under, and understands a page that still names the node that is gone. The model of the new conversation doesn't read a closing turn that has no words yet.
- **A change that waits for approval** is a card, without the sentence that a usual Voice reply says aloud for it: what comes after the closing words is silent. It can be decided while the tools still run. It refuses the next start, as any does, but nothing of a conversation or a recording that has begun: the card waits until that is over.
- **Left out without a word:** at the usage limit, with a change that waits, in a thread that is too long. What was said is saved. When Loore has promised a change, the person is told instead: the same refusal as that of a usual reply after Stop, from the final turn and from the recording. When it fails before a word, it stands in the thread as any reply that failed; when it fails after its words, they stay.
- **In the first reflection** Loore has no tools, so it runs only when something is unanswered. The last reply there keeps its own closing words, and is never `[nothing to add]`.
- **What it costs:** one more request with the whole context after every conversation. Its tools and its effort are not the conversation's, so it can't read the conversation's prompt cache: the context is paid in full once, and the rounds after its tools read it from the cache. That is as it was with the usual reply after Stop, but it now comes after every conversation in which Loore spoke.

**Stop never deletes a recording silently.** Live hears less than a recording holds: a voice less than 9 dB above the room is no voice to it, and words can be lost with the connection. So the page finalizes the recording, exactly as Stop does without live (it is written down whole and answered; one without a word is kept with its sound and a note, and that is said), when

1. live has not sent one turn, whatever was heard or not (a lone "um" included). The end after 3 minutes without a word counts as Stop then;
2. words are missing: the transcription has not told within 2 s what a sound was, however short, also when it was over Loore's voice (any sound since the turn that Loore's last answer was for; the recording holds nothing older), or the connection broke during a sound of 0.4 s or more, or a turn's words were to come from its recording;
3. there was a voice for 1.5 s or more in all since Loore's last answer, and no word of it came (`UNWRITTEN_MS`; one cough is shorter). Also when other words were heard since.

The phone apps do the same; the engine decides it (`answerStop`, `isUnheard`), and the conformance files hold the cases. When the page is left without Stop, `POST /end` says `unheard: true` in cases 1 and 3, and the recording is offered as unfinished.

What it can't tell cheaply, and what therefore stays silent: sound after an answer that the detector does not take for a voice, in a conversation in which it understood them before; and a word that is missing among others in the same piece of speech. When the recording was used after an answer and has no word either, it is kept as an entry with its sound and the note, however short it is, and the page says so.

After the final turn the call takes no other turn. The same request sent again gets the same answer.

**Stop with a bad connection.** If a final turn with words, or after a promise, gets no answer for 8 s, the page gives Stop to the recording: it is finalized, which has its own ways without a network. The server may have carried out the final turn all the same, or may still get it. One of the two counts, whichever the server came to first, decided under the account's lock (`live_call.take_rest`, `claim_recording`):

- The final turn was first: its entry and its reply are the recording's too. Nothing is transcribed a second time. The page's finalize gets 400 (or 404 when the row is gone already), and the status of the recording names the entry and the reply, or why there is none; the page follows that reply as usual. A chunk that is refused meanwhile is no sign that the recording was ended elsewhere. When both the answer and the last piece of sound (15 s at most) are lost for longer than the page waits, the entry has all its words, and its sound ends before that piece.
- The recording was first: it goes on with the entry that is there, or becomes one, and a turn that comes later is answered with 404 `call_over` and writes nothing.

**A change they ask for.** During the call the model has reading tools only. Asked for a change it says that it will prepare it when they press Stop, and begins that answer with the mark `[at stop]`, which is neither shown nor spoken. The page keeps the promise until Stop, and the closing turn prepares it. When Stop is the recording's, the server knows of the promise and keeps it, also if nothing was said since, if nothing is left of the recording, or if a later answer was not heard. (Not yet: a promise in an answer that nobody heard.)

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

The press on Record always starts the usual recording. The call listens to the same microphone. So where live can't go on, the recording does, with the state "Recording" and without an error: no sound access for live in this browser, no answer to the start within 20 s, no transcription secret, too many starts, the transcription gone for 20 s, the live time of the first reflection used up. The page says "Loore answers when you press Stop."; Loore finishes what it is saying first. Only when the start got no answer it says why instead: "The connection is slow. Loore answers after Stop." (Peter's words, 30 December 2026; `SLOW_START_TEXT`, the reason `slow`).

**A slow connection at the start.** On a full connection a packet can take 3 s, and the start several times that. So its answer may take 20 s from the press on (`START_WITHIN_MS`, an introduced number; it was 5 s until 30 December 2026). A request that got no answer at all is made once more, 1 s later (`START_AGAIN_MS`, introduced) and within the 20 s. A refusal ends the waiting at once. Until the answer the state is "Starting", and what is said is kept, in one piece with its pauses: nothing is cut, sent or called lost. With the answer all of it goes to the transcription and is answered as one entry. Stop meanwhile gives it to the recording, and an answer that comes after that, or after the 20 s, changes nothing.

- The engine hears of it as `offline {starting: true}` when the call opens, `offline` when the start is answered, `online` when the first connection is open.
- 20 s of sound are understood for about 5.5 s (3.7 times as fast as they were spoken). So the rules that take a missing word for a lost one, a dead connection or a noise count from the last word that came, for this sound and for what is said behind it; for all later sound they are as they were. The sound is about 1.3 MB; on a connection so full that no word comes for 2.5 s, the words of this entry come from its recording.
- The transcription's own 10 s for opening a connection begin with the answer.

What refuses a recording refuses this one too, with today's screens and the refusals read aloud: AI usage None, spending, a waiting approval, a thread that is too long.

**A slow connection in the conversation** (30 December 2026). The live sound needs 64 kB/s up while somebody speaks. On a line that gives less, or stalls, the sound arrives late, and so do its words. Until then the page took late words for lost ones, went on without them, and in 24 of 640 simulated conversations words were missing in the thread, stood in the wrong order or twice. Now:

- The page knows how far the sound is behind: the service confirms each segment when it has all of its sound (`input_audio_buffer.committed`). The wait for that counts, and what has not left the page (`bufferedAmount`). The second alone is not enough: measured in Chrome on a Mac, the browser and the system held about 3 s of sound on their side before it showed anything.
- While it is more than 0.5 s behind (`BEHIND_MS`, introduced; a good line needs less than 0.35 s), nothing counts as late, lost or a noise only because no word came, no sound is sent a second time, and Loore doesn't begin before the words of what was said are there. After 8 s (`OFFLINE_MS`) the recording is asked for the words, as without a connection. That holds also when a reply to the first half is there already: it is dropped, because Loore doesn't answer what it does not know in full.
- The state is "Reconnecting" when the sound is 5 s behind (`BEHIND_SAID_MS`), or when somebody has waited in silence for 6 s (`WAIT_SAID_MS`) and the line is why: their words are not there yet, or the server has not taken the turn. When it has, the model takes its time, which can be a minute when it looks something up, and the state is "Thinking" as before. Both numbers are introduced.
- The recording goes on alone (reason `slow`, the same line on the screen as after a start without an answer) when the sound is 30 s behind or the transcription gone for so long (`BEHIND_TOO_FAR_MS`), or when somebody has waited 30 s in all for the line since Loore last spoke (`WAIT_TOO_LONG_MS`; of each wait the part over 4 s, `WAIT_USUAL_MS`). All three are introduced. A turn on its way is not waited for: the recording has all of it. What Loore is saying is heard to its end first.
- An entry's own recording is sent as Opus in a WebM file (`webm.js`, 32 kbit/s, introduced), made by the browser's encoder (WebCodecs) from the sound that is there, in about 10 ms for a second of it: 14.5 kB instead of 142 kB for 3 s, measured. A browser without that encoder sends the WAV as before, at half the rate on a slow line; so does one whose encoder fails, or is not done after 5 s and a tenth of the sound's length (`ENCODED_WITHIN_MS`, introduced), and it is not asked again on that page. And it goes only when the live sound is not behind; when its words are wanted, because the live ones failed, it goes at once.
- The end after 3 minutes without a word counts words from the recording too, and a voice whose sound has not arrived yet. Without that a conversation whose words all came from the recording ended itself while somebody was speaking.
- A segment that isn't confirmed for 2.5 s (`DOUBT_MS`, introduced), or 6 s on a line that is known to be slow, may be on a dead connection. A second one is opened beside it and takes over only if the first gave no sign of life in between.
- Known and left as it is, in the code before this too, and also on a good line: a transcription that falls silent just between the last two words of a sentence loses the last one, and sound that is repeated from the middle of a sentence can have its first word heard differently, which then stands twice. Each was about one in some hundred simulated conversations with a failing service.

`simulation.slow.test.js` holds such a line in every test run, and prints a table for many.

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
  - `final: true`: Stop, sent at every Stop, with an empty `text` when nothing is unanswered. `after`: the `key` of a turn whose answer the page has not seen; the final turn goes on with that turn's entry. `promised: true`: Loore promised a change. One final turn a call: the same request again gets the same answer, anything else 404 `call_over`. The running recording is over with it in every case. When Stop has interrupted Loore and `text` is empty, send `/stop` first and wait up to 1 s for its answer, so that the closing turn knows how far Loore was heard. The answer is `{entry_id, reply_id, closing}`:
    - `closing: true, aloud`: the closing turn. Beside them, here and wherever else a reply is told to be one, `tools: false` when Loore has no tools in this thread (a first reflection); else the field is missing. The page is ready again at once and goes on under `reply_id`.
    - `closing: true, reply_id: null, code`: it was left out. Ready again, without an error.
    - `closing: false, reply_id: null`: nothing to do. Ready again.
    - `closing: false` with a `reply_id`: the usual Voice reply, with its speech.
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

Outside `/api/call`, for the closing turn:

- `POST /drafts/streaming/<session>/finalize` takes `gave_way: true`: live was over before Stop.
- The status of a finished recording, and the event `all_complete`, carry `closing: true` and `aloud` (and `tools: false`) beside `llm_node_id` and `user_node_id`. `closing: true` without `llm_node_id`: it was left out, or had nothing to say. A `warning` may stand beside it (a sound without a word was kept).
- `GET /nodes/<reply_id>/llm-status` carries `closing: true` and `aloud` (and `tools: false`). `content` is there as soon as it has words, also while `status` is `processing`; `completed` says that its tools are done too, and then `tool_calls_meta` holds what they did. `aloud` turns false when there are no words to speak. 404 or 410: it had nothing to say and is gone. Its speech comes over `GET /sse/nodes/<reply_id>/tts-stream`, as that of any Voice reply; `all_complete` comes with the end of its words, before `completed`.
- A request that names the node that is gone (`node_id`, `parent_id`, also of a recording) is understood for 14 days.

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

**A reply that is played is drawn by its own sound, too** (Peter, 30 December 2026: the pulse and the looping bars "feel inconsistent when the animation is real for live voice call"). On an account with the live conversation the same line, in Loore's colour, stands in the place of the pulse and the bars wherever the Voice page plays a reply: the closing words, the usual reply after Stop, one opened with `?resume=`. Without it the page is unchanged. `frontend/src/call/PlayedSound.js`, `playedWave.js`.

- The player's sound is not led through anything, because that can silence it (Safari, a locked phone, Bluetooth). Its files are looked at a second time (the highest and the lowest sample of each 20 ms, without gain), and the line is written by what the player says it plays at that moment. So it runs on to rest when nothing sounds: paused, waiting for Play or for the next piece. Moved, it goes on with the sound at the new place. 3 s after the last word (`RESTS_MS`) the page is as before.
- The sound comes first: a look never takes the connection, or a file, from the player. Only the piece that plays is looked at, once the player has it to its end (`isLoaded` of `whatPlays`), and nothing ahead. When the player needs the connection again while a look goes on (the next piece, a place it was moved to, a new reply), the look is broken off. Where the browser never says that the player has all of it, nothing is looked at.
  - Why nothing ahead (measured in Chrome on 30 December 2026, a minute of speech as the second piece): when the player gets to a file that the page is loading at that moment, Chrome keeps it waiting until the page has all of it. Between the two pieces it was silent for 1.6 s at 200 kB a second and for 12.9 s at 60, instead of 0.2 and 0.7. With this rule it is silent for as long as without the line.
  - The price: Chrome doesn't give a page what its player has loaded, so every piece is loaded twice, and the line begins later in a piece the longer it takes to load: 0.6 s into a piece of a minute at 2 MB a second, 10 s at 200 kB.
- A line that stands still while Loore speaks would be untrue, so it rests only for a short time while a piece sounds that isn't looked at yet: 0.7 s for a reply's first piece, 3 s for a later one (`RESTS_FIRST_MS`, `RESTS_LATER_MS`, introduced numbers). Then the pulse and the bars stand there until its points are known. While nothing sounds the line rests, however long. A piece whose file can't be looked at has the pulse and the bars.
- Only the points of a file are kept. A single file longer than 15 minutes is not looked at (`LONGEST_S`, an introduced number): it would take too much of a phone's memory.
- `CallLine` draws whatever has `clock`, `look` and `at`, as `wave.js` and `playedWave.js` have.

## How it is tested

- `engine.test.js` and the conformance files (`frontend/src/call/conformance/`): the rules, for the phone apps too. `RECORD_CALL=1` writes them again.
- `simulation.js` runs whole calls with invented speech, lost connections, slow servers and Stop at any moment, and checks that every word is in the thread once and answered once. Of 230 new calls on 29 December 2026 (seeds 12000 to 12229) one was wrong: a last word was missing, because the connection to the transcription broke before it was written; the call's recording has it. Of 200 calls with the page left in the middle (13000 to 13199) none.
- Walked through in Chrome with a fake microphone and mocked providers, at 1440 and 390 px. For Stop: its answer lost while the last piece of sound was being sent again; the final turn arriving after the recording was finalized; live giving way to the recording after an answered entry; no word heard, with and without an answer before it; the page left before a word was heard. Not tried: Safari, a real iPhone (lock, Bluetooth), real people. The wording of the "just listen" note has not been tried with a model yet.

## Not in the first version

Phone apps; a call with a locked phone; changing lists or settings during a call (they are prepared at Stop); choosing the voice.
