// The rules of a live call (docs/LIVE-CALL.md) as a state machine. Events
// go in, commands come out; nothing here knows a browser, so every rule has
// a test (engine.test.js). session.js feeds the events and carries out the
// commands.
//
// The usual recording of the Voice page runs along with every call
// (docs/LIVE-CALL.md). A call ends in one of three ways: with an answer to
// Stop, silently, or the recording goes on without it.
//
// Words used here:
//   segment  a stretch of the person's sound between two pauses, numbered
//            from 1. The transcription answers with the segment's words.
//   entry    what the person says until Loore's voice begins: one or more
//            segments, one entry in the thread.
//   reply    Loore's answer to the entry as it was at the last pause.
//   begun    Loore's voice has started on the reply. Until then the person
//            can go on with the same entry, and the reply is dropped.
//
// Events (handle(event) returns the commands):
//   sound {since, sure}                 the person's voice began *since* ms ago.
//                                       Over Loore's voice it may not be sure
//                                       that it is one (a key, a whisper): then
//                                       only its words count. Comes once more
//                                       when it becomes sure
//   silence {since}                     it ended
//   words {segment, text, final, lost}  the segment's words so far; lost:
//                                       the transcription gave up on it
//   offline {starting}, online          the transcription connection. starting:
//                                       the server has not answered the start
//                                       yet; offline without it once it has
//   microphone {ok, blocked}            the microphone was lost / is back;
//                                       blocked: the browser refuses it, and
//                                       this is what the person can do
//   mute, unmute
//   answered {key, entryId, replyId, text, then}  the server made the entry;
//                                       text: its words, when they were taken
//                                       from the recording (missing: true);
//                                       then: after this answer live is over:
//                                       "record" or "close" (the call).
//                                       To Stop: closing, aloud: the reply is
//                                       Loore's closing turn; replyId null:
//                                       there is none (code: why it was left
//                                       out), and all is done
//   trouble {key}                       a try to send the turn failed; it is
//                                       tried again
//   taken {key}                         the server has the entry; its words
//                                       are still to come from the recording
//   refused {key, message, code, ends, entryId}  there is no reply; entryId:
//                                       what was said is in the thread
//   text, part, listening, done {speech}, failed (with replyId): the reply's
//                                       stream; speech false: not all of it
//                                       could be read aloud. text and done,
//                                       atStop: Loore says that it prepares a
//                                       change at Stop. listening, untilStop:
//                                       they asked it to only listen
//   sounding {replyId}                  its first sound left the player
//   heard {replyId, index}              that part was played to its end
//   stop                                the person presses Stop: "answer now".
//                                       An answer that has only just begun is
//                                       said to its end (STOP_HEARD_MS)
//   plain {why, atOnce}                 live cannot go on: the recording does,
//                                       when Loore has said what it is saying
//   leave                               the page closes
//   tick {dip, behind}                  time passed (about ten a second); behind:
//                                       ms the sound is behind on its way; dip:
//                                       for how long the voice has been quiet
//                                       though it doesn't count as ended yet
//
// Commands:
//   again {segment, segments, seconds}  before this segment's own sound: once
//                                       more the sound of these, or the last
//                                       *seconds* of it, so that the words
//                                       are understood as a whole
//   commit {segment}                    no more sound for this segment
//   turn {key, text, parentId, replaces, silent, segments, missing, pausedAt}
//        and at Stop {final, promised, after}: the server decides what it
//                                       brings, see "over"; text is empty when
//                                       nothing is unanswered. after: the turn
//                                       that is still on its way, whose entry
//                                       this one goes on with
//   follow {replyId}, unfollow {replyId}
//   load {replyId, index, url, seconds}, begin {replyId}
//   quieter, hold, louder, silence      Loore's voice; held it waits where it
//                                       is, and louder lets it go on
//   stop {replyId, heard, ended}        tell the server; heard in characters;
//                                       ended: not the person's voice stopped it
//                                       (Stop, the page left, live gave way)
//   deaf                                Stop, as Loore began to speak: nothing
//                                       more is heard, the microphone goes off,
//                                       and the answer goes on
//   recording {entryId, segments}       the entry is complete
//   passed {entryId, parentId, clean}   and answered: what is recorded now
//                                       belongs to the next one, under
//                                       parentId. All since the last turn, or
//                                       (clean) from now on
//   lessSensitive                       Loore's own voice, or a noise, was taken
//                                       for the person's while Loore spoke
//   asSensitive                         and that is long ago
//   finish {reason, message, code, text, parentId, missing}
//                                       the call ends without an answer; text:
//                                       what the thread doesn't have. reason:
//                                       stopped, quiet, refused, close, leave
//   over {reason: 'answered', replyId, entryId}    the usual reply to Stop
//        {reason: 'answered', closing: true, aloud, why, replyId, entryId}
//                                       the conversation is over, and Loore
//                                       makes its closing turn: the page is
//                                       ready again at once. why: stopped or
//                                       quiet (nobody spoke for three minutes)
//        {reason: 'stopped' or 'quiet', entryId, code}  it is over, and there
//                                       is nothing more
//        {reason: 'refused', message, code, entryId}  or why there is no reply
//        {reason: 'recording', why, parentId, gaveWay}  the recording goes on,
//                                       under parentId. why: finalize (Stop: its
//                                       words are needed), until-stop, limit,
//                                       or what "plain" said. gaveWay: live was
//                                       over before Stop, and the page says that
//                                       Loore answers after it; the finalize
//                                       tells the server

import {
  asSaid, charactersHeard, endsSentence, hasWords, heardAgain, isEcho, letsLooreGoOn, onlyHesitation,
  placesOf, sentenceAt, withoutEcho, wordsOf,
} from './words';

export const RULES = {
  // The start (server.js). INTRODUCED HEURISTICS: so long an answer to it is
  // waited for, from the press on; and so long after a request that got no
  // answer it is asked for once more. On a full connection a packet can take
  // 3 s, and a request several.
  START_WITHIN_MS: 20000,
  START_AGAIN_MS: 1000,
  // From the specification.
  PAUSE_MS: 600,
  LONG_PAUSE_MS: 2500,
  MAX_DROPPED: 3,
  SILENT_MS: 8000,
  NOBODY_SPOKE_MS: 3 * 60 * 1000,
  // INTRODUCED HEURISTICS, none measured with people yet.
  // The pause when the words end a sentence.
  SENTENCE_PAUSE_MS: 350,
  // The last word of a segment, and its full stop, never come before its
  // commit but 0.25 to 0.35 s after it (measured with the real model), so it
  // is committed before the pause is long enough to answer.
  COMMIT_MS: 300,
  // That they were the last ones is said another 0.4 s later. It is not
  // waited for when a word came after the commit and then none for this
  // long; less when the sentence is closed. Should there be more after all,
  // the reply is dropped, as when the person goes on.
  LAST_WORD_MS: 500,
  SENTENCE_END_MS: 100,
  // A sentence with a breath in it is heard in pieces, and wrongly. When the
  // person goes on, the sound of the sentence so far is sent again before
  // the new one: from the last sentence end that was heard as a whole, but
  // at most this much. More makes the words late when little is said after it
  // (measured, the last word after 0.6 s and after 1 s of new speech): 0.6 and
  // 0.2 s later with 4 s, 0.8 and 0.6 s with 5 s, 1.3 s with 8 s. After 3 s
  // of new speech it makes no difference.
  AGAIN_MS: 4000,
  // What is sent before and after the voice itself (session.js, the gate).
  AROUND_MS: 700,
  // After this many sounds in a row without a new word nothing is sent
  // again: somebody types, or a door bangs.
  AGAIN_FOR_NOTHING: 3,
  // The page says "Thinking" when a sentence was closed and nothing followed
  // for this long: more than most people pause between two sentences.
  TURN_OVER_MS: 1000,
  // How long the last words may take before what is known is sent.
  LAST_WORDS_MS: 2500,
  // The same without a connection, before the recording is used instead.
  OFFLINE_MS: 8000,
  // A sound that turns out to hold no word: this long after it Loore is
  // loud again, or begins.
  NO_WORD_MS: 1500,
  // Sound that goes on this long without a word is a noise.
  NOISE_MS: 3000,
  // After "um" the person usually goes on: Loore's voice waits this long.
  HESITATION_MS: 2000,
  // Speech that starts this soon after Loore's voice is no answer to it:
  // both started at the same moment, and the person goes on.
  SAME_MOMENT_MS: 400,
  // "Yes" said when no more than this was left of what Loore says is an
  // answer. (It may have waited for the word, so the clock doesn't tell.)
  ANSWER_MS: 1500,
  // Until then the entry can still be gone on with (see SAME_MOMENT_MS).
  KEEP_MS: 2500,
  // Without a transcription no word can stop Loore; speech this long does.
  UNHEARD_SPEECH_MS: 1200,
  // Words come 0.9 to 1.4 s after a voice begins. When the voice has gone on
  // this long Loore holds its own until it knows more: "mhm, sure" lets it
  // go on where it was, a cough or music (NOISE_MS) too, any other word stops
  // it.
  HOLD_MS: 700,
  // Not when that was wrong the last so many times: no speech, but a noise or
  // Loore's own voice.
  WRONG_STOPS: 3,
  // And not before Loore has spoken this long without the microphone taking
  // anything for a voice: then its own does not come back from there.
  NO_ECHO_MS: 2000,
  // Stop means "answer now". Pressed when less than this of an answer was
  // heard, the person did not mean that answer but was still waiting for it:
  // it is said to its end, and no other is made. From here on, or pressed
  // once more after this long, it means silence.
  STOP_HEARD_MS: 1000,
  // Stop waits this long for the last words.
  ENDING_MS: 2000,
  // A final turn that does not get through for this long: Stop is that of
  // the recording, which has its own ways without a network.
  STOP_TROUBLE_MS: 8000,
  // Without the transcription for this long the recording goes on alone.
  PLAIN_AFTER_MS: 20000,
  // Sounds without a word while Loore speaks: from this many on they are
  // taken for its own voice from the loudspeaker (or a loud room), and the
  // person has to be louder. A cough is one; without this Loore's voice
  // would go quieter and louder all the time.
  WORDLESS: 2,
  // Without one for this long it need not be any more.
  SENSITIVE_AGAIN_MS: 60000,
  // Shorter sounds are not taken for speech when nothing can tell.
  UNHEARD_SOUND_MS: 400,
  // As much sound of a voice without a word since the last answer is not a
  // cough: live could not write it down, and the recording has it.
  UNWRITTEN_MS: 1500,
  // An echo is over when Loore's sound is. A sound that begins this long after
  // it, or lasts this much longer, is the person, also when they answer in
  // Loore's own words ("relief or guilt?" - "Guilt.").
  ECHO_BEGINS_MS: 100,
  ECHO_LASTS_MS: 400,
  // The sound is this far behind on a slow line, more than it ever is on a good
  // one: then nothing is late, lost or a noise only because no word came.
  BEHIND_MS: 500,
  // The page says "Reconnecting" when the sound is this far behind, or when
  // somebody has waited in silence for so long and the line is why.
  BEHIND_SAID_MS: 5000,
  WAIT_SAID_MS: 6000,
  // And the recording goes on alone when it is this far behind, or when they
  // have waited so long in all, since Loore last spoke: of each pause the part
  // that is longer than one before an answer usually is.
  BEHIND_TOO_FAR_MS: 30000,
  WAIT_TOO_LONG_MS: 30000,
  WAIT_USUAL_MS: 4000,
  // A connection that was back for less than this was not back.
  BACK_MS: 4000,
  // A connection that is back sooner is not mentioned.
  RECONNECTING_AFTER_MS: 1500,
  // The characters of the reply around the place its voice has reached that
  // are compared with what the microphone hears (about 6 s back, 4 s ahead:
  // the place is estimated from the part's length).
  SAID_BEFORE: 90,
  SAID_AFTER: 60,
};

// On the screen when the start got no answer and the recording goes on alone.
// (Peter, 30 December 2026: word for word.)
export const SLOW_START_TEXT = 'The connection is slow. Loore answers after Stop.';

export const SILENT_REPLY_TEXT = "Loore's voice is missing for now. "
  + 'You can read the answer here, and go on speaking.';

const newEntry = () => ({
  segments: [], // in the order they were said
  id: null, // in the thread
  saved: [], // the segments the thread has
  // The words of each segment that the last turn had, and the thread has.
  sentWords: new Map(),
  savedWords: new Map(),
  nothing: 0, // sounds in a row that brought no new word
  owed: false, // its reply was dropped, so it has to be sent again
  unused: 0, // replies nobody heard: dropped, or "[listening]"
  listening: false, // the model waits for the rest
  silentSent: false,
  posting: null, // the turn on its way: {key, segments, words, trouble, missing}
  kept: false, // closed: its recording was handed over
});

const newReply = (key, askedAt) => ({
  key, id: null, text: '', parts: [], loaded: 0, played: 0, begun: false,
  begunAt: null, soundAt: null, done: false, error: null, askedAt,
});

export function createEngine({
  clock, position = () => null, keyPrefix = '', parentId: startParent = null,
}) {
  let now = clock();
  let out = [];

  let muted = false;
  let microphone = true;
  let blocked = null; // the browser refuses the microphone: what to do
  let wordless = 0; // sounds without a word while Loore spoke
  let alarmAt = null; // the last time Loore's voice, or a noise, was taken for the person's
  const stops = []; // Loore held by the voice alone: whether each was right
  let noEcho = false; // Loore's voice doesn't come back through the microphone
  let offlineSince = null;
  let starting = false; // the server has not answered the start yet
  let behind = 0; // how far the sound is behind on its way, in ms
  let lineSince = null; // since when an answer waits for the line
  let waited = 0; // how long the person has waited for the line, in ms
  let tickedAt = null;
  let behindAt = 0; // the last time it was: words that are missing may still come
  let lastOffline = null; // the break before: {since, until}
  let quieter = false;
  let held = false;

  let voice = false;
  let voiceSince = now;
  let sure = false; // that it is a voice
  let sureSince = now;
  let voiceEndedAt = now;
  let dip = 0; // the voice may be over already (see tick)
  let lastWordAt = 0;
  let lastActivity = now;

  let current = 1;
  const segments = new Map();

  let parentId = startParent;
  let entry = newEntry();
  let reply = null;
  let lastReply = null;
  let turns = 0;
  let passedAt = now; // the last answer was heard, or stopped
  let heldSince = now; // and was asked for: the running recording has all since

  let promised = false; // Loore said it will prepare a change at Stop
  let plain = null; // why the recording is to go on alone
  let stopAt = null; // Stop was pressed then; the answer is said to its end

  let note = null; // what went wrong with the last reply
  let ending = null;
  let over = null;

  const command = (type, data = {}) => { out.push({ type, ...data }); };
  const loose = () => [...segments.values()].filter((s) => !s.closed);

  // ── The entry's words ──────────────────────────────────────────────────

  // A segment's own words: without what Loore was saying at its start.
  const ownWords = (segment) => (
    segment.spoken ? withoutEcho(segment.text, segment.spoken) : segment.text.trim());

  // The words each of these segments has. The sound of some was sent again
  // with the segment after them: then its words take the place of theirs
  // (words.js, heardAgain).
  const wordsBySegment = (numbers) => {
    const words = new Map();
    numbers.forEach((n) => {
      const segment = segments.get(n);
      if (segment.closed && !segment.settled && segment.fixed !== null) {
        words.set(n, segment.fixed);
        return;
      }
      const own = ownWords(segment);
      // One before it may stand in the entry before this one, or have its
      // words from the recording by now: then they are as they were.
      const wordsNow = (m) => segments.get(m).fixed ?? words.get(m) ?? null;
      const before = segment.again.filter((m) => wordsNow(m) !== null);
      if (!before.length) {
        words.set(n, own);
        return;
      }
      const olds = before.map(wordsNow);
      const final = segment.final && !segment.lost;
      const key = JSON.stringify([olds, own, final]);
      if (segment.known !== key) {
        segment.known = key;
        segment.shares = heardAgain(olds, own, {
          final, skip: segment.skip, inside: segment.inside,
        });
      }
      before.forEach((m, i) => {
        if (words.has(m) && segments.get(m).fixed === null) words.set(m, segment.shares[i]);
      });
      words.set(n, segment.shares[before.length]);
    });
    return words;
  };

  const textOf = (numbers) => [...wordsBySegment(numbers).values()].filter(Boolean).join(' ');

  // What this segment says that was not said before it.
  const newWordsOf = (segment) => {
    if (!segment.again.length) return ownWords(segment);
    const { number } = segment;
    return wordsBySegment([...entry.segments.filter((n) => n < number), number]).get(number);
  };

  // The entry's words that are not among the *known* ones (wordsBySegment).
  // The same words, understood better since, say nothing new; a segment's
  // last word may come late.
  const unknownWords = (known) => {
    const words = wordsBySegment(entry.segments);
    const joined = (list) => list.filter(Boolean).join(' ');
    const count = (text) => wordsOf(text).length;
    const all = joined([...words.values()]);
    const before = joined([...known.values()]);
    const after = (old, text) => (count(text) > count(old) ? heardAgain([old], text)[1] : '');
    const last = after(before, all);
    if (count(all) - count(before) <= count(last)) return last;
    // Some of the new ones stand between the known ones.
    return joined([...words].map(([n, text]) => (
      known.has(n) ? after(known.get(n), text) : text)));
  };

  // Sounds of thinking are written down but don't ask for a reply.
  const hasNewWords = () => !onlyHesitation(unknownWords(entry.sentWords));

  // ── Time ───────────────────────────────────────────────────────────────

  // When the last word came of what was kept until the start was answered, up
  // to this segment: much sound at once is understood for some seconds, and
  // what is said meanwhile waits behind it.
  const keptWordAt = (number) => Math.max(0, ...loose()
    .filter((s) => s.kept && s.number <= number).map((s) => s.wordAt));

  // Sound that holds no words: a fan that was switched on, a street. A voice
  // that begins while it goes on counts from there.
  const isNoise = () => voice && offlineSince === null && now - Math.max(
    voiceSince, lastWordAt, sure ? sureSince : 0, lastOffline ? lastOffline.until : 0,
    keptWordAt(current), behindAt,
  ) > RULES.NOISE_MS;

  // Since when the person has said nothing.
  const quietSince = () => {
    if (!voice) return voiceEndedAt;
    return isNoise() ? Math.max(voiceSince, lastWordAt) : now;
  };
  const quietFor = () => now - quietSince();

  // While the sound is behind, none of it is late; after OFFLINE_MS the
  // recording is asked, as without a connection.
  const arrivesAt = (segment) => Math.max(segment.committedAt,
    Math.min(behindAt, segment.committedAt + RULES.OFFLINE_MS));

  // Sent once more after a break: its words come one after another again, and
  // the connection may stop in the middle of them. Only the service can say
  // which was the last one.
  const waitsSince = (segment) => Math.max(arrivesAt(segment),
    segment.resent ? segment.wordAt : 0, keptWordAt(segment.number));

  // The segment's words may still come.
  const isWaiting = (segment, patience) => {
    if (segment.closed || segment.final) return false;
    if (segment.committedAt === null) return !isNoise();
    if (!ending && !segment.resent && segment.wordAt > segment.committedAt && now - segment.wordAt
        >= (endsSentence(segment.text) ? RULES.SENTENCE_END_MS : RULES.LAST_WORD_MS)
        // Of the sound that was sent again only the old words may be there.
        && hasWords(newWordsOf(segment))) {
      return false;
    }
    // Stop waits for nothing longer.
    if (patience) return now - (ending ? segment.committedAt : arrivesAt(segment)) < patience;
    if (offlineSince === null) return now - waitsSince(segment) < RULES.LAST_WORDS_MS;
    return starting || now - offlineSince < RULES.OFFLINE_MS
      || now - segment.committedAt < RULES.PAUSE_MS;
  };

  // The person waits for an answer, and the line is why: their words are not
  // there yet, or the server has not taken the turn. Not when it has: a model
  // that looks things up may take a minute. Nor for a sound that goes on: a noise
  // is never sent off.
  const waitsForLine = () => !starting && !muted && microphone && !speaking()
    && (!!entry.posting || loose().some((s) => s.committedAt !== null && !s.final
      && !s.aside && !s.echo && isLongEnough(s)));
  const waitFor = () => (lineSince === null ? 0 : Math.min(now - lineSince, quietFor()));

  const isLongEnough = (segment) => hasWords(newWordsOf(segment))
    || (segment.endedAt ?? now) - segment.startedAt >= RULES.UNHEARD_SOUND_MS;

  // Not one word since the commit, and that for so long: the connection
  // has stopped, though nothing says so yet, and what came before may be
  // half a sentence.
  const isLate = (segment) => segment.committedAt !== null
    && (segment.resent || segment.wordAt <= segment.committedAt)
    && now - waitsSince(segment) >= RULES.LAST_WORDS_MS;

  // Words of this segment were lost, most likely with the connection; only
  // its recording has them (*unheard*: a turn that asks for it is, or was,
  // on its way).
  const isMissing = (segment) => (segment.lost || segment.unheard
    || (!segment.final && (offlineSince !== null || isLate(segment)))) && isLongEnough(segment);

  // ── Loore's voice ──────────────────────────────────────────────────────

  const speaking = () => !!(reply && reply.begun);

  const beQuieter = () => {
    if (quieter) return;
    quieter = true;
    command('quieter');
  };
  const hold = () => {
    if (held) return;
    held = true;
    quieter = true;
    command('hold');
  };
  const beLouder = () => {
    if (!quieter) return;
    quieter = false;
    held = false;
    command('louder');
  };

  // What Loore says around this moment: from a little before the segment
  // began until a little ahead of its voice.
  const listenAlong = (segment) => {
    if (!speaking() || (segment.from && segment.from !== reply)) return;
    // Said before this reply was asked for.
    if (entry.segments.includes(segment.number)) return;
    const at = charactersHeard(reply.text, reply.parts, position());
    if (!segment.from) {
      segment.from = reply;
      segment.fromCharacter = Math.max(0, at - RULES.SAID_BEFORE);
    }
    segment.spoken = reply.text.slice(segment.fromCharacter, at + RULES.SAID_AFTER);
  };

  // ── The entry's end ────────────────────────────────────────────────────

  // Nothing joins this entry any more: its recording can go.
  const keepRecording = () => {
    if (entry.kept || entry.id === null) return;
    entry.kept = true;
    const numbers = entry.segments.filter((n) => entry.saved.includes(n));
    const words = wordsBySegment(entry.segments);
    entry.segments.forEach((n) => {
      const segment = segments.get(n);
      Object.assign(segment, { closed: true, fixed: segment.fixed ?? words.get(n) });
    });
    if (numbers.length) command('recording', { entryId: entry.id, segments: numbers });
  };

  const startNextEntry = () => {
    keepRecording();
    // "Yes" over Loore's last words may still become the next entry's.
    const clean = !!reply.finishedAt && !voice && !loose().some((s) => !s.final || s.aside);
    command('passed', { entryId: entry.id, parentId: reply.id, clean });
    promised = promised || !!reply.atStop;
    passedAt = now;
    heldSince = reply.askedAt;
    parentId = reply.id;
    lastReply = reply;
    reply = null;
    quieter = false;
    held = false;
    entry = newEntry();
    lastActivity = now;
  };

  const join = (segment) => {
    segment.aside = false;
    if (!entry.segments.includes(segment.number)) entry.segments.push(segment.number);
    entry.segments.sort((a, b) => a - b);
  };

  // ── Going on, and speaking over ────────────────────────────────────────

  // The person went on before Loore's voice began (or as it began): the
  // reply is not used, and the entry stays open.
  const dropReply = () => {
    if (reply.loaded) command('silence');
    if (reply.id !== null) {
      command('unfollow', { replyId: reply.id });
      command('stop', { replyId: reply.id, heard: 0 });
    }
    reply = null;
    quieter = false;
    held = false;
    entry.unused += 1;
    entry.owed = true;
  };

  // Loore is silent in the middle; the server learns how far it was heard.
  const hush = ({ ended = false } = {}) => {
    const heard = charactersHeard(reply.text, reply.parts, position());
    command('silence');
    command('unfollow', { replyId: reply.id });
    command('stop', { replyId: reply.id, heard, ...(ended ? { ended } : {}) });
    reply.heard = heard;
    startNextEntry();
  };

  const interrupt = (segment) => {
    const agreed = loose().filter((s) => s.aside && s.number < segment.number
      && s.endedAt !== null && segment.startedAt - s.endedAt < 2 * RULES.ANSWER_MS);
    hush();
    agreed.forEach(join);
    join(segment);
  };

  // Whether the person's sound went on when Loore's was over.
  const outlastsLoore = (segment) => {
    const over = segment.from && segment.from.finishedAt;
    if (!over) return false;
    const until = segment.endedAt ?? (segment.number === current && voice ? now : voiceEndedAt);
    return until - over > RULES.ECHO_LASTS_MS;
  };

  // The person speaks while Loore does.
  const stopLoore = (segment) => {
    // Both began at the same moment: they go on with the same entry.
    const together = !entry.kept
      && segment.startedAt < (reply.soundAt ?? now) + RULES.SAME_MOMENT_MS;
    if (together) {
      join(segment);
      dropReply();
    } else {
      interrupt(segment);
    }
  };

  const falseAlarm = () => {
    alarmAt = now;
    command('lessSensitive');
  };

  // Loore was held by the voice alone: whether it was a voice.
  const judgeStop = (segment, wasRight, isLoore = false) => {
    if (!segment.stopped) return;
    segment.stopped = false;
    // Its own voice from the loudspeaker would stop it each time.
    stops.push(...(isLoore ? new Array(RULES.WRONG_STOPS).fill(false) : [wasRight]));
  };
  const mayHold = () => {
    const last = stops.slice(-RULES.WRONG_STOPS);
    return noEcho && (last.length < RULES.WRONG_STOPS || last.some(Boolean));
  };

  // What a segment's words change.
  const judge = (segment) => {
    if (segment.closed) return;
    if (!hasWords(segment.again.length ? newWordsOf(segment) : segment.text)) {
      if (segment.final && !segment.lost) judgeStop(segment, false);
      return;
    }
    listenAlong(segment);
    const echo = !!segment.spoken && isEcho(segment.text, segment.spoken, segment.final);
    if (echo && outlastsLoore(segment)) {
      segment.spoken = null;
    } else if (echo) {
      segment.echo = true;
      if (segment.final) {
        // One that was not sure did not make Loore quieter: there is nothing
        // to learn from it.
        if (segment.sure) falseAlarm();
        judgeStop(segment, false, true);
        entry.segments = entry.segments.filter((n) => n !== segment.number);
      }
      return;
    }
    segment.echo = false;
    judgeStop(segment, true);
    entry.nothing = 0;
    lastActivity = now;
    note = null;
    if (ending || !reply) {
      join(segment);
    } else if (!reply.begun || entry.segments.includes(segment.number)) {
      // Its last words may also come (or only be confirmed) when Loore's
      // voice has begun: only more words than were sent change anything.
      join(segment);
      if (hasNewWords()) dropReply();
    } else {
      segment.aside = letsLooreGoOn(ownWords(segment), segment.final);
      if (!segment.aside) stopLoore(segment);
    }
  };

  // ── The turn ───────────────────────────────────────────────────────────

  // Stop, and nothing is unanswered: Loore's closing turn is asked for.
  const sendStop = () => {
    turns += 1;
    const key = `${keyPrefix}${turns}`;
    entry.posting = {
      key, segments: [], words: new Map(), trouble: false, missing: false,
    };
    // A promised change is waited for as words are.
    Object.assign(ending, { key, sentAt: now, isEmpty: !promised });
    command('turn', {
      key, text: '', parentId, replaces: null, silent: false, segments: [], missing: false,
      pausedAt: quietSince(), final: true, promised, after: null,
    });
  };

  const sendTurn = ({ silent = false, final = false } = {}) => {
    const earlier = entry.posting;
    turns += 1;
    const key = `${keyPrefix}${turns}`;
    const numbers = [...entry.segments];
    const lost = loose().filter((s) => isMissing(s) && s.committedAt !== null);
    lost.forEach((s) => { if (!numbers.includes(s.number)) numbers.push(s.number); });
    numbers.sort((a, b) => a - b);
    entry.segments = [...numbers];
    const missing = numbers.some((n) => isMissing(segments.get(n)));
    // The recording of these is used; their words are not waited for. Until
    // the thread has them, only the recording does (see isMissing).
    if (missing) {
      numbers.map((n) => segments.get(n)).forEach((s) => {
        Object.assign(s, { unheard: isMissing(s), final: true, lost: false });
      });
    }
    entry.sentWords = wordsBySegment(numbers);
    entry.owed = false;
    entry.listening = false;
    entry.silentSent = silent;
    entry.posting = {
      key, segments: numbers, words: entry.sentWords, trouble: false, missing,
    };
    if (final) Object.assign(ending, { key, sentAt: now });
    else reply = newReply(key, now);
    note = null;
    command('turn', {
      key,
      text: textOf(numbers),
      parentId,
      replaces: entry.id,
      silent,
      segments: numbers,
      missing,
      pausedAt: quietSince(),
      ...(final ? { final, promised, after: earlier ? earlier.key : null } : {}),
    });
  };

  // ── The end ────────────────────────────────────────────────────────────

  const isWorth = (text) => hasWords(text) && !onlyHesitation(text);
  // Also what was said last, when its words have not come in time.
  const isLost = (s) => isMissing(s) || (!s.final && isLongEnough(s));
  const joinLost = () => loose().filter((s) => isLost(s) && !s.aside && !s.echo).forEach(join);

  // There was a voice since the last answer, and no word of it came.
  const isUnwritten = () => loose()
    .filter((s) => !s.aside && !s.echo && !s.settled && s.startedAt >= passedAt
      && !hasWords(s.text))
    .reduce((ms, s) => ms + (s.endedAt ?? now) - s.startedAt, 0) >= RULES.UNWRITTEN_MS;
  // Something may have been said that only the recording has: that, or not one
  // turn was sent in all this time (a voice that hardly stands out from the
  // room). It is never deleted: the recording is used as any other is.
  const isUnheard = () => turns === 0 || isUnwritten();

  const isOver = (how) => {
    over = how;
    ending = null;
    voice = false;
  };

  const finish = () => {
    joinLost();
    // The page closes while a turn is on its way: it arrives all the same,
    // unless it is in trouble.
    const { posting } = entry;
    const known = posting && !posting.trouble ? posting : null;
    const has = new Set([...entry.saved, ...(known ? known.segments : [])]);
    const text = unknownWords(known ? known.words : entry.savedWords);
    if (entry.id !== null && !posting) keepRecording();
    const { reason, message = null, code = null } = ending;
    command('finish', {
      reason,
      message,
      code,
      text: isWorth(text) ? text : null,
      parentId: entry.id ?? parentId,
      missing: entry.segments.some((n) => !has.has(n) && isLost(segments.get(n))),
      unheard: isUnheard(),
    });
    isOver({ reason, message, code });
  };

  // The recording that runs along goes on alone: it holds everything since
  // the last answer that was heard.
  const goOnRecording = (why) => {
    if (speaking()) hush({ ended: true });
    else if (reply) dropReply();
    command('over', {
      reason: 'recording', why, parentId, ...(why === 'finalize' ? {} : { gaveWay: true }),
    });
    isOver({ reason: 'recording', why });
  };

  const endCall = (reason, { message = null, code = null } = {}) => {
    if (over || ending) return;
    if (speaking()) {
      hush({ ended: true });
    } else if (reply && reason === 'leave') {
      // It is written all the same, and stands in the thread.
      command('silence');
      if (reply.id !== null) command('unfollow', { replyId: reply.id });
    } else if (reply) dropReply();
    ending = { reason, message, code, at: now };
    if (voice) { voice = false; voiceEndedAt = now; }
  };

  // Stop: one request, with all that was not answered yet; the server says
  // whether it gets the usual reply, or Loore only closes the conversation.
  // Without the words, or where some may be missing, the recording does it.
  const answerStop = () => {
    joinLost();
    const isOpen = entry.id !== null || !!entry.posting;
    const isSaid = isWorth(textOf(entry.segments));
    // The transcription never said what it was: a short "yes", or nothing.
    // Also over Loore's voice, which Stop may just have ended.
    const isUnknown = loose().some((s) => (
      !s.final && !s.aside && !s.echo && s.startedAt >= heldSince));
    if (isUnknown || entry.segments.some((n) => isLost(segments.get(n)))
        || (entry.posting && entry.posting.missing) || (isOpen && !isSaid)
        || isUnwritten() || (turns === 0 && !isSaid)) {
      goOnRecording('finalize');
    } else if (isSaid) sendTurn({ final: true });
    else sendStop();
  };

  const stopCall = (reason) => {
    if (over || ending) return;
    endCall(reason);
    ending.stop = true;
  };

  // Whether Stop was pressed just as Loore began to speak (or a second time
  // right after that).
  const isForThisAnswer = () => speaking() && now - (stopAt ?? reply.soundAt ?? now)
    < RULES.STOP_HEARD_MS;

  // ── What time decides ──────────────────────────────────────────────────

  const commitSegment = (segment) => {
    segment.committedAt = now;
    segment.endedAt = Math.min(now, quietSince());
    command('commit', { segment: segment.number });
    current = segment.number + 1;
    // The sound goes on (a noise): the next segment has begun.
    if (voice) openSegment();
  };

  // Whether the sentence that ends before segment *next* was still at its
  // end when both were heard as one.
  const isSentenceEnd = (number, next, words) => endsSentence(words.get(number))
    && [...segments.values()].some((s) => s.final && !s.lost && s.again.includes(number)
      && (s.number === next || s.again.includes(next)));

  // The segments whose sound is sent again before the next one.
  const soundAgain = () => {
    const nothing = { numbers: [], skip: 0, inside: false };
    if (speaking() || offlineSince !== null || behind > RULES.BEHIND_MS || entry.nothing >= RULES.AGAIN_FOR_NOTHING
      || (entry.posting && entry.posting.missing)) return nothing;
    const words = wordsBySegment(entry.segments);
    const numbers = [];
    let length = 0;
    let inside = false; // the sentence began before that
    for (let n = current - 1; segments.has(n); n -= 1) {
      const s = segments.get(n);
      const joined = entry.segments.includes(n);
      if (s.closed || s.aside || s.echo || s.lost || s.unheard || s.settled) break;
      // Kept until the start was answered: with its pauses it is longer than
      // its sound, so nobody knows which words the last seconds of it hold.
      if (s.kept) break;
      // Loore's own words were cut off its beginning.
      if (s.from && ownWords(s) !== s.text.trim()) break;
      if (joined || !s.final) {
        const ms = (s.endedAt ?? now) - s.startedAt + RULES.AROUND_MS;
        if (numbers.length && isSentenceEnd(n, numbers[0], words)) break;
        inside = length + ms > RULES.AGAIN_MS;
        // Two or three words alone would not be recognised again: before
        // them comes the end of the longer piece, too.
        if (inside && length >= RULES.AGAIN_MS / 2) break;
        numbers.unshift(n);
        length += ms;
        if (inside) break;
      } // else: a sound without words
    }
    // Of a piece that makes it too long only the end is sent.
    return numbers.length
      ? { numbers, inside, skip: Math.max(0, 1 - RULES.AGAIN_MS / length) } : nothing;
  };

  function openSegment() {
    const again = soundAgain();
    const segment = {
      number: current, startedAt: voiceSince, endedAt: null, committedAt: null, wordAt: 0,
      text: '', final: false, lost: false, closed: false, aside: false, echo: false,
      unheard: false, settled: false, from: null, fromCharacter: 0, spoken: null,
      again: again.numbers, skip: again.skip, inside: again.inside, stopped: false, fixed: null,
      resent: false, kept: starting, sure, place: null,
    };
    segments.set(current, segment);
    if (again.numbers.length) {
      command('again', {
        segment: current,
        segments: again.numbers,
        seconds: again.skip ? RULES.AGAIN_MS / 1000 : null,
      });
    }
    if (speaking()) listenAlong(segment);
    else if (lastReply && !lastReply.heard
        && segment.startedAt - lastReply.finishedAt < RULES.ECHO_BEGINS_MS) {
      segment.from = lastReply;
      segment.fromCharacter = Math.max(0, lastReply.text.length - 90);
      segment.spoken = lastReply.text.slice(segment.fromCharacter);
    }
    return segment;
  }

  // How much of Loore's answer was left when this was said, in ms.
  const leftAfter = (segment) => {
    const { place } = segment;
    if (!place || !place.at) return now - (segment.endedAt ?? now);
    const { at: { part, share }, more } = place;
    const lengths = lastReply.parts.slice(part).map((p) => p.seconds * 1000);
    return lengths.reduce((a, b) => a + b, 0) - share * (lengths[0] || 0) + more;
  };

  const finishReply = () => {
    if (!reply || !reply.done || reply.played < reply.loaded) return;
    if (!reply.begun && reply.loaded) return; // waits for the person's sound
    reply.finishedAt = now;
    if (reply.error) note = reply.error;
    command('unfollow', { replyId: reply.id });
    startNextEntry();
    // "Yes", said over Loore's last words, is an answer; earlier it only
    // showed that the person was listening.
    loose().filter((s) => s.aside).forEach((s) => {
      if (leftAfter(s) < RULES.ANSWER_MS) join(s);
      else if (s.final) s.closed = true;
    });
  };

  const loadParts = () => {
    while (reply.parts[reply.loaded]) {
      const part = reply.parts[reply.loaded];
      command('load', {
        replyId: reply.id, index: reply.loaded, url: part.url, seconds: part.seconds,
      });
      reply.loaded += 1;
    }
  };

  // Said, sent off and late, and only the service can say what it was.
  const isComing = (s) => s.resent && s.committedAt !== null && !s.final && !s.aside && !s.echo
    && !s.unheard && isLongEnough(s);

  // Loore's voice begins unless the person may be going on.
  const mayBegin = () => {
    if (voice && !isNoise()) return false;
    if (loose().some(isComing)) return false;
    if (loose().some((s) => !entry.saved.includes(s.number)
        && isWaiting(s, RULES.NO_WORD_MS))) return false;
    const last = entry.segments[entry.segments.length - 1];
    const words = last ? newWordsOf(segments.get(last)) : '';
    return !(hasWords(words) && onlyHesitation(words) && quietFor() < RULES.HESITATION_MS);
  };

  const settle = () => {
    if (over) return;

    // The answer that Stop let go on was heard, or what the person had said
    // before Stop has ended it: now it is as after any Stop.
    if (stopAt !== null && !speaking()) stopCall('stopped');

    // The live time is used up with the answer that was just heard.
    if (!ending && !reply && lastReply && lastReply.then) {
      const { then } = lastReply;
      lastReply.then = null;
      if (then === 'close') endCall('close');
      else goOnRecording('limit');
      if (over) return;
    }

    const open = segments.get(current);
    if (open && open.committedAt === null) {
      // What is said before the server has answered stays in one piece: it is
      // understood better as a whole, and nothing waits for it.
      const quiet = !starting && quietFor() >= RULES.COMMIT_MS
        && (!voice || hasWords(newWordsOf(open)));
      if (quiet || ending) commitSegment(open);
    }

    if (ending && ending.isEmpty) {
      // Nothing of theirs is on its way: they don't wait for a slow line.
      if (now - ending.sentAt >= RULES.ENDING_MS) finish();
      return;
    }
    if (ending && ending.key) {
      if (entry.posting.trouble && now - ending.sentAt >= RULES.STOP_TROUBLE_MS) {
        goOnRecording('finalize');
      }
      return;
    }
    if (ending) {
      const waiting = loose().some((s) => (offlineSince === null
        ? !s.final : isWaiting(s, RULES.ENDING_MS)))
        || (!ending.stop && entry.posting && !entry.posting.trouble);
      if (waiting && now - ending.at < RULES.ENDING_MS) return;
      if (ending.stop) answerStop();
      else finish();
      return;
    }

    // The turn on its way is not waited for: the recording has all of it.
    // But an answer the server is making already is heard: only the
    // transcription is gone then.
    const isGone = offlineSince !== null && !starting && !(reply && !entry.posting)
      && now - offlineSince >= RULES.BEHIND_TOO_FAR_MS;
    if (!speaking() && (behind >= RULES.BEHIND_TOO_FAR_MS || isGone
      || waited >= RULES.WAIT_TOO_LONG_MS)) {
      goOnRecording('slow');
      return;
    }
    if (offlineSince !== null && !starting && now - offlineSince >= RULES.PLAIN_AFTER_MS) {
      plain = plain || 'lost';
    }
    if (plain && !reply && !(entry.posting && !entry.posting.trouble)) {
      goOnRecording(plain);
      return;
    }

    // Words that came late and not in time: before Loore answers what it does
    // not know in full, the recording has to say it.
    if (reply && !reply.begun) {
      const tooLate = loose().filter((s) => isComing(s) && !isWaiting(s));
      if (tooLate.length) {
        tooLate.forEach(join);
        dropReply();
      }
    }
    if (reply && !reply.begun && reply.loaded && mayBegin()) {
      reply.begun = true;
      reply.begunAt = now;
      command('begin', { replyId: reply.id });
    }

    if (speaking()) loose().filter((s) => !s.final).forEach(listenAlong);
    if (reply && offlineSince !== null && voice && (sure || !speaking())
        && now - (speaking() ? sureSince : voiceSince) >= RULES.UNHEARD_SPEECH_MS) {
      const segment = segments.get(current);
      if (speaking()) {
        interrupt(segment);
      } else {
        join(segment);
        dropReply();
      }
    }
    if (speaking() && !voice && reply.soundAt !== null
        && now - Math.max(reply.soundAt, voiceEndedAt) >= RULES.NO_ECHO_MS) noEcho = true;
    const speech = segments.get(current);
    if (speaking() && offlineSince === null && reply.soundAt !== null && voice && sure && speech
        && now - sureSince >= RULES.HOLD_MS && !dip && !hasWords(speech.text) && !isNoise()
        && (held || mayHold())) {
      speech.stopped = true;
      hold();
    }
    if (quieter && speaking()) {
      const undecided = loose().some((s) => s.sure && !s.aside && !s.echo
        && isWaiting(s, RULES.NO_WORD_MS));
      if (voice && sure ? isNoise() : !undecided) beLouder();
    }
    if (speaking() && now - (reply.soundAt ?? now) >= RULES.KEEP_MS) keepRecording();
    if (alarmAt !== null && now - alarmAt >= RULES.SENSITIVE_AGAIN_MS) {
      alarmAt = null;
      wordless = 0;
      command('asSensitive');
    }

    const heardAll = !loose().some((s) => !s.aside && !s.echo && isWaiting(s));
    if (!reply && !entry.posting && heardAll && !starting) {
      const lost = loose().some((s) => isMissing(s) && !s.unheard && s.committedAt !== null);
      const text = textOf(entry.segments);
      const usual = endsSentence(text) ? RULES.SENTENCE_PAUSE_MS : RULES.PAUSE_MS;
      const pause = entry.unused >= RULES.MAX_DROPPED ? RULES.LONG_PAUSE_MS : usual;
      const said = !onlyHesitation(text);
      if (((entry.owed && said) || hasNewWords() || lost) && quietFor() >= pause) {
        sendTurn();
      } else if (entry.listening && !entry.silentSent && !muted && microphone
          && quietFor() >= RULES.SILENT_MS) {
        sendTurn({ silent: true });
      }
    }

    // Without the transcription, or before it has the sound, there are no words,
    // but somebody speaks.
    if (voice && (offlineSince !== null || behind > RULES.BEHIND_MS)) lastActivity = now;
    const busy = entry.posting ? !entry.posting.trouble : !!reply;
    if (!busy && now - lastActivity >= RULES.NOBODY_SPOKE_MS) {
      stopCall('quiet');
      settle();
    }
  };

  // ── Events ─────────────────────────────────────────────────────────────

  // The thread has the entry as it was sent.
  const entrySaved = ({ entryId, text }) => {
    const numbers = entry.posting.segments;
    entry.id = entryId;
    entry.saved = numbers;
    entry.savedWords = entry.posting.words;
    entry.posting = null;
    numbers.forEach((n) => { segments.get(n).unheard = false; });
    if (!text) return;
    lastActivity = now;
    // Its words from the recording, for all of its segments: what the
    // transcription still says of them would double them. So would the segment
    // after them, when their sound was sent again with it: *fixed* is what
    // each of them says, and what was not known before is the last one's.
    let words = [text];
    if (numbers.length > 1) {
      const known = [...wordsBySegment(numbers).values()];
      const heard = heardAgain(known, text);
      const added = heard.pop();
      const last = heard.pop();
      const isOther = added === text.trim() && hasWords(known.join(' '));
      words = isOther ? known : [...heard, [last, added].filter(Boolean).join(' ')];
    }
    numbers.forEach((n, i) => {
      Object.assign(segments.get(n), {
        text: i === 0 ? text : '', spoken: null, from: null, settled: true, again: [],
        fixed: words[i],
      });
    });
    entry.sentWords = wordsBySegment(numbers);
    entry.savedWords = entry.sentWords;
  };

  const isCurrent = (event) => !!reply && reply.id !== null && reply.id === event.replyId;

  const events = {
    sound({ since = 0, sure: isSure = true }) {
      if (muted || !microphone || ending || (voice && (sure || !isSure))) return;
      if (!voice) {
        voice = true;
        voiceSince = now - since;
      }
      sure = isSure;
      if (sure) sureSince = now - since;
      const segment = segments.get(current) || openSegment();
      segment.sure = segment.sure || sure;
      if (sure && speaking()) beQuieter();
    },
    silence({ since = 0 }) {
      if (!voice) return;
      voice = false;
      voiceEndedAt = Math.max(voiceSince, now - since);
      const said = segments.get(current);
      if (said && speaking()) said.place = { at: position(), more: held ? 0 : since };
    },
    words({ segment: number, text, final = false, lost = false }) {
      const segment = segments.get(number);
      if (!segment || segment.closed || segment.settled || (segment.final && !final)) return;
      const before = wordsOf(newWordsOf(segment)).length;
      const said = asSaid(text);
      if (said !== segment.text) segment.wordAt = now;
      segment.text = said;
      if (final) segment.final = true;
      const gained = wordsOf(newWordsOf(segment)).length;
      // Words of the sound that goes on now show that it is speech.
      if (number === current && gained > before) lastWordAt = now;
      if (final && !lost && !gained && segment.again.length) entry.nothing += 1;
      if (final && !lost) segment.unheard = false;
      if (lost) segment.lost = true;
      if (final && !lost && segment.from && segment.sure && !hasWords(segment.text)) {
        wordless += 1;
        if (wordless >= RULES.WORDLESS) falseAlarm();
      }
      // Its recording is on its way to be transcribed: that brings them.
      if (entry.posting && entry.posting.missing && entry.posting.segments.includes(number)) {
        if (gained > before) lastActivity = now;
        return;
      }
      judge(segment);
    },
    offline({ starting: isStarting = false }) {
      if (offlineSince !== null && !starting) return;
      starting = isStarting;
      offlineSince = lastOffline && now - lastOffline.until < RULES.BACK_MS
        ? lastOffline.since : now;
    },
    online() {
      if (offlineSince === null) return;
      lastOffline = { since: offlineSince, until: now };
      offlineSince = null;
      starting = false;
      // The kept sound is on its way: its words may take as long as ever.
      loose().filter((s) => !s.final && s.committedAt !== null)
        .forEach((s) => { Object.assign(s, { committedAt: now, resent: true }); });
      const open = segments.get(current);
      if (open && open.kept) open.resent = true;
    },
    microphone({ ok, blocked: refused = null }) {
      microphone = !!ok;
      blocked = ok ? null : refused;
      if (!ok && voice) { voice = false; voiceEndedAt = now; }
      if (ok) voiceEndedAt = now;
      if (!ok) beLouder();
    },
    mute() {
      if (muted) return;
      muted = true;
      if (voice) { voice = false; voiceEndedAt = now; }
      beLouder();
    },
    unmute() {
      if (!muted) return;
      muted = false;
      // The eight seconds of silence count from here.
      voiceEndedAt = now;
    },
    answered({
      key, entryId, replyId, text, then = null, closing = false, aloud = false, code = null,
    }) {
      if (!entry.posting || entry.posting.key !== key) return;
      if (ending && ending.key === key) {
        if (entryId) entrySaved({ entryId });
        keepRecording();
        const why = ending.reason;
        let how = { reason: 'answered', replyId, entryId: entryId || null };
        if (!replyId) how = { reason: why, entryId: entryId || null, ...(code ? { code } : {}) };
        else if (closing) how = { ...how, closing, aloud, why };
        command('over', how);
        isOver(how);
        return;
      }
      entrySaved({ entryId, text });
      if (reply && reply.key === key) {
        reply.id = replyId;
        reply.then = then;
        command('follow', { replyId });
      } else {
        // Dropped while the turn was on its way.
        command('stop', { replyId, heard: 0 });
      }
    },
    trouble({ key }) {
      if (entry.posting && entry.posting.key === key) entry.posting.trouble = true;
    },
    taken({ key }) {
      if (entry.posting && entry.posting.key === key) entry.posting.trouble = false;
    },
    refused({
      key, message, code = null, ends, entryId = null,
    }) {
      if (!entry.posting || entry.posting.key !== key) return;
      if (entryId !== null) entrySaved({ entryId });
      else entry.posting = null;
      if (reply && reply.key === key) reply = null;
      if (ending && ending.isEmpty) {
        finish();
        return;
      }
      if (ending && ending.key === key) {
        if (entryId === null && entry.segments.length) {
          goOnRecording('finalize');
          return;
        }
        keepRecording();
        const how = {
          reason: 'refused', message, code, entryId,
        };
        command('over', how);
        isOver(how);
      } else if (!ends) {
        note = message;
      } else if (entryId === null) {
        // Nothing of it is saved but in the recording, and with that the
        // usual Stop asks again.
        goOnRecording(code === 'live_over' ? 'limit' : 'lost');
      } else {
        endCall('refused', { message, code });
      }
    },
    text(event) {
      if (!isCurrent(event)) return;
      reply.text = event.text || '';
      reply.atStop = reply.atStop || !!event.atStop;
    },
    part(event) {
      if (!isCurrent(event) || reply.parts[event.index]) return;
      reply.parts[event.index] = {
        url: event.url, seconds: event.seconds, text: event.text || '',
      };
      loadParts();
    },
    listening(event) {
      if (!isCurrent(event) || reply.begun) return;
      command('unfollow', { replyId: reply.id });
      reply = null;
      entry.unused += 1;
      entry.listening = true;
      if (event.untilStop) goOnRecording('until-stop');
    },
    done(event) {
      if (!isCurrent(event)) return;
      reply.atStop = reply.atStop || !!event.atStop;
      if (event.text) reply.text = event.text;
      reply.done = true;
      if (event.speech === false) reply.error = SILENT_REPLY_TEXT;
      finishReply();
    },
    failed(event) {
      if (!isCurrent(event)) return;
      if (reply.loaded) {
        reply.done = true;
        reply.error = event.error;
        finishReply();
        return;
      }
      // The entry stays open: it had no answer, so what the person says
      // next belongs to it.
      command('unfollow', { replyId: reply.id });
      reply = null;
      note = event.error;
      lastActivity = now;
    },
    sounding(event) {
      if (isCurrent(event) && reply.soundAt === null) reply.soundAt = now;
    },
    heard(event) {
      if (!isCurrent(event)) return;
      reply.played = Math.max(reply.played, event.index + 1);
      finishReply();
    },
    stop() {
      if (over || ending) return;
      if (!isForThisAnswer()) {
        stopCall('stopped');
      } else if (stopAt === null) {
        stopAt = now;
        events.silence({});
        command('deaf');
      }
    },
    plain({ why, atOnce = false }) {
      plain = why;
      if (!atOnce || ending) return;
      // Nothing is recorded any more: the answer can't be heard to its end.
      if (stopAt !== null) stopCall('stopped');
      else goOnRecording(why);
    },
    leave() {
      // The request that answers Stop outlives the page.
      if (ending && ending.key) {
        isOver({ reason: 'leave' });
        command('over', { reason: 'leave' });
        return;
      }
      endCall('leave');
      ending.reason = 'leave';
      finish();
    },
    tick({ dip: quiet = 0, behind: late = 0 }) {
      dip = quiet;
      behind = late;
      if (speaking() || entry.listening) waited = 0;
      else if (tickedAt !== null && waitFor() >= RULES.WAIT_USUAL_MS) waited += now - tickedAt;
      tickedAt = now;
      if (behind <= RULES.BEHIND_MS) return;
      behindAt = now;
      // Their words come one after another, with gaps: only the service can
      // say which is the last one.
      loose().filter((s) => s.committedAt !== null && !s.final)
        .forEach((s) => { s.resent = true; });
    },
  };

  const handle = (event) => {
    out = [];
    now = clock();
    if (!events[event.type]) return out;
    if (over) {
      // The answer to a turn that was on its way. The recording goes on with
      // its entry, so nobody hears it.
      if (!entry.posting || entry.posting.key !== event.key) return out;
      if (over.reason === 'recording') {
        entry.posting = null;
        if (event.replyId) command('stop', { replyId: event.replyId, heard: 0 });
      } else if (event.entryId) {
        // Its own recording can go, and the thread is known.
        entrySaved(event);
        if (reply) reply.id = event.replyId ?? null;
        keepRecording();
      }
      return out;
    }
    events[event.type](event);
    settle();
    if (!waitsForLine()) lineSince = null;
    else if (lineSince === null) lineSince = now;
    return out;
  };

  // ── What the page shows ────────────────────────────────────────────────

  // "Thinking" says that the person's turn is over. A pause is not the end of
  // it, though a reply is already asked for: they may go on until Loore's
  // voice begins, and with an unfinished sentence Loore waits for them. So it
  // is over when the model has begun to answer (it could have waited), when
  // the sentence was closed and stayed so, or after a long silence.
  const isThinking = () => {
    if (!reply && !entry.posting) return false;
    if (!mayBegin()) return false; // they speak, or may be going on
    if (entry.silentSent || (reply && reply.text)) return true;
    const isClosed = (entry.posting && entry.posting.missing)
      || endsSentence(textOf(entry.segments));
    return quietFor() >= (isClosed ? RULES.TURN_OVER_MS : RULES.SILENT_MS);
  };

  const state = () => {
    if (over) return 'ended';
    if (ending) return 'ending';
    if (stopAt !== null) return 'speaking';
    if (!microphone) return 'no-microphone';
    if ((offlineSince !== null && !starting && now - offlineSince >= RULES.RECONNECTING_AFTER_MS)
        || (entry.posting && entry.posting.trouble) || behind >= RULES.BEHIND_SAID_MS
        || waitFor() >= RULES.WAIT_SAID_MS) return 'reconnecting';
    if (muted) return 'muted';
    if (speaking()) return 'speaking';
    return isThinking() ? 'thinking' : 'listening';
  };

  // The sentence being said, or the last one that was.
  const sentenceOf = (source, at) => {
    if (!source.parts.length) return source.text;
    const places = placesOf(source.text, source.parts);
    return sentenceAt(source.text.slice(0, places[places.length - 1].end), at);
  };

  const view = () => {
    const words = textOf(entry.segments);
    const said = lastReply && !words
      ? sentenceOf(lastReply, lastReply.heard ?? lastReply.text.length) : null;
    return {
      state: state(),
      muted,
      blocked,
      words: speaking() ? null : words || null,
      loore: speaking()
        ? sentenceOf(reply, charactersHeard(reply.text, reply.parts, position())) : said,
      note,
      over,
      // Stop was pressed: the microphone is off, and this is the last answer.
      ...(stopAt !== null && speaking() ? { last: true } : {}),
      // Where the thread opens: the newest node this call made.
      node: (reply && reply.id) ?? entry.id ?? (lastReply ? lastReply.id : null),
    };
  };

  return { handle, view };
}
