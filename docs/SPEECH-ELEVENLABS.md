# Speech by ElevenLabs (A.237)

A third speech engine beside the two of OpenAI, chosen by one setting for a whole server. Off by default: at the merge nothing changes for anybody. What the engines have in common, how production changes from one to another and back: [RUNBOOKS.md, "Speech engine"](RUNBOOKS.md#speech-engine-switching-to-the-realtime-api-848).

**Not to be switched on for people yet.** With this engine every text that is read aloud goes to a company that receives nothing today. Two things come first: people are told (the privacy page names who processes what, and says twice that speech is OpenAI's; the sentences in the both-providers question and under Background tasks on the web, iPhone and Android say it too), and the provider's terms for this use are settled in writing.

## What a person notices

Another voice, and in Voice a shorter wait for the first sentence. Everything that speaks changes together: replies in Voice, reading aloud (entries, profile, saved references), and the short announcement and refusal clips. Audio made before stays and plays as it is. One text is never read by two voices: a reading that stopped halfway is made again whole (`tts_chunk_digest` carries engine, model and voice). When speech fails, it fails as with the other engines: the text is there, the usual message says that the sound is not. No other engine takes over.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `TTS_ENGINE` | `speech` | `elevenlabs` switches it on, for the web server and the workers |
| `ELEVENLABS_API_KEY` | none | Required then. The key needs the permissions `text_to_speech` and `speech_history_write` |
| `TTS_ELEVENLABS_MODEL` | `eleven_v4_turbo` | or `eleven_v4`, `eleven_flash_v2_5` |
| `TTS_ELEVENLABS_VOICE` | Brian | The id of a voice of the account |
| `TTS_ELEVENLABS_NO_LOGGING` | on | Asks ElevenLabs with every request not to keep it |
| `TTS_ELEVENLABS_DELETE_HISTORY` | on | Deletes a job's items from the account's history when the job ends |
| `TTS_ELEVENLABS_USD_PER_1K_CHARS` | 0 | A plan's own price; 0 takes the published one (`ELEVENLABS_SPEECH_PRICING`) |

A wrong model, a voice that is no id, a missing key, a key with a space or a line break in it, or a negative price stops the app at boot (`validate_tts_settings`).

## How a part is made

`backend/utils/elevenlabs_speech.py` (`Speaker`), used by `ElevenLabsSpeechEngine` in `backend/tasks/tts.py`:

1. **The text made plain** (`plain_text`). The models read letters: Markdown's marks go, a heading and a list item get a full stop when they have none, a table's cells are set off by commas. An aside in brackets is set off by commas instead, because the v4 models take a short one, `[sighs]` or `(sighs)`, for a stage direction and don't say it. Every step takes time by the length of the text and no faster (a test holds 5,000 characters of each hostile kind).
2. **The request**, streamed, 24 kHz raw sound. The text, the model and the voice go with it: no name, no id, no address.
3. **Checks without a cost:** the length against what the text needs (wide, for scripts with a word in a sign or two), and no hole of 4 s or more. There is no paid check of the words: see "What was measured".
4. **The finish:** the loudness of the voice used until now (their voices are 1.5 to 3 dB quieter), peaks limited, 0.1 s of quiet before and 0.4 s after, the same kind of MP3 as from the other engines, so no player and no phone app sees a difference.
5. **Errors:** busy, or too many requests at once: wait and ask again, up to five times. A broken or slow answer: ask again, three times in all. No credits, a wrong key, an unknown voice: fail at once with their code in the log. Never the text.

Every request that was answered has its row in `api_cost_log` (`model_id` the model, price by characters), also a reading that was thrown away (`request_ref` `speech:rejected`). The admin's spending shows ElevenLabs as a provider of its own.

`open()` connects ahead, `stop` gives up the part being received (`SpeechGivenUp`): both for the live call.

## What stays at ElevenLabs

- ElevenLabs keeps what was made, text and sound, in the account's history until it is deleted there. Whether the request not to keep it is followed is documented for its Enterprise customers only.
- So the engine deletes its items when a job ends (`delete_history`): one that fails costs no other its turn, and is tried once more after a second. A job waits ten seconds at most.
- What is left then goes to `backend/tasks/speech_history.py`, which tries for about a day, and names what stays in an error. Ids only: no text and no person in the message or the log.
- The same task also gets the id of each item as soon as ElevenLabs names it, to delete it 15 minutes later (`note_item`): a worker that is stopped in the middle of a reading deletes nothing itself. Usually the item is gone by then, and that is fine.
- A request that broke off before ElevenLabs answered has no id. If something was kept of it, only a look into the account's history shows it.
- When the key lacks the permission, no item goes. That is an error once per process (Sentry), after that a line in the log per job and per item, with the ids.
- By its own pages, ElevenLabs can still have the content in debugging logs, and in backups for up to 30 days.
- Whether it trains on the texts is a switch in the account ("Improve the models for everyone"), not in the request. It counts for the future only.

## A decision made while a text is being read

Before each part the job looks whether the text may be sent (`_check_still_allowed`, and the same in `VoiceTTSStream`). An entry deleted or set to AI usage None, or an account set to None, stops the reading at the next part; it ends as a reading refused at the start does. Parts already made stay, as audio made before does.

This engine also looks right before it sends a part once more, after a wait or a broken answer (`Speaker.before_request`). The account's spending limit counts there too (A.238).

## What was measured (2026-12-23)

**Words.** 24 samples of 2026-12-18 (two voices, three models, English, Czech, Slovak) and five more with German, each transcribed and compared with its text:

- Brian says every word in English, German, Czech and Slovak. One fault: `eleven_flash_v2_5` does not read the Czech abbreviation "např." (twice).
- Bella: in Czech and Slovak whole words can't be understood, with all three models.
- None of the 29 left out a sentence, added one, or stopped early. (The Realtime engine left the text in 14 of 139 readings, and is checked for it.) A sample this small does not show a fault that happens once in a hundred parts.

**Time**, from a loaded laptop, connection open:

| Text | Model | First sound | Whole part |
|---|---|---|---|
| a sentence of 97 characters, three times | Turbo | 0.13, 0.26, 0.61 s | 0.7, 0.8, 1.9 s |
| | Flash | 0.14, 0.17, 0.23 s | 0.3, 0.4, 0.7 s |
| | v4 (twice) | 0.70, 0.78 s | 1.7, 1.8 s |
| three sentences, 146 characters (German) | Turbo | 0.4 s | 1.4 s |
| | Flash | 0.3 s | 0.5 s |
| | v4 | 1.0 s | 3.5 s |

The engine used until now needs about 1.3 s for the first part of a reply (the live call's measurement) and 2.5 s for 194 characters; the Realtime engine about 2 s more a part. Loore hands on a part when it is complete, so the last column counts. Opening the connection takes 0.2 to 0.5 s more, once per job. One entry with two chapters through the real app: 2.4 s from the start of the job to the finished file.

**Not perfect:** a line that is nothing but a short aside, "(sighs)", is still performed by v4 Turbo as a soft sound. Within a sentence it is read.

## Left out

- Playing a part before it is complete: the first sound could come 0.5 to 1 s earlier. The next step for the live call.
- A voice of the person's choice; an engine per account.
- Sending the neighbouring text with a part for a smoother join.
