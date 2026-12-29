# Speech by Microsoft's Azure Speech (A.238)

A third speech engine, Microsoft's Azure Speech, chosen by one setting for a whole server. Off by default: at the merge nothing changes for anybody. How production changes from one engine to another and back: [RUNBOOKS.md, "Speech engine"](RUNBOOKS.md#speech-engine-switching-to-the-realtime-api-848). Why it exists: OpenAI switches off the model that reads aloud today on 2027-01-06, and these voices are made only to read a text, not to answer it.

**It has spoken with the real service once, on 2026-12-29:** eleven sent texts from a laptop, all accepted at the first attempt ("What was measured"). It was written after Microsoft's documentation (read 2026-12-23) and after the requests of two listening tests. The tests use a small server on the same machine that behaves as those say. What nobody has tried yet is listed under "Before it is switched on".

**Not to be switched on for people before they are told.** With this engine every text that is read aloud goes to a company that receives nothing today. The privacy page names who processes what and says that speech is OpenAI's; the both-providers question and Background tasks (web, iPhone, Android) say it too.

## What a person notices

Another voice. Everything that speaks changes together: replies in Voice, reading aloud (entries, profile, saved references), and the short announcement and refusal clips. Audio made before stays and plays. When speech fails, it fails as with the other engines: the text is there, the usual message says that the sound is not. No other engine takes over.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `TTS_ENGINE` | `speech` | `azure` switches it on, for the web server and the workers |
| `AZURE_SPEECH_KEY` | none | Required then. A key of a Speech resource of the paid tier (S0): only its sound may be used commercially |
| `AZURE_SPEECH_REGION` | `germanywestcentral` | The region of that resource. The texts go there; the key works nowhere else |
| `TTS_AZURE_VOICE` | `de-DE-SeraphinaMultilingualNeural` | One voice for all languages. Seraphina, chosen by the owner on 2026-12-29 among all of Microsoft's and Google's voices. An HD voice is written with a colon: `en-US-Nova:DragonHDLatestNeural` |
| `TTS_AZURE_VOICES` | none | Another voice for single languages: `cs=cs-CZ-VlastaNeural, sk=sk-SK-ViktoriaNeural` |
| `TTS_AZURE_USD_PER_1M_CHARS` | 0 | A price of one's own for the standard voices; 0 takes the published one (`AZURE_SPEECH_PRICING`) |
| `TTS_AZURE_HD_USD_PER_1M_CHARS` | 0 | The same for the HD voices |

A name that is no voice, a voice that can't say the language it is set for, a region that is no name, a missing key or one with a space or a line break in it, or a negative price stops the app at boot (`validate_tts_settings`).

**Standard and HD voices.** Microsoft's HD voices (`...:DragonHDLatestNeural`, `...:DragonHDOmniLatestNeural`) say the same languages, are asked the same way and cost 22 instead of 15 dollars for a million characters. Microsoft says that they read a text a little differently each time. Refused are `HDV3`, still a preview, and `HDFlash`, which reads a few languages only.

## Language and voice

The multilingual voice garbled the beginning of a short Czech text when it had to find the language itself. So it is told, with `<lang xml:lang="cs-CZ">`. `backend/utils/text_language.py` finds the language on Loore's server; no request is made for it. The first of these that shows a language counts:

1. the part itself (a Czech reply with an English chapter is read as both), without what it quotes, when it has more than two sentences;
2. the whole reply, or what is written of it so far, without its quotations when they aren't all of it; then the part with its quotations;
3. the parts before it in the same job;
4. up to three entries before the reply in its thread, the nearest first (a reply that is only "Ano."). Not a session's instructions, not a deleted entry, not one whose AI usage is None. They are read for their language only and never sent;
5. none: the voice finds it itself, as in the listening test.

**A text in two languages** is in the one most of it is written in (`language_around_quotations`): the lengths of its sentences are counted, each in the language it is more in, so that nine Czech words with their letters don't outweigh 23 English ones. With less than one and a half times as much of the one (`CLEARLY_MORE`) the conversation's language decides, then the first sentence's.

**A short reply stays in its conversation's language.** "Ten sen se vrací." alone is Galician by its words. So a reply of one or two sentences (`SHORT_SENTENCES`), and a part of that length in a longer reply, is looked at like a sentence inside a text: it leaves the language of the steps 2 to 4 only when it can't just as well be in it (`language_in`). The same goes for a short entry before the reply; then the one before that is read too.

The body's own language (`<speak xml:lang>`) is the text's too, and English when none was found, as in the listening tests; not the voice's home, which is German for the default voice.

**One reply, one voice.** The multilingual and the HD voices say the same 90 locales, whatever their home (Microsoft's list of voices, 2026-12-29), so by default the voice never changes. Two old ones say 42 (`en-US-JennyMultilingualNeural`, `en-US-RyanMultilingualNeural`): no Slovak, Ukrainian, Romanian, Greek or Hebrew. With `TTS_AZURE_VOICES`, the reply's language chooses the voice once; a part gets another voice only when the chosen one can't say its language.

**No language rather than a wrong one.** A wrong language makes the whole text unintelligible, no answer goes on to the next step above. So the best language must be ahead of the next one, and a least share of the words must be its frequent words (`LEAST_SHARE`: 15 of 100 for English, French, Spanish, Portuguese, Catalan and Galician, 4 to 12 for others, none for languages with letters of their own).

**How well the language is found** (2026-12-23, 35,117 paragraphs of macOS's own translated texts in 41 languages and variants; formal texts, not diary entries). The lists and shares were chosen on the other half of the paragraphs; this half was looked at once in between, for words that Portuguese shares with Galician and Indonesian with Malay.

| Length of the text | Right | No answer | Wrong |
|---|---|---|---|
| 21 to 50 characters | 42.6 % | 57.2 % | 0.23 % |
| 50 to 100 | 87.2 % | 12.6 % | 0.26 % |
| 100 to 200 | 94.2 % | 5.5 % | 0.26 % |
| over 200 | 97.7 % | 2.2 % | 0.15 % |

Short messages of two programs, in more languages, are harder: of those with 100 to 200 characters 90.0 % right, 8.8 % without an answer, 1.2 % wrong.

**Short replies** (2026-12-29): texts of one, two and three short sentences (3 to 8 words each), from the material described under "A sentence in another language". Without an answer the steps 2 to 5 above count.

| Sentences | English | Czech | Slovak | German | Spanish |
|---|---|---|---|---|---|
| One: right / wrong | 63.0 / 0.03 % | 59.4 / 0.04 % | 52.1 / 0.05 % | 77.4 / 0.07 % | 47.7 / 0.09 % |
| Two | 91.5 / 0.01 % | 89.2 / 0.02 % | 80.8 / 0.03 % | 97.5 / 0.04 % | 81.1 / 0.11 % |
| Three | 97.7 / 0.04 % | 97.2 / 0.00 % | 91.9 / 0.00 % | 99.8 / 0.00 % | 93.6 / 0.03 % |

Known gaps:

- Often no answer: Danish and Norwegian, Indonesian and Malay, Galician; Portuguese somewhat more often than other large languages.
- Malay is told as Indonesian in about one of ten program messages, Galician now and then as Portuguese.
- No answer in most cases, because they aren't listed: Albanian, Basque, Belarusian, Icelandic, Swahili, Uzbek, Azerbaijani, Marathi.
- **Still told as a wrong language:** one that isn't listed and is close to one that is. Asturian and Aragonese as Spanish, Occitan as Catalan, Frisian as Dutch, Corsican as Italian, Assamese as Bengali, Kashmiri as Urdu, Yiddish as Hebrew. Of the longer messages in languages without a list 45 of 100 get a wrong answer, nearly all in these.

### A sentence in another language

A Czech sentence read as English can't be understood, an English one read as Czech hardly (heard on 2026-12-29). So each sentence and each quotation of a part is looked at by itself (`text_language.passages`). Where the language changes, the text gets another `<lang>`, in the same `<voice>` and the same request; the voice reads on and changes only the pronunciation:

```xml
<voice name='de-DE-SeraphinaMultilingualNeural'><s><lang xml:lang='en-US'>You wrote:</lang></s><s><lang xml:lang='cs-CZ'>“Někde u starého mostu mě přešel strach z odchodu.”</lang></s><s><lang xml:lang='en-US'>What made you sure?</lang></s></voice>
```

**One sentence, one language.** Microsoft reads all of one sentence in one language, whatever its `<lang>` elements say. With `<lang>` alone, "You wrote:" before the Czech quotation was read in Czech too (heard on 2026-12-29, and measured on the sound). So where a text has two languages, every sentence is an `<s>` of its own, and so are what introduces a quotation and the quotation with its marks. Read that way both texts were right, English with a Czech quotation and Czech with an English one.

- Another language only when the sentence can't just as well be in the text's (`_stands_out`): at least two of its words speak for the other one, frequent words the text's language doesn't have or letters it doesn't write with, and four times as many as for the text's. A word with a capital letter inside a sentence may be a name ("Vision Pro") and doesn't count. An undecided sentence is read in the language of the text around it: also one between two sentences in the other language, or in a line that is all in it, when nothing in it speaks for the text's language.
- What is quoted, by any pair of quotation marks, is looked at apart from its sentence, also in the middle of one; what stands before and behind it is then read as a sentence too.
- Foreign words in a sentence that aren't quoted stay in the sentence's language. People say "fresh start" in Czech, and not as in English (Peter, 2026-12-29).
- A full stop after a number, an initial or a title, or before a small letter ends no sentence: "Sejdeme se 3. ledna", "12. 5. 2026", "am 3. Mai" (`_goes_on`). A year before a capital letter does.
- Where the requests name each sentence, two stay together when their border isn't sure: after a number, an initial or a title, before a small letter (`text_language.sentences`). A border at a wrong place would be heard.
- A sentence in a relative of the text's language needs two points more than the text's own (`AHEAD_OF_RELATIVE`, `_RELATIVES`: Czech and Slovak, Malay and Indonesian, Danish, Norwegian and Swedish, and others). In a text in a third language it may be told as its relative's, when it could be both: a Slovak sentence in an English text as Czech. In a Japanese text nothing is taken for Chinese.
- "Loore" is written for the language it stands in.
- A text in one language is sent exactly as before: one `<lang>`, or none when no language is found.
- In a text with two languages each sentence adds 37 characters to what is billed (0.0006 dollars with a standard voice). The time a reading may take and the size of a request go by the words alone.
- A voice that says one language gets no marks; a language the voice can't say isn't named.

**How well it is found** (2026-12-29). The first rules were measured with 240 sentences invented for it, and those showed no mistake. A review then found "Take a deep breath." read as Czech in an English text. The rules above came of it, and were measured on 540,000 short sentences (3 to 8 words) of the translated texts of macOS and other programs on one Mac. One half was used to change the rules and the word lists, the other was looked at once, at the end:

| Read in another language by mistake, of 1,000 sentences in a text of their own language | Before (first half) | Now (unseen half) |
|---|---|---|
| English | 1.2 | 0.0 (0 of 13,725) |
| Czech | 3.2 | 0.4 (6 of 16,505) |
| Slovak | 3.2 | 0.3 (5 of 17,210) |
| German | 1.7 | 0.1 (2 of 13,740) |
| Spanish | 1.9 | 0.4 (4 of 9,365) |
| The highest of 13 others | 9.1 (Croatian) | 0.4 (Portuguese) |

Most that are left are English sentences nobody had translated. The two columns aren't quite the same count: before the second, filling texts and most untranslated English were taken out. Of 9,724 English sentences of this repository's documents 3 were taken for another language, one of them rightly.

| A quotation in another language, recognised | in English | in Czech | in Slovak | in German | in Spanish |
|---|---|---|---|---|---|
| English | | 53 % | 53 % | 57 % | 59 % |
| Czech | 69 % | | 35 % | 70 % | 64 % |
| Slovak | 52 % | 16 % | | 53 % | 51 % |
| German | 75 % | 76 % | 75 % | | 74 % |
| Spanish | 70 % | 62 % | 64 % | 70 % | |

60 % over all (60,000 quotations). Another 3 % were read as the relative's: every fifth Slovak one, as Czech. The others are read in the language of the text around them, above all a Slovak one in a Czech text and the reverse. It is the harder material: names of programs and orders without a frequent word. Of the invented sentences 76 % were recognised and 4 % told as the relative's.

Heard were two such texts, Czech and English, read by Seraphina. Not heard: the HD voices with more than one `<lang>`, other languages, a quotation in the middle of a sentence, and the pause between paragraphs in such a text.

Not found: a title of one or two words, and other short passages without a frequent word. A mark in the text says it (next section).

### Marked in the text itself (A.260)

Whoever writes a text knows which language its words are in, also those of a short quotation or a single word, where the server's look at each sentence finds nothing. So while `TTS_ENGINE=azure` is set, the last note of every reply's prompt asks the model to write `<lang cs>Někde u starého mostu</lang>` (`language_marks.NOTE`), also with an edited prompt, in Voice, in Text mode and in any other thread. It is asked to leave the marks out for names and for foreign words of everyday speech: people say "fresh start" in Czech, and not as in English. A person can write the same marks in their own entries (Peter, 2026-12-29).

**The marks stay in the stored text, and nobody is shown one.** `Node.get_content()` leaves them out, so the thread, the log, previews, public pages, search, embeddings, quotes, shares, titles, profiles and the clients' stream have the text without them. `Node.get_raw_content()` has them, for four places:

- **the edit window**: `raw_content` in the opened entry's answer (`GET /nodes/<id>`), only for who may edit it, null without marks. Web, iPhone and Android open their form on it;
- **the model that reads the thread**: entries and replies as they are stored, so the same bytes on every turn (the prompt cache);
- **the voice**, when it is Microsoft's. Another engine gets the text without marks;
- **the person's own download**, in their entries and replies. The exports that go to a model have none.

**What counts:** a complete pair with the code of a language (`<lang cs>…</lang>`, `<lang pt-BR>…</lang>`), also one inside another. Everything else is ordinary text and is shown, and so is everything in code: a fenced block, or backticks on one line. The profile, artifacts and saved references are shown as they are.

**What a model writes** goes through a filter first, whatever the voice (`MarkReader` in `ReplyStream`, `of_answer` for the finished answer). A mark that the stream cuts in two is held back until it is whole. Right marks are stored in the one form above, `<lang="cs">` too. Unlike a person's, the others go (never closed, without a language) and their words stay. One whose own ">" was forgotten counts as if it were there: `<lang cs Někde…</lang>`. That is certain at the first sign a mark doesn't have, after 60 signs, or when a word stands behind the language. What a model gives its tools, and Glean's answers, get none at all.

**An edit keeps them.** A form that was opened on `raw_content` names it as its `base_content` and is saved as it is. A change to the shown text (a ticked box, an app from before this) keeps the marks of everything before and after the change (`carried`).

**A model's edit of an artifact** (`update_artifact`'s `edits`: intentions, memory, a person's own pages) is looked for in the text without marks, because a model copies a passage with its marks or without. The change is made in the stored text (`language_marks.replaced`). A passage that is changed as a whole loses its marks. A change inside a passage stays inside it. Where a change begins or ends in a passage, the rest of the passage keeps closed marks of its own and the new words are outside. All other marks stay as they are written, unless the change turns a passage into code: then the text loses all its marks. What the new text repeats at the beginning and the end of the old one is not a change. When a model sends the whole new text instead (`updated_content`), it has no marks. The to-do list's merge compares the text with its marks, which its model reads and gives back.

**To the voice** the marks go through the steps of reading aloud, which cut the text and take out its formatting: each word of a marked passage carries its language in signs that no text has (Unicode noncharacters; a request leaves out any that were forgotten). `azure_speech._heeded` decides what the voice is told: every mark, also around one word, each read as a sentence of its own (Peter, 2026-12-29). A mark wins over what the server finds. In a language that the voice can't say, it is as if there were none.

**What counts characters** counts them in the shown text: the 100,000 an entry may have and where a longer one is split (a mark across the cut is closed and opened again), previews, the marked words of a search, the number of a `:::share` block, the length at which a first reflection's reply is ended, and the place where a live answer was interrupted (`Node.heard_chars`; `language_marks.raw_place` finds it in the stored text, never inside a mark). Quotes name an entry, not a place in it. `Node.token_count` includes the marks, because the model reads them. Before the free period starts, the length of an entry does too, and a prompt's placeholders are looked for in the text with marks and without.

**How long it can get.** With its marks an entry has at most 200,000 characters (`node_split.MARKED_CHAR_CAP`). An edit above that is refused before anything reads its marks; a new entry is split into shorter parts, and marks around nothing go.

INTRODUCED HEURISTICS:

- In a model's answer a mark is anything like `<lang ...>` or `</lang>` with up to 60 signs in it, on one line, outside code. One that is never finished stays visible in the middle of a reply; at its end it goes, and the words after it stay.
- With 200,000 characters there is room for a mark around every third word of the longest entry. In a text over 1,000,000 characters (`MOST_CHARS`), a paste that is about to be split, no mark is read; in its parts they count again, but for one that goes across a cut. The check that a public entry quotes only public ones therefore looks at every text without anything that is written like a mark (`without_any`).
- Marks more than 20 deep in each other (`DEEPEST`) are dropped. A line with more than 200 spaces or backticks before its first word begins no block of code.
- While a reply is read as it is written, a mark that isn't closed yet counts up to the next empty line. If the model forgets to close one, the rest of the reply isn't read in that language.
- Headings, code and the addresses of links carry no marks to the voice.
- `carried` takes a changed text for one change, from its first different sign to its last. Marks between two changes made at once are lost.

Not asked for: Glean's replies, whose text the server puts together from a list, and the first message of an invitation's conversation. There the server's look at each sentence stays.

**Live conversation** (`feat/one-voice`) needs five things of its own when both are together:

1. `TTSChunk.spoken_text`, which the page shows, must be `language_marks.untagged(chunk.text)`.
2. Its listener must pass the model's text on through `ReplyStream`, so that the marks are out before the page, the count of what was heard and the search for "[listening]" see it.
3. A reply that was stopped is stored again, shorter (`live_call`): counted in the shown text, stored as `language_marks.carried(node.get_raw_content(), shorter)`.
4. The instruction belongs into the notes of its replies too, also after the last tool round.
5. `Node.heard_chars` counts the shown text, but the model's history has the marks now, and the two branches merge there without a conflict: `with_heard_line` must cut at `raw_place(content, cut_place(visible(content), heard))`, `moved_place` compare the shown texts, and the download cut an interrupted answer in its shown text.

**How the models mark** (2026-12-29): Opus 5.6 and Haiku 5.5 played 16 invented voice conversations with the whole system prompt and this note, as agents, not through Loore. Nobody told them what was looked at. In ten a quotation, a title or a sentence in another language was to be expected, in six none: everyday loanwords in Czech and English, names and places, one language throughout.

| | Opus | Haiku |
|---|---|---|
| Marked, and rightly | 22 | 18 |
| Should be marked and isn't | 0 | 1 ("going forward", quoted in a Czech sentence) |
| Marked without need | 0 | 1 (a whole Czech reply as Czech; it is read the same) |
| Loanwords or names marked | 0 | 0 |
| Broken marks, or talk about them | 0 | 0 |

Too few to give a rate. Not tried: long conversations, other models, the real service with these replies.

## Each person's voice (A.259)

People choose the voice they hear on the web's Account page; `TTS_AZURE_VOICE` is the default. Nothing of it is there while another engine speaks.

**The list** is `backend/utils/speech_voices.json`: 115 of Microsoft's released voices, 55 standard and 60 HD, each with the id the account stores, Microsoft's name, the name shown, woman or man, home and kind. All say every language the text finder knows. Not on it: voices of one language, previews, and the two old ones that say 42 (Jenny and Ryan; Jenny's HD voice is there). Microsoft doesn't say whether Fable is a woman or a man (`sex` is null). Each name shown stands once, so that nobody mixes up two voices on the page, in the Account row or on the phones: an HD voice has "HD" after its name, and the second HD voice of Ava, Andrew, Brian, Emma and Phoebe is "Ava HD 2" and so on. A voice Microsoft takes away is removed from the file: whoever chose it hears the default, and the page says so.

**The setting** is `User.speech_voice`, an id or NULL. NULL is the default, also after the default changes. `PUT /api/dashboard/user {"speech_voice": id or null}` takes ids of the list only.

**Whose voice:** that of the person who has something read, also when the text is someone else's. It is asked once: when a job starts, when a Voice turn starts, for a clip. So a reading under way is finished in its voice, and the next one has the new voice. What was read before keeps its sound. A reading that failed and is asked for again after a change is made anew from its first part, so that one audio has one voice. A chosen voice reads all languages; `TTS_AZURE_VOICES` belongs to the default only.

**When Microsoft refuses a chosen voice** (HTTP 400, 403 or 404 to the first text of a job), the default reads that text instead, and the rest of the job. An audio can have two voices in one rare case: a reading failed after its first parts, and when it is asked for again Microsoft refuses the voice; the parts already made stay. If the default is refused too, the text was the reason and the job fails as before. Each such job costs one refused request, and Sentry gets the voice's name: then it is time to take it off the list.

**Clips** (the approval announcement, a refused turn) are kept for each voice, made when somebody with that voice first needs one. Where none may or can be made, the default's clip is played if there is one.

**Samples:** each voice reads the same three sentences once, through this engine, so all are equally loud. `flask voice-samples` says what is missing and what it costs, `flask voice-samples --make` makes it (0.42 dollars for all by its count of the text; about 0.48 are billed with the marks around it). The files are in `<AUDIO_STORAGE_PATH>/shared/voice-samples`; listening asks nobody for speech. Without samples there is no choice.

`GET /api/voices` answers `{"current", "default", "text", "voices": [{"id", "name", "sex", "home", "kind", "sample", "volume", "seconds"}]}`, or 404 while there is no choice (another engine, no samples, a default that isn't on the list). `current` can be an id that isn't among the voices: it was taken off the list.

An HD voice costs 22 instead of 15 dollars for a million characters, so with one a person reaches their spending limit sooner. The page doesn't say so.

## The name

"Loore" is said differently by each voice. It is sent as the word "lore" would be written: "Lore" in English and by default, "Lór" in Czech and Slovak, "Lohr" in German, "ロア" in Japanese (`say_name`). **Nobody has heard these yet.**

SSML has two notations for the same thing, not used here:

- `<phoneme alphabet="ipa" ph="lɔɹ">Loore</phoneme>` for the English voice, `ph="loːr"` for the Czech and the Slovak. These sounds are in Microsoft's tables for en-US, cs-CZ and sk-SK. But a sound the voice's table doesn't have ends the whole request with HTTP 400, and it is documented nowhere whether the voice's table or the `<lang>` element's counts. Japanese takes no IPA.
- `<sub alias="Lore">Loore</sub>` does what the respelling does, and its marks are billed.

## How a part is made

`backend/utils/azure_speech.py` (`Speaker`), used by `AzureSpeechEngine` in `backend/tasks/tts.py`. What is not Azure's own stands apart, for any voice that only reads: `backend/utils/speech_parts.py` (`plain_text`, the finish, the MP3 writer, the bounds) and in `tts.py` the base class `_StreamedSpeechEngine`.

1. **The text made plain** (`plain_text`): Markdown's marks go, headings and list items end in a pause.
2. **SSML** (`ssml`). The person's text is only ever text: `&`, `<` and `>` are escaped; characters XML can't hold, control characters and halves of characters are left out. The tests send tags, the end of the body, entities, comments and control characters, and read the result with an XML parser.
3. **The request**, streamed, 24 kHz raw sound (`raw-24khz-16bit-mono-pcm`), over one connection for a job. It carries the text, its language and the voice: no name, no id, no address of a person.
4. **Checks without a cost:** silence, a length far from what the text needs (0.4 to 3 times, plus 10 s; counted by script), a hole of 4 s or more.
5. **The finish:** loudness, peaks, quiet before and after, the same kind of MP3 as the other engines, worked on in pieces of ten seconds (`PIECE_SECS`): a part of 266 s takes 39 MB of memory, as a whole it took up to 310. Tried on the files of 117 voices: as they come they differ by 12 dB, afterwards by less than 1.
6. **Errors:**

| Answer | What happens |
|---|---|
| 429, 503 | Waits 0.5, 1, 2, 4, 8 s, then fails after one more try |
| 408, other 5xx, no connection, a broken or slow answer, a failed check | Asked for once more, then fails |
| 400, 401, 403, 404, 415 | Fails at once |

The log and the error carry the status and lengths, never the text, the key or the answer's words. For a live call there are `open()` (a request without a text, which opens the connection) and `stop`; nothing uses them yet.

**Ten minutes.** Azure ends the sound of a request after ten minutes and doesn't say so. Loore's parts (up to 4,096 characters) take up to six minutes in an alphabet, but about 16 in Chinese. A part expected to take more than 400 s is sent in pieces that end at a sentence; sound of ten minutes is refused.

## A decision made while a text is being read

Right before every request, also before one that is sent again after a wait: the entry or the account set to AI usage None, and a deletion. Either ends the reading as one refused at its start. Parts already made stay.

**The spending limit counts when a job starts, as with the other engines.** A reading that has begun is finished, however many parts it has, and each part has its cost row: a voice that stops in the middle of a sentence would sound broken.

## Costs

15 dollars for a million characters by a standard voice (Microsoft's price list, 2026-12-23), about 0.014 dollars for a minute of English; 22 by an HD voice, about 0.02 a minute. The model used until now costs about 0.015. Microsoft counts every sign inside `<voice>`, the marks there included, and a Chinese character twice, also in Japanese and Korean. Every request answered with 200 has its row in `api_cost_log` at the price of the voice that read it (`model_id` `azure-neural` or `azure-neural-hd`), a thrown-away one with `request_ref` `speech:rejected`. The admin's spending shows Azure as a provider of its own (`azure_usd`).

## What Microsoft keeps

By its page of 2026-12-16 neither text nor sound of this interface is stored or logged ([data, privacy and security for text to speech](https://learn.microsoft.com/en-us/azure/ai-foundry/responsible-ai/speech-service/text-to-speech/data-privacy-security)), and the data is processed in the resource's region. So there is nothing to delete after a job. Not settled by the pages: a plain sentence that the texts aren't used for training, and how long technical records without text are kept.

## What was measured

**This engine with the real service** (2026-12-29, a laptop, the default voice, invented texts, 0.05 dollars): seven short texts in English, Czech, Slovak and German, three of them in two languages, and one entry of 1,673 characters through the ordinary task (4 parts, 104 s of sound, done in 17 s).

- Every request was accepted at the first attempt, no reading was thrown away.
- First sound after 0.31 to 0.85 s; whole parts at 2 to 7 times the speed they play. The raw sound comes as fast as the MP3 did.
- -20.4 to -21.3 dBFS after the finish.
- The connection opened ahead took 0.12 s.
- An unknown voice is answered with 400, a wrong key with 401. Neither is paid.
- The answers carry no id of the request, and the documentation names no header for one, so the log has none.

**The listening tests before it** (not this engine; MP3, from a laptop, one reading each):

- 2026-12-14, Ava, no `<lang>`: first sound after 0.55 to 0.86 s; a whole part of 190 to 903 characters at 100 to 170 characters a second; 0.057 s of sound for a character in English, 0.074 in Czech.
- 2026-12-29, 117 voices, 194 characters of English: first sound after 0.2 to 1.8 s (Seraphina 0.5; the HD voices 0.2 to 0.5), the whole at about 100 characters a second in the middle (Seraphina 112). 0.044 to 0.071 s of sound for a character; Seraphina 0.058, in Czech 0.078.
- The same day a Czech text with `<lang xml:lang="cs-CZ">` by nine voices, four of them HD: all answered with whole readings.

## Before it is switched on

On staging: one long entry, one Voice conversation and one saved reference.

Not tried in any way: an HD voice with raw sound; the voices of one language with this engine; the expected length for Chinese, Japanese, Korean, Arabic and the Indian scripts (taken from other voices); two workers at the same time.

## Left out

- Playing a part before it is complete.
- An engine per account.
- Speed, mood and pauses by SSML.
